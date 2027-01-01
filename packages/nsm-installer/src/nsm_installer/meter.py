"""The installer's progress meter (DESIGN #15): numbered parts (each unit's build, then each unit's files), the steps of
a build with their item counts, one overall fraction weighted by expected time, and a time left. Moved from REmix's
src/installer/meter.py (REmix main 8dc7f3cf, its #427, #1905, #1917). engine.py and steps.py feed it; it hands each
change to a listener as an event dict, which the command line streams as JSON lines (--events) and the window draws.

Weights: a build's steps by their expected seconds (steps.expected: this PC's last time for the step, else the
product's measured time, else the step's own `seconds`, else a default), an install of files by their count. A running
step's share is its items done (@@nsm markers, protocol.py), at most twice its time so far against its expected time (a
step names its later items only when it gets to them: all done so far isn't all), or, for a step that reports none, that
time alone, held below 90%. The fraction shown never goes back (a step rerun, a file count learned late).

Time left: the rest of the run played out, the parts one after another, a build's steps as the runner runs them (each
after the steps it names in `after`, at most `jobs` at once); a step takes its expected seconds scaled by this PC's pace
(the finished steps' own times over their expected ones; a running step its expected time less what it has run, never
less than a tenth of it), then each install its files. None until enough has finished to set the pace (MIN_SEEN of the
expected work, or one step expected to take MIN_STEP seconds).

Steps done: counted over every unit's build at once. The total is set by plan() and stays; a step that runs again counts
once, and a step the build adds later isn't counted, so the count never goes down.

Every event has "event" (plan, part, step, items, files, done), "fraction" (0-1), "elapsed" and "left" (seconds; left
None while too early to tell), "count" ([steps done, all steps] of the whole run), plus its own fields:
    plan   parts: [{n, kind (build|install), unit, title, steps?: [{n, what, expect, after}], total?, files?}]
    part   n, of, kind, unit, title, state (start|done)
    step   part, n, of, what, state (start|done|failed), seconds (done or failed); n and of count the unit's whole list
           of steps (a rebuild that reruns steps 6-8 of 8 says 6 of 8)
    items  part, step, what, done, total, items: {what: [done, total]}
    files  part, unit, done, total
    done   ok, cancelled
"""
import functools
import threading
import time

INSTALL_SECONDS_PER_FILE = 0.002    # copying or linking one file and hashing it: ~1,400 files in ~3 s (REmix #184)
MIN_SEEN = 0.08                     # of the expected work finished before a time left is given (REmix #1905)
MIN_STEP = 10.0                     # ...or one finished step expected to take this many seconds


def _locked(f):
    """One change and its event at a time (a build's output is read on its own thread)."""
    @functools.wraps(f)
    def g(self, *a, **k):
        with self.lock:
            return f(self, *a, **k)
    return g


