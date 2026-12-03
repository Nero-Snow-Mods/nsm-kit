# nsm-installer

The player installer every Nero Snow Mods release ships, branded per mod. Moved from Resident Evil REmix's installer
and made game-agnostic (DESIGN #1-#4, #8, #9).

Planned parts (each an issue):
- **Engine:** install, repair, uninstall and status per unit (a mod's core and its packs), with manifests, the
  game-running and install locks, and REFramework checks per game. A command line with JSON output and exit codes;
  the window is a thin shell on it.
- **Build-step runner:** runs a mod's build steps as programs, reads their `@@nsm {...}` progress lines, weights the
  progress bar by measured times, reruns only steps whose inputs changed, cancels and takes back a failed run's writes.
- **Window:** a local web page in an Edge app window; theme, text and credits from the product file, Nero Snow Mods
  branding.
- **Packager:** the portable zip (embedded Python, the mod's files, its build-step programs, credits).
- **Finding games:** Steam libraries, Epic, and a manual folder pick.
- **`nsm-pins`:** compares a mod's pinned nsm-kit tags with the latest; the release gate uses it.

Configured by the mod's `nsm-product.json` (identity and theme, target game, REFramework, units, sources, build steps,
text, credits): data only, no code hooks (DESIGN #8).
