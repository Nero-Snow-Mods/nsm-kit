"""The build-step runner (issue #2, DESIGN #2, #15): a unit's steps, from its `steps` in the product file, run as
programs on the player's PC into the build folder, rerunning only the stale ones. Moved from REmix's
src/installer/pack_build.py (REmix main 8dc7f3cf, its DESIGN #62, #70, #126, #437, #192, #427) with every import of
REmix's own code gone: the recipe, the game's fingerprint and the measured times are product-file data now.

A step is a command line (`run`), the files it reads (`reads`, patterns in the product's folder or a game's or the
build's, plus what it reports with @@nsm read lines as it runs, protocol.py; a Python step with `trace` reports every
file it opens, trace.py), where it may write (`writes`, default its unit's built folders) and its expected `seconds`.
Each runs as its own process, its working folder the product file's, its stdin closed, with NSM_PROGRESS=1 set: its
@@nsm lines go to the meter (meter.py), the rest to the log. What it wrote is what changed under the folders it may
write in (a before/after look at sizes and times), so a step in any language is recorded the same way.

The stamp, <build>/../stamps/<unit>.json, keeps per step: its command line, whether it finished, its time, the
product's files it read (sha256, with size and time to skip rehashing), the games' files it read (size and time: a
game is too big to hash, and a patch changes both), the build files it read and the folders it listed, and the build
files it wrote. A step is stale when it is new, did not finish, a file it read changed or is gone, a file its `reads`
patterns match now wasn't there, or a file it wrote is missing; then so is every later step that reads, lists or
writes a file it writes (REmix DESIGN #70). A changed list of steps keeps the steps still in it, matched by their
command lines (REmix #437): a step no longer there has its files deleted, and a step that read those is stale. Only
the stale steps run, in order, each after its own old files are deleted (a file another step writes too is kept, and
taken off a hard link into the game first, REmix #194); when a rerun step's set of files changed, every later step
runs too (a step may look for a file without opening it). A full build (never built, an older stamp, or asked for)
empties the unit's built folders first (everything under them is the unit's, REmix DESIGN #59) and runs every step.
A unit whose files are in the build with no stamp was built by hand and is used as it is.

A failed step stops the build (exit 1, its output's last lines in the message) and a cancel kills the running step
and its child processes (exit 7); either way the stamp says that step did not finish, the next build goes on from
there, and the engine never installs a unit whose last build didn't finish (REmix #192). Steps run one at a time:
side by side (REmix #193) needs each step's writes known while others run, and is issue #13.

The build folder (REmix DESIGN #126): %LOCALAPPDATA%/<dataFolder>/build when the target game is on that drive or a
build is already there, else <the game's drive>:/<dataFolder>/build, so an install can hard link the built files
(DESIGN #11) instead of copying them across drives. The free space a build needs is checked with the install's
(engine._space), from the product's measured sizes."""
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from nsm_installer import __version__, games, protocol
from nsm_installer import files as F
from nsm_installer.errors import CANCELLED, FAILED, MISSING, USAGE, InstallError
from nsm_installer.game import Lock
from nsm_installer.product import step_name

STAMP = 1               # the stamp format: an older or newer one means a full build
DEFAULT_SECONDS = 60    # a step's expected time when nothing says (the meter's weight only)
TAIL = 15               # lines of a failed step's output in its error
ROOTS = ("build", "target", "source", "product")    # build first: a dev checkout's build may sit in its product folder


# ------------------------------------------------------------------ where

DATA = ("build", "stamps", "cache", "stash")     # a data folder's build parts: the build, its stamps, the steps' cache,
#                                                and a rerun step's old files while it runs (stash.py, #23)
BUILD_LOCK = ".nsm-build.lock"          # beside them while a build, an install from it, a move or a delete runs


def data_folder(product, game_root=None):
    """Where the build goes (REmix DESIGN #126): the player's pick (move-data, kept in settings.json as dataFolder,
    REmix #472), else %LOCALAPPDATA%/<dataFolder> when the target game is on that drive, or it isn't known, or a build is
    already there (never orphaned); else <the game's drive>:/<dataFolder>."""
    if chosen := games.settings(product).get("dataFolder"):
        return Path(chosen)
    local = games.app_data(product)
    if game_root is None or not F.drive(game_root) or F.drive(game_root) == F.drive(local) or (local / "build").is_dir():
        return local
    return Path(F.drive(game_root) + "\\") / product.data_folder


