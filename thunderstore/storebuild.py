#!/usr/bin/env python3
"""The Thunderstore package of a release: the release zip with the DLLs rebuilt for Thunderstore.

Thunderstore's moderators flag the update check, so the DLLs uploaded there are built with
-p:StoreBuild=thunderstore, which leaves it out. GitHub and Nexus keep the normal build.

  storebuild.py plan --source <checkout of the tag>
      prints workspace_ref= and stash=, read from the tag's own release workflow

  storebuild.py build --repo DooDesch-Mods/ScheduleOne-X --tag v1.2.3 --source <checkout of the tag>
                      --workspace <Workspace checkout>
      builds what the release workflow builds, X_<version>_thunderstore.zip and prints its path (nothing when there is nothing to do)

  storebuild.py guard --manifest thunderstore/manifest.json --repo ... --tag v1.2.3
      fails when a new release would reuse a version number that Thunderstore already has
"""
import argparse
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

TEAM = "DooDesch"
TS = "https://thunderstore.io"
SUFFIX = "_thunderstore.zip"

# What a Thunderstore DLL must not contain. .NET stores type names as UTF-8 and string literals as UTF-16.
FORBIDDEN = {
    "the MelonLoader update warning (LoaderCheck)": b"MelonLoaderCheck",
    "the MelonLoader download link": "MelonLoader.Installer/releases".encode("utf-16-le"),
    "the mod update check (Nudge)": "DooDesch-Nudge".encode("utf-16-le"),
}


def problems(zip_bytes):
    """Every forbidden trace in any DLL of the package, as readable lines."""
    found = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        dlls = [n for n in z.namelist() if n.lower().endswith(".dll")]
        if not dlls:
            found.append("the package has no DLL")
        for name in dlls:
            data = z.read(name)
            found += [f"{name} contains {what}" for what, needle in FORBIDDEN.items() if needle in data]
    return found


def num(version):
    return tuple(int(p) for p in version.split("."))


def bump(version):
    major, minor, patch = num(version)
    return f"{major}.{minor}.{patch + 1}"


def package_version(tag_version, published):
    """The version the Thunderstore package of this tag gets; None when Thunderstore already has it.

    `published` is Thunderstore's newest version, or None for a new package. A tag that is already there
    (with the update check) goes up again as the next patch number, which the guard keeps free.
    """
    if published is None or num(tag_version) > num(published):
        return tag_version
    if published == tag_version:
        return bump(tag_version)
    if published == bump(tag_version):
        return None
    raise ValueError(f"Thunderstore already has {published}, newer than the tag {tag_version}")


def release_plan(workflow):
    """What a mod's build-and-release.yml builds, so no repository repeats it elsewhere."""
    projects, lib, extra = [], "lib", []
    for line in workflow.replace("\\\n", " ").splitlines():
        match = re.search(r"dotnet build +(\S+\.csproj)\b(.*)", line)
        if not match or not re.search(r"(--configuration|-c) +Release\b", line) or line.lstrip().startswith("#"):
            continue
        project, rest = match.groups()
        if project not in projects:
            projects.append(project)
        found = re.search(r'WorkspaceLibPath="?\$\{\{ *github\.workspace *\}\}/Workspace/([\w./-]+)', rest)
        if found:
            lib = found.group(1)
        framework = re.search(r" -f +(\S+)", rest)
        flags = (["-f", framework.group(1)] if framework else []) + re.findall(r"[/-]p:BuildEditor=\w+", rest)
        extra += [f for f in flags if f not in extra]
    if not projects:
        raise ValueError("the release workflow has no 'dotnet build <project> --configuration Release'")
    ref = re.search(r"ScheduleOne-Workspace\s+(?:\w[\w-]*:.*\s+)*?ref: *([0-9a-f]{40})", workflow)
    return {"projects": projects, "lib": lib, "args": extra, "workspace_ref": ref.group(1) if ref else "",
            "stash": "ScheduleOne-Stash" in workflow}


def plan_of(source):
    return release_plan(pathlib.Path(source, ".github/workflows/build-and-release.yml").read_text(encoding="utf-8"))


def fetch(url, token=None):
    """The body, or None on 404."""
    headers = {"User-Agent": "thunderstore-storebuild"}
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def published_version(name):
    body = fetch(f"{TS}/api/experimental/package/{TEAM}/{name}/")
    return None if body is None else json.loads(body)["latest"]["version_number"]


