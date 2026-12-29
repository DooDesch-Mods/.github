# Thunderstore: at most one update per mod and day

A tag `vX.Y.Z` publishes to GitHub and Nexus at once. Thunderstore gets the newest GitHub release once a day,
at 18:00 German time, by `.github/workflows/thunderstore-daily.yml`. Versions released in between are never
uploaded there. No mod repository uploads to Thunderstore itself.

```sh
python -I thunderstore/daily-upload.py                 # dry run: what would go up
gh workflow run thunderstore-daily.yml -R DooDesch-Mods/.github                       # the same in CI
gh workflow run thunderstore-daily.yml -R DooDesch-Mods/.github -f upload=true        # upload now
python -I thunderstore/daily-upload.test.py            # tests, no network
```

It skips a package that Thunderstore lists as rejected, one that already got an upload today and one that is up
to date. Libraries go first. A dependency pinned to a version that never reached Thunderstore is raised, in the
uploaded manifest only, to the newest version of that library. If the library cannot go up, the mod is skipped
and the report says why.

New mod: add its repository to `mods.txt` with the first release, and copy no `thunderstore` job into its workflow.
