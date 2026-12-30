# Thunderstore: at most one update per mod and day

A tag `vX.Y.Z` publishes to GitHub and Nexus at once. Thunderstore gets the newest GitHub release once a day,
at 18:07 German time, by `.github/workflows/thunderstore-daily.yml`. Versions released in between are never
uploaded there. No mod repository uploads to Thunderstore itself.

```sh
python -I thunderstore/daily-upload.py                 # dry run: what would go up
gh workflow run thunderstore-daily.yml -R DooDesch-Mods/.github                       # the same in CI
gh workflow run thunderstore-daily.yml -R DooDesch-Mods/.github -f upload=true        # upload now
python -I thunderstore/daily-upload.test.py            # tests, no network
```

## The Thunderstore package

Thunderstore gets its own build: the moderators flag the update check (the MelonLoader warning `LoaderCheck` and the
release check `Nudge`), so the asset `<Mod>_<version>_thunderstore.zip` is built with `-p:StoreBuild=thunderstore`.
GitHub and Nexus keep the normal build. The upload takes only that asset and refuses it when a DLL still carries the
check.

Each mod repository builds it with `.github/workflows/thunderstore.yml`, which calls `thunderstore-build.yml` here
after every release. What to build, the lib folder and the Workspace pin are read from the release workflow of that
tag. By hand for the latest release: `gh workflow run thunderstore.yml -R DooDesch-Mods/<repo>`.

A release that is already on Thunderstore with the check gets its Thunderstore package as the next patch number.
The next GitHub release must skip that number; the step `DooDesch-Mods/.github/thunderstore/version-guard` in each
release workflow stops a tag that does not.

A rejected package stays rejected after a new upload until a moderator approves it. To upload one version for that
review with the next daily run, add `resubmit=<version>` after the repository in `mods.txt`. By hand instead:
`gh workflow run thunderstore-daily.yml -R DooDesch-Mods/.github -f upload=true -f only=<repo> -f allow_rejected=true`.

It skips a package that Thunderstore lists as rejected, one that already got an upload today and one that is up
to date. Libraries go first. A dependency pinned to a version that never reached Thunderstore is raised, in the
uploaded manifest only, to the newest version of that library. If the library cannot go up, the mod is skipped
and the report says why.

New mod: add its repository to `mods.txt` with the first release, copy `thunderstore.yml` and the version guard from another mod, and add no
Thunderstore upload job.
