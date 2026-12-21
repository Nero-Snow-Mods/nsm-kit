# nsm-product.json

A mod's only way to configure its installer (DESIGN #8): data, no code. Checked by `nsm-product validate <file>`
against [the schema](../packages/nsm-installer/src/nsm_installer/schema/nsm-product.schema.json) and its rules
(DESIGN #12). Examples: [REmix](../examples/remix/nsm-product.json), [the DMC5 chassis (rough)](../examples/dmc5-chassis/nsm-product.json).

Paths in the game are relative to the game folder, with `/`, never `..`. Patterns: `**/` any folders (or none), `*`
any part of a name, `?` one character, case-insensitive.

| Key | What |
|---|---|
| `format` | `1`. An installer refuses a newer format. |
| `id` | Lower case, `a-z0-9_-`. The records' folder in the game: `reframework/data/nsm/<id>/`. |
| `name`, `version` | As players see them. `version` is `major.minor.patch[-pre]`; an older version never installs over a newer one unless asked (DESIGN #13). |
| `dataFolder` | The mod's folder in `%LOCALAPPDATA%` (settings, remembered game folders, build data). Default: `id`. |
| `formerDataFolders` | Names `dataFolder` had before (#53): a folder under one of them (in `%LOCALAPPDATA%`, at the game drive's root, or the player's `move-data` pick) is renamed to `dataFolder` on first use, build, stamps, cache and settings with it, so a renamed mod rebuilds nothing; when both are there the new one keeps its own and takes what it lacks. |
| `games` | Every game the mod needs, by id: `name`, `exe` (relative to the game's folder, which counts only with it there), optional `steamAppId`, `epicAppName` and/or `epicLaunchExecutable` (the exe Epic's manifest launches), `storeUrl`, `folders` (DESIGN #14), and for the target game `requiredDlc`: `[{name, free, steamAppId, storeUrl, files}]`, DLC checked before every install (each file in the game's folder, and not unticked in Steam's appmanifest `DisabledDLC`); missing, the window's row for it says how to get it and nothing installs (#54). `stores` (#56): `[{name, url}]`, where it can be got, on a game, a `requiredDlc` entry or a pack's `contents` entry; the window shows one as "Get it on <store>", several as "Get it from..." with a list. Only stores whose copy the mod works with: a link is a promise. Without it, `storeUrl`, else `steamAppId`'s Steam page. |
| `target` | The game the mod installs into. |
| `reframework` | `asset` (the zip the player downloads: a stable release's per-game `RE4.zip`, or a nightly's `REFramework.zip`), `page`, `file` (default `dinput8.dll`), `minBuild` (a build date or null), `required` (files an install needs; default `[file]`). Leave it out for a mod without REFramework. **Pinning a nightly** (#27): `asset` `REFramework.zip` (nightlies since the monolithic build ship one zip for every game), `page` that nightly's own release page (each nightly has its own tag, so Get REFramework opens exactly that build), `minBuild` its build date. The window and `status` show a build by its commit: a release as its tag (`v1.5.9.1, built 2025-03-05`), anything else as `Nightly build, built 2026-12-03, 898a284`, never by the DLL's own `Tag:`, which is the last release before it. |
| `core` | `id`, `title`, `files`, `alone` (offered on its own: the window reads it). Every pack needs the core; uninstalling it takes every pack. |
| `packs` | Each `id`, `title`, `sourceGame` (must be found to install it), `order` (load order), `released` (false = dev-only, left out of players' installers), `worksWithFrom` (the oldest version of the pack this release still works with: an older one an install leaves out is listed and uninstalled after the build, DESIGN #21; left out = any version), `contents` (for the window: by kind, each a name or `{name, info}`, `info` being what it needs that no install gives, such as a DLC of the game, shown in a popup by an (i) beside the name), `withCore` (true: the mod's own content kept as a pack, part of the core for the player: installed whenever the core is, uninstalled only with it, shown on the core's row with no tick), `parts` (what a player may pick of it, DESIGN #22: each `id`, `title`, `kind` (characters, stages: the page's groups), `brings` (what comes with it, listed), `needs` (groups of alternatives a pick must meet, each a unit id or `<unit>/<part>`; checked before the build, exit 11); a step names its parts in its own `parts`), `group` (the group it is shown and installed in, DESIGN #23), `files`. |
| `groups` | Packs shown and installed as one (DESIGN #23): each `id` (also a command-line name: `install <group>` installs its packs piecewise, `uninstall <group>` its installed ones), `title` (the pack list's row and the index file's title of each of its packs), `order`, `description`. A pack names its group in `group`. |
| `packFiles` | The `files` of a pack that lists none; `{unit}` is the pack's id. |
| `files` items | Shipped: `{"from": "<folder beside the product file>", "to": "<folder in the game>", "include": [patterns]}`; `"ifAbsent": true` for a third-party piece other mods also ship (reframework-d2d): installed only where nothing is at its path, a copy already there is left alone and isn't ours, and once another mod changes ours it is theirs (no conflict, kept on uninstall; status lists it as `leftAlone`). `"to": "."` is the game's own folder. For a file of the mod's own whose name another mod may use (a proxy DLL, DESIGN #25), an `ifAbsent` item also takes `"without"`: a plain sentence, what the player goes without while another mod's copy is there (the window, status and the install say it, `notices`), and `"ours"`: a text in the file that marks any copy as this mod's own, also with its record lost. `"needed": true` when the mod can't run beside another mod's copy: an install refuses (exit 5, `cantRunBeside`) before anything is built, status lists a problem, and `without` says what to do. Built: `{"built": "<root in the build folder>"}`, installed at the same path in the game; with `"include": [patterns]` (relative to the root, `{unit}` filled in) the unit owns only the matching files there, so packs can build into one shared game folder by file name (`{"built": "natives/x64/sound/wwise", "include": ["chassis_{unit}_*"]}`). Units' built roots may not overlap, except the same root with `include` in each. |
| `build.ignore` | Build files no unit installs on purpose; any other file outside every unit refuses an install. |
| `build.measured` | A JSON file beside the product file with a reference build's step times and unit sizes (`nsm-install build --full --record-times` writes it): the bar's weights, the free-space check, and which steps a first build may run side by side. |
| `build.jobs` | How many of a unit's build steps may run at once (default 1); see [build-steps.md](build-steps.md#side-by-side) (#13). |
| `ownFolders` | Folders only this mod writes in; emptied ones are removed on uninstall, up to these. |
| `index` | `{"path": ...}`: a file the installer writes from what is installed (`packs` in order, `titles`, `product`, `version`, `dev`), for the mod's scripts. |
| `playerData` | What the mod writes while playing: folders, files or patterns (a file in a folder a unit installs into); kept on uninstall unless `--purge` with the whole mod, which also removes the folders a purged file leaves empty inside `ownFolders`. |
| `logs` | What the mod writes that nobody keeps (a start-up log): folders, files or patterns, deleted when the whole mod is uninstalled, purge or not, also inside `playerData` (DESIGN #25). A pattern with a wildcard must be inside `ownFolders` or `playerData`. |
| `shared` | `{"pattern", "what"}`: files only this mod may write; status names another writer's copy (DESIGN #13). |
| `neverLoose` | `{"pattern", "why"}`: files that must never be loose in the game; no unit may install one, status flags one. |
| `links` | The window's links, opened in the player's browser, by key (`releases`, `issues`, ...); a link's label is `text["link.<key>"]` (DESIGN #17). |
| `theme` | The window's look: `accent`, `accentText` (links, the bar's end), `background` (`#rrggbb`), `logo` (a picture beside the product file), `title` (`{"text", "accent"}`: the header's text, default `name`, and the part of it drawn in `accentText`, as REmix's `{"text": "REmix", "accent": "mix"}`). Default: REmix's dark, red look. |
| `text` | The window's string table: any key of [`window/text.json`](../packages/nsm-installer/src/nsm_installer/window/text.json) (English defaults; `{name}`, `{game}`, ... filled in), `link.<key>`, `contents.<kind>`. Another key is refused. |
| `credits` | Third-party code and tools, the window's Credits screen: `name`, `license`, `what`, `url`, `notice` (a file beside the product file). |
| `package` | How `nsm-package` makes the player's zip (DESIGN #18): `exe`, `files`, `inHouse`, `onlyUsed`, `packFiles`, `requirements`, `installer`, `check`, `add`, `keepNotes`, `privateWords`, `binaries`, `notice`, `export`. [Packaging](packaging.md). Not shipped: the zip's product file has none. |
| `notes`, unit `notes`, file `note` | Free text. |
| unit `steps` | The build steps (DESIGN #2, #15): each `run` (a command line), `reads`, `writes`, `seconds`, `name`, `trace`. [Build steps](build-steps.md) explains them and the `@@nsm` protocol. |

## The engine's command line

```
nsm-install status [--json] [--quick]
nsm-install install [units...] [--force] [--allow-older] [--accept-removals] [--dry-run] [--link] [--no-build] [--events] [--cancel-on-stdin]
nsm-install build [units...] [--full] [--record-times] [--events] [--cancel-on-stdin]
nsm-install uninstall <units|all> [--keep-changed] [--force] [--purge] [--dry-run]
nsm-install delete-build <unit|all>        # a unit's build and stamp; all: every build, the stamps and the cache
nsm-install move-data <folder>             # the build data into <folder>\<dataFolder>, remembered
nsm-install clear-cache                    # the steps' cache only (NSM_CACHE): the next build is slower
nsm-install remove-everything [--keep-changed] [--force] [--dry-run]   # uninstall all --purge, then all build data
nsm-install reframework [zip] [--check]
nsm-install locate <game> <folder> | --forget
nsm-install validate
nsm-window [--dev] [--check FILE]          # the window (docs/window.md)
nsm-package [--test-packs ...] [--installer ...]   # the zip (docs/packaging.md)
nsm-export <folder> [--list]               # the public code repo (docs/packaging.md)
```

Every command takes `--product` (default `$NSM_PRODUCT`, else `nsm-product.json` here), `--game-dir`, `--json` and
`--dev`; install, build and status take `--build` and `--source <pack>=<folder>`. Exit codes: 0 done, 1 failed (taken back),
2 bad arguments or product file, 3 missing (game, REFramework, source game, build, core), 4 not installed, 5 files in
the way, 6 busy, 7 cancelled, 8 no space, 9 a newer version installed, 10 installed packs too old for this release
would be left behind (listed in `removals`; `--accept-removals` uninstalls them once the build succeeded, DESIGN #21).