def default_build(product, game_root=None):
    return data_folder(product, game_root) / "build"


def build_lock(product, build, make=False):
    """The lock on a build's data folder (<build>/../.nsm-build.lock): held while a build runs or an install reads the
    build, and while move-data or delete-build changes it, so neither happens under the other (issue #15). make: the
    folder is made when missing (a build makes it anyway); else a folder that isn't there needs no lock (nothing of a
    build is in it) and none is taken, so a refusal writes nothing. Only a lock whose process is gone is taken over: a
    build can take hours."""
    folder = Path(build).parent
    if not folder.is_dir():
        if not make:
            return contextlib.nullcontext()
        folder.mkdir(parents=True, exist_ok=True)
    return Lock(folder, product, BUILD_LOCK, busy=f"a build or install is using the build data in {folder}",
                stale=None)


def stamp_path(build, uid):
    return Path(build).parent / "stamps" / f"{uid}.json"


def read_stamp(build, uid):
    return F.read_json(stamp_path(build, uid))


def writable(folder):
    """Make folder and write a file in it; InstallError(FAILED) when that fails (a drive root that takes no new
    folders, a read-only drive). Nothing else is written."""
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        probe = Path(folder) / ".nsm-write-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as e:
        raise InstallError(FAILED, f"can't write in the build folder {folder} ({e.strerror or e}). Nothing was "
                                   "written.", build=str(folder)) from None


class Context:
    """Where one unit's steps run: the product's folder, the build folder, the target game's and (a pack's) source
    game's folders; a game not found is None."""

    def __init__(self, product, unit, build, target=None, source=None):
        self.product, self.unit, self.build = product, unit, Path(build)
        self.roots = {"product": product.root, "build": self.build, "target": Path(target) if target else None,
                      "source": Path(source) if source else None}

    def values(self):
        return {"python": sys.executable, "unit": self.unit.id,
                **{k: str(v) for k, v in self.roots.items() if v is not None}}

    def fill(self, text):
        values = self.values()
        return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)

    def missing(self):
        """The games the unit's steps use that weren't found ("target", "source")."""
        used = {n for s in self.unit.steps for t in s["run"] + s.get("reads", []) for n in re.findall(r"\{(\w+)\}", t)}
        return [r for r in ("target", "source") if r in used and self.roots[r] is None]

    def classify(self, path):
        """(root, path relative to it) of an absolute path a step read, or None when it is none of ours: outside every
        root, or the stamps, the steps' cache folder (NSM_CACHE), git's or Python's caches."""
        p = os.path.abspath(os.path.join(self.product.root, path))
        if any(under(p, self.build.parent / d) is not None for d in ("stamps", "cache", "stash")):
            return None
        for name in ROOTS:
            base = self.roots[name]
            if base is not None and (rel := under(p, base)) is not None:
                if name == "product" and {".git", "__pycache__"} & set(rel.split("/")):
                    return None
                return name, rel
        return None


def under(path, root):
    """path relative to root (posix), or None when it isn't under root (case-insensitive where the OS is)."""
    p, r = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
    if p.startswith(r.rstrip(os.sep) + os.sep):
        return os.path.abspath(path)[len(r.rstrip(os.sep)) + 1:].replace(os.sep, "/")
    return None


# ------------------------------------------------------------------ files a step reads

def split_read(pattern):
    """A `reads` pattern's root and its pattern there ("{source}/*.pak" -> ("source", "*.pak"))."""
    m = re.fullmatch(r"\{(product|build|target|source)\}/(.*)", pattern)
    return (m.group(1), m.group(2)) if m else ("product", pattern)


def expand(root, pattern):
    """The files under root matching a pattern, relative and sorted: walking only below its literal folders, and no
    deeper than it can match (a game's `*.pak` reads its top folder only). Never into git's or Python's caches, as
    classify: a Python step writes __pycache__ beside the tools it reads (#35)."""
    if root is None:
        return []
    top = F.literal_prefix(pattern)
    base = Path(root) / top
    if not any(c in pattern for c in "*?"):
        return [pattern] if F.file_stat(Path(root) / pattern) else []
    if not base.is_dir():
        return []
    levels = None if "**" in pattern else len(pattern.split("/")) - (len(top.split("/")) if top else 0)
    out = []
    for dirpath, dirs, names in os.walk(base):
        depth = len(Path(dirpath).relative_to(base).parts)
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        if levels is not None and depth >= levels - 1:
            dirs[:] = []
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        for name in names:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if not name.endswith(F.TMP) and F.matches(pattern, rel):
                out.append(rel)
    return sorted(out)


