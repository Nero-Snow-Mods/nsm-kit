"""The build-step runner (steps.py, DESIGN #15) with a fake recipe: built before the install, stale steps rerun, a
changed list of steps, a failed or cancelled step, the meter, declared and reported reads, where a step may write,
the build folder's drive and its free space. Moved from REmix's tools/check/install_cases/builds.py and progress.py
(REmix main 8dc7f3cf), with REmix's names replaced by neutral ones; REmix's in-place and texture-cache cases are left
out with what they test (DESIGN #15); side by side is its own case here (#13)."""
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from conftest import P1_FILES, expect, snapshot, write
from nsm_installer import engine, files as F, product as products, steps
from nsm_installer.errors import CANCELLED, CONFLICT, FAILED, MISSING, NO_SPACE, USAGE
from nsm_installer.meter import Meter

FAKE_STEP = """import argparse, os, sys, time
from pathlib import Path
ap = argparse.ArgumentParser()
ap.add_argument("--out")
ap.add_argument("--source")
ap.add_argument("--name")
ap.add_argument("--sheet")
ap.add_argument("--after")
ap.add_argument("--to", default="natives/stm/_Demo/p1")
a = ap.parse_args()
if os.environ.get("FAKE_STEP_FAIL") == a.name:
    print("step failed on purpose")
    sys.exit(3)
if os.environ.get("NSM_PROGRESS"):          # the @@nsm markers, as a real step prints them
    print('@@nsm {"items": 3, "what": "things"}', flush=True)
    for _ in range(3):
        print('@@nsm {"tick": 1, "what": "things"}', flush=True)
if os.environ.get("FAKE_STEP_SLEEP", ":").split(":")[0] == a.name:
    time.sleep(float(os.environ["FAKE_STEP_SLEEP"].split(":")[1]))
d = Path(a.out) / a.to
d.mkdir(parents=True, exist_ok=True)
got = Path(a.sheet).read_text(encoding="utf-8") if a.sheet else ""
if a.after:
    got += (Path(a.out) / "natives/stm/_Demo/p1" / f"{a.after}.user.2").read_text(encoding="utf-8")
log = Path(os.environ["FAKE_STEP_LOG"])
log.mkdir(exist_ok=True)
(log / f"{time.time_ns():020d}-{a.name}").write_text(a.name, encoding="utf-8")
(d / f"{a.name}.user.2").write_text("built " + a.name + " " + got, encoding="utf-8")
print(f"wrote {a.name}.user.2 from {a.source}")
"""

# a step in another language would do the same: read what it likes, and say so with an @@nsm read line
UNTRACED = """import os, sys
from pathlib import Path
out, src = Path(sys.argv[1]), Path(sys.argv[2])
data = (src / "extra.dat").read_bytes() if (src / "extra.dat").exists() else b""
print("@@nsm " + '{"read": ["%s"]}' % (src / "extra.dat").as_posix(), flush=True)
d = out / "natives/stm/_Demo/p1"
d.mkdir(parents=True, exist_ok=True)
(d / "untraced.user.2").write_bytes(b"paks " + str(len(list(src.glob("*.pak")))).encode() + b" " + data)
"""


def step(name, sheet, after=None, **more):
    run = ["{python}", "fake/fake_step.py", "--out", "{build}", "--source", "{source}", "--name", name,
           "--sheet", f"sheets/{sheet}.json"] + (["--after", after] if after else [])
    return {"run": run, "trace": True, **more}