def release(repo, tag):
    body = fetch(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", os.environ.get("GITHUB_TOKEN"))
    return None if body is None else json.loads(body)


def download(repo, asset):
    """A release asset, also of a private repository."""
    return subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream",
                           f"repos/{repo}/releases/assets/{asset['id']}"], check=True, capture_output=True).stdout


def rebuild(source, projects, lib, version, extra):
    """Build every project for Thunderstore; returns {dll file name: bytes}."""
    built = {}
    props = [f"-p:Version={version}", f"-p:WorkspaceLibPath={lib}", "-p:StoreBuild=thunderstore",
             "-p:Configuration=Release", "-p:DeployVerifyDisable=true"]
    for project in projects:
        framework = [a for i, a in enumerate(extra) if a == "-f" or (i and extra[i - 1] == "-f")]
        other = [a for a in extra if a not in framework]
        # --no-incremental: a normal build of the same checkout must never be taken for this one.
        subprocess.run(["dotnet", "build", project, "--no-incremental", *props, *framework, *other],
                       cwd=source, check=True, stdout=sys.stderr)
        query = [f"-p:TargetFramework={framework[1]}"] if framework else []
        target = subprocess.run(["dotnet", "msbuild", project, "-getProperty:TargetPath", *props, *other, *query],
                                cwd=source, check=True, capture_output=True, text=True).stdout.strip()
        path = pathlib.Path(source, target)
        built[path.name] = path.read_bytes()
    return built


def repackage(zip_bytes, built, version):
    """The release zip with the rebuilt DLLs, the new version number and no badge of the other DLL."""
    out = io.BytesIO()
    replaced = set()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item)
            base = item.filename.rsplit("/", 1)[-1]
            if base in built:
                data = built[base]
                replaced.add(base)
            elif item.filename == "manifest.json":
                manifest = json.loads(data.decode("utf-8-sig"))
                manifest["version_number"] = version
                data = json.dumps(manifest, indent=2).encode("utf-8")
            elif item.filename == "README.md":
                lines = data.decode("utf-8-sig").splitlines(keepends=True)
                data = "".join(l for l in lines if not l.startswith("[![MLVScan")).encode("utf-8")
            dst.writestr(item.filename, data)
    if not replaced:
        raise ValueError(f"the release zip has none of {', '.join(sorted(built))}")
    return out.getvalue()


def build(args):
    rel = release(args.repo, args.tag)
    if rel is None:
        sys.exit(f"no release {args.tag}")
    tag_version = args.tag.lstrip("v")
    zips = [a for a in rel["assets"] if a["name"].endswith(f"_{tag_version}.zip")]
    if len(zips) != 1:
        sys.exit(f"expected one *_{tag_version}.zip on {args.tag}, found {len(zips)}")
    original = download(args.repo, zips[0])
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        name = json.loads(z.read("manifest.json").decode("utf-8-sig"))["name"]
    version = package_version(tag_version, published_version(name))
    if version is None:
        print(f"Thunderstore already has the package of {args.tag}.", file=sys.stderr)
        return
    plan = plan_of(args.source)
    built = rebuild(args.source, plan["projects"], os.path.abspath(os.path.join(args.workspace, plan["lib"])),
                    version, plan["args"])
    package = repackage(original, built, version)
    found = problems(package)
    if found:
        sys.exit("not a Thunderstore build:\n" + "\n".join(found))
    path = pathlib.Path(f"{name}_{version}{SUFFIX}").resolve()
    path.write_bytes(package)
    print(path)


def show_plan(args):
    plan = plan_of(args.source)
    print(f"workspace_ref={plan['workspace_ref']}")
    print(f"stash={'true' if plan['stash'] else 'false'}")


def guard(args):
    if release(args.repo, args.tag) is not None:
        return  # a re-run of a release that already exists
    name = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8-sig"))["name"]
    version, published = args.tag.lstrip("v"), published_version(name)
    if published is not None and num(version) <= num(published):
        sys.exit(f"::error::Thunderstore already has {name} {published}. Tag v{bump(published)} or higher.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    for flag in ("--repo", "--tag", "--source", "--workspace"):
        b.add_argument(flag, required=True)
    sub.add_parser("plan").add_argument("--source", required=True)
    g = sub.add_parser("guard")
    for flag in ("--repo", "--tag", "--manifest"):
        g.add_argument(flag, required=True)
    args = ap.parse_args()
    {"build": build, "guard": guard, "plan": show_plan}[args.command](args)


if __name__ == "__main__":
    main()
