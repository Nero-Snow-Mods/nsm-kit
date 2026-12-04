# nsm-installer changes

Each release's section is its GitHub release notes and what `nsm-pins` shows a mod (DESIGN #7, #16): what was fixed
or added, and a `Players affected:` line. Patch = fixes only, minor = additions, major = the mod must change (DESIGN #6).

## 0.4.1
Players affected: yes, from a mod's next release packaged with it: a player who pip-installed a package (numpy,
Pillow) for their own Python of the same version no longer risks the mod's exe loading theirs instead of the one it
ships.
- Fixed: the packaged exe's `sys.path` held the player's user site-packages (`%APPDATA%\Python\Python3XY\site-packages`)
  and the package's top folder; now only `files/python/python3XY.zip`, `files/python` and `files/lib` (#39).

## 0.4.0
Players affected: yes, from a mod's next release packaged with it: the zip's top folder is the mod's exe, the
notices, Python's DLL and the vcruntime DLLs, and one `files` folder; nothing else changes for them.
- `nsm-package` puts Python's runtime, lib/ and app/ under `files/` (`files/python/`, `files/lib/`, `files/app/`),
  leaving at the top only what Windows loads beside the exe (DESIGN #20, #37). `nsm_installer.layout` says where
  each part is; the launcher, sitecustomize.py and the tracer find app/ and lib/ there.
- `package.binaries` may name our own built programs (a mod's converters, the DMC5 mod's .NET forges): an exe
  there ships, scanned for user folders like the DLLs; any other exe still stops packaging (#40).

## 0.3.0
Players affected: no until a mod uses them (the DMC5 mod, #7); a product without them installs as before.
- A shipped `files` item's `ifAbsent`: a third-party piece other mods also ship (reframework-d2d) is installed only
  where nothing is at its path; a copy already there is left alone and isn't a conflict, and one of ours another mod
  has changed since is handed over (kept on uninstall, off the record); status lists both as `leftAlone` (#28).
- `playerData` names files and patterns as well as folders (KH2 Sora's `progress.json`, in a folder his pack
  installs into): kept on uninstall, purged with the whole mod (#29).
- A `built` item's `include`: packs that build into one shared game folder (the DMC5 packs' Wwise banks) each own
  only their matching files there, for install, a step's default `writes`, a full rebuild and `delete-build` (#32).
  `{unit}` is filled in inside `include` patterns too; the validator refuses overlapping built roots.
- Fixed: a step's declared `reads` pattern over the mod's tools (`tools/**`) no longer matches the `__pycache__`
  Python writes beside them, which left every Python step's build stale right after it was built (#35).

## 0.2.0
Players affected: yes. Remove everything now deletes the build data too (about 4.5 GB for REmix's Requiem pack), as
REmix's own window did; before it left it in `%LOCALAPPDATA%\<dataFolder>`.
- `nsm-install remove-everything`: the whole mod uninstalled with its player data, then every build, the stamps, the
  cache and the remembered settings, every check first; the window's Remove everything runs it and its confirmation
  says the build data goes (DESIGN #19, issue #15).
- `nsm-install delete-build <unit|all>` and the window's Delete build data on a pack built and not installed.
- `nsm-install move-data <folder>` and the window's Change... for where the build data lives, remembered
  (REmix #472); status says `build.movable` and `build.chosen`.
- A build, or an install reading the build, holds `.nsm-build.lock` in the data folder: a move or delete meanwhile
  is refused (exit 6).

## 0.1.0
Players affected: no (first release; no mod ships it yet).
- The install engine moved from REmix: install, repair, uninstall and status per unit (DESIGN #11, #13).
- Finding games: a folder given, the remembered pick, Steam, Epic, the product's folders (DESIGN #14).
- `nsm-product validate` and the product file's schema (DESIGN #12).
- The build-step runner (DESIGN #15).
- `nsm-pins`: compares a mod's pins with nsm-kit's tags (DESIGN #7).
- The window, `nsm-window`, moved from REmix: theme, string table, links and credits from the product file;
  a game not installed shows Locate... and nothing installs (DESIGN #17); the header's text and its accented
  part from `theme.title` (#20).
- `nsm-package` and `nsm-export`, moved from REmix: the portable zip from the product's `package` section,
  behind the `nsm-pins` release gate; the packaged window installs with `--link`; a packaged build step's
  `{python}` runs through `<Mod>.exe run` (DESIGN #18).
- A packaged traced step records the mod's own files it reads (they sit in the package's folder, which the
  tracer skipped as Python's): an update rebuilds what changed instead of reusing the old build (issue #19).
