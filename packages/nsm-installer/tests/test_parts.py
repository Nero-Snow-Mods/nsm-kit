"""Parts of a pack a player picks (issue #50, REmix #2540): a part's steps run only when it is picked, the shared steps
get the pick in NSM_PARTS and rerun when it changes, the pick is remembered, a part left out leaves the build and the
game, a pick that isn't playable is refused before anything is built, changing it needs the source game (uninstalling
the pack doesn't). And REmix #2544: a step that read or listed another pack's built files reruns when they change,
come or go."""
import json

import pytest

from conftest import expect, write
from nsm_installer import engine, picks, product as products, steps
from nsm_installer.errors import MISSING, UNPLAYABLE, USAGE

STEP = """import os, sys
from pathlib import Path
out, name = Path(sys.argv[1]), sys.argv[2]
d = out / "natives/stm/_Demo/p1"
d.mkdir(parents=True, exist_ok=True)
log = Path(os.environ["FAKE_STEP_LOG"])
log.mkdir(exist_ok=True)
import time
(log / f"{time.time_ns():020d}-{name}").write_text(name, encoding="utf-8")
if name == "shared":
    (d / "table.user.2").write_text(os.environ.get("NSM_PARTS", "-") + os.environ.get("NSM_STEP_PARTS", ""), encoding="utf-8")
elif os.environ.get("NSM_STEP_PARTS", "x") not in ("x", "a", "b", "a,b"):
    sys.exit("a part step's NSM_STEP_PARTS: " + os.environ["NSM_STEP_PARTS"])
else:
    (d / f"{name}.user.2").write_text(name, encoding="utf-8")
"""

# a p2 step that reads p1's built table and lists p1's folders' parent (REmix's grab halves, #2544)
READER = """import os, sys
from pathlib import Path
out = Path(sys.argv[1])
d = out / "natives/stm/_Demo/p2"
d.mkdir(parents=True, exist_ok=True)
top = out / "natives/stm/_Demo"
names = sorted(os.listdir(top)) if top.is_dir() else []
t = out / "natives/stm/_Demo/p1/table.user.2"
got = t.read_text(encoding="utf-8") if t.is_file() else "none"
(d / "halves.user.2").write_text(got + " " + ",".join(names), encoding="utf-8")
"""


def run(name, parts=None):
    s = {"run": ["{python}", "fake/part_step.py", "{build}", name], "trace": True}
    if parts:
        s["parts"] = parts
    return s


