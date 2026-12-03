"""DESIGN #13's rules, new in nsm-installer (from the DMC5 chassis's install core, decided 2026-12-03): a file not ours
replaced only with --force, kept as a safety copy and put back on uninstall; an older version never over a newer one;
shared files and never-loose files from the product file. And issue #3's case: the target game not installed."""
import json

from conftest import expect, snapshot, tree, write
from nsm_installer import engine, reframework as rf
from nsm_installer.errors import CONFLICT, FAILED, MISSING, NEWER


def test_not_ours_force_keeps_a_safety_copy(world):
    w = world
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/autorun/demo_main.lua").write_text("-- a hand copy", encoding="utf-8")
    before = tree(w.game)
    e = expect(CONFLICT, w.install, ["base"])
    assert e.details["conflicts"]["base"]["notOurs"] == ["reframework/autorun/demo_main.lua"] and tree(w.game) == before
    r = w.install(["base"], force=True)
    assert r["units"][0]["safetyCopies"] == 1
    assert (w.game / "reframework/autorun/demo_main.lua").read_text(encoding="utf-8") == "-- main"
    copy = w.game / "reframework/data/nsm/demo/backup/base/reframework/autorun/demo_main.lua"
    assert copy.read_text(encoding="utf-8") == "-- a hand copy"
    assert w.record("base")["restore"] == ["reframework/autorun/demo_main.lua"]
    s = w.status()
    assert next(u for u in s["units"] if u["unit"] == "base")["safetyCopies"] == ["reframework/autorun/demo_main.lua"]
    w.install(["base"])                 # a reinstall keeps the safety copy on record
    assert w.record("base")["restore"] == ["reframework/autorun/demo_main.lua"] and copy.is_file()
    r = w.uninstall(["base"])
    assert r["units"][0]["restored"] == ["reframework/autorun/demo_main.lua"]
    assert tree(w.game) == before


def test_safety_copy_put_back_when_install_fails(world, monkeypatch):
    from nsm_installer import files as F
    w = world
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/autorun/demo_main.lua").write_text("-- a hand copy", encoding="utf-8")
    before = tree(w.game)
    real, calls = F.copy_hashed, []

    def flaky(s, d):
        calls.append(d)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(s, d)

    monkeypatch.setattr(F, "copy_hashed", flaky)
    try:
        w.install(["base"], force=True)
        raise AssertionError("a failing copy raises")
    except OSError:
        pass
    assert tree(w.game) == before


def test_safety_copy_left_when_a_changed_file_is_kept(world):
    w = world
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/autorun/demo_main.lua").write_text("-- a hand copy", encoding="utf-8")
    w.install(["base"], force=True)
    (w.game / "reframework/autorun/demo_main.lua").write_text("-- edited after", encoding="utf-8")
    r = w.uninstall(["base"], keep_changed=True)
    u = r["units"][0]
    assert u["kept"] == ["reframework/autorun/demo_main.lua"] and u["restored"] == []
    assert u["safetyCopiesLeft"] and "backup" in u["safetyCopiesLeft"][0]
    assert (w.game / "reframework/autorun/demo_main.lua").read_text(encoding="utf-8") == "-- edited after"


def test_older_never_installs_over_newer(world):
    w = world
    w.reframework()
    w.edit(version="1.2.0")
    w.install()
    w.edit(version="1.1.9")
    before = snapshot(w.game)
    e = expect(NEWER, w.install)
    assert "1.2.0" in e.message and snapshot(w.game) == before
    s = w.status()
    assert s["newerInstalled"] and any("newer" in p for p in s["problems"])
    w.install(allow_older=True)
    assert w.record("p1")["productVersion"] == "1.1.9"
    w.edit(version="1.1.9")
    w.install()                         # the same version: a repair
    w.edit(version="2.0.0-beta.1")
    w.install()
    w.edit(version="2.0.0")
    w.install()                         # a release is newer than its pre-release
    w.edit(version="2.0.0-beta.1")
    expect(NEWER, w.install)
    w.uninstall(["all"])                # an older installer can still uninstall


def test_shared_and_never_loose(world):
    w = world
    w.reframework()
    w.edit(shared=[{"pattern": "natives/x64/ui/**/ui2121.gui.*", "what": "select screen"}],
           neverLoose=[{"pattern": "natives/x64/ui/**/ui4004.gui.*", "why": "hangs the game's loads"}])
    s = w.status()
    assert s["foreignShared"] == [] and s["neverLoose"] == []
    write(w.game, {"natives/x64/ui/gui/ui2100/gui/ui2121.gui.270020": b"another mod's select",
                   "natives/x64/ui/gui/ui4000/gui/ui4004.gui.270020": b"loose controls"})
    s = w.status()
    assert [f["path"] for f in s["foreignShared"]] == ["natives/x64/ui/gui/ui2100/gui/ui2121.gui.270020"]
    assert [f["path"] for f in s["neverLoose"]] == ["natives/x64/ui/gui/ui4000/gui/ui4004.gui.270020"]
    assert any("another mod's copy" in p for p in s["problems"]) and any("loose" in p for p in s["problems"])
    # our own copy of a shared file is not foreign; another's is "not ours" (force keeps a safety copy)
    w.edit(core={**json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))["core"],
                 "files": [{"from": "src/autorun", "to": "reframework/autorun", "include": ["demo_*.lua"]},
                           {"from": "ui", "to": "natives/x64/ui"}]})
    write(w.mod / "ui", {"gui/ui2100/gui/ui2121.gui.270020": b"our select"})
    e = expect(CONFLICT, w.install, ["base"])
    assert e.details["conflicts"]["base"]["notOurs"] == ["natives/x64/ui/gui/ui2100/gui/ui2121.gui.270020"]
    w.install(["base"], force=True)
    assert w.status()["foreignShared"] == []
    w.uninstall(["base"])
    assert (w.game / "natives/x64/ui/gui/ui2100/gui/ui2121.gui.270020").read_bytes() == b"another mod's select"
    # a unit that would install a never-loose file: refused before anything is written
    write(w.mod / "ui", {"gui/ui4000/gui/ui4004.gui.270020": b"ours"})
    (w.game / "natives/x64/ui/gui/ui4000/gui/ui4004.gui.270020").unlink()
    before = snapshot(w.game)
    e = expect(FAILED, w.install, ["base"], force=True)
    assert "never be a loose file" in e.message and snapshot(w.game) == before


def test_target_game_not_installed(world):
    """Issue #3: status works and says so; every write is refused, naming the game, and nothing is written."""
    w = world
    nowhere = w.tmp / "NoGame"
    s = engine.status(w.product, game_dir=nowhere, build=w.build)
    assert s["game"]["found"] is False and s["game"]["path"] is None and s["game"]["title"] == "Target Game"
    assert s["game"]["tried"] == [str(nowhere)]
    assert [u["unit"] for u in s["units"]] == ["base", "p1", "p2"] and not any(u["installed"] for u in s["units"])
    assert s["reframework"]["installed"] is False
    assert any("Target Game wasn't found" in p for p in s["problems"])
    s = engine.status(w.product, build=w.build)         # nothing given, nothing found anywhere
    assert s["game"]["found"] is False
    for fn, args in ((engine.install, (None,)), (engine.uninstall, (["all"],))):
        e = expect(MISSING, fn, w.product, *args, game_dir=nowhere)
        assert "Target Game wasn't found" in e.message and "Locate" in e.message
    e = expect(MISSING, rf.reframework, w.product, game_dir=nowhere, folder=w.tmp)
    assert "wasn't found" in e.message
    assert not nowhere.exists()
