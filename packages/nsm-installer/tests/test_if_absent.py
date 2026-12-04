"""Issue #28: a shipped files item's ifAbsent, for a third-party piece other mods also ship (reframework-d2d): installed
only where nothing is, a copy already there left alone (no conflict, not ours), and once another mod changes ours it
is theirs: a reinstall, an uninstall and status leave it alone."""
import json

from conftest import PRODUCT, tree, write
from nsm_installer import product as products

D2D = {"d2d.lua": "-- d2d 1.4.1", "d2d.dll": "dll 1.4.1"}


def with_d2d(w):
    write(w.mod / "third_party" / "d2d", D2D)
    core = json.loads(json.dumps(PRODUCT["core"]))
    core["files"].append({"from": "third_party/d2d", "to": "reframework/autorun", "include": ["d2d.*"],
                          "ifAbsent": True})
    w.edit(core=core)
    w.reframework()


def test_validates(world):
    with_d2d(world)
    assert products.check(json.loads((world.mod / "nsm-product.json").read_text(encoding="utf-8"))) == []


def test_installed_when_absent_and_removed_on_uninstall(world):
    w = world
    with_d2d(w)
    before = tree(w.game)
    r = w.install(["base"])
    assert "leftAlone" not in r["units"][0]
    assert (w.game / "reframework/autorun/d2d.lua").read_text(encoding="utf-8") == "-- d2d 1.4.1"
    assert "reframework/autorun/d2d.dll" in {f["path"] for f in w.record("base")["files"]}
    w.uninstall(["base"])
    assert tree(w.game) == before


def test_a_copy_already_there_is_left_alone(world):
    w = world
    with_d2d(w)
    write(w.game, {"reframework/autorun/d2d.lua": "-- another mod's d2d 1.5"})
    r = w.install(["base"])             # no conflict, no --force
    assert r["units"][0]["leftAlone"] == ["reframework/autorun/d2d.lua"] and r["units"][0]["safetyCopies"] == 0
    assert (w.game / "reframework/autorun/d2d.lua").read_text(encoding="utf-8") == "-- another mod's d2d 1.5"
    assert (w.game / "reframework/autorun/d2d.dll").read_text(encoding="utf-8") == "dll 1.4.1"
    paths = {f["path"] for f in w.record("base")["files"]}
    assert "reframework/autorun/d2d.lua" not in paths and "reframework/autorun/d2d.dll" in paths
    s = next(u for u in w.status()["units"] if u["unit"] == "base")
    assert s["leftAlone"] == ["reframework/autorun/d2d.lua"] and not s["changed"]
    w.install(["base"])                 # a reinstall leaves it alone too
    w.uninstall(["base"])
    assert (w.game / "reframework/autorun/d2d.lua").read_text(encoding="utf-8") == "-- another mod's d2d 1.5"
    assert not (w.game / "reframework/autorun/d2d.dll").exists()


def test_ours_changed_by_another_mod_is_handed_over(world):
    w = world
    with_d2d(w)
    w.install(["base"])
    write(w.game, {"reframework/autorun/d2d.dll": "dll 1.5 from another mod"})
    s = w.status()
    base = next(u for u in s["units"] if u["unit"] == "base")
    assert base["leftAlone"] == ["reframework/autorun/d2d.dll"] and not base["changed"]
    assert not any("changed" in p for p in s["problems"])
    r = w.install(["base"])             # no conflict; it is the other mod's now, off our record
    assert r["units"][0]["leftAlone"] == ["reframework/autorun/d2d.dll"]
    assert "reframework/autorun/d2d.dll" not in {f["path"] for f in w.record("base")["files"]}
    assert (w.game / "reframework/autorun/d2d.dll").read_text(encoding="utf-8") == "dll 1.5 from another mod"
    w.uninstall(["base"])
    assert (w.game / "reframework/autorun/d2d.dll").read_text(encoding="utf-8") == "dll 1.5 from another mod"


def test_handed_over_does_not_refuse_an_uninstall(world):
    w = world
    with_d2d(w)
    w.install(["base"])
    write(w.game, {"reframework/autorun/d2d.lua": "-- updated by another mod"})
    r = w.uninstall(["base"])           # not "changed since install": no --keep-changed needed
    assert "reframework/autorun/d2d.lua" in r["units"][0]["kept"]
    assert (w.game / "reframework/autorun/d2d.lua").read_text(encoding="utf-8") == "-- updated by another mod"
    assert not (w.game / "reframework/autorun/demo_main.lua").exists()


def test_a_file_not_if_absent_still_refuses(world):
    from conftest import expect
    from nsm_installer.errors import CONFLICT
    w = world
    with_d2d(w)
    write(w.game, {"reframework/autorun/demo_main.lua": "-- a hand copy"})
    expect(CONFLICT, w.install, ["base"])