class Builds:
    """The fake world (conftest) with a pack p1 of three fake steps, built into an empty build folder."""

    def __init__(self, w, monkeypatch):
        self.w = w
        w.build = w.tmp / "data" / "build"
        write(w.mod, {"fake/fake_step.py": FAKE_STEP, "fake/untraced.py": UNTRACED,
                      **{f"sheets/{n}.json": "{}" for n in "xyz"}})
        self.ran_log = w.tmp / "ran"
        monkeypatch.setenv("FAKE_STEP_LOG", str(self.ran_log))
        w.reframework()
        self.steps = [step("one", "x"), step("two", "y", after="one"), step("three", "z")]
        self.set_steps(self.steps)
        self.d = w.build / "natives/stm/_Demo/p1"

    def set_steps(self, steps_, unit="p1"):
        doc = json.loads((self.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
        for p in doc["packs"]:
            if p["id"] == unit:
                p["steps"] = steps_
        self.w.save(doc)

    def ran(self):
        """The fake steps that ran since the last call, oldest first."""
        out = [p.read_text(encoding="utf-8") for p in sorted(self.ran_log.iterdir())] if self.ran_log.exists() else []
        for p in self.ran_log.glob("*"):
            p.unlink()
        return out

    def ctx(self):
        return steps.Context(self.w.product, self.w.product.unit("p1"), self.w.build, self.w.game, self.w.src1)

    def state(self):
        return steps.state(self.ctx())

    def build(self, **kw):
        return steps.build(self.ctx(), **kw)

    def stamp(self):
        return steps.read_stamp(self.w.build, "p1")

    def sheet(self, n, text):
        (self.w.mod / "sheets" / f"{n}.json").write_text(text, encoding="utf-8")


@pytest.fixture
def b(world, monkeypatch):
    return Builds(world, monkeypatch)


MID_EDIT_STEP = """import json, os, sys, time
from pathlib import Path
d = Path(sys.argv[1]) / "natives/stm/_Demo/p1"
d.mkdir(parents=True, exist_ok=True)
got = Path("sheets/x.json").read_text(encoding="utf-8")
tmp = Path("sheets/made.tmp")                  # a file of its own in the product's folder, written and read
tmp.write_text("{}", encoding="utf-8")
os.replace(tmp, "sheets/made.json")
json.loads(Path("sheets/made.json").read_text(encoding="utf-8"))
flag = Path(sys.argv[2])
if flag.exists():                              # the test edits the sheet now, after it was read
    flag.unlink()
    while not flag.with_suffix(".go").exists():
        time.sleep(0.02)
(d / "edit.user.2").write_text(got, encoding="utf-8")
"""


def test_a_file_edited_while_its_step_runs_is_stale(b):
    """#72: a sheet edited after a step read it, while the step still runs, leaves the step stale; a file the step wrote
    in the product's folder itself doesn't; the next build runs it on the edit and is current."""
    flag = b.w.tmp / "wait"
    write(b.w.mod, {"fake/mid_edit_step.py": MID_EDIT_STEP})
    b.set_steps([{"run": ["{python}", "fake/mid_edit_step.py", "{build}", str(flag)], "trace": True}])
    flag.write_text("", encoding="utf-8")

    def edit():
        end = time.monotonic() + 30
        while flag.exists() and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.05)
        b.sheet("x", '{"v": 2}')
        flag.with_suffix(".go").write_text("", encoding="utf-8")
    t = threading.Thread(target=edit)
    t.start()
    b.build()
    t.join()
    made = b.d / "edit.user.2"
    assert made.read_text(encoding="utf-8") == "{}", "it read the sheet before the edit"
    st = b.state()
    assert st["current"] is False and "x.json changed" in st["why"] and "made.json" not in st["why"], st
    b.build()
    assert made.read_text(encoding="utf-8") == '{"v": 2}' and b.state()["current"], b.state()


ENV_STEP = """import os, sys
from pathlib import Path
d = Path(sys.argv[1]) / "natives/stm/_Demo/p1"
d.mkdir(parents=True, exist_ok=True)
(d / "env.user.2").write_text(os.environ.get("NSM_TEST", "-"), encoding="utf-8")
"""


def test_dev_only_steps_and_test_packs(b):
    """#18: a step's `released: false` runs only in a --dev run (the product loaded with dev). #22: a test pack's steps
    run with NSM_TEST=1, a released pack's never (not even when this process has it set)."""
    w = b.w
    write(w.mod, {"fake/env_step.py": ENV_STEP})
    b.set_steps(b.steps + [{"run": ["{python}", "fake/env_step.py", "{build}"], "released": False}])
    w.install(["base", "p1"])
    assert b.ran() == ["one", "two", "three"] and not (b.d / "env.user.2").exists(), "a player's build: not run"
    dev = products.load(w.mod, dev=True)
    engine.build(dev, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"], dev=True)
    assert (b.d / "env.user.2").read_text(encoding="utf-8") == "-", "a --dev run runs it; not a test pack"
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][0]["test"] = True
    w.save(doc)
    os.environ["NSM_TEST"] = "1"
    try:
        engine.build(products.load(w.mod, dev=True), ["p1"], game_dir=w.game, build=w.build,
                     sources=[f"p1={w.src1}"], dev=True, full=True)
        assert (b.d / "env.user.2").read_text(encoding="utf-8") == "1", "a test pack's steps get NSM_TEST"
        doc["packs"][0].pop("test")
        w.save(doc)
        engine.build(products.load(w.mod, dev=True), ["p1"], game_dir=w.game, build=w.build,
                     sources=[f"p1={w.src1}"], dev=True, full=True)
        assert (b.d / "env.user.2").read_text(encoding="utf-8") == "-", "never passed on from outside"
    finally:
        del os.environ["NSM_TEST"]


REUSE_STEP = """import os, sys
from pathlib import Path
from nsm_installer import stash
out = Path(sys.argv[1]) / "natives/stm/_Demo/p1"
out.mkdir(parents=True, exist_ok=True)
sheet = Path(sys.argv[2]).read_text(encoding="utf-8")
log = Path(os.environ["FAKE_STEP_LOG"])
log.mkdir(exist_ok=True)
for name in ("same", "changes"):
    rel = f"natives/stm/_Demo/p1/{name}.user.2"
    if name == "same" and stash.take(rel):          # its input never changes: the last build's file is the same
        continue
    (out / f"{name}.user.2").write_text(name + " " + sheet, encoding="utf-8")
    (log / f"{len(list(log.iterdir())):04d}-made-{name}").write_text(f"made {name}", encoding="utf-8")
left = os.environ.get("NSM_STASH")
print("stash files left:", sum(1 for _ in Path(left).rglob("*") if _.is_file()) if left and Path(left).exists() else 0)
"""


def test_a_rerun_step_takes_back_its_unchanged_files(b):
    """#23: a stale step's old files wait in its stash (NSM_STASH) instead of being deleted; a file it takes back is
    the same file (not remade), counts as written, and is installed; the stash is gone after the step."""
    w = b.w
    write(w.mod, {"fake/reuse_step.py": REUSE_STEP})
    b.set_steps([{"run": ["{python}", "fake/reuse_step.py", "{build}", "sheets/x.json"], "trace": True}])
    w.install(["base", "p1"])
    assert sorted(b.ran()) == ["made changes", "made same"]
    same = b.d / "same.user.2"
    first = os.stat(same)
    b.sheet("x", '{"v": 2}')                # the step is stale: it reruns
    w.install(["p1"])
    assert b.ran() == ["made changes"], "the unchanged file was taken back, not made again"
    again = os.stat(same)
    assert (again.st_ino, again.st_mtime_ns) == (first.st_ino, first.st_mtime_ns), "the same file"
    assert (b.d / "changes.user.2").read_text(encoding="utf-8") == 'changes {"v": 2}'
    assert sorted(b.stamp()["steps"][0]["writes"]) == ["natives/stm/_Demo/p1/changes.user.2",
                                                       "natives/stm/_Demo/p1/same.user.2"], "taken back = written"
    assert (w.game / "natives/stm/_Demo/p1/same.user.2").is_file()
    assert not (w.build.parent / "stash").exists(), "nothing left in the stash"
    assert b.state()["current"], b.state()


SIDE_STEP = """import json, os, sys, time
from pathlib import Path
name, to, sleep = sys.argv[1], sys.argv[2], float(sys.argv[3])
build, log = Path(os.environ["NSM_BUILD"]), Path(os.environ["FAKE_STEP_LOG"])
log.mkdir(exist_ok=True)
t0 = time.time()
if os.environ.get("FAKE_FAIL_ONCE") == name and not (log.parent / f"failed-{name}").exists():
    (log.parent / f"failed-{name}").write_text("x", encoding="utf-8")
    sys.exit(3)
reads = json.loads(Path(f"sheets/{name}.json").read_text(encoding="utf-8"))     # the build files it reads
got = ""
for rel in reads:
    print("@@nsm " + json.dumps({"read": [(build / rel).as_posix()]}), flush=True)
    got += (build / rel).read_text(encoding="utf-8") if (build / rel).is_file() else "-"
time.sleep(sleep)
d = build / to
d.mkdir(parents=True, exist_ok=True)
(d / f"{name}.user.2").write_text(name + "(" + got + ")", encoding="utf-8")
(log / f"{time.time_ns():020d}-{name}").write_text(json.dumps([name, t0, time.time()]), encoding="utf-8")
"""


LOOK_STEP = """import json, os, sys
from pathlib import Path
name, build = sys.argv[1], Path(os.environ["NSM_BUILD"])
print("@@nsm " + json.dumps({"read": [(build / "natives/made" / x).as_posix() for x in ("two", "two/f")] if name == "one" else [],
                              "listed": [(build / "natives/made").as_posix()]}), flush=True)
for f in (build / "natives/made" / name / "f", build / "natives/stm/_Demo/p1" / name):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(name, encoding="utf-8")
"""


def test_independent_steps_run_side_by_side(b):
    """#13: with build.jobs, a step runs beside the others when the last build's records (or, for a first build, the
    measured waits) say it uses none of their files and their writes can't overlap; it waits for the ones whose files
    it uses. A step that failed beside another runs again on its own; one that turns out to use the files of a step it
    ran beside runs again after it."""
    w = b.w
    if (os.cpu_count() or 1) < 2:
        pytest.skip("one processor: steps run one at a time")
    p1 = "natives/stm/_Demo/p1"
    write(w.mod, {"fake/side_step.py": SIDE_STEP, "sheets/a.json": "[]", "sheets/b.json": "[]",
                  "sheets/c.json": json.dumps([f"{p1}/a/a.user.2"]), "sheets/d.json": "[]"})

    def side(name, sleep=1.5, writes=True):
        return {"name": name, "run": ["{python}", "fake/side_step.py", name, f"{p1}/{name}", str(sleep)],
                "trace": True,
                **({"writes": [f"{p1}/{name}/**"]} if writes else {})}
    b.set_steps([side("a"), side("b"), side("c", 0.2), side("d", 0.2, writes=False)])
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"].update(jobs=3, measured="measured.json")
    w.save(doc)

    def times():
        out = {}
        for x in b.ran():
            name, t0, t1 = json.loads(x)
            out.setdefault(name, []).append((t0, t1))
        return out

    def beside(t, x, y):
        return t[x][-1][0] < t[y][-1][1] and t[y][-1][0] < t[x][-1][1]
    b.build()
    t = times()
    assert not any(beside(t, x, y) for x, y in ("ab", "bc", "ac", "cd")), "a first build, nothing known: one at a time"
    said = []
    stamp = b.build(full=True, log=said.append)
    t = times()
    assert beside(t, "a", "b"), "the records say a and b use none of each other's files: side by side"
    assert t["c"][0][0] >= t["a"][0][1], "c reads a's file: it waits for a"
    assert not beside(t, "d", "b") and not beside(t, "d", "c"), "d names no writes: it runs alone"
    assert (b.d / "c/c.user.2").read_text(encoding="utf-8") == "c(a())", "c read a's new file"
    assert [r["writes"] for r in stamp["steps"]] == [[f"{p1}/{n}/{n}.user.2"] for n in "abcd"], \
        "each changed file credited to the step whose writes name it"
    assert sorted(stamp["ran"]) == [1, 2, 3, 4] and not any("again" in s for s in said)
    part = steps.meter_part(b.ctx())
    assert part["jobs"] == 3 and [s["after"] for s in part["steps"]] == [[], [], [1], []], \
        "the meter plays out the same waits"
    # the reference build's waits let a first build run side by side
    engine.build(w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"], full=True,
                 record_times=True)
    m = json.loads((w.mod / "measured.json").read_text(encoding="utf-8"))["p1"]
    assert m["waits"] == {"a": [], "b": [], "c": ["a"], "d": []}, "c waits for a"
    times()
    shutil.rmtree(w.build.parent)
    b.build()
    t = times()
    assert beside(t, "a", "b") and t["c"][0][0] >= t["a"][0][1], "a first build with measured waits"
    # a step that fails beside another runs again on its own
    os.environ["FAKE_FAIL_ONCE"] = "b"
    try:
        said = []
        b.build(full=True, log=said.append)
    finally:
        del os.environ["FAKE_FAIL_ONCE"]
    t = times()
    assert len(t["b"]) == 1 and any("step 2 failed beside step(s) 1; running it again on its own (" in s for s in said)
    assert t["b"][0][0] >= t["a"][0][1], "on its own: after a"
    # c now reads b's file, which its last record didn't: it ran beside b, so it runs again after it
    b.sheet("c", json.dumps([f"{p1}/a/a.user.2", f"{p1}/b/b.user.2"]))
    b.sheet("b", "[ ]")             # b is stale too, so b and c both rerun
    said = []
    stamp = b.build(log=said.append)
    t = times()
    assert len(t["c"]) == 2 and any("step 3 uses files of step 2, which it ran beside" in s for s in said), said
    assert t["c"][1][0] >= t["b"][0][1] and (b.d / "c/c.user.2").read_text(encoding="utf-8") == "c(a()b())"
    assert b.state()["current"], b.state()


def test_a_step_that_ended_before_one_it_needs_runs_again(b):
    """Measured waits that miss one (recorded from a build in the wrong order) let a step end before an earlier step it
    uses the files of has started: it runs again after that one, and the records it leaves hold the wait."""
    w = b.w
    if (os.cpu_count() or 1) < 2:
        pytest.skip("one processor: steps run one at a time")
    p1 = "natives/stm/_Demo/p1"
    write(w.mod, {"fake/side_step.py": SIDE_STEP, "sheets/a.json": "[]", "sheets/b.json": json.dumps([f"{p1}/a/a.user.2"]),
                  "sheets/c.json": json.dumps([f"{p1}/b/b.user.2"]),
                  "measured.json": json.dumps({"p1": {"waits": {"a": [], "b": ["a"], "c": []}}})})
    b.set_steps([{"name": n, "run": ["{python}", "fake/side_step.py", n, f"{p1}/{n}", t], "trace": True,
                  "writes": [f"{p1}/{n}/**"]} for n, t in (("a", "1.5"), ("b", "0.1"), ("c", "0.1"))])
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"].update(jobs=2, measured="measured.json")
    w.save(doc)
    said = []
    stamp = b.build(log=said.append)
    assert stamp["ran"] == [3, 1, 2, 3] and any("step 3 uses files of step 2, which ran after it" in s for s in said), said
    assert (b.d / "c/c.user.2").read_text(encoding="utf-8") == "c(b(a()))"
    assert b.state()["current"], b.state()
    assert b.build(full=True)["ran"] == [1, 2, 3], "the records hold the wait"


def test_units_side_by_side(b, monkeypatch):
    """#82: with build.together, units build at once: a step waits for the steps of the units before it whose files it
    uses, by the records or the measured `across`; with neither, for all of theirs. One whose record was wrong runs
    again; a failure stops every unit and keeps what finished."""
    w = b.w
    if (os.cpu_count() or 1) < 2:
        pytest.skip("one processor: steps run one at a time")
    p1, p2 = "natives/stm/_Demo/p1", "natives/stm/_Demo/p2"
    write(w.mod, {"fake/side_step.py": SIDE_STEP, "sheets/a.json": "[]", "sheets/b.json": "[]", "sheets/x.json": "[]",
                  "sheets/y.json": json.dumps([f"{p1}/b/b.user.2"])})

    def side(unit, name, sleep):
        to = f"natives/stm/_Demo/{unit}/{name}"
        return {"name": name, "run": ["{python}", "fake/side_step.py", name, to, str(sleep)], "trace": True,
                "writes": [f"{to}/**"]}
    b.set_steps([side("p1", "a", 0.2), side("p1", "b", 1.0)])
    b.set_steps([side("p2", "x", 1.0), side("p2", "y", 0.2)], unit="p2")
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"].update(jobs=4, together=True, measured="measured.json")
    w.save(doc)
    log = []

    def build(**kw):
        log.clear()
        r = engine.build(w.product, ["p1", "p2"], game_dir=w.game, build=w.build,
                         sources=[f"p1={w.src1}", f"p2={w.src2}"], log=log.append, **kw)
        times = {}
        for line in b.ran():
            name, t0, t1 = json.loads(line)
            times.setdefault(name, []).append((t0, t1))
        return r, times
    made = lambda: (w.build / p2 / "y/y.user.2").read_text(encoding="utf-8")      # noqa: E731
    _, t = build()
    assert t["x"][0][0] >= t["b"][0][1], "nothing known: p2 waits for the whole of p1"
    assert made() == "y(b())"
    r, t = build(full=True, record_times=True)
    assert t["x"][0][0] < t["b"][0][1], "by the records x uses nothing of p1: beside it"
    assert t["y"][0][0] >= t["b"][0][1] and made() == "y(b())", "y reads b's file: it waits for b"
    assert [u["ran"] and sorted(u["ran"]) for u in r["units"]] == [[1, 2], [1, 2]]
    measured = json.loads((w.mod / "measured.json").read_text(encoding="utf-8"))
    assert measured["p2"]["across"] == {"units": ["p1"], "waits": {"y": {"p1": ["b"]}}}
    shutil.rmtree(w.build.parent)
    _, t = build()
    assert t["x"][0][0] < t["b"][0][1] and t["y"][0][0] >= t["b"][0][1], "a first build by the measured waits"
    # the measured waits miss that y uses b's file: it runs too early, then again on the file as built
    del measured["p2"]["across"]["waits"]["y"]
    (w.mod / "measured.json").write_text(json.dumps(measured), encoding="utf-8")
    shutil.rmtree(w.build.parent)
    _, t = build()
    assert len(t["y"]) == 2 and made() == "y(b())" and any("p2: running again on its own" in s for s in log), log
    assert all(steps.state(steps.Context(w.product, w.product.unit(u), w.build, w.game, src))["current"]
               for u, src in (("p1", w.src1), ("p2", w.src2)))
    # a rebuild of p1's step changes the file y reads: y's plan waits for p1
    b.sheet("b", "[ ]")
    b.sheet("x", "[ ]")
    _, t = build()
    assert set(t) == {"b", "x", "y"} and t["y"][0][0] >= t["b"][0][1], t
    # a step that fails for good stops both units; what finished is kept
    (w.mod / "sheets/a.json").write_text("not json", encoding="utf-8")
    e = expect(1, build, full=True)
    assert "Pack One failed at step 1/2 (a)" in e.message
    assert steps.unfinished(w.build, "p1") == [1], "b had finished: kept"
    (w.mod / "sheets/a.json").write_text("[]", encoding="utf-8")
    build()
    assert made() == "y(b())" and not steps.unfinished(w.build, "p1") and not steps.unfinished(w.build, "p2")


def test_a_file_a_later_step_makes_is_the_units_own(b):
    """A step that looks for a file, or lists a folder, a later step of its unit makes, outside the unit's built roots,
    is current after a first build."""
    w = b.w
    write(w.mod, {"fake/look_step.py": LOOK_STEP})
    look, late = ({"name": n, "run": ["{python}", "fake/look_step.py", n], "writes": [f"natives/made/{n}/**", to]}
                  for n, to in (("one", "natives/stm/_Demo/p1/one"), ("two", "natives/stm/_Demo/p1/two")))
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"]["ignore"].append("natives/made/**")
    w.save(doc)
    b.set_steps([look, late])
    b.build()
    assert b.state()["current"], b.state()
    (w.build / "natives/made/other").mkdir()
    (w.build / "natives/made/other/x").write_text("another unit's", encoding="utf-8")
    assert "natives/made/ changed" not in b.state()["why"]


MORE_STEP = """import json, os, sys, time
from pathlib import Path
name, to, sleep = sys.argv[1], sys.argv[2], float(sys.argv[3])
build, log = Path(os.environ["NSM_BUILD"]), Path(os.environ["FAKE_STEP_LOG"])
log.mkdir(exist_ok=True)
t0 = time.time()
n = json.loads(Path(f"sheets/{name}.json").read_text(encoding="utf-8"))     # how many files it makes
time.sleep(sleep)
d = build / to
d.mkdir(parents=True, exist_ok=True)
for k in range(n):
    (d / f"{name}{k}.user.2").write_text(name, encoding="utf-8")
(log / f"{time.time_ns():020d}-{name}").write_text(json.dumps([name, t0, time.time()]), encoding="utf-8")
"""


def test_a_step_reruns_once_after_the_earlier_steps_whose_files_changed(b):
    """#58 (REmix #2599): a later step that ran beside earlier ones runs again after a step whose set of files
    changed, but once, after every earlier step still waiting or running: not once for each of them."""
    w = b.w
    if (os.cpu_count() or 1) < 3:
        pytest.skip("fewer than three processors")
    p1 = "natives/stm/_Demo/p1"
    write(w.mod, {"fake/more_step.py": MORE_STEP, **{f"sheets/{n}.json": "1" for n in "abc"}})

    def more(name, sleep):
        return {"name": name, "run": ["{python}", "fake/more_step.py", name, f"{p1}/{name}", str(sleep)],
                "trace": True, "writes": [f"{p1}/{name}/**"]}
    b.set_steps([more("a", 1.0), more("b", 2.0), more("c", 0.1)])
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"].update(jobs=3)
    w.save(doc)
    b.build()
    b.build(full=True)          # records: the three use none of each other's files
    b.ran()
    b.sheet("a", "2")           # a and b now make more files; c is stale too, its files the same
    b.sheet("b", "2")
    b.sheet("c", " 1")
    said = []
    b.build(log=said.append)
    t = {}
    for x in b.ran():
        name, t0, t1 = json.loads(x)
        t.setdefault(name, []).append((t0, t1))
    assert t["c"][0][1] < t["a"][0][1], "c started beside a and b, by its records"
    assert len(t["c"]) == 2, f"c runs again once, not after each of a and b: {said}"
    assert t["c"][-1][0] >= max(t["a"][-1][1], t["b"][-1][1]), "its second run after both"
    assert b.state()["current"], b.state()


EDIT_STEP = """import os, sys
from pathlib import Path
f = Path(os.environ["NSM_BUILD"]) / sys.argv[1]
Path(f"sheets/{sys.argv[2]}.json").read_text(encoding="utf-8")
text = f.read_text(encoding="utf-8")
if not text.endswith("+edit"):          # an edit in place: a file already edited is left as it is
    f.write_text(text + "+edit", encoding="utf-8")
"""


def test_a_rerun_that_leaves_a_shared_file_as_it_is_keeps_it(b):
    """#62 (REmix #2713): a step that edits another step's file in place, rerun on its own, finds the file already
    edited and leaves it; the file stays one of its writes (its record lost it, and with it where it may write)."""
    w = b.w
    shared = "natives/stm/_Demo/p1/one.user.2"
    write(w.mod, {"fake/edit_step.py": EDIT_STEP, "sheets/e.json": "1"})
    b.set_steps([step("one", "x"), {"name": "edit", "run": ["{python}", "fake/edit_step.py", shared, "e"],
                                     "trace": True}])
    b.build()
    assert shared in b.stamp()["steps"][1]["writes"]
    b.sheet("e", "2")           # only the editor is stale: the file it edits stays in place, already edited
    said = []
    b.build(log=said.append)
    assert any("step 2/2" in x for x in said) and not any("step 1/2" in x for x in said), said
    assert (w.build / shared).read_text(encoding="utf-8").endswith("+edit")
    assert shared in b.stamp()["steps"][1]["writes"], b.stamp()["steps"][1]
    assert b.state()["current"], b.state()


def test_builds(b):
    """REmix's build_cases: built before the install, current not rebuilt, stale steps rerun in order, full, a failed
    step, the next build going on from it, a hand build used as it is."""
    w = b.w
    before = snapshot(w.game)
    expect(MISSING, w.install, ["base", "p1"], build_units=False)
    assert snapshot(w.game) == before, "--no-build refuses a pack not built"
    r = w.install(None, dry_run=True)
    assert r["builds"] == {"p1": "not built yet"} and not w.build.exists() and snapshot(w.game) == before, \
        "--dry-run says it would build, builds nothing"
    said = []
    r = w.install(["base", "p1"], log=said.append)
    stamp = b.stamp()
    two = w.game / "natives/stm/_Demo/p1/two.user.2"
    assert r["builds"] == {"p1": "not built yet"} and two.read_text(encoding="utf-8") == "built two {}built one {}"
    assert stamp["state"] == "built" and any("step 2/3: fake_step.py --name two" in x for x in said)
    assert b.ran() == ["one", "two", "three"], "a pack not built is built, then installed"
    rec = stamp["steps"][1]
    assert "sheets/y.json" in rec["reads"]["product"] and "fake/fake_step.py" in rec["reads"]["product"]
    assert "natives/stm/_Demo/p1/one.user.2" in rec["buildReads"]
    assert rec["writes"] == ["natives/stm/_Demo/p1/two.user.2"], "the stamp has what each step read and wrote"
    r = w.install(["p1"])
    assert r["builds"] == {} and b.ran() == [], "a current pack is not rebuilt"
    b.sheet("x", '{"changed": 1}')
    st = b.state()
    assert st["current"] is False and st["stale"] == [1, 2] and "sheets/x.json" in st["why"], \
        "a changed sheet makes stale its step and the step reading that step's file"
    w.install(["p1"])
    assert b.ran() == ["one", "two"] and two.read_text(encoding="utf-8") == 'built two {}built one {"changed": 1}', \
        "the rebuild reruns only those steps, in order"
    b.sheet("z", '{"z": 1}')
    r = w.install(["p1"])
    assert b.ran() == ["three"] and "step 3" in r["builds"]["p1"], "a sheet only the last step reads reruns only it"
    b.build(full=True)
    assert b.ran() == ["one", "two", "three"], "full=True reruns every step"
    installed = snapshot(w.game)
    b.sheet("y", '{"y": 1}')
    os.environ["FAKE_STEP_FAIL"] = "two"
    try:
        e = expect(FAILED, w.install, ["p1"])
    finally:
        del os.environ["FAKE_STEP_FAIL"]
    stamp = b.stamp()
    assert "step 2/3" in e.message and "failed on purpose" in e.message and snapshot(w.game) == installed
    assert stamp["state"] == "building" and not stamp["steps"][1]["done"], "a failing step stops the install"
    st = b.state()
    assert st["current"] is False and st["stale"] == [2] and "did not finish" in st["why"], \
        "an unfinished step is stale"
    assert steps.unfinished(w.build, "p1") == [2], "unfinished() names the step that didn't finish"
    e = expect(FAILED, w.install, ["p1"], build_units=False)
    assert "step 2" in e.message and snapshot(w.game) == installed, "--no-build refuses a half-built pack"
    s = w.status()
    p1 = next(u for u in s["units"] if u["unit"] == "p1")
    assert p1["build"]["unfinished"] == [2] and any("stopped at step 2" in p for p in s["problems"]), \
        "status says the last build didn't finish"
    b.ran()
    w.install(["p1"])
    assert b.ran() == ["two"], "the next build reruns the step that failed"
    steps.stamp_path(w.build, "p1").unlink()
    st = b.state()
    assert st["current"] is True and "by hand" in st["why"], "a pack without a stamp (hand build) is used as it is"


def test_changed_steps(b):
    """REmix's recipe_cases (#437): a changed list of steps keeps the steps still in it."""
    b.build()
    b.ran()
    one, two, three = b.steps
    four = step("four", "z")
    b.set_steps([one, two, three, four])
    st = b.state()
    assert st["current"] is False and st["stale"] == [4] and "new in the unit's steps" in st["why"]
    b.build()
    assert b.ran() == ["four"] and (b.d / "four.user.2").is_file(), "a step added at the end runs alone"
    b.set_steps([one, two, four])
    b.build()
    assert b.ran() == [] and not (b.d / "three.user.2").exists() and (b.d / "four.user.2").is_file()
    assert b.state()["current"] is True, "a step taken out has its files deleted, nothing reruns, the pack is current"
    b.sheet("z", '{"z": 1}')
    changed = {**one, "run": [a if a != "sheets/x.json" else "sheets/z.json" for a in one["run"]]}
    b.set_steps([changed, two, four])
    b.build()
    assert b.ran() == ["one", "two", "four"] and (b.d / "two.user.2").read_text(encoding="utf-8").endswith('{"z": 1}'), \
        "a changed step reruns, and every step after it (its files changed)"


def test_progress_and_cancel(b):
    """REmix's progress_cases: the meter on a rebuild of steps one and two, then a cancelled build."""
    w = b.w
    w.install(["base", "p1"])
    b.ran()
    b.sheet("x", '{"progress": 1}')
    events, said = [], []
    w.install(["p1"], log=said.append, progress=events.append)
    assert b.ran() == ["one", "two"]
    plan = next(e for e in events if e["event"] == "plan")
    assert [(p["n"], p["kind"], p["unit"]) for p in plan["parts"]] == [(1, "build", "p1"), (2, "install", "p1")]
    assert [s["n"] for s in plan["parts"][0]["steps"]] == [1, 2] and plan["parts"][0]["total"] == 3, \
        "the plan numbers the parts, a build lists the steps it will run"
    parts = [(e["n"], e["of"], e["state"]) for e in events if e["event"] == "part"]
    stepped = [(e["n"], e["of"], e["state"]) for e in events if e["event"] == "step"]
    items = {(e["step"], e["done"], e["total"]) for e in events if e["event"] == "items"}
    assert parts == [(1, 2, "start"), (1, 2, "done"), (2, 2, "start"), (2, 2, "done")]
    assert stepped == [(1, 3, "start"), (1, 3, "done"), (2, 3, "start"), (2, 3, "done")]
    assert {(1, 3, 3), (2, 3, 3)} <= items, "part x of y, each step's start and end, its items counted"
    assert not any("@@nsm" in x for x in said), "the markers stay out of the log"
    fr = [e["fraction"] for e in events]
    assert all(b_ >= a_ for a_, b_ in zip(fr, fr[1:])) and fr[-1] == 1.0 and events[-1]["event"] == "done", \
        "the fraction only grows and ends at 1"
    stamp = b.stamp()
    assert steps.expected(b.ctx(), stamp)[0] == float(stamp["steps"][0]["seconds"]), \
        "a step's expected time is its last time in the stamp"
    measured = {"p1": {"seconds": {products.step_name(b.steps[2]): 123}}}
    write(w.mod, {"measured.json": json.dumps(measured)})
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"]["measured"] = "measured.json"
    doc["packs"][0]["steps"][1]["seconds"] = 7
    w.save(doc)
    assert steps.expected(b.ctx(), {}) == [steps.DEFAULT_SECONDS, 7.0, 123.0], \
        "with no stamp, the measured time, else the step's own seconds, else the default"
    # cancel: step two sleeps; cancelling kills it, keeps step one, leaves the game as it was
    installed = snapshot(w.game)
    b.sheet("x", '{"progress": 2}')
    cancel = threading.Event()
    os.environ["FAKE_STEP_SLEEP"] = "two:60"
    threading.Timer(2.0, cancel.set).start()
    t0 = time.monotonic()
    events = []
    try:
        expect(CANCELLED, w.install, ["p1"], cancel=cancel, progress=events.append)
    finally:
        del os.environ["FAKE_STEP_SLEEP"]
    stamp = b.stamp()
    assert time.monotonic() - t0 < 30 and snapshot(w.game) == installed
    assert stamp["steps"][0]["done"] and not stamp["steps"][1]["done"], \
        "cancel stops the running step at once, keeps the finished ones, the game untouched"
    assert events[-1]["event"] == "done" and events[-1]["cancelled"] and not events[-1]["ok"]
    b.ran()
    events = []
    w.install(["p1"], progress=events.append)
    assert b.ran() == ["two"], "after a cancel the next build goes on from the step that was stopped"
    started = [(e["n"], e["of"]) for e in events if e["event"] == "step" and e["state"] == "start"]
    assert started == [(2, 3)], "a resumed build counts its steps in the whole list (step 2 of 3, not of 1)"


def test_declared_and_reported_reads(b):
    """A step that isn't traced (a .NET converter): its declared reads (a game's paks by size and time) and the files
    it reports with @@nsm read lines make it stale; a file new to a pattern does too."""
    w = b.w
    write(w.src1, {"a.pak": b"pak a", "extra.dat": b"one"})
    b.set_steps([{"run": ["{python}", "fake/untraced.py", "{build}", "{source}"], "reads": ["{source}/*.pak"],
                  "seconds": 5}])
    b.build()
    rec = b.stamp()["steps"][0]
    assert set(rec["reads"]["source"]) == {"a.pak", "extra.dat"} and "fake/untraced.py" not in rec["reads"].get(
        "product", {}), "declared and reported reads are stamped; an untraced step's own script only if declared"
    assert b.state()["current"] is True
    (w.src1 / "a.pak").write_bytes(b"pak a, patched")
    st = b.state()
    assert st["current"] is False and "a.pak changed" in st["why"], "a game file read changed: stale"
    b.build()
    write(w.src1, {"b.pak": b"pak b"})
    st = b.state()
    assert st["current"] is False and "b.pak is new" in st["why"], "a new file its pattern matches: stale"
    b.build()
    assert (b.d / "untraced.user.2").read_bytes() == b"paks 2 one"
    (w.src1 / "extra.dat").write_bytes(b"two!")
    assert "extra.dat changed" in b.state()["why"], "a file it reported reading changed: stale"
    (w.src1 / "extra.dat").unlink()
    assert "extra.dat is gone" in b.state()["why"]


def test_writes(b):
    """A step may write only under its unit's built folders, or its own writes patterns."""
    w = b.w
    stray = {**step("stray", "x"), "run": step("stray", "x")["run"] + ["--to", "natives/stm/_Demo/p2"]}
    b.set_steps([step("one", "x"), stray])
    e = expect(FAILED, b.build)
    assert "step 2/2" in e.message and "outside where it may write" in e.message, "a write outside its unit fails"
    assert steps.unfinished(w.build, "p1") == [2]
    b.set_steps([step("one", "x"), {**step("stray", "x"), "run": step("stray", "x")["run"] + ["--to", "natives/_Stray"],
                                    "writes": ["natives/_Stray/*"]}])
    b.build()
    e = expect(CONFLICT, w.install, ["base", "p1"])
    assert "belong to no unit" in e.message, "a step's own writes are allowed; the install still refuses a stray file"


def test_a_pack_a_later_release_leaves_out(b):
    """Its files stay in the build, the packs that are left install; a file no stamp explains is refused before any step
    runs."""
    w = b.w
    b.set_steps([step("other", "y") | {"run": step("other", "y")["run"] + ["--to", "natives/stm/_Demo/p2"]}], unit="p2")
    w.install(["base", "p1", "p2"])
    w.uninstall(["p2"])
    kept = w.build / "natives/stm/_Demo/p2/other.user.2"
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    w.edit(packs=[p for p in doc["packs"] if p["id"] != "p2"])
    write(w.mod, {"sheets/x.json": '{"changed": 1}'})
    b.ran()
    w.install(["base", "p1"], sources=[f"p1={w.src1}"])
    assert b.ran() == ["one", "two"] and kept.is_file()

    write(w.mod, {"sheets/x.json": '{"changed": 2}'})
    write(w.build, {"natives/stm/_Demo/p2/nobodys.user.2": b"?"})
    e = expect(CONFLICT, w.install, ["base", "p1"], sources=[f"p1={w.src1}"])
    assert e.details["files"] == ["natives/stm/_Demo/p2/nobodys.user.2"] and b.ran() == []


def test_core_steps_and_status(b):
    """A core built from the target game itself (the DMC5 chassis's select screen): its steps read {target}."""
    w = b.w
    write(w.game, {"natives/ui/ui2121.gui": b"the game's own screen"})
    write(w.mod, {"fake/forge.py": "import sys, pathlib\n"
                  "src = pathlib.Path(sys.argv[1]) / 'natives/ui/ui2121.gui'\n"
                  "out = pathlib.Path(sys.argv[2]) / 'natives/ui/ui2100/ui2100.gui'\n"
                  "out.parent.mkdir(parents=True, exist_ok=True)\n"
                  "out.write_bytes(b'made from ' + src.read_bytes())\n"})
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["core"]["files"].append({"built": "natives/ui/ui2100"})
    doc["core"]["steps"] = [{"name": "forge", "run": ["{python}", "fake/forge.py", "{target}", "{build}"],
                             "reads": ["{target}/natives/ui/ui2121.gui", "fake/forge.py"]}]
    w.save(doc)
    s = w.status()
    core = s["units"][0]
    assert core["build"]["current"] is False and core["build"]["why"] == "not built yet" and not core["built"]
    w.install(["base"])
    assert (w.game / "natives/ui/ui2100/ui2100.gui").read_bytes() == b"made from the game's own screen"
    s = w.status()
    assert s["units"][0]["build"]["current"] is True and s["build"]["sameDrive"], "status: the core's build is current"
    p1 = next(u for u in s["units"] if u["unit"] == "p1")
    assert p1["build"]["current"] is False and p1["build"]["why"] == "not built yet"
    (w.game / "natives/ui/ui2121.gui").write_bytes(b"patched screen")
    s = w.status()
    assert s["units"][0]["build"]["current"] is False and "ui2121.gui changed" in s["units"][0]["build"]["why"]
    s = engine.status(w.product, game_dir=w.tmp / "nowhere", build=w.build)
    assert s["units"][0]["build"]["current"] is None and "Target Game not found" in s["units"][0]["build"]["why"], \
        "status without the game: can't tell, never fails"


def test_space_and_folder(b, monkeypatch):
    """A build's free space is checked before it starts (measured sizes); the build folder goes on the game's drive."""
    w = b.w
    write(w.mod, {"measured.json": json.dumps({"p1": {"bytes": 5 << 30}})})
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"]["measured"] = "measured.json"
    w.save(doc)
    monkeypatch.setattr(engine, "free_bytes", lambda path: 3 << 30)
    e = expect(NO_SPACE, w.install, ["base", "p1"])
    assert "building Pack One" in e.message and not w.build.exists() and b.ran() == [], \
        "no room for the measured size: refused before anything is built"
    local = w.tmp / "LocalAppData" / "DemoMod"
    drives = {"local": "C:", "game": "D:"}
    monkeypatch.setattr(F, "drive", lambda p: drives["local"] if str(p).startswith(str(w.tmp / "LocalAppData"))
                        else drives["game"])
    assert steps.data_folder(w.product, w.game) == Path("D:\\") / "DemoMod", "the game on another drive: there"
    assert steps.data_folder(w.product, None) == local, "the game not found: %LOCALAPPDATA%"
    (local / "build").mkdir(parents=True)
    assert steps.data_folder(w.product, w.game) == local, "a build already in %LOCALAPPDATA% stays there"
    drives["game"] = "C:"
    (local / "build").rmdir()
    assert steps.data_folder(w.product, w.game) == local, "the game on the same drive: %LOCALAPPDATA%"


def test_build_command_and_record(b):
    """engine.build (nsm-install build): builds without installing, --full, --record-times into build.measured."""
    w = b.w
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"]["measured"] = "measured.json"
    w.save(doc)
    before = snapshot(w.game)
    r = engine.build(w.product, game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"])
    assert [u["ran"] for u in r["units"]] == [[1, 2, 3]] and snapshot(w.game) == before and b.ran()
    r = engine.build(w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"])
    assert r["units"][0]["ran"] == [] and b.ran() == [], "a current unit isn't rebuilt"
    r = engine.build(w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"], full=True,
                     record_times=True)
    m = json.loads((w.mod / "measured.json").read_text(encoding="utf-8"))["p1"]
    assert r["units"][0]["ran"] == [1, 2, 3] and set(m["seconds"]) == {products.step_name(s) for s in b.steps}
    assert m["bytes"] == steps.unit_bytes(w.build, w.product.unit("p1")) > 0, "the reference times and size"
    expect(USAGE, engine.build, w.product, ["base"], game_dir=w.game, build=w.build)
    expect(MISSING, engine.build, w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.tmp / 'no'}"])


def test_step_rules(world):
    """The product file's rules for steps (product.step_errors)."""
    w = world
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["core"]["steps"] = [{"run": ["{python}", "x.py", "{source}"]}, {"run": ["tool.exe", "{nope}"]},
                            {"run": ["tool.exe", "{build}"], "trace": True}, {"run": ["tool.exe", "{nope}"]},
                            {"run": ["a.exe"], "reads": ["{elsewhere}/x"]}]
    problems = products.check(doc)
    assert any("{elsewhere}/x" in p for p in problems), "a read's root is checked by the schema"
    doc["core"]["steps"].pop()
    problems = products.check(doc)
    assert any("{source}" in p and "no sourceGame" in p for p in problems)
    assert any("{nope}" in p and "not a placeholder" in p for p in problems)
    assert any("traced step runs {python}" in p for p in problems)
    assert any("same command line" in p for p in problems)
    assert products.step_name({"run": ["{python}", "tools/convert.py", "--out", "{build}", "--fast"]}) == "convert.py --fast"


def test_protocol_and_tracer(tmp_path, monkeypatch):
    """The @@nsm lines (protocol.py) and the tracer's report (trace.py), as a step's process prints them."""
    import subprocess
    import sys
    from nsm_installer import protocol
    assert protocol.parse('@@nsm {"tick": 1, "what": "x"}') == {"tick": 1, "what": "x"}
    assert protocol.parse("@@nsm not json") is None and protocol.parse("hello") is None
    assert protocol.parse("@@nsm [1]") is None
    (tmp_path / "data.txt").write_text("hi", encoding="utf-8")
    (tmp_path / "s.py").write_text("import os, sys\nopen('data.txt').read()\nos.path.exists('maybe.txt')\n"
                                   "os.listdir('.')\nopen('out.txt', 'w').write('x')\n"
                                   "from nsm_installer import protocol\nprotocol.items(2, 'x')\nsys.exit(4)\n",
                                   encoding="utf-8")
    p = subprocess.run([sys.executable, "-m", "nsm_installer.trace", "s.py"], cwd=tmp_path, capture_output=True,
                       text=True, env={**os.environ, "NSM_PROGRESS": "1"})
    marks = [m for line in p.stdout.splitlines() if (m := protocol.parse(line))]
    assert p.returncode == 4 and marks[0] == {"items": 2, "what": "x"}
    got = marks[-1]
    names = {Path(x).name for x in got["read"]}
    assert {"s.py", "data.txt", "maybe.txt"} <= names and "out.txt" not in names
    assert str(tmp_path) in got["listed"] and not any("nsm_installer" in x for x in got["read"]), \
        "what it read, checked and listed; not what it wrote, nor the installer's own modules"


def test_command_line_build(b):
    """nsm-install build --events and status, as processes."""
    from test_cli import run
    w = b.w
    args = ["--game-dir", str(w.game), "--build", str(w.build), "--source", f"p1={w.src1}"]
    p = run(w, "build", "--events", *args)
    lines = [json.loads(x) for x in p.stdout.splitlines()]
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines[0]["event"] == "plan" and lines[-1]["event"] == "result" and lines[-1]["ok"]
    assert {"step", "items", "part", "done"} <= {x["event"] for x in lines}
    p = run(w, "status", *args)
    assert p.returncode == 0 and "current build" in p.stdout, p.stdout
    b.sheet("y", '{"y": 2}')
    p = run(w, "status", *args)
    assert "build stale" in p.stdout and "sheets/y.json changed" in p.stdout, p.stdout
    p = run(w, "build", "p1", *args)
    assert p.returncode == 0 and "steps 2 ran" in p.stdout, p.stdout + p.stderr


def test_a_packaged_trace_keeps_the_products_files(tmp_path, monkeypatch, capfd):
    """Packaged, sys.prefix is the package's folder, which holds files/app/ (the product's, DESIGN #20): the tracer
    keeps what a step reads there, and leaves out Python's own files and files/lib/ (issue #19: an update reused a
    stale build)."""
    import sys
    from nsm_installer import protocol, trace
    pkg = tmp_path / "Mod"
    app, lib, py = pkg / "files" / "app", pkg / "files" / "lib", pkg / "files" / "python"
    monkeypatch.setattr(sys, "prefix", str(pkg))
    monkeypatch.setattr(sys, "base_prefix", str(pkg))
    monkeypatch.setattr(sys, "exec_prefix", str(pkg))
    monkeypatch.setenv("NSM_PRODUCT_ROOT", str(app))
    monkeypatch.setattr(trace, "reads", {str(app / "tools" / "step.py"), str(app / "sheets" / "a.json"),
                                         str(py / "python314.zip" / "json" / "__init__.py"),
                                         str(lib / "numpy" / "core.py"), str(tmp_path / "game" / "a.pak")})
    monkeypatch.setattr(trace, "listed", {str(app / "sheets"), str(lib)})
    trace.report()
    got = [m for line in capfd.readouterr().out.splitlines() if (m := protocol.parse(line))][-1]
    mine = sorted(p for p in got["read"] if p.startswith(str(tmp_path)))     # not this test run's own modules
    assert mine == sorted([str(app / "sheets" / "a.json"), str(app / "tools" / "step.py"),
                           str(tmp_path / "game" / "a.pak")]), mine
    assert got["listed"] == [str(app / "sheets")]


def test_declared_reads_skip_python_and_git_caches(b):
    """#35: a declared pattern over the product's tools (tools/**) doesn't match the __pycache__ a Python step writes
    beside them, or .git: the build stays current after the step has run."""
    w = b.w
    b.set_steps([{"run": ["{python}", "fake/untraced.py", "{build}", "{source}"], "reads": ["fake/**"], "seconds": 5}])
    b.build()
    assert b.state()["current"] is True
    write(w.product.root, {"fake/__pycache__/untraced.cpython-313.pyc": b"pyc", "fake/.git/HEAD": b"ref"})
    assert b.state()["current"] is True, "caches beside the tools are not reads"
    write(w.product.root, {"fake/helper.py": b"x = 1"})
    st = b.state()
    assert st["current"] is False and "fake/helper.py is new" in st["why"], "a real new file still is"


def test_walk_keys_gives_what_walk_and_stat_key_give(tmp_path):
    """#45: the build folder read from its folders' own lists is the same as asking for each file."""
    write(tmp_path, {"a.txt": b"1", "x/b.bin": b"22", "x/y/c.bin": b"", f"x/d{F.TMP}": b"half"})
    (tmp_path / "empty").mkdir()
    assert F.walk_keys(tmp_path) == {rel: F.stat_key(p) for rel, p in F.walk(tmp_path, tmp_path).items()}
    assert sorted(F.walk_keys(tmp_path)) == ["a.txt", "x/b.bin", "x/y/c.bin"] and F.walk_keys(tmp_path / "none") == {}


def test_waits_compares_two_records_once(monkeypatch):
    """#45: kept between calls (seen), and worked out again for a step with a new record."""
    asked = []
    monkeypatch.setattr(steps, "depends", lambda later, earlier: asked.append((later["n"], earlier["n"])) or
                        later["n"] == 2)
    todo, seen = [{"run": [x]} for x in "abc"], {}
    known = {i: {"n": i} for i in range(3)}
    want = [set(), set(), {0, 1}]
    assert steps.waits(todo, known, None, seen) == steps.waits(todo, known, None, seen) == want and len(asked) == 3
    known[1] = {"n": 2}
    assert steps.waits(todo, known, None, seen) == [set(), {0}, {0, 1}] and len(asked) == 5


def test_measured_waits_wait_for_a_step_they_never_had():
    """#60 (REmix #2711): a first build goes by the reference build's measured waits; a step added to the recipe since
    is unknown to them, so a later step waits for it (as for any step with no record), not as if it were independent."""
    steps_ = [{"name": n, "run": ["x", n]} for n in ("a", "b", "c", "d")]
    measured = {"a": [], "c": ["a"], "d": []}       # recorded before b was in the recipe
    w = steps.waits(steps_, {}, measured)
    assert w[2] == {0, 1}, "c: a by the measured waits, and b, which they never had"
    assert w[3] == {1}, "d waits for nothing the reference build had, only for b"
    assert w[1] == {0}, "b itself is unknown: it waits for every earlier step"


def test_a_build_of_chosen_steps(b):
    """#65, DESIGN #24: only the chosen steps that are stale run, with the stale earlier steps they wait for; a later
    step that uses what one of them rewrote is left not done (stale, the unit unfinished) for the next build."""
    from test_cli import run
    w = b.w
    names = [products.step_name(s) for s in b.steps]
    b.build()
    b.ran()
    b.sheet("x", '{"x": 1}')
    b.sheet("z", '{"z": 1}')
    assert b.state()["stale"] == [1, 2, 3]
    b.build(only=[names[2]])
    assert b.ran() == ["three"] and b.state()["stale"] == [1, 2], "a chosen step alone: the other stale ones stay so"
    b.build(only=[names[1]])
    assert b.ran() == ["one", "two"] and b.state()["current"] is True, "a chosen step's stale earlier step runs first"
    b.build(only=[names[0], names[2]])
    assert b.ran() == [], "chosen steps that are current: nothing runs"
    b.sheet("x", '{"x": 2}')
    stamp = b.build(only=[names[0]])
    st = b.state()
    assert b.ran() == ["one"] and stamp["left"] == [2] and st["stale"] == [2] and "chosen steps" in st["why"]
    assert steps.unfinished(w.build, "p1") == [2], "a step using what a chosen step rewrote is left not done"
    assert "two {\"x\": 2}" not in (b.d / "two.user.2").read_text(encoding="utf-8")
    b.build()
    assert b.ran() == ["two"] and b.state()["current"] is True, "the next build runs it"
    e = expect(USAGE, b.build, only=["no such step"])
    assert "no step named" in e.message
    b.sheet("z", '{"z": 2}')
    b.sheet("y", '{"y": 2}')
    args = ["--game-dir", str(w.game), "--build", str(w.build), "--source", f"p1={w.src1}"]
    p = run(w, "build", "p1", "--step", f"p1={names[2]}", *args)
    assert p.returncode == 0 and "steps 3 ran" in p.stdout and b.ran() == ["three"], p.stdout + p.stderr
    p = run(w, "build", "p1", "--step", "p2=x", *args)
    assert p.returncode != 0 and "doesn't build" in (p.stdout + p.stderr)
    b.build()
    b.ran()
    b.sheet("x", '{"x": 3}')
    b.sheet("y", '{"y": 3}')
    b.build(only=[names[1]], as_built=True)
    st = b.state()
    assert b.ran() == ["two"] and st["stale"] == [1, 2], \
        "inputs as built: the stale earlier step is kept as built, and the chosen one stays stale through it"
    assert "two {\"y\": 3}" in (b.d / "two.user.2").read_text(encoding="utf-8")
    (b.d / "one.user.2").unlink()
    b.build(only=[names[1]], as_built=True)
    assert b.ran() == ["one", "two"] and b.state()["current"] is True, "an earlier step whose files are gone runs"
    p = run(w, "build", "p1", "--step", f"p1={names[2]}", "--as-built", *args)
    assert p.returncode == 0, p.stdout + p.stderr
    shutil.rmtree(w.build)
    stamp = b.build(only=[names[0]])
    st = b.state()
    assert b.ran() == ["one"] and stamp["left"] == [2, 3] and st["stale"] == [2, 3] and "not built yet" in st["why"], \
        "a unit not built: the chosen steps and those they wait for (no record or measured waits: every earlier one)"
    b.build(only=[names[1]])
    assert b.ran() == ["two"] and b.state()["stale"] == [3]
