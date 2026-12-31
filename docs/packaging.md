# Packaging a mod: `nsm-package` and `nsm-export`

The player gets one portable zip per release (DESIGN #4): Python's own embeddable package with its `pythonw.exe`
renamed to the mod's name, nsm-installer at the version the mod pins, the mod's files and build-step programs, the
third-party tools they run, and every licence. Nothing to install, nothing online. What goes in is the product file's
`package` section (DESIGN #18); `nsm-package` has no mod's names in it. Moved from REmix's `tools/release/package.py`,
`export.py` and `strip.py` (REmix main c41255ff).

```
nsm-package                                   # a release: dist/<zip>/ and dist/<zip>-<version>.zip
nsm-package --test-packs p2,p3                # a test package: those dev packs go in as released; <zip>-<version>-test.zip
nsm-package --installer ../nsm-kit/packages/nsm-installer   # a test package with a local nsm-installer
nsm-export ../my-mod-public [--list]          # the public code repo
```

Run in the mod's repo (its product file at the top, `--product` otherwise) on Windows with a 64-bit Python that has
pip; the Python doing the packaging is the one the zip carries. It goes online (python.org, the wheels, nsm-kit's
tags); the zip never does.

## The package

Players see the exe, the notices, the few files Windows has to load beside the exe, and one folder for the rest
(DESIGN #20; `nsm_installer/layout.py` says where each part goes):

```
<exe>.exe                     the PSF's signed pythonw.exe, renamed: the window, the command line, `run` for steps
THIRD-PARTY-NOTICES.txt       package.notice, then every part and where its licence is
python3XY.dll, vcruntime140.dll, vcruntime140_1.dll
                              loaded by Windows from the exe's folder: they can't move
python3XY._pth                Python finds it beside its DLL: names files/python/'s zip, files/python/ and files/lib/
files/python/                 the rest of Python's embeddable package: the standard library's zip, .pyd files and the
                              DLLs they load (found beside each .pyd)
files/lib/                    nsm-installer (the pinned one) and package.requirements' wheels, compiled
files/lib/sitecustomize.py    hands every start to nsm_installer.launch (from nsm-installer's packaged/)
files/app/nsm-product.json    the product file: dev packs out, test packs released, no package section, notes out
files/app/...                 the mod's files in the repo's layout, notes stripped, compiled
files/app/third_party/        Python's licences, each lib/ package's, and package.add's tools and notices
files/app/VERSION             the product's version (and git describe)
```

## `package` in the product file

Paths are relative to the product file's folder (files/app/ in the package). Patterns as elsewhere: `**/` any folders, `*`,
`?`, case-insensitive.

| Key | What | REmix's |
|---|---|---|
| `exe`, `zip` | The exe's name (default `dataFolder`, else `id`); the zip's (default `exe`). Never `python...`: that's how sitecustomize.py tells a packaged start. | `EXE`, `NAME` |
| `files` | What app/ holds: files, and folders whole (less `__pycache__`, `.git`). | `APP_FILES` |
| `inHouse` | Never shipped, whatever `files` says. | `IN_HOUSE` |
| `onlyUsed` | Folders whose `.py` files (directly in them) ship only when a shipped unit's step runs one or shipped Python imports it. | `player_scripts()` |
| `packFiles` | A pack's own files, `{unit}` its id: out with a dev pack (`released: false`). | `left_out()` |
| `requirements` | lib/'s packages besides nsm-installer: the wheels for this Python on 64-bit Windows. Each must be in `credits`. | `tools/release/requirements.txt`, `DISTS` |
| `installer` | The requirements file with the nsm-installer pin (default `requirements.txt`): what ships, and what the release gate checks. | - |
| `check` | Command lines run first (`{python}`, `{product}`); a non-zero exit stops packaging. The mod's own "is the tool the official one", "are the helpers built". `{"run": [...], "packs": [...]}`: only when one of those packs is in the package. | `upscaler()`, `audio_tools()`, `native.load()` |
| `add` | `{from, to, include, credit}`: third-party tools and their notices, copied as they are into files/app/`to`. A name in `include` without wildcards must be there. `credit` names its `credits` entry; `packs` (optional): only when one of those packs is in the package. | `bundle_upscaler()`, `bundle_audio_tools()` |
| `keepNotes` | Our files whose comments and note cells are data. | `KEEP_NOTES` |
| `privateWords` | An in-house JSON file `{"words": [], "people": [], "paths": []}`: names, usernames and ids that never ship; the authors' names (fine in credits, not in a code aside); prefixes of the in-house notes (`docs/wiki/`). Never shipped itself; missing means none (a public checkout). | `tools/check/private_words.py`, `LEAKS` |
| `binaries` | Our own built binaries in app/ (DLLs, and programs: a mod's converters), scanned for user folder paths. An exe of ours ships only if it is named here. | `src/native/bin/*.dll` |
| `notice` | A text file: the top of THIRD-PARTY-NOTICES.txt (who made the mod, its licence, "not affiliated with"). | `top_notice()`'s first paragraph |
| `export` | `files` (what builds the package: helper sources, tool getters, notices), `public` (the public repo's own top-level files), `keepComments` (C sources: comments stay, asides naming people or the notes go). | `BUILD_FILES`, `PUBLIC`, `C_SOURCES` |

## What stops it

Every check runs before the zip is written, and says what to fix:
- **The release gate** (DESIGN #7): `nsm-pins` on `package.installer`'s file. A newer patch of a pinned nsm-kit
  package (exit 1) or a check that couldn't run (exit 2: a pin that isn't a release tag, or offline) refuses a release.
  A test package prints it and goes on.
- A `package.check` program fails; a `files` or `add` path isn't there.
- An in-house data file that shipped code names (its file name, or its stem quoted, as in `rows('plan')`): a checkout
  has every file, so only players' builds would fail (REmix 2026-11-30).
- The shipped product file names something app/ doesn't hold: a unit's shipped files, a step's program or script, the
  logo, a credit's notice, the measured times.
- Stripping changed the code (each stripper compares syntax trees or tokens); a private word, user folder,
  `CLAUDE.md` or in-house notes path left in our text; a user folder in our binaries or in compiled bytecode.
- A lib/ package not in `credits`, or without licence files; Python's notices missing for this Python.
- An exe other than `<exe>.exe`, `add`'s credited tools and our own programs named in `binaries`.
- The smoke test: the package's own exe validates its product file, answers `status --json` with no game, and imports
  every lib/ package. A failed one stops packaging.

## Test packages
`--test-packs` puts named dev packs in whole, as released; `--installer` ships a local or unreleased nsm-installer;
`--keep-notes` leaves our notes in (to check a stripped package builds the same files). Each makes a test package:
the gate only warns and the zip ends `-test`. Never release one.

## nsm-export
The public code repo: nsm-package's file choice, the product file as it is, `export.files` and `export.public`,
stripped like the package (`keepComments` files lose only private asides, line by line). The whole export is scanned
(in-house files, private words with the authors' names allowed, user folders in `binaries`, files over 50 MB); any
hit empties the folder (all but `.git`), so nothing half-written gets committed. Commit and push by hand, one commit
per export.

## Packaging traps (REmix's, kept)
From REmix's wiki page on the packaged installer, and what this move found. Tested ones name their test in
`packages/nsm-installer/tests/test_packager.py`.

- **A downloaded zip marks every file** (REmix #1070): Explorer's extract copies the zip's `Zone.Identifier` onto
  each file. Since the embeddable package (no .NET), Python loads marked DLLs and `.pyd` files: `test_whole_package`
  marks the exe, every DLL and `.pyd` (ZoneId 3) and runs the smoke test again (Python 3.14.5, 2026-12-03). CI,
  smoke tests and `gh release download` never see marks; a browser download does.
- **The packaged installer hard links built files** (REmix #194): the packaged window runs `install --link`
  (`test_the_packaged_window_installs_with_hard_links`): 2 MB written instead of 1.4 GB in REmix. A linked file is the
  build's own, so a pack file edited in the game edits the build; another drive falls back to a copy; a step gives a
  linked file a copy of its own before rewriting it (steps.py), so a rebuild never reaches the installed game. A
  checkout's `nsm-install install` copies unless given `--link`.
- **`{python}` is the exe** (found in this move): packaged, `sys.executable` is `<Mod>.exe`, which reads its first
  argument as a command, so a step's `{python} script.py` runs as `<Mod>.exe run script.py` and a traced step as
  `<Mod>.exe run -m nsm_installer.trace ...` (`test_a_packaged_step_runs_through_run`).
- **`multiprocessing` can't start a child in the packaged exe**: sitecustomize.py takes every start of `<Mod>.exe`, so
  a spawned child would get the installer, not Python. A step that wants workers starts them as processes itself:
  `[sys.executable, "run", "worker.py", ...]`.
- **A first argument starting with `-` is Python's own**, read before sitecustomize.py runs: no command of the exe
  starts with one (`run -m` is fine: Python takes `run` as the script and leaves the rest).
- **pip `--target` writes console-script launchers** (exes) into files/lib/bin: removed, so the only exe of ours is the
  renamed `pythonw.exe` (`test_only_one_exe_of_ours`).
- **A security-only Python has no embeddable package** (3.12 now): package with a Python in bugfix support
  that nsm-installer has Python's notices for (`packaged/python/incorporated-<x.y>.txt`; 3.14 now). Adding a version:
  make the file from that version's `Doc/license.rst`, as the 3.14 one says at its top.
- **Windows PowerShell started from PowerShell 7 can't check a signature** (CI, 2026-12-03): it inherits PS7's
  `PSModulePath`, can't load the module `Get-AuthenticodeSignature` is in, and prints nothing; the signer check
  starts it without that variable and names the error if it reads nothing.
- **A uv venv has no pip**: nsm-package installs lib/ with pip, so it is in nsm-kit's dev group; a mod's venv needs it.
- **A user folder in a binary hides in UTF-16** (REmix #1881): REmix's check for the UTF-16 form could never match
  (it wanted `C:` then a zero byte; UTF-16 writes `C`, 0, `:`, 0); fixed here (`test_leaks`).
- **Run from inside the zip** (REmix #472): Windows runs the exe from a temp folder named for the zip, and our files
  may be gone when the window closes; the window says so (`window.in_zip_temp`).
- **A thread blocked reading stdin freezes child processes on Windows** (REmix #428): the cancel watcher polls the pipe
  with `PeekNamedPipe` (cli.py) and never blocks on a read.
- **A Microsoft Store Python sees its own copy of `%LOCALAPPDATA%`** (REmix #139): the packaged exe's build data is
  invisible to such a Python; look at it with Explorer or Git Bash. Players run only the exe.
- **The build data goes on the game's drive** (REmix #472, DESIGN #15), so linking works; test it with `subst` for a
  second drive letter.
