---
number: 11
title: "The install engine is REmix's, moved: units are a core and packs from the product file, a fresh per-unit record, nsm-install with REmix's exit codes, and status that works without the game."
status: current
---
# DESIGN #11: The install engine is REmix's, moved: units are a core and packs from the product file, a fresh per-unit record, `nsm-install` with REmix's exit codes, and status that works without the game.

`nsm_installer.engine` is REmix's `remix_install` (REmix main 8dc7f3cf, its DESIGN #56-#61, #76, #114) with every
REmix, RE4 and Requiem name turned into product-file data (DESIGN #8): `units.json` becomes the product's `core`,
`packs` and `packFiles`; the game profiles become `games`; REmix's pack numbers become each pack's `order`;
`packs.json` becomes the product's `index`; the purge folders become `playerData`; `ours` becomes `ownFolders`. A
unit's files are either shipped (`from` a folder beside the product file, `to` a folder in the game, `include`
patterns) or built (every file under a root of the build folder, at the same path in the game). Kept as REmix tested
them: every check before the first write, a record written before the first file, a reinstall writing only changed
files, a failed or cancelled install taking the whole unit out, the core taking every pack with it, hard links from the
build (off unless `--link`; a player's installer passes it, the packager's issue #4 decides), exit codes 0-8 plus 9
(DESIGN #13). The record is new (no player has REmix's, DESIGN #9): `format`, `writtenBy`, `product`,
`productVersion`, `unit`, `kind`, `title`, `state`, `installedAt`, `game`, `from` (`product`, `build`), `source`,
`dev`, `dirs`, `restore`, `files` (`path`, `size`, `sha256`, `mtime`, `source` stat), `buildId`, `linked`. **New:**
`status` never fails for a target game that isn't found (issue #3): it reports `game.found: false` with where it
looked, every unit not installed, and exits 0; `install`, `uninstall` and `reframework` refuse with exit 3 and "<game>
wasn't found ... locate it". Decided 2026-12-03 (SpeakingJake, sessions on #1 and #5).

## Rejected
- **Keeping REmix's `status` raising without RE4:** the window (issue #3) must open on a PC without the game and say
  so; a front end that has to parse a failure to draw its first screen is fragile.
- **Building packs inside `install` now:** REmix's `install` builds stale packs first (`pack_build`); that is the
  build-step runner's job (issue #2), which plugs in before the install plan. Until then a pack not built is refused.
- **Copying REmix's record format:** it carried REmix-only keys (`kind: base`, the repo's `git describe`); nothing has
  to read old records.

## Why
The engine's behaviour is the part players trust and REmix's checks prove; moving it whole and renaming only what was
REmix's keeps that, while every mod gets it by writing data.