def _stamp_file(root, rel, kind, old):
    """A read file's entry: a game's [size, mtime_ns]; the product's [sha256, size, mtime_ns] (the old hash kept when
    size and time are the same)."""
    st = F.file_stat(Path(root) / rel)
    if st is None:
        return None
    key = [st.st_size, st.st_mtime_ns]
    if kind != "product":
        return key
    if old and old[1:] == key:
        return old
    return [F.sha256(Path(root) / rel), *key]


def make_record(ctx, step, wrote, reported, listed, seconds, old=None):
    """A stamp's entry for a step that finished."""
    reads = {"product": {}, "target": {}, "source": {}}
    build_reads, lists = set(), set()
    found = [split_read(p) for p in step.get("reads", [])]
    found = [(root, rel) for root, pat in found for rel in expand(ctx.roots[root], pat)]
    found += [c for p in reported if (c := ctx.classify(p))]
    old_reads = (old or {}).get("reads", {})
    for root, rel in found:
        if root == "build":
            build_reads.add(rel)
        elif rel not in reads[root] and (e := _stamp_file(ctx.roots[root], rel, root, old_reads.get(root, {}).get(rel))):
            reads[root][rel] = e
    for p in listed:
        if (c := ctx.classify(p)) and c[0] == "build":
            lists.add(c[1])
    build_reads -= set(wrote)       # a file it wrote is its own output, not another step's it depends on
    return {"name": step_name(step), "run": step["run"], "done": True, "seconds": round(seconds, 1),
            "reads": {k: dict(sorted(v.items())) for k, v in reads.items() if v}, "buildReads": sorted(build_reads),
            "buildLists": sorted(lists), "writes": sorted(wrote)}


def changed_reads(ctx, step, rec):
    """Why a finished step's inputs changed ("x changed", "y is gone", "z is new"), or None."""
    moved = []
    for root, files in rec.get("reads", {}).items():
        for rel, was in files.items():
            now = _stamp_file(ctx.roots[root], rel, root, was) if ctx.roots.get(root) else None
            if now is None:
                moved.append(f"{rel} is gone")
            elif now[:1] != was[:1] if root == "product" else now != was:
                moved.append(f"{rel} changed")
    for pattern in step.get("reads", []):
        root, pat = split_read(pattern)
        if root != "build":
            moved += [f"{rel} is new" for rel in expand(ctx.roots[root], pat) if rel not in rec.get("reads", {}).get(root, {})]
    if not moved:
        return None
    return ", ".join(moved[:3]) + (f" and {len(moved) - 3} more" if len(moved) > 3 else "")


# ------------------------------------------------------------------ what a build would do

def remap(old_recs, steps):
    """The last build's records matched to the steps by their command lines (REmix #437): (records in the steps'
    order, a new step's a fresh one not done; the old records no step matches)."""
    left = list(old_recs)
    recs = []
    for s in steps:
        k = next((k for k, r in enumerate(left) if r.get("run") == s["run"]), None)
        recs.append(left.pop(k) if k is not None else {"name": step_name(s), "run": s["run"], "done": False,
                                                       "new": True})
    return recs, left


def folders(paths):
    """Every folder above these build paths."""
    return {p.rsplit("/", n)[0] for p in paths for n in range(1, p.count("/") + 1)}


def spread(stale, recs):
    """stale ({step index: why}) plus every later step that reads, lists or writes what a stale step writes."""
    stale = dict(stale)
    writes = [set(r.get("writes", [])) for r in recs]
    reads = [set(r.get("buildReads", [])) for r in recs]
    lists = [set(r.get("buildLists", [])) for r in recs]
    grew = True
    while grew:
        grew = False
        for i in sorted(stale):
            for k in range(i + 1, len(recs)):
                if k in stale:
                    continue
                if reads[k] & writes[i] or lists[k] & folders(writes[i]):
                    stale[k] = f"reads files of step {i + 1}"
                elif writes[k] & writes[i]:
                    stale[k] = f"writes files step {i + 1} writes too"
                else:
                    continue
                grew = True
    return dict(sorted(stale.items()))


