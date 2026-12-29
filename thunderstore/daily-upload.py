#!/usr/bin/env python3
"""Upload the latest GitHub release of every mod to Thunderstore, at most once a day per mod.

A tag publishes to GitHub and Nexus only. This script, run daily by
.github/workflows/thunderstore-daily.yml, brings Thunderstore up to the newest release; the versions
in between are never uploaded. Without --upload it only prints what it would do.

Only the release asset *_thunderstore.zip goes up, the build without the update check (storebuild.py),
and only when its DLLs carry no trace of it. A release without that asset is skipped.

Skipped: packages Thunderstore lists as rejected (unless mods.txt says resubmit=<version> for exactly
this version, or --allow-rejected names the mod), packages already uploaded today (German time),
packages that are up to date. See thunderstore/README.md.
"""
import argparse
import datetime as dt
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from zoneinfo import ZoneInfo

ORG = "DooDesch-Mods"
TEAM = "DooDesch"
COMMUNITY = "schedule-i"
TS = "https://thunderstore.io"
BERLIN = ZoneInfo("Europe/Berlin")
HERE = pathlib.Path(__file__).resolve().parent

_spec = importlib.util.spec_from_file_location("storebuild", HERE / "storebuild.py")
storebuild = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(storebuild)


class Skip(Exception):
    pass


def fetch(url, token=None, accept="application/json"):
    """Return the body, or None on 404. Every other error is raised."""
    headers = {"User-Agent": "thunderstore-daily-upload", "Accept": accept}
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def get_json(url, token=None):
    body = fetch(url, token)
    return None if body is None else json.loads(body)


def num(version):
    return tuple(int(p) for p in version.split("."))


class Index:
    """What Thunderstore currently has, asked once per package."""

    def __init__(self, get=get_json):
        self.get = get
        self.cache = {}

    def package(self, team, name):
        key = (team, name)
        if key not in self.cache:
            self.cache[key] = self.get(f"{TS}/api/experimental/package/{team}/{name}/")
        return self.cache[key]

    def has_version(self, team, name, version):
        return self.get(f"{TS}/api/experimental/package/{team}/{name}/{version}/") is not None


def check_listing(pkg, version, today, allow_rejected=False):
    """Raise Skip when this release must not go up now."""
    if pkg is None:
        return
    if not allow_rejected and any(c.get("review_status") == "rejected" for c in pkg.get("community_listings", [])):
        raise Skip("rejected on Thunderstore")
    latest = pkg["latest"]
    if num(latest["version_number"]) >= num(version):
        raise Skip("up to date")
    created = dt.datetime.fromisoformat(latest["date_created"].replace("Z", "+00:00"))
    if created.astimezone(BERLIN).date() == today:
        raise Skip(f"already updated today ({latest['version_number']})")


def resolve(candidates, index):
    """Order the candidates so libraries go first, and point dependencies at versions that will exist.

    A mod may pin a library version that was never uploaded, because only the newest release of a day
    goes up. Thunderstore refuses a dependency it does not have, so such a pin is raised to the newest
    version of that library. Returns (ordered, blocked); changes manifest['dependencies'] in place.
    """
    ordered, blocked, state = [], {}, {}

    def visit(name):
        if name in state:
            return state[name]
        state[name] = False  # also ends a dependency cycle
        cand = candidates[name]
        deps = []
        for dep in cand["manifest"]["dependencies"]:
            team, lib, version = dep.rsplit("-", 2)
            planned = None
            if team == TEAM and lib in candidates and visit(lib):
                planned = candidates[lib]["version"]
            if (planned and planned == version) or index.has_version(team, lib, version):
                deps.append(dep)
                continue
            pkg = index.package(team, lib)
            newest = planned or (pkg and pkg["latest"]["version_number"])
            if not newest or num(newest) < num(version):
                blocked[name] = f"needs {dep}, which Thunderstore does not have"
                return False
            deps.append(f"{team}-{lib}-{newest}")
        cand["manifest"]["dependencies"] = deps
        ordered.append(name)
        state[name] = True
        return True

    for name in sorted(candidates):
        visit(name)
    return ordered, blocked


def read_mods(text):
    """mods.txt as {repo: version to resubmit although rejected, or None}."""
    mods = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        repo, *options = line.split()
        if any(not o.startswith("resubmit=") for o in options) or len(options) > 1:
            raise ValueError(f"mods.txt: cannot read '{line}'")
        mods[repo] = options[0].split("=", 1)[1] if options else None
    return mods


