---
number: 22
title: "A pack can be made of parts a player picks: steps name their parts, shared steps get the pick in NSM_PARTS and rerun when it changes, the pick is remembered and checked against each part's needs; a step that read another unit's build reruns when it changes."
status: current
---
# DESIGN #22: Parts of a pack a player picks

Issue #50 (REmix #2540, #2544, SpeakingJake 2026-12-14). Packs grow (REmix's Requiem pack is 8.8 GB and 2.5 minutes to
build); a player may want one character of it, or one stage.

- **Data only (DESIGN #8):** a pack's `parts` (id, title, kind, what it brings, its `needs`) and each step's `parts`
  (the parts it builds) are in the product file; what a part holds is the mod's business (REmix works it out from its
  sheets). A step without `parts` is shared: it runs for every pick, with the picked ids in `NSM_PARTS`, and leaves the
  others' rows out of what it makes. Every part picked is the whole pack: `NSM_PARTS` isn't set and the build is the
  same as a pack's without parts.
- **The pick:** `--parts <pack>=a,b` (or the window's page); else the one remembered in the pack's install record
  (`parts`; `null` = every part); else every part. `build` also falls back to the last build's stamp. A part this
  release no longer has is dropped from a remembered pick.
- **Changing it** is an install like any other: a newly picked part's steps run (then every later step, as for any
  step whose files changed), a part no longer picked has its steps' files taken out of the build and the reinstall
  takes them out of the game, and every shared step reruns. It builds, so it needs the pack's source game; the
  refusal says so, and that uninstalling the whole pack doesn't.
- **Playable:** a part's `needs` are groups that must each be met by one alternative: a unit being installed or
  installed, or `<unit>/<part>` picked in it. A pick that fails is refused before anything is built (exit 11,
  `unplayable`); the window's Done runs the same check as a dry run.
- **Sizes:** `--record-times` keeps each step's built bytes (`stepBytes`); a part's size is its steps' (a step for
  several parts counts in each), the shared steps' are given apart. **No build time is shown beforehand**: it depends
  too much on the PC, and the measured one is a reference machine's (REmix's SpeakingJake, 2026-12-15); the progress
  bar's time left, worked out from the run's own pace, stays.
- **A mod's own content as a pack (`withCore`):** a pack that is part of the core for the player (its own folders,
  load order and menus, REmix's `re4`): installed whenever the core is (an install of the core, or any install while
  the core is in and it isn't), uninstalled only with the core (asked alone: USAGE); the window shows it on the core's
  row, and the core then has no box: it is always installed (SpeakingJake: "the bread & butter of the mod"). A
  `contents` entry's `info` (what it needs that no install gives, a DLC of the game) is an (i) beside its name with
  a popup, not a line in the description.
- **Another unit's build** (REmix #2544): a step's reads in the build that are none of its unit's are recorded with
  size and time (missing ones too), and the build folders it listed that aren't its unit's with their names; a change
  makes the step stale. A step that makes something for every pack it finds then reruns when a pack comes, goes or is
  rebuilt with another pick. **An install follows through:** after building the units it installs, every other
  installed pack of this version whose last build read another unit's build and is now stale is rebuilt (its stale
  steps) and reinstalled with them, with its own pick; one whose source game isn't found is left as it is, said in
  the log.

## Rejected
- **A part's build time on the page:** a reference machine's minutes mislead a slower PC (and a faster one).
- **The mod's own content as a pack the player may untick:** without it the mod's own characters and modes are gone
  and other packs that lean on it misbehave.
- **Parts as units of their own:** each would need its own record, files and source game; a part's files and its
  pack's shared tables are one build.
- **Single items (an enemy, a weapon) as parts:** the number of mixes to test grows too fast; the mod keeps parts
  coarse.
- **The window working out what is playable itself:** two checks to keep alike; the page asks the engine.
- **For #2544, the mod making the files for every pack it may ever meet, or each pack for the packs it finds:** both
  are the mod's code for a dependency the runner already sees in the step's reads.

## Why
A player installs what they want to play, in less space and time, and changes it later without starting again; the
runner already knew which step makes what, so a part is a filter on its steps, not a second kind of unit.
