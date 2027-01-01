# Build steps

A unit (the core or a pack) whose files are made on the player's PC from their own games lists its build steps in
`nsm-product.json` (DESIGN #2, #15). The installer runs each as its own process, in order, into the build folder, and
reruns only the stale ones. A step can be in any language: a Python script, a .NET converter, any exe.

## In the product file

```json
"steps": [
 {"name": "select screen",
  "run": ["tools/ChassisForge/ChassisForge.exe", "--game", "{target}", "--out", "{build}"],
  "reads": ["{target}/re_chunk_000.pak", "tools/ChassisForge/**"],
  "seconds": 40},
 {"run": ["{python}", "tools/convert_look.py", "--source", "{source}", "--out", "{build}"],
  "trace": true}
]
```

| Key | What |
|---|---|
| `run` | The command line. A program relative to the product file's folder runs from there; the working folder is the product file's. |
| `name` | How the window and the measured file name it. Default: the program's name and its own switches. |
| `reads` | Patterns of the files it reads: in the product's folder (hashed), or after `{target}/`, `{source}/` (compared by size and time: games are too big to hash) or `{build}/` (another step's files). |
| `trace` | A Python step (`{python} <script.py> ...`) run under `nsm_installer.trace`, which reports every file it opens (REmix's step tracer). |
| `writes` | Patterns in the build folder it may write. Default: its unit's built folders (a shared root's matching files only). A file written anywhere else fails the step. |
| `seconds` | Its expected time on a typical PC, the bar's weight until this PC or the measured file has one. |
| `parts` | The unit's parts this step builds (#50, DESIGN #22): it runs only when one of them is picked; a part no longer picked takes its steps' files out of the build (and the next install out of the game). Left out: a shared step, run for every pick. |
| `released` | `false`: a dev-only step (#18). It runs only in a dev checkout's `--dev` run (`nsm-install ... --dev`, `nsm-window --dev`); a player's installer leaves it out of its product file, and `onlyUsed` doesn't ship its script. In a test package's test packs it ships and runs, as the pack does. A mod keeps it in step with its own data (REmix: its sheets' `released` cells, in its preflight). Default true. |

Placeholders: `{python}` (the installer's Python), `{product}`, `{build}`, `{target}`, `{source}` (a pack's source
game only), `{unit}`. A step also gets `NSM_PROGRESS=1`, `NSM_BUILD`, `NSM_UNIT`, `NSM_TARGET`, `NSM_SOURCE`,
`NSM_PRODUCT_ROOT` (the product file's folder) and `NSM_CACHE` (a folder beside the build for its own cache, kept
between builds) in its environment, and `NSM_TEST=1` when its pack is a test pack (shipped by
`nsm-package --test-packs`, so a step can build the pack's dev-only rows too, as REmix's `test_packs.json` did; #22);
`NSM_PARTS` when only some of its unit's parts are picked (their ids, comma-separated; not set when every part is,
so a whole pack builds as one without parts: #50), for a shared step to leave the others' rows out, with
`NSM_STEP_PARTS` the step's own `parts` (empty for a shared step); a shared step reruns whenever the pick changes;
and `NSM_STASH`: when a stale step reruns, the files it wrote last time wait there instead of
being deleted, and the step may move any back into the build unchanged when it knows it would come out the same (its
own ledger of inputs and code; `nsm_installer.stash.take(rel)` in Python, a rename elsewhere). A file moved back counts
as written; whatever is left there is deleted when the step ends (#23, REmix's stash and `memo.reuse`). Its stdin is
closed. Exit 0 is success; anything else fails the build, and the last lines of its output are shown.

A step is **stale**, and reruns, when it is new or changed in the list, didn't finish, a file it read changed or is
gone, a file its `reads` patterns match is new, or a file it wrote is missing from the build; so is every later step
that reads, lists or writes a file a stale step writes. What a step wrote is what changed in the build folder while it
ran, so nothing has to declare it.

A file in the product's folder that was edited while a step reading it ran is stamped as edited, whichever of the two
the step read, so the next build runs that step again (#72); a file a step of the build wrote there itself is not.

### Side by side

With `"build": {"jobs": n}` in the product file (#13; at most the PC's processors), up to n of a unit's steps run at
once. A step waits for every earlier step whose files it reads, lists or writes, or that reads or lists its files, by
both steps' records in the last build's stamp; for a first build by the `waits` the reference build measured (below);
with neither, for every earlier step, as one at a time does. It runs beside others only when it and each of them list
`writes` patterns that can't name the same file, so every file that changes while they run is known to be one step's
(a step with no `writes` runs alone). A step that failed beside another runs again on its own before the build fails;
one whose new record says it uses the files of a step it ran beside, or of an earlier step that ended after it, runs
again after it. The log gives the reason. Steps beside each other should make no temporary files in the build outside
their own `writes` (`x.part` beside an allowed `x` is let through): the runner can't tell whose they are. Each step's stash is its own
(`stash\<unit>\<n>`). Of the steps that may start, the one with the longest chain of steps waiting for it (by their
expected seconds) goes first. The default, 1, runs the steps one at a time in their order.

**Units side by side** (`"build": {"together": true}`, #82, DESIGN #26): a build or an install of several units runs the
steps of all of them at once, `jobs` in all. A step also waits for the steps of the units before it that it uses the
files of (or that use its files), by both records, else by the measured `across`, else for every step of those units;
`writes` that may overlap keep steps of two units apart as they do within one. A unit whose last records use files of a
unit still being built is planned once that one is done. When the records or the measured waits were wrong (a step
used another unit's file and ran beside or before the step that writes it), it runs again on its own at the end. A
failure stops every unit: running steps end, what finished is kept. The steps' own lines in the log start with their
unit (`  re3 4| ...`). A build of chosen steps still goes one unit after another.

**Another unit's built files** (#50, REmix #2544): a file a step read in the build that is none of its unit's (not
under its built roots, written by none of its steps) is kept in its record with its size and time, also when it wasn't
there (`null`), and a build folder it listed that isn't its unit's with the names in it (`buildListings`). When that
file changes, comes or goes, or those names change (another pack built, rebuilt with another pick, or uninstalled),
the step is stale. So a step that makes something for every pack it finds reruns when one comes or goes, and an
install rebuilds and reinstalls such an installed pack along with the packs it installs (its source game found).

## The `@@nsm` protocol

A step talks to the installer with lines on stdout: `@@nsm `, then one JSON object, alone on its line, flushed. Every
other line is the step's log. Unknown keys are ignored.

| Line | Means |
|---|---|
| `@@nsm {"items": 2300, "what": "textures"}` | 2,300 more items of this kind to do in this step (totals add up). |
| `@@nsm {"tick": 1, "what": "textures"}` | One more done (or `"tick": n`). |
| `@@nsm {"read": ["C:/Games/DMC5/re_chunk_000.pak"]}` | Files it read beyond its `reads` (absolute, or relative to its working folder): they are stamped too. |
| `@@nsm {"listed": ["C:/.../build/natives/x64/ui"]}` | Folders it listed: a step that globs a folder depends on what other steps write there. |
| `@@nsm {"wrote": ["cache/rows.json"]}` | Files it wrote in the product's own folder (a cache, a generated file) and reads as well: changed by the step, so not an edit made during the build. `trace` reports them. |

Print `items` and `tick` only when `NSM_PROGRESS` is set, so a hand run's output stays clean. A step that prints no
items moves the bar by its time against its expected time. One that prints them moves it by the smaller of its items'
share and twice its time's share, so items named late, or a last kind of item still to come, don't put the bar ahead.

### From C#

```csharp
static readonly bool Progress = Environment.GetEnvironmentVariable("NSM_PROGRESS") != null;

static void Nsm(string json)
{
    if (!Progress) return;
    Console.Out.Write("@@nsm " + json + "\n");
    Console.Out.Flush();
}

// in the converter
Nsm($"{{\"items\": {files.Count}, \"what\": \"meshes\"}}");
foreach (var f in files) { Convert(f); Nsm("{\"tick\": 1, \"what\": \"meshes\"}"); }
Nsm("{\"read\": [" + string.Join(",", read.Select(p => JsonSerializer.Serialize(p))) + "]}");
```

### From Python

```python
from nsm_installer import protocol      # or print the lines yourself

protocol.items(len(textures), "textures")
for t in textures:
    convert(t)
    protocol.tick("textures")
protocol.read([extra_file])
```

## The build folder

`%LOCALAPPDATA%\<dataFolder>\build`, or `<the game's drive>:\<dataFolder>\build` when the target game is on another
drive (so an install can hard link built files instead of copying them), unless a build is already in
`%LOCALAPPDATA%`; or where the player moved it (`nsm-install move-data <folder>`, the window's Change...: remembered in
`%LOCALAPPDATA%\<dataFolder>\settings.json`). Beside it: `stamps\<unit>.json` (what each step read and wrote) and
`cache\` (`NSM_CACHE`). An install refuses before building when a drive hasn't the room the product's measured file
says the unit takes. While a build runs, or an install reads the build, `.nsm-build.lock` beside them keeps
`move-data` and `delete-build` away (exit 6). `delete-build <unit>` deletes a unit's build and stamp (refused while it
is installed from it); `delete-build all` every build, the stamps and the cache; `remove-everything` also the settings,
so nothing is left (DESIGN #19).

`nsm-install build [units] [--full] [--record-times] [--step UNIT=NAME ...]` builds without installing; `--step` runs only the named steps (if stale) and the stale steps they wait for, leaving later steps that use their files not done (DESIGN #24), and with `--as-built` on what earlier steps built last (an earlier step runs only when its files aren't there); `--record-times` after a full build
on a reference PC writes each step's time and each unit's size into the product's `build.measured` file:

```json
{"sora": {"seconds": {"select screen": 38.2, "convert_look.py": 12.0},
          "waits": {"select screen": [], "convert_look.py": ["select screen"]}, "bytes": 925246266}}
```