def release_package(repo, token):
    """The newest release of a repo: the version and content of its Thunderstore package."""
    rel = get_json(f"https://api.github.com/repos/{ORG}/{repo}/releases/latest", token)
    if rel is None:
        raise Skip("no GitHub release")
    tag_version = rel["tag_name"].lstrip("v")
    zips = [a for a in rel["assets"] if a["name"].endswith(storebuild.SUFFIX)]
    if not zips:
        raise Skip(f"release {rel['tag_name']} has no *{storebuild.SUFFIX}")
    if len(zips) != 1:
        raise ValueError(f"expected one *{storebuild.SUFFIX} on release {rel['tag_name']}, found {len(zips)}")
    data = fetch(zips[0]["browser_download_url"], accept="application/octet-stream")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        manifest = json.loads(z.read("manifest.json").decode("utf-8-sig"))
    version = manifest["version_number"]
    if version not in (tag_version, storebuild.bump(tag_version)):
        raise ValueError(f"manifest says {version}, release is {tag_version}")
    if len(manifest["description"]) > 250:
        raise ValueError("manifest description is longer than 250 characters")
    return {"version": version, "manifest": manifest, "data": data}


def check_package(cand):
    with zipfile.ZipFile(io.BytesIO(cand["data"])) as z:
        missing = {"manifest.json", "icon.png", "README.md"} - set(z.namelist())
    if missing:
        raise ValueError(f"the release zip lacks {', '.join(sorted(missing))}")
    found = storebuild.problems(cand["data"])
    if found:
        raise ValueError("; ".join(found))


def write_package(cand, folder):
    """The release zip, with the dependency list resolve() settled on."""
    path = folder / f"{cand['manifest']['name']}_{cand['version']}.zip"
    with zipfile.ZipFile(io.BytesIO(cand["data"])) as src, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for item in src.infolist():
            if item.filename == "manifest.json":
                out.writestr(item.filename, json.dumps(cand["manifest"], indent=2))
            else:
                out.writestr(item, src.read(item))
    return path


def tcli_config(manifest, repository=TS):
    q = json.dumps  # a JSON string is a valid TOML string
    return "\n".join([
        "[config]",
        'schemaVersion = "0.0.1"',
        "[package]",
        f"namespace = {q(TEAM)}",
        f"name = {q(manifest['name'])}",
        f"versionNumber = {q(manifest['version_number'])}",
        f"description = {q(manifest['description'])}",
        f"websiteUrl = {q(manifest.get('website_url', ''))}",
        "containsNsfwContent = false",
        "[publish]",
        f"repository = {q(repository)}",
        f"communities = [{q(COMMUNITY)}]",
        "[publish.categories]",
        f'{COMMUNITY} = ["mods"]',
        "",
    ])


def upload(cand, repository=TS):
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        package = write_package(cand, folder)
        config = folder / "thunderstore.toml"
        config.write_text(tcli_config(cand["manifest"], repository), encoding="utf-8")
        # tcli reads the token from TCLI_AUTH_TOKEN, so it never appears on a command line.
        subprocess.run(["tcli", "publish", "--file", str(package), "--config-path", str(config)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--upload", action="store_true", help="really upload; without it, only report")
    ap.add_argument("--only", help="one repo from mods.txt, e.g. ScheduleOne-Based")
    ap.add_argument("--allow-rejected", action="store_true",
                    help="also upload a rejected package, for a new review; needs --only")
    args = ap.parse_args()
    if args.allow_rejected and not args.only:
        ap.error("--allow-rejected needs --only")

    if args.upload and not os.environ.get("TCLI_AUTH_TOKEN"):
        sys.exit("TCLI_AUTH_TOKEN is empty: the Thunderstore token is not available here.")

    resubmit = read_mods((HERE / "mods.txt").read_text(encoding="utf-8"))
    repos = list(resubmit)
    if args.only:
        repos = [r for r in repos if r == args.only] or sys.exit(f"{args.only} is not in mods.txt")

    token = os.environ.get("GITHUB_TOKEN")
    index = Index()
    today = dt.datetime.now(BERLIN).date()
    candidates, report, failed = {}, {}, []

    for repo in repos:
        try:
            cand = release_package(repo, token)
            name = cand["manifest"]["name"]
            check_listing(index.package(TEAM, name), cand["version"], today,
                          args.allow_rejected or resubmit[repo] == cand["version"])
            check_package(cand)
            candidates[name] = cand
        except Skip as e:
            report[repo] = f"skipped: {e}"
        except Exception as e:  # one broken mod must not stop the others
            report[repo] = f"ERROR: {e}"
            failed.append(repo)

    ordered, blocked = resolve(candidates, index)
    for name, why in blocked.items():
        report[name] = f"skipped: {why}"
    for name in ordered:
        cand = candidates[name]
        deps = ", ".join(d for d in cand["manifest"]["dependencies"] if d.startswith(TEAM + "-"))
        line = f"{cand['version']}" + (f" (needs {deps})" if deps else "")
        if not args.upload:
            report[name] = f"would upload {line}"
            continue
        try:
            upload(cand)
            report[name] = f"uploaded {line}"
        except subprocess.CalledProcessError as e:
            report[name] = f"ERROR: tcli ended with {e.returncode} for {line}"
            failed.append(name)

    text = "\n".join(f"{k}: {v}" for k, v in report.items())
    print(text)
    if os.environ.get("GITHUB_ACTIONS"):
        # Annotations are readable through the API, the job log is not from every place.
        print("::notice title=Thunderstore::" + text.replace("%", "%25").replace("\n", "%0A"))
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("```\n" + text + "\n```\n")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
