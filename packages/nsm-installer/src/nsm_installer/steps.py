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
writes a file it writes (REmix DESIGN #70). A product file edited while the step ran is stamped as EDITED, so the next
build runs the step again on it (#72). A changed list of steps keeps the steps still in it, matched by their
command lines (REmix #437): a step no longer there has its files deleted, and a step that read those is stale. Only
the stale steps run, in order, each after its own old files are deleted (a file another step writes too is kept, and
taken off a hard link into the game first, REmix #194; a rerun that reads such a file and leaves it as it is, already
right, keeps it as one of its files, #62); when a rerun step's set of files changed, every later step
runs too (a step may look for a file without opening it); one that had already started, beside it or before it, runs
again once, after every earlier step still to finish (#58). A full build (never built, an older stamp, or asked for)
empties the unit's built folders first (everything under them is the unit's, REmix DESIGN #59) and runs every step.
A unit whose files are in the build with no stamp was built by hand and is used as it is.

A failed step stops the build (exit 1, its output's last lines in the message) and a cancel kills the running step
and its child processes (exit 7); either way the stamp says that step did not finish, the next build goes on from
there, and the engine never installs a unit whose last build didn't finish (REmix #192). Running them is building.py's.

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
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from nsm_installer import games
from nsm_installer import files as F
from nsm_installer.errors import FAILED, USAGE, InstallError
from nsm_installer.game import Lock
from nsm_installer.product import step_name

STAMP = 1               # the stamp format: an older or newer one means a full build
EDITED = "edited while the step ran"     # in place of a product file's hash (#72): no file's, so the step is stale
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
        return _chosen(product, Path(chosen))
    local = games.app_data(product)
    if game_root is None or not F.drive(game_root) or F.drive(game_root) == F.drive(local) or (local / "build").is_dir():
        return local
    return games.adopt(product, Path(F.drive(game_root) + "\\"))


def _chosen(product, folder):
    """The player's pick, renamed with the mod when it has a former name (move-data named it <dest>/<dataFolder>,
    #53) and remembered under the new one."""
    if folder.name.lower() not in {n.lower() for n in product.former_data_folders}:
        return folder
    now = games.adopt(product, folder.parent)
    if now != folder:
        games.save_settings(product, {**games.settings(product), "dataFolder": str(now)})
    return now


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


def stamped_files(build):
    """{unit id: the build files its last build's steps wrote}, of every unit with a stamp, also one the product no
    longer lists."""
    return {p.stem: {w for r in (F.read_json(p) or {}).get("steps", []) for w in r.get("writes", [])}
            for p in stamp_path(build, "x").parent.glob("*.json")}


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
    if old and old[1:] == key and old[0] != EDITED:
        return old
    return [F.sha256(Path(root) / rel), *key]


def foreign(ctx, rel, own):
    """Whether a build file is none of this unit's: not under its built roots and written by none of its steps (own),
    so another unit's build makes it, or a step outside this unit's build does (#50, REmix #2544)."""
    return not ctx.unit.owns_built(rel) and rel not in own


def listing(ctx, rel):
    """The names in a build folder, sorted; None when it isn't there."""
    try:
        return sorted(os.listdir(F.long(ctx.build / rel)))
    except OSError:
        return None


def make_record(ctx, step, wrote, reported, listed, seconds, old=None, own=(), began=None, made=()):
    """A stamp's entry for a step that finished. own: every build file the unit's steps write; a file it read or a
    folder it listed in the build that is none of the unit's (foreign) is kept with its size and time, or its names, so
    the step reruns when another unit's build changes it, makes it or takes it away (#50, REmix #2544).
    began: when the step started (time.time_ns): a product file changed since is stamped EDITED, as nothing says which
    of the two the step read (#72), unless a step of this build wrote it itself (made: paths in the product's folder)."""
    own = set(own) | set(wrote)
    reads = {"product": {}, "target": {}, "source": {}, "build": {}}
    build_reads, lists = set(), set()
    found = [split_read(p) for p in step.get("reads", [])]
    found = [(root, rel) for root, pat in found for rel in expand(ctx.roots[root], pat)]
    found += [c for p in reported if (c := ctx.classify(p))]
    old_reads = (old or {}).get("reads", {})
    build_reads.update(rel for root, rel in found if root == "build")
    files = [k for k in dict.fromkeys(found) if k[0] != "build" or foreign(ctx, k[1], own)]
    # on threads (#45): a step may read thousands of the product's files, and hashing lets go of Python's lock
    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        stamped = pool.map(lambda k: _stamp_file(ctx.roots[k[0]], k[1], k[0], old_reads.get(k[0], {}).get(k[1])), files)
        for (root, rel), e in zip(files, stamped):
            if e and root == "product" and began is not None and e[2] >= began and rel not in made:
                e = [EDITED, *e[1:]]
            if e or root == "build":        # another unit's file it looked for and didn't find: null, new when it comes
                reads[root][rel] = e
    for p in listed:
        if (c := ctx.classify(p)) and c[0] == "build":
            lists.add(c[1])
    build_reads -= set(wrote)       # a file it wrote is its own output, not another step's it depends on
    seen = {rel: listing(ctx, rel) for rel in sorted(lists) if foreign(ctx, rel + "/", own)}
    rec = {"name": step_name(step), "run": step["run"], "done": True, "seconds": round(seconds, 1),
           "reads": {k: dict(sorted(v.items())) for k, v in reads.items() if v}, "buildReads": sorted(build_reads),
           "buildLists": sorted(lists), "writes": sorted(wrote)}
    if seen:
        rec["buildListings"] = seen
    return rec


def drop_own(ctx, recs):
    """Take out of a finished build's records, as another unit's, what this unit's own steps made: on a first build a
    step may look for a file, or list a folder, that a later step of its unit makes, and nothing said yet whose it is.
    Kept, it called the step stale on the next look. A folder is the unit's when all in it is."""
    own = {w for r in recs for w in r.get("writes", [])}
    held = own | folders(own)
    for r in recs:
        for key, mine in (("reads", lambda rel: rel in held),
                          ("listings", lambda rel: all(f"{rel}/{n}" in held for n in listing(ctx, rel) or ["?"]))):
            at = r.get("reads", {}) if key == "reads" else r
            name = "build" if key == "reads" else "buildListings"
            if name in at:
                at[name] = {rel: was for rel, was in at[name].items() if not mine(rel)}
                if not at[name]:
                    del at[name]


def changed_reads(ctx, step, rec):
    """Why a finished step's inputs changed ("x changed", "y is gone", "z is new"), or None."""
    moved = []
    for root, files in rec.get("reads", {}).items():
        for rel, was in files.items():
            now = _stamp_file(ctx.roots[root], rel, root, was) if ctx.roots.get(root) else None
            if was is None:
                if now is not None:
                    moved.append(f"{rel} is new")
            elif now is None:
                moved.append(f"{rel} is gone")
            elif now[:1] != was[:1] if root == "product" else now != was:
                moved.append(f"{rel} changed")
    for pattern in step.get("reads", []):
        root, pat = split_read(pattern)
        if root != "build":
            moved += [f"{rel} is new" for rel in expand(ctx.roots[root], pat) if rel not in rec.get("reads", {}).get(root, {})]
    for rel, names in rec.get("buildListings", {}).items():
        if listing(ctx, rel) != names:
            moved.append(f"{rel}/ changed (another unit's build)")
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


# ------------------------------------------------------------------ which steps may run side by side (#13)

def overlap(a, b):
    """Whether two steps' `writes` patterns may name the same file (when it can't tell: they may)."""
    return _overlap(tuple(a), tuple(b))


@lru_cache(maxsize=4096)
def _overlap(a, b):
    if any(map(F.any_of(b), (p for p in a if not F.wild(p)))) or any(map(F.any_of(a), (q for q in b if not F.wild(q)))):
        return True
    tops = [[F.literal_prefix(p).lower() for p in side if F.wild(p)] for side in (a, b)]
    return any(not x or not y or x == y or x.startswith(y + "/") or y.startswith(x + "/")
               for x in tops[0] for y in tops[1])


def depends(later, earlier):
    """Whether a step must wait for an earlier one, by their last records: it reads, lists or writes what that one
    writes, or that one reads or lists what it writes (REmix #193)."""
    def uses(r, w):
        return bool(set(r.get("buildReads", [])) & w or set(r.get("buildLists", [])) & folders(w))
    wl, we = set(later.get("writes", [])), set(earlier.get("writes", []))
    return uses(later, we) or uses(earlier, wl) or bool(wl & we)


def known_records(ctx, stamp):
    """{step index: its last finished record} from a stamp (the records matched to the steps by command line)."""
    stamp = stamp or {}
    if stamp.get("format") != STAMP:
        return {}
    recs, _ = remap(stamp.get("steps", []), ctx.unit.steps)
    return {i: r for i, r in enumerate(recs) if r.get("done")}


def waits(steps, known, measured=None, seen=None):
    """The earlier steps each step waits for (indices): by both steps' last records (known), else by the reference
    build's measured waits ({step name: [earlier step names]}, build.measured; a step they don't name, added since, is
    waited for, #60), else every earlier step. seen: a dict
    the build keeps between calls, so two records are compared once (#45)."""
    measured = measured or {}
    names = [step_name(s) for s in steps]
    def waits_for(i, k):
        if i in known and k in known:
            if seen is None:
                return depends(known[i], known[k])
            key = id(known[i]), id(known[k])
            if key not in seen:
                seen[key] = known[i], known[k], depends(known[i], known[k])     # the records held: their ids stay theirs
            return seen[key][2]
        if names[i] in measured and names[k] in measured:   # a step added since the reference build: waited for (#60)
            return names[k] in measured[names[i]]
        return True
    return [{k for k in range(i) if waits_for(i, k)} for i in range(len(steps))]


def jobs(ctx):
    """How many of a unit's steps may run at once: the product's build.jobs, at most this PC's processors."""
    return max(1, min(ctx.product.build_jobs, os.cpu_count() or 1))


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
    repick = stamp.get("parts") != ctx.unit.chosen      # the parts picked changed (#50): every shared step again
    for i, (step, rec) in enumerate(zip(steps, recs)):
        if rec.get("new"):
            stale[i] = "new in the unit's steps" + (" (a part picked)" if step.get("parts") else "")
        elif repick and not step.get("parts"):
            stale[i] = "the parts picked changed"
        elif not rec.get("done"):
            stale[i] = rec.get("left") or "did not finish"
        elif gone & set(rec.get("buildReads", [])):
            stale[i] = "reads files of a step no longer listed"
        elif why := changed_reads(ctx, step, rec):
            stale[i] = why
        elif missing_writes(ctx.build, rec):
            stale[i] = "some of its files are missing from the build"
    return {"full": None, "stale": spread(stale, recs), "recs": recs, "dropped": dropped}


def chosen(ctx, stale, names, known=None, needed=None):
    """The steps a build of only some steps runs (#65, DESIGN #24): those named that are stale, and every stale earlier
    step one of them waits for (by the steps' last records, else the reference build's waits, else every earlier one),
    sorted indices. names: step names (product.step_name); an unknown one is a usage error. needed: the stale steps
    an earlier one may be added from (inputs as built: only those whose files aren't there); None: every stale one."""
    steps = ctx.unit.steps
    index = {step_name(s): i for i, s in enumerate(steps)}
    if unknown := [n for n in names if n not in index]:
        raise InstallError(USAGE, f"{ctx.unit.id} has no step named {', '.join(map(repr, unknown))} (its steps: "
                                  f"{', '.join(index)})", unit=ctx.unit.id)
    w = waits(steps, known if known is not None else {}, ctx.product.measured(ctx.unit.id).get("waits"))
    need = {index[n] for n in names} & set(stale)
    grew = True
    while grew:
        more = {k for i in need for k in w[i] if k in stale and (needed is None or k in needed)} - need
        need |= more
        grew = bool(more)
    return sorted(need)


def absent(ctx, recs):
    """The steps whose files aren't all in the build: not done, new, or a file missing (a build of chosen steps with
    inputs as built adds only these earlier steps, #65)."""
    return {i for i, r in enumerate(recs)
            if not r.get("done") or missing_writes(ctx.build, r)}


def missing_writes(build, rec):
    """A step record's written files that aren't in the build, looked up in the extended form (files.long): with
    Windows' long paths off a deep build file (260 characters or more) isn't found by its plain path, and its step
    was called stale on every build (REmix #2779: RE9's and SH2R's stage library steps)."""
    return [w for w in rec.get("writes", []) if not F.long(Path(build) / w).is_file()]


def left_behind(recs, ran, todo):
    """Steps a build of chosen steps didn't run that read, list or write what one it ran writes (spread): {index: why}.
    Their records say they didn't finish, so the next build runs them and the unit isn't installed as it is."""
    return {k: why for k, why in spread({i: "" for i in ran}, recs).items() if k not in ran and k not in todo}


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


def meter_part(ctx, st=None, only=None, as_built=False):
    """A unit's build part of the meter's plan: the steps a build would run, with their expected times. only: the
    step names of a build of chosen steps (#65); as_built: their inputs as built (build's as_built)."""
    stamp = read_stamp(ctx.build, ctx.unit.id) or {}
    expect = expected(ctx, stamp)
    todo = (st or {}).get("stale") or range(1, len(ctx.unit.steps) + 1)
    known = known_records(ctx, stamp)
    if only is not None and (st or {}).get("stale"):
        needed = None
        if as_built and stamp.get("format") == STAMP and "steps" in stamp:
            recs, _ = remap(stamp["steps"], ctx.unit.steps)
            needed = absent(ctx, recs)
        todo = [i + 1 for i in chosen(ctx, [n - 1 for n in todo], only, known, needed)]
    w = waits(ctx.unit.steps, known, ctx.product.measured(ctx.unit.id).get("waits"))
    return {"kind": "build", "unit": ctx.unit.id, "title": ctx.unit.title, "jobs": jobs(ctx),
            "together": ctx.product.build_together and only is None,
            "total": len(ctx.unit.steps),
            "steps": [{"n": n, "what": step_name(ctx.unit.steps[n - 1]), "expect": expect[n - 1],
                       "after": sorted(k + 1 for k in w[n - 1])} for n in todo]}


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
    for d in (stash.parent, stash.parent.parent):      # stash/<unit>/, stash/: when no other step's is there
        try:
            d.rmdir()
        except OSError:
            break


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
        return F.any_of(tuple(step["writes"]))(rel)
    return ctx.unit.owns_built(rel)


def snapshot(build):
    """{path in the build: [size, mtime_ns]} of every file in it: what a step wrote is what changed (the whole build,
    so a write where the step may not write is seen too)."""
    return F.walk_keys(build)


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


def build(ctx, log=lambda s: None, full=False, meter=None, cancel=None, only=None, as_built=False):
    """Build the unit into the build folder: only its stale steps unless it is stale as a whole or full=True; returns
    the stamp. only: step names, a build of chosen steps (#65, DESIGN #24): of the stale steps, those and the stale
    earlier ones they wait for; a later step that uses what one of them rewrote is left not done (the stamp's "left"),
    run by the next build. as_built (with only): the chosen steps take their inputs as built: an earlier stale step is
    added only when its files aren't there (absent); one stale because its own inputs changed stays as it is, and the
    next plan finds the chosen steps stale again through it (spread), so nothing is called current that isn't. A unit
    stale as a whole (not built yet) builds the chosen steps and every step they wait for (by the reference build's
    measured waits), the rest left not done; full=True builds every step. Raises InstallError(FAILED) naming the step that failed, or InstallError(CANCELLED) once cancel (a
    threading.Event) is set; the stamp then says that step did not finish. meter: a Meter whose plan has this unit's
    build part."""
    from nsm_installer import building      # it uses this module
    return building.build_units([ctx], log, full, meter, cancel, {ctx.unit.id: only} if only is not None else None,
                                as_built)[ctx.unit.id]


def across(product, build, unit):
    """What each step of a built unit waits for in the units before it (#82, DESIGN #26), by their stamps: {"units":
    [the units compared: those wholly built], "waits": {step name: {unit id: [step names]}}}."""
    from nsm_installer.building import Uses
    uses, out = Uses(), {"units": [], "waits": {}}
    recs = (read_stamp(build, unit.id) or {}).get("steps", [])
    for other in product.units():
        if other.id == unit.id:
            break
        theirs = (read_stamp(build, other.id) or {}).get("steps", [])
        if not other.steps or not theirs or not all(r.get("done") for r in theirs):
            continue
        out["units"].append(other.id)
        for r in recs:
            if used := sorted(t["name"] for t in theirs if uses.depends(r, t)):
                out["waits"].setdefault(r["name"], {})[other.id] = used
    return out


def record_times(product, build, units):
    """The measured file (build.measured) with these units' times, from their stamps (each step's last time), their
    steps' waits and their built sizes: run after a full build on a reference PC (`nsm-install build --full --record-times`)."""
    if not product.measured_file:
        raise InstallError(USAGE, "the product file has no build.measured file to record into")
    path = product.root / product.measured_file
    data = F.read_json(path) or {}
    for unit in units:
        stamp = read_stamp(build, unit.id) or {}
        seconds = {r["name"]: r.get("seconds") for r in stamp.get("steps", []) if r.get("done")}
        recs = stamp.get("steps", [])
        sizes = {r["name"]: sum(st.st_size for w in r.get("writes", []) if (st := F.file_stat(Path(build) / w)))
                 for r in recs if r.get("done")}
        data[unit.id] = {**data.get(unit.id, {}), "seconds": seconds, "bytes": unit_bytes(build, unit),
                         "stepBytes": sizes}
        if recs and all(r.get("done") for r in recs):       # what each step waits for, for a first build (#13)
            data[unit.id]["waits"] = {r["name"]: sorted({recs[k]["name"] for k in range(i) if depends(r, recs[k])})
                                      for i, r in enumerate(recs)}
            data[unit.id]["across"] = across(product, build, unit)
    F.write_json(path, data)
    return {"path": str(path), "units": [u.id for u in units]}


def part_sizes(product, unit):
    """{part id: {"bytes", "seconds"}} of a unit's parts, from build.measured (#50): the steps of each part (a step for
    several parts counted in each), plus "": the shared steps every pick runs. None for a figure not measured."""
    m = product.measured(unit.id)
    secs, sizes = m.get("seconds") or {}, m.get("stepBytes") or {}
    out = {}
    for pid in [""] + unit.part_ids():
        mine = [step_name(st) for st in unit.steps if (pid in (st.get("parts") or [])) or (not pid and not st.get("parts"))]
        b = [sizes.get(n) for n in mine]
        t = [secs.get(n) for n in mine]
        out[pid] = {"bytes": None if not mine or None in b else sum(b), "seconds": None if not mine or None in t else
                    round(sum(t), 1)}
    return out