def plan(ctx, stamp):
    """What a build would do: {"full": why or None, "stale": {step index: why}, "recs": the records in the steps'
    order, "dropped": the records of steps no longer listed}."""
    steps = ctx.unit.steps
    if not stamp:
        return {"full": "not built yet", "stale": {}}
    if stamp.get("format") != STAMP or "steps" not in stamp:
        return {"full": "built by another installer version's runner", "stale": {}}
    recs, dropped = remap(stamp["steps"], steps)
    gone = {w for r in dropped for w in r.get("writes", [])} - {w for r in recs for w in r.get("writes", [])}
    stale = {}
    for i, (step, rec) in enumerate(zip(steps, recs)):
        if rec.get("new"):
            stale[i] = "new in the unit's steps"
        elif not rec.get("done"):
            stale[i] = "did not finish"
        elif gone & set(rec.get("buildReads", [])):
            stale[i] = "reads files of a step no longer listed"
        elif why := changed_reads(ctx, step, rec):
            stale[i] = why
        elif any(not (ctx.build / w).is_file() for w in rec.get("writes", [])):
            stale[i] = "some of its files are missing from the build"
    return {"full": None, "stale": spread(stale, recs), "recs": recs, "dropped": dropped}


def say_plan(p, steps):
    if p["full"]:
        return p["full"]
    return "changed since it was built: " + "; ".join(
        [f"step {i + 1} ({step_name(steps[i])}): {why}" for i, why in p["stale"].items()]
        + [f"{r.get('name')}: no longer listed" for r in p.get("dropped", [])])


def unfinished(build, uid):
    """Steps (1-based, as said to the player) the unit's last build started and didn't finish: such a unit is
    half-built and is never installed as it is (REmix #192). Reads only the stamp."""
    stamp = read_stamp(build, uid) or {}
    return [i + 1 for i, rec in enumerate(stamp.get("steps", [])) if not rec.get("done")]


def state(ctx):
    """{"steps": how many, "built": its files are in the build, "current": no build needed (None: can't tell, a game
    the steps read wasn't found), "why": said to the player, "stale": the steps a build would run (1-based),
    "unfinished": the steps the last build didn't finish}."""
    unit = ctx.unit
    built = is_built(ctx.build, unit)
    if not unit.steps:
        return {"steps": 0, "built": built, "current": True, "why": "no build steps", "stale": [], "unfinished": []}
    out = {"steps": len(unit.steps), "built": built, "stale": [], "unfinished": unfinished(ctx.build, unit.id)}
    stamp = read_stamp(ctx.build, unit.id)
    if not built:
        return {**out, "current": False, "why": "not built yet", "stale": list(range(1, len(unit.steps) + 1))}
    if stamp is None:
        return {**out, "current": True, "why": "built by hand (no stamp): used as it is"}
    if missing := ctx.missing():
        names = [ctx.product.game_title(ctx.product.target if r == "target" else unit.source_game) for r in missing]
        return {**out, "current": None, "why": f"can't tell whether it is current: {', '.join(names)} not found"}
    p = plan(ctx, stamp)
    if p["full"] or p["stale"]:
        stale = list(range(1, len(unit.steps) + 1)) if p["full"] else [i + 1 for i in p["stale"]]
        return {**out, "current": False, "why": say_plan(p, unit.steps), "stale": stale}
    return {**out, "current": True, "why": f"built {stamp.get('builtAt')}, current"}


def expected(ctx, stamp=None):
    """Each step's expected seconds, the meter's weights: its time in this PC's last build of it (the stamp), else the
    product's measured time for it (build.measured), else its own `seconds`, else DEFAULT_SECONDS. 0 is a time (a
    sub-second step), not a missing one (REmix #1917)."""
    measured = ctx.product.measured(ctx.unit.id).get("seconds") or {}
    old = {json.dumps(r.get("run")): r for r in (stamp or {}).get("steps", [])}
    out = []
    for step in ctx.unit.steps:
        o = old.get(json.dumps(step["run"]), {})
        for t in (o.get("seconds") if o.get("done") else None, measured.get(step_name(step)), step.get("seconds")):
            if t is not None:
                out.append(float(t))
                break
        else:
            out.append(float(DEFAULT_SECONDS))
    return out


def is_built(build, unit):
    """Whether any file of the unit is in the build (its built folders: a core's shipped files don't count)."""
    return bool(unit.built_files(build))


