---
number: 18
title: "The packager is REmix's, moved into nsm-installer (nsm-package, nsm-export): what a mod's zip holds is the product file's package section, the release gate is nsm-pins, the packaged window installs with --link, and every check runs before the zip is written."
status: current
---
# DESIGN #18: The packager is REmix's, moved: what the zip holds is product data, the gate is nsm-pins, every check runs first.

`nsm_installer.packager`, `export` and `strip` (issue #4) are REmix's `tools/release/package.py`, `export.py` and
`strip.py` (REmix main c41255ff, the same at d9490409); `sitecustomize.py` came with the window (DESIGN #17).
`nsm-package` makes `dist/<zip>/` and `dist/<zip>-<version>.zip` as DESIGN #4 says; `nsm-export` makes the mod's
public code repo. docs/packaging.md has the keys, the checks and the traps.

- **The file lists are data** (DESIGN #8): REmix's `APP_FILES`, `IN_HOUSE`, `KEEP_NOTES`, `BUILD_FILES` and its
  private words become the product's `package` keys (`files`, `inHouse`, `keepNotes`, `export.files`,
  `privateWords`). REmix's code that knew its own layout becomes rules any mod can use: `onlyUsed` (a folder's scripts
  ship only when a shipped step runs them or shipped code imports them: REmix's `player_scripts`), `packFiles` (a dev
  pack's own files stay out: REmix's profiles and sheets folders), `check` (the mod's own programs that say a tool is
  the official one or a helper is built: REmix's upscaler, audio-tool and native-helper checks), `add` (third-party
  tools and notices copied as they are, each naming its credit: REmix's `bundle_*`).
- **lib/ is credited, not listed**: REmix's `DISTS` was a second list beside the credits; now every lib/ package
  other than nsm-installer must be in the product's `credits` (CLAUDE.md rule 5) and carry licence files, and
  THIRD-PARTY-NOTICES.txt is written from the credits, Python's notices and lib/'s licences, under the mod's own
  `notice`.
- **nsm-installer at the pinned version**: the line of `package.installer`'s requirements file is built as a wheel and
  installed into lib/; the mod's own Python code, build steps and tools go in app/.
- **The release gate is nsm-pins** (DESIGN #7.3): packaging a release runs `pins.check` on that file first; a newer
  patch (1) or a check that couldn't run (2) refuses. A test package (`--test-packs`, `--installer`,
  `--keep-notes`) warns and is named `-test`.
- **The player's installer passes --link** (REmix #194): the packaged window installs with `--link`; a checkout
  copies.
- **`{python}` packaged is the exe**: a step's script runs as `<Mod>.exe run <script>` and a traced step as
  `run -m nsm_installer.trace` (the launcher learned `run -m`). REmix never hit it: its build ran `REmix.exe run`
  itself.
- **Checked before the zip, and by the exe itself**: in-house data read by shipped code, names in the product file the
  package doesn't hold, leaks in text, binaries and bytecode, stray exes, uncredited packages; then the package's own
  exe validates, answers status and imports lib/ (REmix's `smoke.py`, built in).

Decided 2026-12-03 (SpeakingJake: issue #4's brief).

## Rejected
- **Each mod keeps its own package.py on a shared library**: every mod would grow its own checks, and a fix would
  reach one mod. The generic rules above cover what REmix's code did for REmix.
- **A hook in the product file to a mod's packaging script**: DESIGN #8, no code hooks; `check` runs a mod's programs
  as processes (DESIGN #2), which can only stop packaging, never change what goes in.
- **Shipping a stripped nsm-installer**: it is public MIT code; stripping it would only make players' tracebacks harder
  to read.

## Why
The zip is what players get: every mod's should be made the same way, with the same checks, and a fix to packaging
should reach every mod as a pin bump. Keeping the lists as data also keeps each mod's choices (what is in-house, what
is dev-only) in one reviewed place, the product file.