class Meter:
    def __init__(self, listener=lambda e: None, clock=time.monotonic):
        self.lock = threading.RLock()
        self.listener = listener
        self.clock = clock          # a test's own clock
        self.parts = []
        self.started = clock()
        self.shown = 0.0            # the fraction last shown: never goes back
        self.planned = set()        # (unit, step number) of every step planned at the start
        self.finished = set()       # those that have finished at least once

    # -- what is planned
    @_locked
    def plan(self, parts):
        """parts: [{"kind": "build", "unit", "title", "steps": [{"n", "what", "expect", "after"?}], "total"?, "jobs"?,
        "together"? (its steps run beside the other units')}
        or {"kind": "install", "unit", "title", "files"}]; a build's steps are the ones it will run, n and total (its
        step count) as in the unit's list."""
        self.parts = []
        for n, p in enumerate(parts, 1):
            part = {**p, "n": n, "state": "pending"}
            if p["kind"] == "build":
                part["steps"] = [self._new_step(s, i) for i, s in enumerate(p["steps"], 1)]
            else:
                part["done"] = 0
            self.parts.append(part)
        self.planned = {(p["unit"], s["n"]) for p in self.parts if p["kind"] == "build" for s in p["steps"]}
        self.finished = set()
        self._emit("plan", parts=[self._public(p) for p in self.parts])

    @staticmethod
    def _new_step(s, i=None):
        return {"n": s.get("n", i), "what": s["what"], "expect": max(1.0, float(s["expect"])),
                "after": list(s.get("after", [])), "state": "pending", "items": {}}

    def part_of(self, kind, unit):
        return next((p for p in self.parts if p["kind"] == kind and p["unit"] == unit), None)

    @_locked
    def set_steps(self, unit, steps, total=None, jobs=None):
        """A build's steps as it runs them: [{"n", "what", "expect", "after"?}], n as in the unit's list, total its
        step count, jobs how many run at once. Steps already listed keep their state (a rerun step starts again);
        steps the build adds as it goes (a later step to rerun) join."""
        p = self.part_of("build", unit)
        if p is None:
            return
        if total is not None:
            p["total"] = total
        if jobs is not None:
            p["jobs"] = jobs
        have = {s["n"]: s for s in p.get("steps", [])} if p.get("started") else {}
        for s in steps:
            have.setdefault(s["n"], self._new_step(s))
        p["steps"], p["started"] = [have[n] for n in sorted(have)], True
        self._emit("plan", parts=[self._public(q) for q in self.parts])

    # -- what happens
    @_locked
    def part(self, kind, unit, state):
        p = self.part_of(kind, unit)
        if p is None:
            return
        p["state"] = state
        if kind == "build" and state == "done":      # with any planned step it turned out not to need
            self.finished |= {k for k in self.planned if k[0] == unit}
        self._emit("part", n=p["n"], of=len(self.parts), kind=kind, unit=unit, title=p["title"], state=state)

    @_locked
    def step(self, unit, n, state, seconds=None):
        p, s = self._step(unit, n)
        if s is None:
            return
        s["state"] = state
        if state == "start":
            s["t0"] = self.clock()
            s["items"] = {}
        elif state == "done":
            s["took"] = self.clock() - s.get("t0", self.clock())
            self.finished |= self.planned & {(unit, n)}
        extra = {} if seconds is None else {"seconds": round(seconds, 1)}
        self._emit("step", part=p["n"], n=n, of=p.get("total") or len(p["steps"]), what=s["what"], state=state,
                   **extra)

    @_locked
    def items(self, unit, n, fields):
        """An @@nsm items or tick marker of step n (protocol.py)."""
        p, s = self._step(unit, n)
        if s is None or "what" not in fields:
            return
        d = s["items"].setdefault(str(fields["what"]), [0, 0])
        try:
            d[1] += int(fields.get("items", 0))
            d[0] += int(fields.get("tick", 0))
        except (TypeError, ValueError):
            return
        self._emit("items", part=p["n"], step=n, what=fields["what"], done=d[0], total=d[1],
                   items={k: list(v) for k, v in s["items"].items()})

    @_locked
    def files(self, unit, done, total):
        p = self.part_of("install", unit)
        if p is None:
            return
        p["done"], p["files"] = done, total
        self._emit("files", part=p["n"], unit=unit, done=done, total=total)

    @_locked
    def finish(self, ok, cancelled=False):
        if ok:
            self.shown = 1.0
        self._emit("done", ok=ok, cancelled=cancelled)

    # -- sums
    def _step(self, unit, n):
        p = self.part_of("build", unit)
        s = next((s for s in p["steps"] if s["n"] == n), None) if p else None
        return p, s

    @staticmethod
    def _step_share(s, now):
        if s["state"] == "done":
            return 1.0
        if s["state"] != "start":
            return 0.0
        done = sum(d for d, _ in s["items"].values())
        total = sum(t for _, t in s["items"].values())
        by_time = (now - s.get("t0", now)) / s["expect"]
        return min(done / total, 2 * by_time, 0.99) if total else min(by_time, 0.9)

    def work(self):
        """(work done, all work), in expected seconds."""
        now, done, total = self.clock(), 0.0, 0.0
        for p in self.parts:
            if p["kind"] == "build":
                for s in p["steps"]:
                    total += s["expect"]
                    done += s["expect"] * self._step_share(s, now)
            else:
                w = 1.0 + INSTALL_SECONDS_PER_FILE * (p.get("files") or 0)
                total += w
                done += w if p["state"] == "done" else w * (p["done"] / p["files"] if p.get("files") else 0)
        return done, total

    def left(self):
        """Seconds left (module docstring), or None while too early to tell."""
        now = self.clock()
        steps = [s for p in self.parts if p["kind"] == "build" for s in p["steps"]]
        total = sum(s["expect"] for s in steps)
        seen = [s for s in steps if s["state"] == "done" and "took" in s]
        if not seen or (sum(s["expect"] for s in seen) < MIN_SEEN * total
                        and not any(s["expect"] >= MIN_STEP for s in seen)):
            return None
        pace = min(4.0, max(0.25, sum(s["took"] for s in seen) / sum(s["expect"] for s in seen)))
        builds = [p for p in self.parts if p["kind"] == "build"]
        if any(p.get("together") for p in builds):      # units side by side (#82)
            end = self._play(builds, pace, now)
        else:                       # one unit after another
            end = sum(self._play([p], pace, now) for p in builds)
        for p in self.parts:        # then the installs
            if p["kind"] == "build":
                continue
            if p["state"] != "done":
                w = 1.0 + INSTALL_SECONDS_PER_FILE * (p.get("files") or 0)
                end += w * (1 - p["done"] / p["files"]) if p.get("files") else w
        return end

    @staticmethod
    def _play(parts, pace, now):
        """When these build parts' last step ends, from now: their steps run as the runner runs them, side by side."""
        left, ends, live = {}, {}, {}
        steps = {(p["n"], s["n"]): s for p in parts for s in p["steps"]}
        for key, s in steps.items():
            if s["state"] == "done":
                ends[key] = 0.0
            elif s["state"] == "start":
                full = s["expect"] * pace
                live[key] = max(full - (now - s.get("t0", now)), full / 10)
            elif s["state"] != "failed":
                left[key] = s["expect"] * pace
        lanes = max(1, *(p.get("jobs") or 1 for p in parts))
        after = {(part, n): [a for a in ((part, x) for x in s["after"]) if a in left or a in live]
                 for (part, n), s in steps.items()}
        clock, pending = 0.0, sorted(left)
        while pending or live:
            for n in list(pending):
                if len(live) >= lanes:
                    break
                if all(a in ends for a in after[n]):
                    pending.remove(n)
                    live[n] = clock + left[n]
            if not live:        # never: a step waits only for steps listed before it
                n = pending.pop(0)
                live[n] = clock + left[n]
            n = min(live, key=live.get)
            clock = live.pop(n)
            ends[n] = clock
        return clock

    def _emit(self, event, **fields):
        done, total = self.work()
        elapsed = self.clock() - self.started
        fraction = self.shown = max(self.shown, done / total if total else 0.0)
        left = self.left()
        self.listener({"event": event, **fields, "fraction": round(fraction, 4), "elapsed": round(elapsed, 1),
                       "left": None if left is None else round(left), "count": [len(self.finished), len(self.planned)]})

    @staticmethod
    def _public(p):
        out = {k: p[k] for k in ("n", "kind", "unit", "title") if k in p}
        if p["kind"] == "build":
            out["steps"] = [{"n": s["n"], "what": s["what"], "expect": round(s["expect"]), "after": s["after"]}
                            for s in p["steps"]]
            if p.get("total"):
                out["total"] = p["total"]
        else:
            out["files"] = p.get("files")
        return out