def unit_bytes(build, unit):
    """The bytes of a unit's files in the build."""
    return sum(st.st_size for p in unit.built_files(build).values() if (st := F.file_stat(p)))


def meter_part(ctx, st=None):
    """A unit's build part of the meter's plan: the steps a build would run, with their expected times."""
    stamp = read_stamp(ctx.build, ctx.unit.id) or {}
    expect = expected(ctx, stamp)
    todo = (st or {}).get("stale") or range(1, len(ctx.unit.steps) + 1)
    return {"kind": "build", "unit": ctx.unit.id, "title": ctx.unit.title, "jobs": 1, "total": len(ctx.unit.steps),
            "steps": [{"n": n, "what": step_name(ctx.unit.steps[n - 1]), "expect": expect[n - 1], "after": []}
                      for n in todo]}


# ------------------------------------------------------------------ building

def remove(build, rel):
    """A build file deleted, and the folders that leaves empty (up to the build folder)."""
    p = F.long(Path(build) / rel)
    try:
        p.unlink()
    except FileNotFoundError:
        return
    top = F.long(build)
    d = p.parent
    while d != top and top in d.parents:
        try:
            d.rmdir()
        except OSError:     # not empty
            break
        d = d.parent


def to_stash(build, rel, stash):
    """A rerun step's old build file moved into its stash (#23), for the step to take back; deleted when it can't be."""
    src, dest = F.long(Path(build) / rel), F.long(Path(stash) / rel)
    if not src.is_file():
        return
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dest)
    except OSError:
        pass
    remove(build, rel)          # its emptied folders (and the file itself, if it couldn't move)


def clear_stash(stash):
    if stash.exists():
        shutil.rmtree(F.long(stash), ignore_errors=True)
    try:
        stash.parent.rmdir()       # stash/, when no other unit's is there
    except OSError:
        pass


def detach(path):
    """A build file hard linked into the game (an install with --link) made a file of its own (a copy through a temp
    name), so a step rewriting it in place leaves the installed one as it was (REmix #194)."""
    try:
        if os.stat(path).st_nlink < 2:
            return
    except OSError:
        return
    tmp = Path(str(path) + F.TMP)
    shutil.copyfile(path, tmp)
    os.replace(tmp, path)


def may_write(ctx, step, rel):
    if step.get("writes"):
        return any(F.matches(p, rel) for p in step["writes"])
    return ctx.unit.owns_built(rel)


def snapshot(build):
    """{path in the build: [size, mtime_ns]} of every file in it: what a step wrote is what changed (the whole build,
    so a write where the step may not write is seen too)."""
    return {rel: [st.st_size, st.st_mtime_ns] for rel, p in F.walk(build, build).items() if (st := F.file_stat(p))}


def kill_tree(proc):
    """Stop a step and the processes it started."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def keep_awake(on):
    """Keep Windows from sleeping while a build runs (this thread's request, cleared with on=False)."""
    if sys.platform == "win32":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))


def _safe_log(log):
    """log, never stopping a build on a line the console can't show (REmix #1783): such a line is passed on with its
    characters escaped."""
    def out(s):
        try:
            log(s)
        except UnicodeEncodeError:
            log(s.encode("ascii", "backslashreplace").decode("ascii"))
    return out


def command(ctx, step):
    """A step's command line with its placeholders filled: a traced step through trace.py, a program in the product's
    folder by its full path."""
    args = [ctx.fill(a) for a in step["run"]]
    if step.get("trace"):
        args = [args[0], "-m", "nsm_installer.trace", *args[1:]]
    if getattr(sys, "frozen", False) and step["run"][0] == "{python}":
        # packaged, {python} is <Mod>.exe, which reads its first argument as a command (nsm_installer.launch): a script
        # or -m goes through `run`
        args = [args[0], "run", *args[1:]]
    if not os.path.isabs(args[0]) and (ctx.product.root / args[0]).is_file():
        args[0] = str(ctx.product.root / args[0])
    return args


