# nsm-installer

The player installer every Nero Snow Mods release ships, branded per mod. Moved from Resident Evil REmix's installer
and made game-agnostic (DESIGN #1-#4, #8, #9).

Parts (each an issue):
- **Engine** (done, #1; DESIGN #11, #13): install, repair, uninstall and status per unit (a mod's core and its
  packs), with per-unit records, safety copies, the game-running and install locks, and REFramework from the player's
  own download. The command line `nsm-install` (JSON output, `--events`, exit codes); the window is a thin shell on it.
- **Product file** (done, #1; DESIGN #12): the schema and `nsm-product validate`. Fields:
  [docs/product-file.md](../../docs/product-file.md).
- **Build-step runner** (done, #2; DESIGN #15): runs a unit's build steps as programs, reads their `@@nsm {...}`
  progress lines, weights the progress bar by measured times, reruns only steps whose inputs changed, cancels, and
  never installs a half build: [docs/build-steps.md](../../docs/build-steps.md).
- **Window** (#3; DESIGN #17): a local web page in an Edge app window, `nsm-window`; theme, text, links and credits
  from the product file, Nero Snow Mods' name; a game not installed shows Locate... and nothing installs:
  [docs/window.md](../../docs/window.md).
- **Packager** (done, #4; DESIGN #18): `nsm-package` makes the portable zip (Python's embeddable package, the
  pinned nsm-installer, the mod's files and build-step programs, third-party tools, every licence) from the product's
  `package` section, behind the `nsm-pins` release gate; `nsm-export` makes the mod's public code repo:
  [docs/packaging.md](../../docs/packaging.md).
- **Finding games:** Steam libraries, Epic, and a manual folder pick.
- **`nsm-pins`** (done, #6; DESIGN #7, #16): compares a mod's pinned nsm-kit tags with the latest and prints the
  newer versions' notes; exits 1 on a newer patch, which the mod's release step treats as a refusal:
  [docs/releases.md](../../docs/releases.md).

Configured by the mod's `nsm-product.json` (identity and theme, target game, REFramework, units, sources, build steps,
text, credits): data only, no code hooks (DESIGN #8).

Moved from Resident Evil REmix's installer at REmix main `8dc7f3cf` (`src/installer/remix_install/`,
`tools/release/install.py`, `tools/release/gui.py`, `gui/index.html`, `dialogs.py`, `app.py`,
`sitecustomize.py`, `tools/check/install_cases/`), and at REmix main `c41255ff` (`tools/release/package.py`,
`export.py`, `strip.py`, `third_party/python/`); REmix's git history is not carried (DESIGN #9).
