# The installer window

Every mod's window is the same page and server (`nsm_installer.window`, DESIGN #4, #17), branded by its
`nsm-product.json`: name and logo in the header, `theme` colours, `links` in the header, every label from `text`
(defaults: [`window/text.json`](../packages/nsm-installer/src/nsm_installer/window/text.json)), and a Credits screen from
`credits`. Nero Snow Mods' name is at the bottom of every window.

```
nsm-window --product path/to/nsm-product.json [--dev]     # from a checkout or a mod's dev script
nsm-window --check out.json                               # draw it in headless Edge, write what it shows
<Mod>.exe                                                 # packaged (issue #4): no arguments opens the window
```

## What it shows
- **PLAY** (#52), centred in the header: starts the game (through Steam when the game has a `steamAppId`, else
  its exe in its folder). Greyed out until the core is installed, while an install or build runs, while REFramework
  is missing, and while the game runs; after a start it stays greyed out until the game shows as running.
- **The header**: the logo, `theme.title`'s text (default `name`) with its `accent` part in the accent colour, the version.
- **The game**: Steam's picture from this PC's Steam cache (never shipped), the folder, Found / Running. Not on this PC:
  the title, a placeholder for the picture, "isn't installed on this PC" and **Locate...**, the only thing that can be
  pressed; nothing installs until the game is found. Locate... is `nsm-install locate`, remembered for later starts.
- **REFramework** (when the product uses it): installed, too old or missing; Get REFramework opens its page in the
  browser, and the installer puts it in from the player's download.
- **The core**, with a checkbox when `core.alone` is true; **packs**, each with its source game (Locate... when that
  isn't found, and then it can't be picked), what it holds (`contents`, labelled `text["contents.<kind>"]`), installed
  / update ready / built. The window is one column as tall as the window (issue #42): the game at the
  top, the log and footer at the bottom, and the packs taking the height between, their list scrolling in its own
  box (a redraw keeps where the player scrolled it). Only when that list is at its least (three and a half rows) and
  still doesn't fit does the window scroll. It opens sized to show every pack, up to 92% of the screen.
- **A pack that goes with the core** (`withCore`) has no card, and the core has no box: the core's row lists its
  contents, and every install includes the core.
- **A content's `info`** (a DLC it needs) is an (i) beside its name; its popup shows the text.
- **A pack's parts** (DESIGN #22): a pack with two parts or more has **Choose what to install**, its own page: each
  part by kind, with what it brings and its measured size and build time (`build.measured`'s `stepBytes` and
  `seconds`), and what every pick builds besides. Done checks the pick with a dry run (an unplayable one is said on the
  page, exit 11) and ticks the pack; Install sends it (`--parts`). The card says how many parts are picked when not
  all. Changing the parts of an installed pack whose game isn't found is greyed out, saying why; Uninstall still works.
- **A group of packs** (DESIGN #23): one row in the pack list; Choose what to install opens its page, each of its
  packs as on the main page with its parts as ticks under it. A pack whose game isn't found, or with no part that may
  go in, is greyed; a part whose needs aren't met is greyed with a notice naming what to add. The row's tick alone
  installs the group piecewise (the engine picks what can go in); a pick made on its page installs those packs and parts.
- **Space**: the build folder and its drive's free space, Change... (`move-data`: a folder the player picks, the
  build data moved into `<it>\<dataFolder>`), and Remove everything (`remove-everything`: the whole mod uninstalled with
  its player data, then every build and the remembered settings: nothing is left, DESIGN #19). A pack built and not
  installed has Delete build data (`delete-build <pack>`). When the steps keep a cache (`NSM_CACHE`), a Build cache
  row shows its size and Clear (`clear-cache`: only the cache; the next build is slower, nothing installed changes;
  issue #25).
- **Progress** of a run (`--events`), Cancel, and the log (Copy log).

## How it runs
A server on `127.0.0.1` at a port Windows picks, shown in an Edge `--app` window (the default browser without Edge).
Only our page can call it: the run's key in its address and every call's `X-NSM-Key` header, our own `Host`, our own
`Origin` when the browser sends one, and only the calls in `Api.CALLS`; `open` takes a name we know, never an address.
Every action is `nsm-install` (or the packaged exe given commands) run hidden; the page asks `/api/_poll` for what
happens, and 20 s after it stops asking (the window closed) a running install is cancelled and the program ends.
Started again, it brings the open window to the front (`%TEMP%\nsm-<id>-window.json`).

## Packaged
`packaged/sitecustomize.py` goes in the package's `files/lib/` (issue #4, DESIGN #20), with `pythonw.exe` renamed to
the mod's name and its files, `nsm-product.json` included, in `files/app/`; the `._pth` beside the exe puts
`files/lib/` on the path. It hands every start to `nsm_installer.launch`: no arguments, the window; a command,
`nsm-install`; `run <script>`, a script of the mod's (relative to `files/app/`). Its `sys.path` is only the package's
own folders, never the player's user site-packages (issue #39). REmix's traps for the packaged window (a first argument
starting with `-` is Python's; the exe has no console; test it as a new player) are in REmix's
`docs/wiki/remix/workflow/installer-window.md`.