def build(ctx, log=lambda s: None, full=False, meter=None, cancel=None):
    """Build the unit into the build folder: only its stale steps unless it is stale as a whole or full=True; returns
    the stamp. Raises InstallError(FAILED) naming the step that failed, or InstallError(CANCELLED) once cancel (a
    threading.Event) is set; the stamp then says that step did not finish. meter: a Meter whose plan has this unit's
    build part."""
    log = _safe_log(log)
    unit, steps, b = ctx.unit, ctx.unit.steps, ctx.build
    if not steps:
        raise InstallError(USAGE, f"{unit.title} ({unit.id}) has no build steps")
    if missing := ctx.missing():
        raise InstallError(MISSING, f"building {unit.title} needs {', '.join(missing)} game, which wasn't found. Nothing "
                                    "was built.", unit=unit.id)
    sp = stamp_path(b, unit.id)
    old = read_stamp(b, unit.id) if is_built(b, unit) else None
    p = {"full": "a full build was asked for", "stale": {}} if full else plan(ctx, old)
    writable(b)
    if p["full"]:
        for rel in {w for r in (read_stamp(b, unit.id) or {}).get("steps", []) for w in r.get("writes", [])}:
            remove(b, rel)
        for part in unit.built_parts(b):        # a fresh copy: nothing left over from an older build
            if part.is_dir():
                shutil.rmtree(F.long(part))
            elif part.exists():
                part.unlink()
        recs = [{"name": step_name(s), "run": s["run"], "done": False} for s in steps]
        todo = list(range(len(steps)))
        log(f"{unit.id}: building all {len(steps)} steps ({p['full']})")
    else:
        recs = p["recs"]
        kept = {w for r in recs for w in r.get("writes", [])}
        for r in p["dropped"]:                  # a step no longer listed: its files go
            for rel in set(r.get("writes", [])) - kept:
                remove(b, rel)
        todo = sorted(p["stale"])
        log(f"{unit.id}: rebuilding {len(todo)} of {len(steps)} steps ({say_plan(p, steps)})")
    for r in recs:
        r.pop("new", None)
    expect = expected(ctx, old)

    def meter_steps(idx):
        meter.set_steps(unit.id, [{"n": k + 1, "what": step_name(steps[k]), "expect": expect[k]} for k in sorted(idx)],
                        total=len(steps), jobs=1)
    if meter:
        meter_steps(todo)
    stamp = {"format": STAMP, "writtenBy": f"nsm-installer {__version__}", "product": ctx.product.id,
             "productVersion": ctx.product.version, "unit": unit.id, "state": "building",
             "roots": {k: str(v) for k, v in ctx.roots.items() if v is not None}, "steps": recs}
    F.write_json(sp, stamp)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "NSM_PROGRESS": "1", "NSM_BUILD": str(b),
           "NSM_UNIT": unit.id, "NSM_CACHE": str(b.parent / "cache"),     # a step's own cache, kept between builds
           "NSM_PRODUCT_ROOT": str(ctx.roots["product"]),       # the tracer keeps what it reads there (issue #19)
           **{f"NSM_{k.upper()}": str(v) for k, v in ctx.roots.items() if v is not None and k in ("target", "source")}}
    stash = b.parent / "stash" / unit.id     # a rerun step's old files, for it to take back (stash.py, #23)
    env["NSM_STASH"] = str(stash)
    env.pop("NSM_TEST", None)
    if unit.test:
        env["NSM_TEST"] = "1"        # a dev pack shipped in a test package (#22): its steps build its dev-only rows too
    running, last = {}, {}      # the running process; each rerun step's last record (its hashes are reused)

    def run(i):
        """Run step i; returns None, or the InstallError of its failure."""
        step = steps[i]
        name = step_name(step)
        before = snapshot(b)
        args = command(ctx, step)
        log(f"{unit.id}: step {i + 1}/{len(steps)}: {name}")
        if meter:
            meter.step(unit.id, i + 1, "start")
        tail, reported, listed = [], [], []
        t0 = time.monotonic()
        try:
            proc = subprocess.Popen(args, cwd=ctx.product.root, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace")
        except OSError as e:
            code, tail = None, [f"could not start {args[0]}: {e.strerror or e}"]
        else:
            with proc:
                running["proc"] = proc
                if cancel is not None and cancel.is_set():
                    kill_tree(proc)
                for line in proc.stdout:
                    line = line.rstrip("\n")
                    mark = protocol.parse(line)
                    if mark is None:
                        tail = (tail + [line])[-TAIL:]
                        log(f"  {i + 1}| {line}")
                        continue
                    reported += [p for p in mark.get("read", []) if isinstance(p, str)]
                    listed += [p for p in mark.get("listed", []) if isinstance(p, str)]
                    if meter and ("items" in mark or "tick" in mark):
                        meter.items(unit.id, i + 1, mark)
            running.pop("proc", None)
            code = proc.returncode
        seconds = time.monotonic() - t0
        after = snapshot(b)
        wrote = {rel for rel, k in after.items() if before.get(rel) != k}
        outside = sorted(rel for rel in wrote if not may_write(ctx, step, rel))
        stopped = cancel is not None and cancel.is_set()
        failed = code != 0 or bool(outside) or stopped
        if meter:
            meter.step(unit.id, i + 1, "failed" if failed else "done", seconds)
        if failed:
            # its old files and what it wrote before failing: the next build deletes them
            recs[i]["writes"] = sorted(set(recs[i].get("writes", [])) | wrote)
            F.write_json(sp, stamp)
            if stopped:
                return InstallError(CANCELLED, f"building {unit.title} was cancelled at step {i + 1}/{len(steps)}; the "
                                               "steps that finished are kept, and the next build goes on from there",
                                    unit=unit.id, step=i + 1)
            if outside and code == 0:
                return InstallError(FAILED, f"building {unit.title}: step {i + 1}/{len(steps)} ({name}) wrote "
                                            f"{len(outside)} file(s) outside where it may write (e.g. {outside[0]}); "
                                            "fix its writes in the product file", unit=unit.id, step=i + 1,
                                    files=outside)
            return InstallError(FAILED, f"building {unit.title} failed at step {i + 1}/{len(steps)} ({name}), "
                                        + (f"exit {code}" if code is not None else "not started") + ":\n  "
                                        + "\n  ".join(tail), unit=unit.id, step=i + 1, output=tail)
        recs[i] = make_record(ctx, step, wrote, reported, listed, seconds, last.get(i))
        F.write_json(sp, stamp)
        return None

    stop = threading.Event()

    def watch():        # cancel: kill the running step and its children; run() then returns CANCELLED
        while not stop.wait(0.2):
            if cancel.is_set() and (proc := running.get("proc")) is not None:
                kill_tree(proc)
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()
    started, ran = time.monotonic(), []
    keep_awake(True)
    try:
        queue = list(todo)
        while queue:
            i = queue.pop(0)
            if cancel is not None and cancel.is_set():
                raise InstallError(CANCELLED, f"building {unit.title} was cancelled before step {i + 1}/{len(steps)}; "
                                              "the steps that finished are kept", unit=unit.id, step=i + 1)
            last[i] = recs[i]
            had = set(recs[i].get("writes", []))
            others = {w for k, r in enumerate(recs) if k != i for w in r.get("writes", [])}
            recs[i] = {"name": step_name(steps[i]), "run": steps[i]["run"], "done": False, "writes": sorted(had)}
            F.write_json(sp, stamp)
            clear_stash(stash)
            for rel in had - others:            # its own old files: out of the build, into its stash to take back
                to_stash(b, rel, stash)
            for rel in had & others:            # shared ones it may rewrite in place: off the game's copy first
                detach(b / rel)
            try:
                err = run(i)
            finally:
                clear_stash(stash)          # what it didn't take back
            ran.append(i)
            if err:
                raise err
            if not p["full"] and set(recs[i]["writes"]) != had:
                later = [k for k in range(i + 1, len(steps)) if k not in queue]
                if later:
                    log(f"{unit.id}: step {i + 1} now writes other files; rerunning the steps after it too")
                    queue = sorted(set(queue) | set(later))
                    if meter:
                        meter_steps(later)
    finally:
        stop.set()
        keep_awake(False)
    stamp.update(state="built", builtAt=F.now(), seconds=round(time.monotonic() - started),
                 ran=[i + 1 for i in ran])
    F.write_json(sp, stamp)
    return stamp


def record_times(product, build, units):
    """The measured file (build.measured) with these units' times, from their stamps (each step's last time), and
    their built sizes: run after a full build on a reference PC (`nsm-install build --full --record-times`)."""
    if not product.measured_file:
        raise InstallError(USAGE, "the product file has no build.measured file to record into")
    path = product.root / product.measured_file
    data = F.read_json(path) or {}
    for unit in units:
        stamp = read_stamp(build, unit.id) or {}
        seconds = {r["name"]: r.get("seconds") for r in stamp.get("steps", []) if r.get("done")}
        data[unit.id] = {**data.get(unit.id, {}), "seconds": seconds, "bytes": unit_bytes(build, unit)}
    F.write_json(path, data)
    return {"path": str(path), "units": [u.id for u in units]}
