# nsm-installer changes

Each release's section is its GitHub release notes and what `nsm-pins` shows a mod (DESIGN #7, #16): what was fixed
or added, and a `Players affected:` line. Patch = fixes only, minor = additions, major = the mod must change (DESIGN #6).

## 0.14.0
Players affected: yes, all: a first install started by a double-click is much faster, and its progress never goes back.
- The programs a mod's build steps start (a converter's own readers, encoders) run at full speed. Windows 11 holds back
  a program with no window that was started from Explorer, and only the installer's own processes asked out of it: a
  build could take three times as long from the window as from a command line (#84, DESIGN #27).
- Those programs get no console instead of a hidden one when the installer has none itself: many small ones start up to
  ten times sooner. A program that itself starts console programs needs `creationflags=subprocess.CREATE_NO_WINDOW`, or
  theirs are seen; flags a step gives are kept.
- "N of M steps done" counts the whole install: M is fixed from the start, N never goes down (#84). Every progress event
  carries it as `"count": [done, total]`.
- A step that names its items only late no longer jumps ahead: its share follows its time as well.
- A pack that a later release leaves out no longer makes every install stop after the whole build: the files its last
  build left are told apart by its stamp and stay until "Delete build data". A build folder with files nothing explains
  is refused before the first step runs, not after the last.

## 0.13.0
Players affected: only once a mod uses it: a first install of several packs builds them side by side, much sooner done.
- `"build": {"together": true}` (#82, DESIGN #26): the units of one build or install are built side by side, `jobs`
  steps at once over all of them. A step waits for the steps of other units it uses the files of; `--record-times`
  records those waits for a first build (`across`): record after a build of every unit.
- With `jobs` over 1, the step that starts the longest chain of waiting steps goes first (#78).
- `nsm-package`: a `package.add` or `package.check` entry can name `packs`: it goes in (or runs) only when one of them
  is in the package. A check with packs is `{"run": [...], "packs": [...]}`.
- A step that looked for a file, or listed a folder, that a later step of its own unit made is no longer called stale
  after the unit's first build (a unit whose files aren't under its `packFiles`, as one packed into a `.pak`).
- A step that ended before an earlier step it uses the files of had started (measured waits recorded from a build in the
  wrong order) runs again after that one. Before, it silently kept what it made without them.
- A file a step beside is still writing (`x.pak.part` beside its `x.pak`), or that is gone again, no longer fails the
  steps that end meanwhile, and "failed beside step(s)" says why.
- A step whose `writes` name many files (a thousand and more) no longer slows the build: names are looked up, not
  compared one by one.

## 0.12.1
Players affected: no; a mod's developers: a file edited while a build runs is no longer taken as built.
- A product file changed while a step that reads it ran is stamped as edited, so the next build runs the step again
  (#72, REmix #2478). A file the build's own steps write in the product's folder isn't an edit: the Python tracer
  reports those (`@@nsm {"wrote": [...]}`); a step in another language that writes and reads one prints the line itself.

## 0.12.0
Players affected: only once a mod uses it: a mod that can't run beside another mod's file of the same name says so
before it builds or installs anything.
- An `ifAbsent` item's `needed` (#70, DESIGN #25): with another mod's copy there, an install refuses (exit 5,
  `cantRunBeside`) before any build, and status lists a problem; `without` says what to do.

## 0.11.0
Players affected: yes, from a mod's next release that uses it: when another mod already has a file of the same name in
the game's folder, the window says so and what the player goes without; the rest of the mod installs as before.
- A shipped `files` item's `"to": "."`: the game's own top folder (#68, DESIGN #25).
- On an `ifAbsent` item, `without` (what the player goes without while another mod's copy is there: `notices` in
  status, the install and its dry run, a box in the window, a `note:` line) and `ours` (a text in the file that marks
  any copy as the mod's own: replaced and uninstalled as ours, also when its record was lost).
- `logs`: files the mod writes that nobody keeps, deleted when the whole mod is uninstalled.

## 0.10.1
Players affected: rarely; a build in a deep folder (Windows' long paths off) no longer reruns steps whose files are
there.
- A step's written files are looked up in Windows' extended form (`files.long`): a build file of 260 characters or more
  was called missing, so its step was stale on every build (REmix #2779).

## 0.10.0
Players affected: no; a mod's own tools can build only some steps of a pack (REmix's merge check: the steps a change
feeds, instead of every stale step of every pack it touches).
- A build of chosen steps (#65, DESIGN #24): `nsm-install build <unit> --step UNIT=NAME` (repeated), `engine.build(...,
  only={unit: [names]})`: the chosen steps that are stale and the stale earlier steps they wait for. A later step using
  what they rewrote is left not done (the stamp's and the report's `left`), so the next build runs it and the unit is
  never installed as current when it isn't.
- A unit not built yet builds the chosen steps and those they wait for (the reference build's measured waits),
  the rest left for the next build.
- `--as-built` (`as_built=True`): the chosen steps run on what earlier steps built last; an earlier stale step runs
  only when its files aren't there. It stays stale, and so does the chosen step through it, until the next build.

## 0.9.0
Players affected: yes, from a mod's next release packaged with it: a mod can show several packs as one (REmix's Costume
Pack, its costumes from several games), with a page listing its packs and their parts; it installs what the player's
PC has the games and characters for.
- Groups of packs (#57, DESIGN #23): the product file's `groups` and a pack's `group`; one row in the window and a page
  of its packs with their parts, greyed with a notice where a game or a needed part is missing; `install <group>`
  installs piecewise (packs whose game is found, parts whose needs are met, the rest in the report's `skipped` and
  remembered as `waiting`), `uninstall <group>` its installed packs; the index names its packs by the group's title.
- `status` gives each part `unmet` (its needs not met by what is installed) and lists `groups`.
- The window heads a pack's costume parts "Costumes" (`parts.kind.costumes`).

## 0.8.2
Players affected: yes, from a mod's next release packaged with it: an update that reruns a step which edits another
step's files in place no longer forgets those files, so the next update doesn't refuse that step as writing where it
may not, or run later steps again for nothing.
- A step rerun while files it shares with another step stay in place, which reads such a file and leaves it as it is
  (already right), keeps it as one of its files; before, its record lost it, and with it where it may write and what
  waits for it (#62; REmix's sound step lost the 35 prefabs it edits, and a recording of its write places then
  refused its next build).

## 0.8.1
Players affected: yes, from a mod's next release packaged with it: an update of a pack whose steps run side by side no
longer runs some of its steps over and over, so it finishes sooner (REmix saw two quick steps run about 15 times each,
231 s for a build that takes 99 s fresh), and a first build waits for steps added to a mod since its reference build
(REmix's DMC5 pack could be built without its second character's clip names).
- A step queued again because an earlier step now writes other files (the rule that every later step then runs again)
  runs again once, after every earlier step still waiting or running, when it had already started; before, it could
  start again at once and be sent round again by each of them (#58).
- A mod's first build no longer runs a step before one added to its recipe after the reference build's waits were
  recorded: a step those waits don't name is waited for, as a step with no record is (#60; REmix's first DMC5 build
  joined its tables before its second character's were made, so his clip names were missing).

## 0.8.0
Players affected: yes, from a mod's next release packaged with it. A mod that needs a DLC of its game says so before
anything is installed: the window shows the DLC's row (installed, missing, or turned off in Steam) with a link to its
store and Check again, and installing is refused until it is there. Where a game, a DLC or what a character needs is
missing, the window links where to get it: "Get it on Steam" for one store, "Get it from..." with a short list for
several (#56). A mod whose data folder was renamed moves the player's old one to the new name on its first start, with
the build, so nothing is rebuilt or lost (#53, #54).
- The product file's `formerDataFolders` (#53): a data folder of a former name in %LOCALAPPDATA%, at the game drive's
  root or the player's pick is renamed to `dataFolder` (what the new one lacks moves in when both are there); a rename
  that fails leaves the old folder in use until the next start.
- A game's `requiredDlc` (#54): `[{name, free, steamAppId, storeUrl, files}]`, checked for the target game before
  every install (exit 3, `missing`, with `dlc`); `status` gives `dlc` (each with `missing`, `disabled`, `ok`, `message`).
- `stores: [{name, url}]` on a game, a `requiredDlc` entry and a `contents` entry (#56); without it a game's
  `storeUrl` (named by its host), else its Steam page. `status` gives `stores` for the target game, each pack's source
  game and each DLC.

## 0.7.0
Players affected: yes, from a mod's next release packaged with it, when its packs have parts: each such pack's card has
Choose what to install, a page listing its characters and stages with their size; only the parts
ticked are built and installed, the choice is remembered, and changing it later adds or removes only those parts.
Changing it needs the pack's game; uninstalling the pack doesn't. A pick that can't be played is refused before
anything is built. Packs that make something for every other pack they find now rebuild when one is added, removed or
rebuilt. A mod's own content kept as a pack (`withCore`) installs with the core, which then has no box to untick; a character
or stage that needs something no install gives (a DLC) has an (i) by its name saying so. The window no longer guesses a build's time beforehand, and says
a first build can take quite a while. A PLAY button in the header starts the game once the mod is installed and
nothing runs (#52).
- A pack's `withCore`; a `contents` entry may be `{name, info}` (#50).
- A pack's `parts` and a step's `parts` in the product file (#50, DESIGN #22); `install` and `build` take
  `--parts <pack>=a,b`; the pick is the install record's `parts`; shared steps get `NSM_PARTS` and rerun when the pick
  changes; a part's `needs` are checked first (new exit 11, `unplayable`).
- `status` gives each pack with parts its `parts` (with measured `bytes` and `seconds`), `shared` and `picked`;
  `--record-times` records each step's bytes (`stepBytes`).
- A step that read or listed another unit's built files is stale when they change, come or go (REmix #2544); an
  install rebuilds and reinstalls the installed packs of the same version made stale that way.

## 0.6.0
Players affected: yes, from a mod's next release packaged with it: an update that leaves out an installed pack too old
for the new version (not ticked, or its game not found) lists it before anything is built, with Continue and Go back;
such a pack is uninstalled only once the new build has finished, and the files the player changed in it and their saves
and settings stay. Each pack's card shows its size once installed and that its game is needed to build or update it,
not to play it.
- A pack's `worksWithFrom` in the product file: the oldest version of it (the product version that installed it) this
  release works with (#48, DESIGN #21). An installed pack an install leaves out, older than that or unknown to the
  release, refuses the install with exit 10 and the list (`removals`: unit, title, version, reason `notSelected`,
  `sourceMissing` or `notInRelease`, the player's changed files) unless `--accept-removals`; a dry run lists them.
  Accepted, they are uninstalled after the build and the checks, before anything is installed; a failed or cancelled
  build removes nothing.
- A pack installed over an older (or other) installed core brings the core along.
- `status` gives each unit's measured size (`bytes`) and `worksWithFrom`.
- The window asks the engine first (a dry run) and shows the packs it would leave behind in place of Install: Continue
  installs and uninstalls them, Go back changes nothing.

## 0.5.1
Players affected: yes, from a mod's next release packaged with it: building a pack is quicker, most on packs of many
files (REmix's Silent Hill 2 pack, 14,000 files in 23 steps: a rebuild went from 132 to 104 s, with a change of
REmix's own that moves its old files faster).
- Fixed: the build worked out which step waits for which again twice a second, a core busy all build long; now once a
  step ends, and two steps' records are compared once (#45).
- The look over the build folder before and after each step reads the folders' own lists (a third of the time), and
  the files a step read are hashed on up to 8 threads (#45).

## 0.5.0
Players affected: yes, from a mod's next release packaged with it: the window's pack list scrolls in its own box
(the page scrolls only when the window is too short even then); an install into a game folder past 260 characters
works without Windows' long paths setting; the window names the REFramework build it found and can clear the build
cache; rebuilds are quicker for a step that takes back unchanged files, and for a mod that sets `build.jobs`.
- The window's pack list fills the space between the top and the log buttons and scrolls inside it, at least three
  and a half rows tall; the page itself scrolls only below that (#42).
- Fixed: every file operation in the game goes through the extended (`\\?\`) path, so a safety copy or an installed
  file past 260 characters no longer stops an install or uninstall on a PC without long paths turned on (#34).
- REFramework builds are named by their commit: a release as its tag ("v1.5.9.1, built 2025-03-05"), a nightly by
  its date and commit ("nightly, built 2026-12-03, 898a284"), in `status`, `reframework` and the window (#27).
- `nsm-install clear-cache` and the window's Build cache row: the steps' cache (`NSM_CACHE`) cleared on its own,
  under the build lock (#25).
- A step's `released: false`: a dev-only step, run only with `--dev` and left out of a player's product file; a test
  package's test packs keep theirs and their steps get `NSM_TEST=1` (#18, #22).
- A rerun step's old files wait in its stash (`NSM_STASH`, `nsm_installer.stash.take`) for it to take back unchanged
  instead of making them again (#23).
- `build.jobs`: up to that many of a unit's steps run at once, each waiting for the earlier steps whose files it
  uses (by the last build's records, or the measured `waits` that `--record-times` now writes), side by side only
  when their `writes` can't overlap (#13). Default 1: one at a time, as before.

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
