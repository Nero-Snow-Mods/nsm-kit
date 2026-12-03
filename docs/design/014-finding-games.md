---
number: 14
title: "A game is found by a folder given, then the player's remembered pick, then Steam, then Epic, then the product's folders; only a folder with the game's exe counts."
status: current
---
# DESIGN #14: A game is found by a folder given, then the player's remembered pick, then Steam, then Epic, then the product's folders; only a folder with the game's exe counts.

`nsm_installer.games.find` (issue #5): `--game-dir` / `--source` when given (and then only that); else the folder the
player picked with Locate... (`nsm-install locate <game> <folder>`, remembered in `%LOCALAPPDATA%\<dataFolder>\
settings.json`, `--forget` drops it); else the game's `steamAppId` in every Steam library (REmix's
`libraryfolders.vdf` and `appmanifest_<id>.acf` lookup); else its `epicAppName` in Epic's launcher manifests
(`%PROGRAMDATA%\Epic\EpicGamesLauncher\Data\Manifests\*.item`, `AppName` or `MainGameAppName`; or `epicLaunchExecutable` against `LaunchExecutable`, how OpenKH finds Kingdom Hearts' Epic install, for a game whose AppName we can't confirm); else the product's
`folders`. The `exe` may sit below the folder (DmC's `Binaries/Win32/DMC-DevilMayCry.exe`): the folder a store names is still the game's. Each result says how it was found (`via`) and where it looked (`tried`), which `status` and refusals show.
Steam's header picture comes from Steam's own cache, never shipped; a game never installed has none (the window's
placeholder, issue #3). **Every game not found gets Locate...** (SpeakingJake 2026-12-03): the target game and each pack's source game alike, for an unusual folder or a store we don't search; `status` lists every game in `games` with `locate: true` only when it wasn't found. The searches stay the default; a found game shows no button. Decided 2026-12-03 (SpeakingJake, issue #5).

## Rejected
- **Locate... on every game, found or not:** a found game needs no choice; a player with two copies can still pick one with `nsm-install locate`.
- **The pick last, as the issue first listed it:** a player who picked a folder did so on purpose (a second, modding
  copy); the stores would win over that choice. A pick that no longer holds the exe falls through to the stores.
- **REmix's `defaultInstall` first:** Steam's default folder is found through Steam anyway; a product that needs a
  fixed folder lists it in `folders`.
- **GOG and other stores now:** none of our games' players need it yet; another store is a new lookup here and a new
  key in `games`.

## Why
Most players find the game with no clicks; the rest pick it once and are never asked again.
