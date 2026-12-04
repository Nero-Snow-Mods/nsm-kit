"""Issue #32: a built item's include, for packs that build into one shared game folder by file name (the DMC5 packs'
Wwise banks natives/x64/sound/wwise/chassis_<id>_*): each pack owns only its matching files there."""
import json

from conftest import PRODUCT, P2_FILES, write
from nsm_installer import engine, product as products

BANKS = "natives/x64/sound/wwise"
P1_BANKS = {f"{BANKS}/chassis_p1_a.bnk": b"p1a", f"{BANKS}/chassis_p1_b.bnk": b"p1b"}
P2_BANKS = {f"{BANKS}/chassis_p2_a.bnk": b"p2a"}


def shared(w):
    pf = PRODUCT["packFiles"] + [{"built": BANKS, "include": ["chassis_{unit}_*"]}]
    w.edit(packFiles=pf)
    write(w.build, {**P2_FILES, **P1_BANKS, **P2_BANKS})
    w.reframework()


def test_validates_and_refuses_an_overlap(world):
    doc = json.loads(json.dumps(PRODUCT))
    doc["packFiles"] = doc["packFiles"] + [{"built": BANKS, "include": ["chassis_{unit}_*"]}]
    assert products.check(doc) == []
    doc["packFiles"][-1] = {"built": BANKS}             # the same root, no include: both packs would own everything
    assert any("overlap" in e for e in products.check(doc))
    doc["packFiles"][-1] = {"built": "natives/stm/_Demo"}   # around another root
    assert any("overlap" in e for e in products.check(doc))


def test_each_pack_owns_its_own_files(world):
    w = world
    shared(w)
    p1, p2 = w.product.packs["p1"], w.product.packs["p2"]
    assert set(P1_BANKS) <= set(p1.files(w.build)) and not set(P2_BANKS) & set(p1.files(w.build))
    assert set(P2_BANKS) <= set(p2.files(w.build))
    assert p1.owns_built(f"{BANKS}/chassis_p1_a.bnk") and not p1.owns_built(f"{BANKS}/chassis_p2_a.bnk")
    w.install()
    assert all((w.game / rel).is_file() for rel in {**P1_BANKS, **P2_BANKS})
    paths = {f["path"] for f in w.record("p1")["files"]}
    assert set(P1_BANKS) <= paths and not set(P2_BANKS) & paths
    w.uninstall(["p1"])
    assert not any((w.game / rel).exists() for rel in P1_BANKS)
    assert all((w.game / rel).is_file() for rel in P2_BANKS)


def test_a_file_no_pattern_matches_is_unowned(world):
    w = world
    shared(w)
    write(w.build, {f"{BANKS}/someone_else.bnk": b"?"})
    assert engine.unowned(w.product, w.build) == [f"{BANKS}/someone_else.bnk"]


def test_delete_build_and_a_fresh_build_take_only_the_units_files(world):
    w = world
    shared(w)
    parts = {p.relative_to(w.build).as_posix() for p in w.product.packs["p1"].built_parts(w.build)}
    assert set(P1_BANKS) <= parts and not set(P2_BANKS) & parts and "natives/stm/_Demo/p1" in parts
    engine.delete_build(w.product, "p1", game_dir=w.game, build=w.build)
    assert not any((w.build / rel).exists() for rel in P1_BANKS)
    assert all((w.build / rel).is_file() for rel in P2_BANKS)
    assert not w.product.packs["p1"].has_files(w.build) and w.product.packs["p2"].has_files(w.build)
