---
number: 17
title: "The window is REmix's, moved into nsm_installer.window: the same page and server for every mod, its words, look, links and credits from the product file; with no target game it opens with Locate... only, and the server refuses every write until status has found the game."
status: current
---
# DESIGN #17: The window is REmix's, moved: one page and server for every mod, branded by the product file; no game, Locate... only.

`nsm_installer.window` (issue #3) is REmix's `tools/release/gui.py`, `gui/index.html` and `dialogs.py`; `launch.py`
and `packaged/sitecustomize.py` are its `app.py` and `sitecustomize.py` (REmix main 8dc7f3cf). `nsm-window` opens it;
a packaged `<Mod>.exe` with no arguments does (docs/window.md).

- **Words, look, links, credits are data** (DESIGN #8): every label is a key of `window/text.json` (English defaults,
  no game's or mod's name in them), overridden by the product's `text`; `nsm-product validate` refuses a key the window
  doesn't have (a misspelling would never show), except `link.<key>` and `contents.<kind>`, labels of the product's own
  links and pack contents. `theme` sets `accent`, `accentText`, `background` and `logo`; REmix's dark, red look is the
  default. `credits` is a screen of its own. Nero Snow Mods' name is in every window; its link is a slot (`ORG`) for later.
- **A game that isn't installed** (SpeakingJake 2026-12-03): its title, a placeholder where Steam's picture would be,
  "isn't installed on this PC", and Locate... for every game `status.games` marks `locate: true`, the target and each
  pack's source game alike (DESIGN #14). A pack whose source game is missing can't be picked. With the target game
  missing the window still opens, Locate... is the only action, and every install, uninstall and REFramework control
  is off; the server also refuses those calls until a status found the game, and the engine refuses any write without
  it (`engine.find_target`). Locate... runs `nsm-install locate`, so the pick is remembered for later starts.
- **Security kept** (REmix's): the run's key in the page's address and an `X-NSM-Key` header, the `Host` our own
  `127.0.0.1:<port>`, the `Origin` ours when sent, only the names in `Api.CALLS`. `open` takes names, never an
  address: a product link's key, REFramework's page, a credit's page or notice, a game's store page, the game's or
  build's folder from the last status.
- **Only what the engine has:** REmix's build-data move, texture cache and delete-build rows are not moved: the engine
  has no such commands yet. Remove everything is `uninstall all --purge`. (Since DESIGN #19: Delete build data,
  Change... and a Remove everything that leaves nothing are back; the cache row is not.)

## Rejected
- **The window reading status in-process** (importing the engine for the rows): the window, the tests and a player
  typing commands should run the same engine (REmix DESIGN #56); only Steam's picture is read in-process.
- **Labels with HTML in them** (REmix's `<b>`): the product file's words are escaped as text, so a label can't break
  the page.
- **Locate... remembered only for the run** (REmix's `--game-dir` per run): DESIGN #14 remembers the pick, so the next
  start finds the game too.

## Why
Players get the same window in every mod, mods differ only in data, and a player without the game sees why and what
to do instead of a crash or a dead window.