class Parts:
    def __init__(self, w, monkeypatch):
        self.w = w
        w.build = w.tmp / "data" / "build"
        write(w.mod, {"fake/part_step.py": STEP, "fake/reader.py": READER})
        self.log = w.tmp / "ran"
        monkeypatch.setenv("FAKE_STEP_LOG", str(self.log))
        w.reframework()
        self.d = w.build / "natives/stm/_Demo/p1"
        self.set()

    def set(self, needs_b=None, p2_steps=None):
        doc = json.loads((self.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
        p1 = doc["packs"][0]
        p1["parts"] = [{"id": "a", "title": "Hero", "kind": "characters", "brings": ["Sword"]},
                       {"id": "b", "title": "Town", "kind": "stages",
                        **({"needs": needs_b} if needs_b else {})}]
        p1["steps"] = [run("a1", ["a"]), run("b1", ["b"]), run("ab", ["a", "b"]), run("shared")]
        if p2_steps:
            doc["packs"][1]["steps"] = p2_steps
        self.w.save(doc)

    def ran(self):
        out = [p.read_text(encoding="utf-8") for p in sorted(self.log.iterdir())] if self.log.exists() else []
        for p in self.log.glob("*"):
            p.unlink()
        return out

    def install(self, parts=None, **kw):
        return self.w.install(["base", "p1"], parts=parts, **kw)

    def files(self, where):
        return sorted(p.name for p in (where / "natives/stm/_Demo/p1").glob("*.user.2"))


@pytest.fixture
def pp(world, monkeypatch):
    return Parts(world, monkeypatch)


def test_every_part_is_the_whole_pack(pp):
    r = pp.install()
    assert pp.ran() == ["a1", "b1", "ab", "shared"]
    assert pp.files(pp.w.game) == ["a1.user.2", "ab.user.2", "b1.user.2", "table.user.2"]
    assert (pp.d / "table.user.2").read_text(encoding="utf-8") == "-", "every part: no NSM_PARTS"
    assert pp.w.record("p1")["parts"] is None
    assert next(u for u in r["units"] if u["unit"] == "p1")["parts"] is None
    pp.install({"p1": ["a", "b"]})          # every part named: the same, nothing to do
    assert pp.ran() == []


def test_a_part_alone_then_added_then_removed(pp):
    pp.install({"p1": ["a"]})
    assert pp.ran() == ["a1", "ab", "shared"]
    assert pp.files(pp.w.game) == ["a1.user.2", "ab.user.2", "table.user.2"]
    assert (pp.d / "table.user.2").read_text(encoding="utf-8") == "a"
    assert pp.w.record("p1")["parts"] == ["a"]
    pp.install()                            # remembered
    assert pp.ran() == [] and pp.w.record("p1")["parts"] == ["a"]
    pp.install({"p1": ["a", "b"]})          # b added: its step, then every later one (a step's files changed)
    assert pp.ran() == ["b1", "ab", "shared"]
    assert pp.files(pp.w.game) == ["a1.user.2", "ab.user.2", "b1.user.2", "table.user.2"]
    assert pp.w.record("p1")["parts"] is None
    pp.install({"p1": ["b"]})               # a removed: its files leave the build and the game
    assert pp.ran() == ["shared"]
    assert pp.files(pp.w.build) == pp.files(pp.w.game) == ["ab.user.2", "b1.user.2", "table.user.2"]
    assert (pp.w.game / "natives/stm/_Demo/p1/table.user.2").read_text(encoding="utf-8") == "b"


def test_bad_picks_are_refused(pp):
    expect(USAGE, pp.install, {"p1": ["c"]})
    expect(USAGE, pp.install, {"p1": []})
    expect(USAGE, pp.w.install, ["base", "p1"], parts={"p2": ["a"]})
    assert picks.parse(["p1=a, b", "p2=all"]) == {"p1": ["a", "b"], "p2": None}
    expect(USAGE, picks.parse, ["p1"])


def test_an_unplayable_pick_is_refused_before_anything_is_built(pp):
    pp.set(needs_b=[["p1/a", "p2"]])
    e = expect(UNPLAYABLE, pp.install, {"p1": ["b"]})
    assert e.details["unplayable"] == [{"unit": "p1", "part": "b", "title": "Town",
                                        "needs": ["Hero (Pack One)", "Pack Two"]}]
    assert pp.ran() == [] and not pp.d.exists()
    pp.install({"p1": ["a", "b"]})          # with what it needs
    pp.ran()
    write(pp.w.build, {"natives/stm/_Demo/p2/x.user.2": b"x", "reframework/data/demo/p2/pack.json": b"{}"})
    pp.w.install(["base", "p2"])
    pp.install({"p1": ["b"]})               # Pack Two installed: met
    assert pp.w.record("p1")["parts"] == ["b"]


def test_changing_the_pick_needs_the_source_game_uninstalling_doesnt(pp):
    pp.install({"p1": ["a"]})
    (pp.w.src1 / "src1.exe").unlink()
    e = expect(MISSING, engine.install, pp.w.product, ["base", "p1"], parts={"p1": ["a", "b"]},
               **pp.w.kw(sources=[f"p1={pp.w.src1}"]))
    assert e.details["repick"] and "Uninstalling the whole pack doesn't need it" in e.message
    pp.w.uninstall(["p1"])
    assert not (pp.w.game / "natives/stm/_Demo/p1").exists()


def test_status_lists_the_parts_with_their_measured_size(pp):
    doc = json.loads((pp.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["build"]["measured"] = "measured.json"
    pp.w.save(doc)
    pp.install({"p1": ["a"]})
    steps.record_times(pp.w.product, pp.w.build, [pp.w.product.unit("p1").choose(["a"])])
    m = json.loads((pp.w.mod / "measured.json").read_text(encoding="utf-8"))["p1"]
    assert set(m["stepBytes"]) == {"part_step.py a1", "part_step.py ab", "part_step.py shared"}
    s = pp.w.status()
    u = next(x for x in s["units"] if x["unit"] == "p1")
    assert u["picked"] == ["a"] and [p["id"] for p in u["parts"]] == ["a", "b"]
    a = u["parts"][0]
    assert a["kind"] == "characters" and a["brings"] == ["Sword"] and a["bytes"] == 4 and a["seconds"] is not None
    assert u["parts"][1]["bytes"] is None, "b1 never measured"
    assert u["shared"]["bytes"] == 1 and u["build"]["current"] is True


def test_the_product_file_checks_parts(pp):
    doc = json.loads((pp.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][0]["steps"][0]["parts"] = ["zz"]
    doc["packs"][0]["steps"][2]["parts"] = ["b"]
    doc["packs"][0]["parts"][1]["needs"] = [["p9/a"], ["p2/nope"]]
    errs = products.check(doc)
    assert any("step 1 is for part 'zz'" in e for e in errs)
    assert any("part 'a' has no step of its own" in e for e in errs)
    assert any("needs 'p9/a': no unit 'p9'" in e for e in errs)
    assert any("needs 'p2/nope': p2 has no part 'nope'" in e for e in errs)


def test_another_packs_build_changing_reruns_a_step_that_read_it(pp):
    """REmix #2544: p2's step reads p1's table and lists p1's folders' parent; p1 built after p2, rebuilt with another
    pick, or gone: p2's step is stale."""
    write(pp.w.mod, {})
    pp.set(p2_steps=[{"run": ["{python}", "fake/reader.py", "{build}"], "trace": True}])
    pp.w.install(["base", "p2"])
    halves = pp.w.build / "natives/stm/_Demo/p2/halves.user.2"
    assert halves.read_text(encoding="utf-8") == "none p2"
    ctx2 = lambda: steps.Context(pp.w.product, pp.w.product.unit("p2"), pp.w.build, pp.w.game, pp.w.src2)  # noqa
    assert steps.state(ctx2())["current"] is True
    bld = lambda parts=None: engine.build(pp.w.product, ["p1"], parts=parts,  # noqa: E731  (a build only: no follow)
                                          **pp.w.kw(sources=[f"p1={pp.w.src1}"]))
    bld()                                   # p1 comes: p2's listing changed, its table is new
    st = steps.state(ctx2())
    assert st["current"] is False and "is new" in st["why"]
    pp.w.install(["base", "p2"])
    assert halves.read_text(encoding="utf-8") == "- p1,p2"
    bld({"p1": ["a"]})                      # p1's table rewritten for another pick: changed
    st = steps.state(ctx2())
    assert st["current"] is False and "table.user.2 changed" in st["why"]
    pp.w.install(["base", "p2"])
    assert halves.read_text(encoding="utf-8") == "a p1,p2"
    assert steps.state(ctx2())["current"] is True


def test_a_dev_only_part_is_left_out_of_the_players_product_file(pp):
    """A part `released: false` is offered only in a --dev run; the player's product file has neither it nor what names
    it (a step's parts, another part's needs)."""
    from nsm_installer import packager
    doc = json.loads((pp.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][0]["parts"][1]["released"] = False
    doc["packs"][0]["parts"][0]["needs"] = [["p1/b", "base"]]
    pp.w.save(doc)
    assert [p["id"] for p in pp.w.product.unit("p1").parts] == ["a"]
    assert [p["id"] for p in products.load(pp.w.mod, dev=True).unit("p1").parts] == ["a", "b"]
    shipped = packager.shipped_doc(pp.w.product, [])
    p1 = shipped["packs"][0]
    assert [p["id"] for p in p1["parts"]] == ["a"] and p1["parts"][0]["needs"] == [["base"]]
    assert [s.get("parts") for s in p1["steps"]] == [["a"], ["a"], None], "b1 went with b"
    assert products.check(shipped) == []


def test_installing_a_pack_rebuilds_an_installed_one_that_reads_it(pp):
    """REmix #2544: p2 (installed) made its halves when p1 wasn't built; installing p1 rebuilds and reinstalls p2's
    stale step too, so the game gets halves for p1's character."""
    pp.set(p2_steps=[{"run": ["{python}", "fake/reader.py", "{build}"], "trace": True}])
    pp.w.install(["base", "p2"])
    halves = pp.w.game / "natives/stm/_Demo/p2/halves.user.2"
    assert halves.read_text(encoding="utf-8") == "none p2"
    r = pp.install()
    assert [u["unit"] for u in r["units"]] == ["base", "p1", "p2"]
    assert halves.read_text(encoding="utf-8") == "- p1,p2"
    assert pp.w.record("p2")["source"]["path"] == str(pp.w.src2)
    pp.install({"p1": ["b"]})               # p1 rebuilt for another pick: p2 follows
    assert halves.read_text(encoding="utf-8") == "b p1,p2"
    r = pp.install()                        # nothing changed: p2 isn't touched
    assert [u["unit"] for u in r["units"]] == ["base", "p1"]
