"""The builds themselves (DESIGN #15, #26): a unit's steps run into the build folder (UnitBuild), one unit alone or
several side by side (build_units). What a build has to do, and the records it leaves, are steps.py's."""
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from nsm_installer import __version__, protocol
from nsm_installer import files as F
from nsm_installer import steps as S
from nsm_installer.errors import CANCELLED, FAILED, MISSING, USAGE, InstallError
from nsm_installer.product import step_name


class Uses:
    """Whether two steps' last records say one must wait for the other (steps.depends), each pair compared once and
    each record's paths gathered once: units built together compare every step with every other unit's."""

    def __init__(self):
        self.sets, self.pairs = {}, {}

    def _of(self, rec):
        if id(rec) not in self.sets:
            writes = set(rec.get("writes", []))
            self.sets[id(rec)] = (rec, set(rec.get("buildReads", [])), set(rec.get("buildLists", [])), writes,
                                  S.folders(writes))      # the record held: its id stays its
        return self.sets[id(rec)]

    def depends(self, a, b):
        key = id(a), id(b)
        if key not in self.pairs:
            _, reads_a, lists_a, writes_a, folders_a = self._of(a)
            _, reads_b, lists_b, writes_b, folders_b = self._of(b)
            self.pairs[key] = not (reads_a.isdisjoint(writes_b) and lists_a.isdisjoint(folders_b)
                                   and reads_b.isdisjoint(writes_a) and lists_b.isdisjoint(folders_a)
                                   and writes_a.isdisjoint(writes_b))
        return self.pairs[key]


