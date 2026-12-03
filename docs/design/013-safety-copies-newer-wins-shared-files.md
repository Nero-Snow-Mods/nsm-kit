---
number: 13
title: "Where REmix and the DMC5 chassis differed: refuse a file not ours (--force keeps a safety copy uninstall puts back), refuse an uninstall over changed files, refuse an older version over a newer, shared and never-loose files as data, records in reframework/data/nsm/<product>/."
status: current
---
# DESIGN #13: Where REmix and the DMC5 chassis differed: refuse a file not ours (`--force` keeps a safety copy uninstall puts back), refuse an uninstall over changed files, refuse an older version over a newer, shared and never-loose files as data, records in `reframework/data/nsm/<product>/`.

SpeakingJake picked each, 2026-12-03, from the two install cores (REmix's `remix_install`, the chassis's
`tools/chassis_core/install.py`):

1. **A file in the way that the installer didn't write** (another mod's, a hand copy): the install refuses (exit 5),
   nothing written. With `--force` (the window's "Replace them") it is moved to a safety copy,
   `reframework/data/nsm/<product>/backup/<unit>/<path>`, listed in the unit's record (`restore`), and put back when
   the unit is uninstalled, when a reinstall drops that file, or when the install fails. A file of ours the player
   changed is overwritten by `--force` with no copy, as in REmix.
2. **A file of ours changed since install, at uninstall:** refused, nothing removed (exit 5), until the player picks
   `--keep-changed` (remove the rest, leave those; a safety copy under a kept file stays, and the report names it) or
   `--force` (delete them too). REmix's rule.
3. **An older installer over a newer install:** refused (new exit code 9, "a newer version is installed"), by the
   product file's `version` against the records' `productVersion`; `--allow-older` installs anyway. The same version
   is a repair. Uninstalling is never refused for this.
4. **The chassis's shared-screen lock as data:** `shared` (patterns of files only this mod may write): another
   writer's copy is "not ours" (rule 1, same `--force`), and `status` lists every such copy in the game
   (`foreignShared`) as a problem. `neverLoose` (patterns, with why): no unit may install one (exit 1, nothing
   written), none is ever put back from a safety copy, and `status` flags one found in the game.
5. **Records:** one per unit in `reframework/data/nsm/<product>/<unit>.json`, safety copies beside them, and one lock
   `.nsm-install.lock` in the game folder shared by every nsm product, taken over when its process is gone or after 15
   minutes.

## Rejected
- **REmix's `--force` with no copy:** a player's file lost for good on one click. **The chassis's silent replace:** a
  file overwritten without asking breaks "never overwrites a file it didn't write" (CLAUDE.md rule 4).
- **The chassis's uninstall that removes the rest and exits 1:** decides for the player; refusing first keeps every
  check before the first write.
- **"Newer chassis wins" silently (exit 0):** one product per mod now (DESIGN #1), so an older version only arrives
  when a player runs an old zip; saying so is clearer than quietly doing nothing. **No rule (REmix):** a stale zip
  could downgrade a working install.
- **A separate `--take-shared` flag and lock file:** one rule for every file not ours is simpler to explain; the
  records already say which shared files we wrote.
- **Safety copies outside the game (%LOCALAPPDATA%, as the chassis):** lost when the player uninstalls from another
  PC's copy or clears AppData. **The records' path set per product:** every mod's records in one known place is what
  lets two nsm mods in one game see each other's.

## Why
Each pick keeps a player's own files safe without deciding for them, and turns what was one mod's rule into data
every mod can use (DESIGN #8).
