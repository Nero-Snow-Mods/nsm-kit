---
number: 21
title: "A release names each pack's oldest working version; an install that leaves an older installed pack out lists it before anything is built and uninstalls it only once the build has succeeded, keeping the player's changes and data; a pack never goes in over an older core."
status: current
---
# DESIGN #21: Packs left behind by an update: listed first, uninstalled after the build.

Issue #48 (REmix DESIGN #424, SpeakingJake 2026-12-14). A mod's packs are built on the player's PC from their own copy
of each source game, and a player can update the mod without updating every pack: a pack not ticked, or one whose game
is gone. Its files stay those of the version that installed it, while the core (and the packs updated with it) move on.
Some old packs still work with the new core; some don't.

- **The release says which:** a pack's `worksWithFrom` in the product file is the oldest product version of that pack
  the release still works with (a pack's version is the product version that installed it, in its record's
  `productVersion`). Left out, any version works. `validate` refuses one newer than the product's own version. Which
  number to write is the mod's call (REmix checks the shape of the data a pack hands its core at merge, its DESIGN
  #424); the installer only compares.
- **An install lists them before it starts:** every installed pack the install leaves as it is and that is older than
  its `worksWithFrom`, or that the release doesn't have (or offers only to dev builds when this isn't one), is a
  removal, with its reason: `notSelected`, `sourceMissing` (its source game isn't found, so the player couldn't tick
  it) or `notInRelease`, and the files the player changed in it. Without `--accept-removals` the install stops there,
  nothing built or written: exit 10, `LEAVES`, the list in `removals`. A dry run lists them and doesn't stop.
- **Removed only after the build:** accepted, the removals wait until every build and every check of the install has
  passed (a pack's files may be claimed by the units being installed: the removals' records are not counted as in the
  way), then, under the install's lock and before anything is installed, each is uninstalled as `uninstall
  --keep-changed` does it: its files go, the ones the player changed stay where they are, and its handed-over shared
  files stay with the unit that still uses them. Player data (`playerData`) is never touched. A build that fails or is
  cancelled removes nothing: the old packs still work with the old core, which is still installed.
- **The core comes along:** a pack installed over an older (or other) installed core brings the core, so no pack ever
  runs on a core older than it.
- **The window** asks first: Install runs a dry run, and when it lists removals the install row becomes a warning with
  each pack, its installed version and its reason, and two buttons. Continue installs with `--accept-removals`; Go
  back hides the warning and changes nothing. A refusal with exit 10 (a list that changed in between) is shown like
  the other refusals. Each pack's card shows its measured size and that its source game is needed to build or update
  it, not to play it (REmix DESIGN #423: a pack carries every file it uses).

**Rejected:** removing an old pack before the build (a failed build would leave the player with less than before);
keeping it and letting the core skip what it can't read (every core would carry every old pack's format forever);
an option per pack to keep it anyway (the release already says it doesn't work); a minimum core version per pack
instead (the pack's data is what the core reads, so the core release is the one that knows).