class UnitBuild:
    """One unit's build: what it still has to run and has run, and how one of its steps runs. The scheduler
    (_Schedule) decides when. A step runs in a thread of its own; `lock` guards the stamp, the records, the running
    processes and which steps ran beside which."""

    def __init__(self, ctx, log, meter, cancel, finished, prefix=""):
        self.ctx, self.log, self.meter, self.cancel, self.finished = ctx, log, meter, cancel, finished
        self.unit, self.steps, self.b = ctx.unit, ctx.unit.steps, ctx.build
        self.id, self.prefix = ctx.unit.id, prefix
        if not self.steps:
            raise InstallError(USAGE, f"{self.unit.title} ({self.id}) has no build steps")
        if missing := ctx.missing():
            raise InstallError(MISSING, f"building {self.unit.title} needs {', '.join(missing)} game, which wasn't found. "
                                        "Nothing was built.", unit=self.id)
        self.names = [step_name(s) for s in self.steps]
        self.lock = threading.RLock()
        self.stamp_path = S.stamp_path(self.b, self.id)
        self.last_stamp = S.read_stamp(self.b, self.id)
        self.known = S.known_records(ctx, self.last_stamp)      # each step's last finished record: what it waits for
        self.measured = ctx.product.measured(self.id)
        self.expect = S.expected(ctx, self.last_stamp)
        self.seen = {}
        self.stash = self.b.parent / "stash" / self.id  # a rerun step's old files, for it to take back (#23): in <n>/
        self.prepared = self.done = False
        self.stamp = None
        self.made = set()       # the product's files the steps wrote themselves (a cache, a generated file): no edits (#72)
        self.procs, self.last, self.beside = {}, {}, {}     # the running processes; each rerun step's last record (its
        #                                     hashes are reused); the (build, step)s each step ran beside in its last run
        self.pending, self.active, self.had, self.ran = set(), set(), {}, []
        self.alone, self.retried = set(), set()
        self.left = {}          # {step: the files it shares with others, left in place when it started} (#62)
        self.after = set()      # steps queued again for an earlier step's changed files: they wait for every earlier one (#58)
        self.skipped = {}       # a build of chosen steps (#65): later steps it would have run again, left for the next build
        self.allowed = None

    # -- what there is to do
    def waits(self):
        with self.lock:
            return S.waits(self.steps, self.known, self.measured.get("waits"), self.seen)

    def open(self):
        """The steps still to finish; every one while it isn't known yet."""
        return self.pending | self.active if self.prepared else set(range(len(self.steps)))

    def prepare(self, full=False, only=None, as_built=False):
        """Decide the steps to run, take away the files that go, and write the stamp that says a build is running."""
        ctx, steps, b, unit = self.ctx, self.steps, self.b, self.unit
        old = self.last_stamp if S.is_built(b, unit) else None
        p = {"full": "a full build was asked for", "stale": {}} if full else S.plan(ctx, old)
        S.writable(b)
        if p["full"]:
            for rel in {w for r in (self.last_stamp or {}).get("steps", []) for w in r.get("writes", [])}:
                S.remove(b, rel)
            for part in unit.built_parts(b):        # a fresh copy: nothing left over from an older build
                if part.is_dir():
                    shutil.rmtree(F.long(part))
                elif part.exists():
                    part.unlink()
            recs = [{"name": step_name(s), "run": s["run"], "done": False} for s in steps]
            todo = list(range(len(steps)))
            if only is not None and not full:       # nothing built to keep: the chosen steps and every step they wait for
                todo = S.chosen(ctx, todo, only, {})
                self.log(f"{self.id}: building {len(todo)} of {len(steps)} steps, those chosen and the ones they need "
                         f"({p['full']}; the rest are left for the next build)")
            else:
                self.log(f"{self.id}: building all {len(steps)} steps ({p['full']})")
        else:
            recs = p["recs"]
            kept = {w for r in recs for w in r.get("writes", [])}
            for r in p["dropped"]:                  # a step no longer listed: its files go
                for rel in set(r.get("writes", [])) - kept:
                    S.remove(b, rel)
            todo = sorted(p["stale"])
            if only is not None:
                todo = S.chosen(ctx, todo, only, self.known, S.absent(ctx, recs) if as_built else None)
                self.log(f"{self.id}: rebuilding {len(todo)} of {len(steps)} steps, those chosen and the stale ones they "
                         f"need ({'; '.join(f'step {i + 1} ({self.names[i]}): {p['stale'][i]}' for i in todo) or 'none stale'})")
            else:
                self.log(f"{self.id}: rebuilding {len(todo)} of {len(steps)} steps ({S.say_plan(p, steps)})")
        for r in recs:
            r.pop("new", None)
        self.recs, self.full = recs, bool(p["full"])
        self.expect = S.expected(ctx, old)
        self.pending = set(todo)
        self.allowed = set(todo) if only is not None and not full else None
        self.meter_steps(todo)
        self.stamp = {"format": S.STAMP, "writtenBy": f"nsm-installer {__version__}", "product": ctx.product.id,
                      "productVersion": ctx.product.version, "unit": self.id, "state": "building",
                      "roots": {k: str(v) for k, v in ctx.roots.items() if v is not None}, "steps": recs,
                      "parts": unit.chosen}
        self.save()
        self.env = self._env()
        self.began = time.monotonic()
        self.prepared = True

    def _env(self):
        ctx, b = self.ctx, self.b
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "NSM_PROGRESS": "1", "NSM_BUILD": str(b),
               "NSM_UNIT": self.id, "NSM_CACHE": str(b.parent / "cache"),   # a step's own cache, kept between builds
               "NSM_PRODUCT_ROOT": str(ctx.roots["product"]),       # the tracer keeps what it reads there (issue #19)
               **{f"NSM_{k.upper()}": str(v) for k, v in ctx.roots.items() if v is not None and k in ("target", "source")}}
        env.pop("NSM_TEST", None)
        env.pop("NSM_PARTS", None)
        if self.unit.chosen is not None:         # some parts picked (#50): the shared steps leave the others out
            env["NSM_PARTS"] = ",".join(self.unit.chosen)
        if self.unit.test:
            env["NSM_TEST"] = "1"    # a dev pack shipped in a test package (#22): its steps build its dev-only rows too
        return env

    def meter_steps(self, idx):
        if self.meter:
            w = self.waits()
            self.meter.set_steps(self.id, [{"n": k + 1, "what": self.names[k], "expect": self.expect[k],
                                            "after": sorted(a + 1 for a in w[k])} for k in sorted(idx)],
                                 total=len(self.steps), jobs=S.jobs(self.ctx))

    def save(self):
        with self.lock:
            F.write_json(self.stamp_path, self.stamp)

    # -- one step
    def start(self, i, running):
        """Start step i in a thread; running: the (build, step)s that run now, in any unit."""
        me = (self, i)
        with self.lock:
            self.beside[i] = set(running)
        for other, k in running:        # before anything of this step's changes
            with other.lock:
                other.beside[k].add(me)
        with self.lock:
            if self.recs[i].get("done") or i not in self.last:
                self.last[i] = self.recs[i]
            had = self.had[i] = set(self.recs[i].get("writes", []))
            others = {w for k, r in enumerate(self.recs) if k != i for w in r.get("writes", [])}
            self.recs[i] = {"name": self.names[i], "run": self.steps[i]["run"], "done": False, "writes": sorted(had)}
            self.save()
        own = self.stash / str(i + 1)
        S.clear_stash(own)
        for rel in had - others:        # its own old files: out of the build, into its stash to take back
            S.to_stash(self.b, rel, own)
        self.left[i] = had & others
        for rel in had & others:        # shared ones it may rewrite in place: off the game's copy first
            S.detach(self.b / rel)
        self.pending.discard(i)
        self.active.add(i)
        env = {**self.env, "NSM_STASH": str(own)}
        if "NSM_PARTS" in env:          # a pick (#50): the step's own parts, empty for a shared step
            env["NSM_STEP_PARTS"] = ",".join(self.steps[i].get("parts") or [])

        def work():
            err = None
            try:
                err = self._run(i, env)
            except BaseException as e:      # the runner's own failure: raised in the build's thread
                err = e
            finally:
                S.clear_stash(own)          # what it didn't take back
                self.finished.put((self, i, err))
        threading.Thread(target=work, daemon=True).start()

    def _run(self, i, env):
        """Run step i; returns None, or the InstallError of its failure."""
        ctx, unit, step, name, b = self.ctx, self.unit, self.steps[i], self.names[i], self.b
        count = len(self.steps)
        before = S.snapshot(b)
        args = S.command(ctx, step)
        self.log(f"{self.id}: step {i + 1}/{count}: {name}")
        if self.meter:
            self.meter.step(self.id, i + 1, "start")
        tail, reported, listed, own_writes = [], [], [], []
        t0, began = time.monotonic(), time.time_ns()
        try:
            proc = subprocess.Popen(args, cwd=ctx.product.root, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace")
        except OSError as e:
            code, tail = None, [f"could not start {args[0]}: {e.strerror or e}"]
        else:
            with proc:
                with self.lock:
                    self.procs[i] = proc
                if self.cancelled():
                    S.kill_tree(proc)
                for line in proc.stdout:
                    line = line.rstrip("\n")
                    mark = protocol.parse(line)
                    if mark is None:
                        tail = (tail + [line])[-S.TAIL:]
                        self.log(f"  {self.prefix}{i + 1}| {line}")
                        continue
                    reported += [p for p in mark.get("read", []) if isinstance(p, str)]
                    listed += [p for p in mark.get("listed", []) if isinstance(p, str)]
                    own_writes += [p for p in mark.get("wrote", []) if isinstance(p, str)]
                    if self.meter and ("items" in mark or "tick" in mark):
                        self.meter.items(self.id, i + 1, mark)
            with self.lock:
                self.procs.pop(i, None)
            code = proc.returncode
        seconds = time.monotonic() - t0
        after = S.snapshot(b)
        changed = {rel for rel, k in after.items() if before.get(rel) != k}
        with self.lock:
            near = set(self.beside.get(i, ()))
        # beside other steps, a changed file is this step's when its writes name it, another's when that one's do
        # (they don't overlap: _Schedule.fits); with none, everything that changed is its own
        wrote = {rel for rel in changed if not near or S.may_write(ctx, step, rel)}
        # a file it shares with another step stayed in place for this run; one it read and left as it was (it found
        # it already right: an edit it makes in place) is still its file. Without it the record lost the step's part in
        # it, and so where it may write and what waits for it (#62, REmix #2713: the sound step's prefabs)
        read = {c[1] for p in reported if (c := ctx.classify(p)) and c[0] == "build"}
        wrote |= {rel for rel in self.left.get(i, ()) & read
                  if rel in after and rel not in changed and (not near or S.may_write(ctx, step, rel))}
        def anyones(rel):
            return S.may_write(ctx, step, rel) or any(S.may_write(u.ctx, u.steps[k], rel) for u, k in near)
        # x.pak.part beside x.pak: a step beside this one is still writing it
        outside = sorted(rel for rel in changed if not anyones(rel) and not (near and anyones(rel.rpartition(".")[0]))
                         and F.long(b / rel).exists())      # gone again: a file some step made only to use it
        stopped = self.cancelled()
        failed = code != 0 or bool(outside) or stopped
        if self.meter:
            self.meter.step(self.id, i + 1, "failed" if failed else "done", seconds)
        if failed:
            # its old files and what it wrote before failing: the next build deletes them
            with self.lock:
                self.recs[i]["writes"] = sorted(set(self.recs[i].get("writes", [])) | wrote)
                self.save()
            if stopped:
                return InstallError(CANCELLED, f"building {unit.title} was cancelled at step {i + 1}/{count}; the "
                                               "steps that finished are kept, and the next build goes on from there",
                                    unit=self.id, step=i + 1)
            if outside and code == 0:
                return InstallError(FAILED, f"building {unit.title}: step {i + 1}/{count} ({name}) wrote "
                                            f"{len(outside)} file(s) outside where it may write (e.g. {outside[0]}); "
                                            "fix its writes in the product file", unit=self.id, step=i + 1,
                                    files=outside)
            return InstallError(FAILED, f"building {unit.title} failed at step {i + 1}/{count} ({name}), "
                                        + (f"exit {code}" if code is not None else "not started") + ":\n  "
                                        + "\n  ".join(tail), unit=self.id, step=i + 1, output=tail)
        with self.lock:
            own = {w for r in self.recs for w in r.get("writes", [])}
            self.made.update(c[1] for p in own_writes if (c := ctx.classify(p)) and c[0] == "product")
            ours = set(self.made)
        rec = S.make_record(ctx, step, wrote, reported, listed, seconds, self.last.get(i), own, began, ours)
        with self.lock:
            self.recs[i] = rec
            self.save()
        return None

    def cancelled(self):
        return self.cancel is not None and self.cancel.is_set()

    def kill(self):
        with self.lock:
            live = list(self.procs.values())
        for proc in live:
            S.kill_tree(proc)

    # -- after a step
    def rerun(self, idx, why):
        if self.allowed is not None:
            self.skipped.update({k: why for k in idx if k not in self.allowed})
            idx = [k for k in idx if k in self.allowed]
        idx = sorted(set(idx) - self.pending)
        if idx:
            self.log(f"{self.id}: {why}")
            self.pending.update(idx)
            self.meter_steps(idx)

    def ended(self, i, err):
        """Step i ended: queue what must run again. Returns the error that stops the build, or None."""
        self.active.discard(i)
        self.ran.append(i)
        near = self.beside[i]
        if err is not None:
            if not isinstance(err, InstallError):
                raise err
            if err.code != FAILED or not near or i in self.retried or self.cancelled():
                return err
            self.retried.add(i)
            self.alone.add(i)
            who = ", ".join(str(k + 1) if u is self else f"{u.id} {k + 1}"
                            for u, k in sorted(near, key=lambda x: (x[0] is not self, x[0].id, x[1])))
            why = str(err).splitlines()
            self.rerun([i], f"step {i + 1} failed beside step(s) {who}; running it again on its own ("
                            + (why[-1].strip() if len(why) > 1 else why[0] if why else "no reason given") + ")")
            return None
        with self.lock:
            self.known[i] = self.recs[i]
        if not self.full and set(self.recs[i]["writes"]) != self.had[i]:
            later = range(i + 1, len(self.steps))
            # one that already started runs again once, after every earlier step still to finish: each of
            # those may change its files too, and would otherwise send it round again (#58, REmix #2599)
            self.after.update(k for k in later if k in self.active or k in self.ran)
            self.rerun(list(later), f"step {i + 1} now writes other files; rerunning the steps after it too")
        for k in sorted(k for u, k in near if u is self):   # one that turned out to use the files of one it ran beside
            if k in self.known and k not in self.active and self.recs[k].get("done"):
                a, z = min(i, k), max(i, k)
                if S.depends(self.known[z], self.known[a]):
                    self.rerun([z], f"step {z + 1} uses files of step {a + 1}, which it ran beside; running it again")
        beside = {k for u, k in near if u is self}
        for k in sorted(set(self.ran) - beside - self.active):     # one that had ended before this earlier step started
            if k > i and self.recs[k].get("done") and S.depends(self.known[k], self.known[i]):
                self.rerun([k], f"step {k + 1} uses files of step {i + 1}, which ran after it; running it again")
        return None

    def finish(self):
        """The stamp of a build whose steps all ended."""
        recs, ran = self.recs, set(self.ran)
        S.drop_own(self.ctx, recs)
        if self.allowed is not None:
            left = {**{k: "uses files a chosen step's run changed" for k in S.left_behind(recs, ran, self.allowed)},
                    **{k: why for k, why in self.skipped.items() if k not in ran}}
            if self.full:       # a first build of chosen steps: every other step is still to build
                left.update({k: "not built yet" for k in range(len(self.steps)) if k not in ran and k not in left})
            for k in sorted(left):
                recs[k] = {**recs[k], "done": False, "left": f"left by a build of chosen steps: {left[k]}"}
            if left:
                self.log(f"{self.id}: left for the next build: "
                         + ", ".join(f"step {k + 1} ({self.names[k]})" for k in sorted(left)))
            self.stamp["left"] = [k + 1 for k in sorted(left)]
        self.stamp.update(state="built", builtAt=F.now(), seconds=round(time.monotonic() - self.began),
                          ran=[i + 1 for i in self.ran])
        self.save()
        self.done = True
        if self.meter:
            self.meter.part("build", self.id, "done")


class _Schedule:
    """Which step starts when, over units in the order they would be built one after another (#82, DESIGN #26). A step
    waits for the earlier steps of its unit it uses the files of, and for such steps of the units before it."""

    def __init__(self, units, n_jobs, finished):
        self.units, self.n_jobs, self.finished = units, n_jobs, finished
        self.uses = Uses()
        self.order = {u: n for n, u in enumerate(units)}
        self.across = {}        # {(unit, step): [(earlier unit, step)] it waits for}, of the records known now
        self.within = {}        # {unit: its steps' waits}

    def running(self):
        return {(u, k) for u in self.units for k in u.active}

    def waits_across(self, later, i, earlier, k):
        """Whether a step waits for one of a unit before it: by both records, else the reference build's measured
        waits (build.measured "across"), else yes."""
        if i in later.known and k in earlier.known:
            return self.uses.depends(later.known[i], earlier.known[k])
        a, z = later.names[i], earlier.names[k]
        if a in (later.measured.get("waits") or {}) and z in (earlier.measured.get("waits") or {}):
            for one, x, other, y in ((later, a, earlier, z), (earlier, z, later, a)):
                measured = one.measured.get("across") or {}
                if other.id in measured.get("units", ()):
                    return y in measured.get("waits", {}).get(x, {}).get(other.id, ())
        return True

    def blocked(self, u, i):
        if u not in self.within:
            self.within[u] = u.waits()
        still = u.pending | u.active
        if self.within[u][i] & still or (i in u.alone or i in u.after) and any(k < i for k in still):
            return True
        if (u, i) not in self.across:
            self.across[u, i] = [(v, k) for v in self.units[:self.order[u]] for k in range(len(v.steps))
                                 if self.waits_across(u, i, v, k)]
        return any(not v.done and k in v.open() for v, k in self.across[u, i])

    def changed(self):
        """A step's record changed: what waits for what is worked out again (#45: only then)."""
        self.across, self.within = {}, {}

    def by_itself(self, u, i):
        return i in u.alone or not u.steps[i].get("writes")

    def fits(self, u, i, running):
        """Whether a step may start beside the running ones: each names its writes and they can't overlap, so every
        file that changes is known to be one step's."""
        if not running:
            return True
        if self.by_itself(u, i) or any(self.by_itself(v, k) for v, k in running):
            return False
        return not any(S.overlap(u.steps[i]["writes"], v.steps[k]["writes"]) for v, k in running)

    def longest(self):
        """{(unit, step): the expected seconds of the longest chain of waiting steps it starts}."""
        chain = {}
        todo = [(u, i) for u in self.units if u.prepared for i in sorted(u.pending)]
        for u, i in reversed(todo):
            self.blocked(u, i)      # its waits are worked out
            mine = chain[u, i] = chain.get((u, i), 0.0) + u.expect[i]
            for earlier in [(u, k) for k in self.within[u][i]] + self.across.get((u, i), []):
                chain[earlier] = max(chain.get(earlier, 0.0), mine)
        return chain

    def start_ready(self):
        """Start what may start now: with several at once, the step that starts the longest chain first (#78)."""
        running = self.running()
        if len(running) >= self.n_jobs:
            return
        ready = [(u, i) for u in self.units if u.prepared and not u.done for i in sorted(u.pending)
                 if i not in u.active and not self.blocked(u, i)]
        if self.n_jobs > 1 and len(ready) > 1:
            chain = self.longest()
            ready.sort(key=lambda x: -chain.get(x, 0.0))
        for u, i in ready:
            if len(running) >= self.n_jobs:
                break
            if self.fits(u, i, running):
                u.start(i, running)
                running.add((u, i))
            elif self.by_itself(u, i):      # it needs the build to itself: nothing else starts before it
                break


def _late(u, before):
    """Whether what a unit has to run is known only once the units before it are built: its last records read or list
    their files."""
    files = {p for r in u.known.values() for p in r.get("buildReads", [])}
    lists = {p for r in u.known.values() for p in r.get("buildLists", [])}
    for v in before:
        writes = {w for r in (v.last_stamp or {}).get("steps", []) for w in r.get("writes", [])}
        roots = {x["built"].rstrip("/") for x in v.unit.specs if "built" in x}     # it may not have been built yet
        if not files.isdisjoint(writes) or not lists.isdisjoint(S.folders(writes) | roots | S.folders(roots)) \
                or any(v.unit.owns_built(p) for p in files):
            return True
    return False


def _misread(u, before):
    """{step: why} of a built unit's steps that used a file of a unit before it as it was before that one's build
    changed it: records that didn't know the two belong together let them run in the wrong order."""
    ours = {w for v in before for i in v.ran for w in v.recs[i].get("writes", [])}
    held = S.folders(ours)
    again = {}
    for i in set(u.ran):
        rec = u.recs[i]
        for rel, was in rec.get("reads", {}).get("build", {}).items():
            if rel in ours and S._stamp_file(u.b, rel, "build", None) != was:
                again[i] = f"{rel} changed after it read it"
        for rel, names in rec.get("buildListings", {}).items():
            if rel in held and S.listing(u.ctx, rel) != names:
                again[i] = f"{rel}/ changed after it listed it"
    return again


def _beside_foreign(units, uses, u, i, again):
    """Steps of different units that ran side by side and turn out to use each other's files: the later unit's runs
    again once every unit is built."""
    for v, k in u.beside[i]:
        if v is u or k in v.active or not v.recs[k].get("done") or not u.recs[i].get("done"):
            continue
        if uses.depends(u.recs[i], v.recs[k]):
            (z, m), (a, n) = sorted(((u, i), (v, k)), key=lambda x: -units.index(x[0]))
            again.setdefault(z, {})[m] = f"uses files of {a.id}'s step {n + 1}, which it ran beside"


def build_units(ctxs, log=lambda s: None, full=False, meter=None, cancel=None, only=None, as_built=False):
    """Build units into the build folder, their contexts in their order: {unit id: its stamp}. With the product's
    build.together (#82, DESIGN #26) their steps run side by side, else one unit after another. only: {unit id: [step
    names]} (steps.build's `only`, unit by unit). The first failure stops the build once the running steps ended;
    what finished is kept."""
    only = only or {}
    if len(ctxs) < 2 or only or not ctxs[0].product.build_together or S.jobs(ctxs[0]) < 2:
        return {c.unit.id: _build([c], log, full, meter, cancel, only.get(c.unit.id), as_built)[c.unit.id]
                for c in ctxs}
    return _build(ctxs, log, full, meter, cancel)


def _build(ctxs, log, full=False, meter=None, cancel=None, only=None, as_built=False):
    say, said = S._safe_log(log), threading.Lock()

    def log(s):         # from the steps' threads too
        with said:
            say(s)
    finished = queue.Queue()
    several = len(ctxs) > 1
    units = [UnitBuild(c, log, meter, cancel, finished, f"{c.unit.id} " if several else "") for c in ctxs]
    schedule = _Schedule(units, S.jobs(ctxs[0]), finished)
    errors, again = [], {}
    stop = threading.Event()

    def watch():        # cancel: kill the running steps and their children; _run then returns CANCELLED
        while not stop.wait(0.2):
            if cancel.is_set():
                for u in units:
                    u.kill()
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()

    def prepare():
        """Work out what each unit has to do, unless a unit still being built may change that. The first time is before
        any step starts, so no unit's old files go while another's are written."""
        for n, u in enumerate(units):
            if u.prepared or not full and _late(u, [v for v in units[:n] if not v.done]):
                continue
            if meter:
                meter.part("build", u.id, "start")
            u.prepare(full, only, as_built)
            schedule.changed()

    def close():
        for u in units:
            if u.prepared and not u.done and not u.pending and not u.active:
                u.finish()

    S.keep_awake(True)
    try:
        prepare()
        close()
        while not all(u.done for u in units):
            cancelled = cancel is not None and cancel.is_set()
            if not errors and not cancelled:
                prepare()
                schedule.start_ready()
            if not schedule.running():
                if errors:
                    break
                u = next(u for u in units if not u.done)
                if cancelled:
                    i = min(u.pending, default=0)
                    raise InstallError(CANCELLED, f"building {u.unit.title} was cancelled before step {i + 1}/"
                                                  f"{len(u.steps)}; the steps that finished are kept", unit=u.id, step=i + 1)
            try:
                u, i, err = finished.get(timeout=0.5)
            except queue.Empty:
                continue
            if stopped := u.ended(i, err):
                errors.append(stopped)
                continue
            schedule.changed()
            if several and err is None:
                _beside_foreign(units, schedule.uses, u, i, again)
            if not errors:
                close()
        if errors:
            raise errors[0]
    finally:
        stop.set()
        S.keep_awake(False)
        for u in units:             # steps still running when the build stopped on an error of its own
            u.kill()
    stamps = {u.id: u.stamp for u in units}
    for n, u in enumerate(units if several else ()):    # in the units' order: each sees the ones before it as they end
        wrong = {**_misread(u, units[:n]), **again.get(u, {})}
        if not wrong:
            continue
        log(f"{u.id}: running again on its own: " + "; ".join(f"step {i + 1} {why}" for i, why in sorted(wrong.items())))
        for i, why in wrong.items():
            u.recs[i] = {**u.recs[i], "done": False, "left": why}
        u.stamp["steps"] = u.recs
        u.save()
        stamp = _build([u.ctx], log, False, meter, cancel)[u.id]
        stamps[u.id] = {**stamp, "ran": u.stamp["ran"] + stamp["ran"], "seconds": u.stamp["seconds"] + stamp["seconds"]}
    return stamps
