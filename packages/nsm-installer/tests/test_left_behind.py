"""An update and the packs it leaves as they are (issue #48, DESIGN #21): a pack at or above its worksWithFrom stays;
an older one refuses the install with the list (exit 10) unless accepted, and is then uninstalled only after the build
succeeded. A pack never goes in over an older core."""
import json

import pytest

from conftest import P2_FILES, PRODUCT, expect, write
from nsm_installer import engine, steps
from nsm_installer.errors import FAILED, LEAVES


def release(w, version, p1=None, p2=None):
    """The product file as a new release: its version, each pack's worksWithFrom (None: left out)."""
    packs = [dict(p) for p in PRODUCT["packs"]]
    for p, wwf in zip(packs, (p1, p2)):
        if wwf:
            p["worksWithFrom"] = wwf
    w.edit(version=version, packs=packs)


@pytest.fixture
def both(world):
    """Core and both packs installed at 1.0.0."""
    world.reframework()
    write(world.build, P2_FILES)
    world.install()
    assert world.record("p2")["productVersion"] == "1.0.0"
    return world


def test_a_pack_new_enough_stays(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.0.0")
    r = w.install(["base", "p1"])
    assert r["removals"] == [] and w.record("p2")["productVersion"] == "1.0.0"
    assert (w.game / "reframework/data/demo/p2/pack.json").is_file()


def test_no_works_with_from_means_any_version(both):
    w = both
    release(w, "2.0.0")
    assert w.install(["base", "p1"])["removals"] == []
    assert w.record("p2")


def test_an_older_pack_refuses_with_the_list_and_writes_nothing(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.1.0")
    before = w.record("base")
    e = expect(LEAVES, w.install, ["base", "p1"])
    assert [(r["unit"], r["reason"], r["version"]) for r in e.details["removals"]] == [("p2", "notSelected", "1.0.0")]
    assert w.record("base") == before and w.record("p2")["productVersion"] == "1.0.0"
    dry = w.install(["base", "p1"], dry_run=True)       # a dry run lists them without refusing
    assert [r["unit"] for r in dry["removals"]] == ["p2"]


def test_accepted_it_goes_after_the_build_and_player_data_stays(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.1.0")
    save = w.game / "reframework/data/demo/scores.json"
    save.write_text("{}", encoding="utf-8")
    r = w.install(["base", "p1"], accept_removals=True)
    assert [x["unit"] for x in r["removed"]] == ["p2"]
    assert not (w.game / "reframework/data/nsm/demo/p2.json").exists()
    assert not (w.game / "reframework/data/demo/p2/pack.json").exists()
    assert save.is_file() and w.record("p1")["productVersion"] == "1.1.0"
    index = json.loads((w.game / "reframework/data/demo/packs.json").read_text(encoding="utf-8"))
    assert index["packs"] == ["p1"]


def test_its_game_missing_is_said(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.1.0")
    (w.src2 / "src2.exe").unlink()
    e = expect(LEAVES, engine.install, w.product, ["base", "p1"], **w.kw(sources=[f"p1={w.src1}"]))
    assert e.details["removals"][0]["reason"] == "sourceMissing"


def test_a_pack_the_release_lacks_is_listed(both):
    w = both
    w.edit(version="1.1.0", packs=[dict(PRODUCT["packs"][0])])
    e = expect(LEAVES, engine.install, w.product, ["base", "p1"], **w.kw(sources=[f"p1={w.src1}"]))
    assert e.details["removals"][0]["reason"] == "notInRelease"


def test_changed_files_stay(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.1.0")
    mine = w.game / "reframework/data/demo/p2/pack.json"
    mine.write_text('{"edited": 1}', encoding="utf-8")
    e = expect(LEAVES, w.install, ["base", "p1"])
    assert e.details["removals"][0]["changed"] == ["reframework/data/demo/p2/pack.json"]
    w.install(["base", "p1"], accept_removals=True)
    assert mine.read_text(encoding="utf-8") == '{"edited": 1}'
    assert not (w.game / "natives/stm/_Demo/p2/Weapon/b.user.2").exists()


def test_a_failed_build_removes_nothing(both, monkeypatch):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.1.0")
    packs = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))["packs"]
    packs[0]["steps"] = [{"run": ["{python}", "-c", "raise SystemExit(3)"]}]
    w.edit(packs=packs)
    import shutil
    for root in ("natives/stm/_Demo/p1", "natives/stm/streaming/_Demo/p1", "reframework/data/demo/p1"):
        shutil.rmtree(w.build / root)       # not built by hand any more: its steps run
    e = expect(FAILED, w.install, ["base", "p1"], accept_removals=True)
    assert "step 1" in e.message
    assert w.record("p2")["productVersion"] == "1.0.0" and (w.game / "reframework/data/demo/p2/pack.json").is_file()
    assert steps.unfinished(w.build, "p1") == [1]


def test_a_pack_never_goes_in_over_an_older_core(both):
    w = both
    release(w, "1.1.0", p1="1.0.0", p2="1.0.0")
    r = w.install(["p1"])
    assert {u["unit"] for u in r["units"]} == {"base", "p1"}
    assert w.record("base")["productVersion"] == "1.1.0"


def test_status_gives_size_and_works_with_from(both):
    w = both
    release(w, "1.1.0", p1="1.0.0")
    p1 = next(u for u in w.status()["units"] if u["unit"] == "p1")
    assert p1["worksWithFrom"] == "1.0.0" and "bytes" in p1


def test_works_with_from_newer_than_the_release_is_refused(world):
    from nsm_installer import product
    doc = json.loads(json.dumps(PRODUCT))
    doc["packs"][0]["worksWithFrom"] = "1.2.0"
    assert any("newer than the product's version" in p for p in product.check(doc))
