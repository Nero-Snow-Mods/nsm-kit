---
number: 15
title: "The build-step runner is REmix's pack_build as data: a step's reads are declared and reported (@@nsm read lines, REmix's tracer for Python), its writes are what changed in the build, only stale steps rerun, one at a time, into a build folder on the game's drive."
status: current
---
# DESIGN #15: The build-step runner is REmix's pack_build as data: a step's reads are declared and reported, its writes are what changed in the build, only stale steps rerun, one at a time, into a build folder on the game's drive.

`nsm_installer.steps` (issue #2) is REmix's `pack_build.py` (REmix main 8dc7f3cf, its DESIGN #62, #70, #126, #437,
#192) with its imports of REmix's converter (`sheets`, `workers`, `repak`, `memo`) gone. A unit's `steps` in the
product file are each `run` (a command line with `{python}`, `{product}`, `{build}`, `{target}`, `{source}`,
`{unit}`), `reads`, `writes`, `seconds`, `name` and `trace` (docs/build-steps.md). Each runs as its own process
(DESIGN #2), stdin closed, `NSM_PROGRESS=1`; its `@@nsm` lines (`protocol.py`, REmix's `@@remix` renamed, plus `read`
and `listed`) go to the meter and the stamp, the rest to the log.

- **Reads, declared and reported** (SpeakingJake 2026-12-03, asked where REmix and the DMC5 chassis differ): the
  product file's `reads` patterns, plus every `@@nsm {"read": [...]}` the step prints. REmix's `step_trace.py` moved
  as `nsm_installer.trace` (`"trace": true`) and prints those lines, so REmix keeps its per-step reruns; a .NET
  converter declares its reads or prints the lines itself. The product's files are hashed (the hash kept while size
  and time are the same), the games' compared by size and time, the build's are dependencies between steps.
- **Writes** are what changed in the build folder while the step ran (a before/after look at sizes and times), so a
  step in any language is recorded the same way; a write outside its `writes` (default: its unit's built folders)
  fails the step.
- **Stale** (REmix DESIGN #70, #437): new, didn't finish, a read changed or gone, a file new to a `reads` pattern, a
  write missing; spread to every later step reading, listing or writing a stale step's files; a step whose set of
  files changed reruns every later step. A full build (not built, another stamp format, `--full`) empties the unit's
  built folders. A built unit with no stamp is a hand build, used as it is. A product file edited while a step reading
  it ran leaves that step stale (#72): its hash is taken when the step ends, and nothing says which of the two it read.
- **One step at a time.** Side by side (REmix #193) is issue #13.
- **Failed or cancelled:** the stamp says the step didn't finish, the game is untouched, the next build goes on from
  there, and `install` refuses a unit whose last build didn't finish, `--no-build` or not (REmix #192). A cancel kills
  the step's process tree.
- **The meter** is REmix's `meter.py`: weights are this PC's last time for the step, else the product's
  `build.measured` file (`nsm-install build --full --record-times` writes it: per unit each step's seconds and the
  built bytes), else the step's `seconds`, else 60.
- **The build folder** (REmix DESIGN #126): `%LOCALAPPDATA%\<dataFolder>\build` when the target game is on that drive
  or a build is already there, else `<the game's drive>:\<dataFolder>\build`; `stamps\` and `cache\` (`NSM_CACHE`)
  beside it. `install` refuses before building (exit 8) when a drive lacks the measured size less what is built, plus
  a first copy into the game when not linked from the same drive, plus 2 GB.
- **Hooks:** `install` builds stale units first (`--no-build` never builds); `status` gives each unit with steps a
  `build` (`built`, `current` true/false/null when a game it reads isn't found, `why`, `stale`, `unfinished`) and the
  build folder's drive and free space; `nsm-install build [units] [--full] [--record-times]` builds only.

## Rejected
- **Declared reads only:** REmix's steps would list `src/converter/**`, so any converter change reruns every step,
  losing REmix DESIGN #70's speed-up. **The tracer only for Python:** a .NET step could never be finer than its
  patterns; a reporting line costs a C# step a few lines.
- **Writes declared exactly:** a step's outputs depend on its data (which characters, which stages); a list goes stale.
- **REmix's game fingerprint (every pak, via `repak`):** REmix's own code; a game read is now one of a step's reads,
  so a patch reruns only the steps that read what it changed.
- **Side by side now:** the before/after look can't tell two running steps' writes apart; issue #13 decides how.
- **REmix's item cache and in-place reruns (its #430, #710):** they rely on REmix's `memo` library inside the steps; a
  step keeps its own cache in `NSM_CACHE`. The texture cache's report and `--clear-cache` stay REmix's.
- **REmix's `for` rows and player builds that skip unreleased rows (its #394, DESIGN #120):** sheet logic; a pack
  that isn't released isn't offered (`released`), and a mod can list a player's steps only.
- **Building inside the game folder or %TEMP%:** a half-built pack would sit in the game; %TEMP% is cleaned.

## Why
Every mod's converters, whatever their language, get REmix's tested behaviour (rerun only what changed, never install
a half build, a cancel that stops at once, a bar that tells the time) by writing data, and REmix loses none of its
precision.
