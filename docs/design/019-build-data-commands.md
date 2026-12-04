---
number: 19
title: "Build data commands are REmix's, moved (delete-build, move-data) and Remove everything is one command that leaves nothing; a lock beside the build keeps them from a running build; the steps' cache has no row of its own."
status: current
---
# DESIGN #19: Build data commands moved; Remove everything leaves nothing; a build lock; no cache row.

Issue #15: REmix's window (before its switch, REmix #2078) had rows nsm-installer couldn't back (DESIGN #17), and its
Remove everything left a player's build data, about 4.5 GB for one pack, in `%LOCALAPPDATA%\<dataFolder>`. Moved from
REmix's `remix_install/data.py` (`delete_build`, `delete_data`, `move_data`; REmix main 4a03708c^1), made
product-neutral: every name and folder comes from the product file's `dataFolder` and its units' `built` folders.

- **`delete-build <unit>`**: the unit's built folders and its stamp; the next install builds it from the start.
  **`delete-build all`**: every build, `stamps\` and `cache\`, and the data folder once empty. Refused (5) while a
  unit it deletes is installed from the build (REmix's rule: with `--link` its files in the game are the build's, so
  deleting would free nothing; uninstall it first). Needs no game: one not found has nothing installed.
- **`move-data <folder>`** (REmix #472): the data folder becomes `<folder>\<dataFolder>` (the folder itself when it
  has that name), remembered as `dataFolder` in `settings.json`, which `steps.data_folder` reads before its drive
  rule. The build, stamps and cache move along. Refused when the new place already has build data (5), when it is on
  another drive and a unit is installed from the build (5), or when that drive hasn't room (8). On one drive a unit
  installed from the build doesn't refuse (a rename keeps the game's hard links): a change from REmix, which refused
  any move with a pack installed.
- **Remove everything is `remove-everything`**, one engine call, not the window's two runs (REmix ran `uninstall all
  --purge` then `delete-build all`): its checks all run first (the uninstall's changed files, the game not running,
  no build using the data), then the whole mod is uninstalled with its player data, then every build, the stamps, the
  cache, `settings.json` (the remembered game folders and data folder) and a failed start's error file are deleted,
  and the data folders once empty. Nothing installed is fine: then only the data goes. The window's confirmation adds
  `remove.sureBuild` after `remove.sure`, so a product that words `remove.sure` itself (REmix does) still says the
  build data goes.
- **A build lock**, `.nsm-build.lock` in the data folder, held while a build runs or an install reads the build, and
  while `delete-build`, `move-data` or `remove-everything` change it (exit 6 when held). A lock whose process is gone
  is taken over; unlike the game's install lock, never one that is only old: a build can take hours. A refusal of
  move or delete makes no lock: a data folder that isn't there needs none.
- **The steps' cache has no row of its own.** REmix's "Texture cache: N MB, Clear" was its own texture decoder's
  cache. Here the cache is already product-neutral, `cache\` beside the build (`NSM_CACHE`, DESIGN #15), so it needs
  no product-file data; `delete-build all` and Remove everything take it. A separate Clear row is left out (out of
  scope for this issue); a mod that wants it asks for a generic one (issue #25).

Decided 2026-12-04 (SpeakingJake's brief for issue #15).

## Rejected
- **The window chaining `uninstall all --purge` and `delete-build all`** (REmix's way): the second run's checks (a
  build running) come after the first run's writes, so a refused delete leaves a half-removed mod.
- **Refusing any `move-data` while a unit is installed** (REmix): on one drive the move is a rename and the game's
  links stay valid, so the refusal would only make a player uninstall and rebuild for nothing.
- **The cache as product-file data** (a mod naming its cache folders): every mod's steps already share one cache
  folder by `NSM_CACHE`; naming it again would be a second list for the same thing.
- **Deleting `%LOCALAPPDATA%\<dataFolder>` whole**: only what nsm-installer wrote there goes; anything else is
  reported as left, never deleted (rule 4).

## Why
A player who removes a mod expects nothing of it left, and players already had that from REmix's window; making it
one engine command keeps every check before the first write, and the lock is what makes "refused while a build runs"
true for a player typing commands as well as for the window.
