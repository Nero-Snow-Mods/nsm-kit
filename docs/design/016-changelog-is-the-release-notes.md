---
number: 16
title: "A package's CHANGELOG.md section is its release notes; a tag workflow checks and publishes it, and nsm-pins reads it from GitHub at the tag."
status: current
---
# DESIGN #16: A package's CHANGELOG.md section is its release notes; a tag workflow checks and publishes it, and nsm-pins reads it from GitHub at the tag.

Each package keeps a `CHANGELOG.md` with a `## <x.y.z>` section per release: what was fixed or added and a required
`Players affected:` line (DESIGN #7.1). Pushing a tag `<package>-v<x.y.z>` runs `.github/workflows/release.yml`. It
refuses a tag that isn't on `main`, whose version differs from the package's `pyproject.toml`, or that has no changelog
section (`tools/release_check.py`). Then it runs the tests and makes the GitHub release with the section as its notes.
`nsm-pins` (issue #6, `nsm_installer.pins`) reads tags with `git ls-remote --tags --refs`. It reads each newer
version's notes from `raw.githubusercontent.com/<repo>/<tag>/packages/<package>/CHANGELOG.md`. Neither needs a token.
Exit codes: 0 current or only a newer minor / major, 1 a newer patch, 2 the check couldn't run (an unpinned ref,
offline). How to release and the mods' session-start line: [docs/releases.md](../releases.md). Decided 2026-12-03
(SpeakingJake).

## Rejected
Notes written only in the GitHub release: `nsm-pins` would read them through the REST API, which allows 60
unauthenticated requests an hour, and the notes would sit apart from the code. Auto-generated notes (commit and PR
titles): these don't say whether players are affected. Exit 0 when the check can't run: a release gate that
passes while offline doesn't block a mod's release when it should.

## Why
The notes are reviewed in the same PR as the fix and the version bump. The workflow can check they exist before the
release. Mods read them with only `git` and a plain HTTPS request.
