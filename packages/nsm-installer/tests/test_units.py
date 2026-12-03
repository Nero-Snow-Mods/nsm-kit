"""Install, status and uninstall of the core and a pack on a fake game: refusals that write nothing, files in the way,
changed files, purge, an unowned build file, a failure taken back, an install that died, an unknown unit, the lock.
Moved from REmix's tools/check/install_cases/units.py (REmix main 8dc7f3cf)."""
import json
import shutil

import pytest

from conftest import expect, snapshot
from nsm_installer import engine, files as F, game as G
from nsm_installer.errors import BUSY, CONFLICT, MISSING, NOT_INSTALLED, USAGE


def test_refusals_write_nothing(world):
    w = world
    before = snapshot(w.game)
    e = expect(MISSING, w.install)
    assert "REFramework" in e.message and snapshot(w.game) == before
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/autorun/other_mod.lua").write_text("-- someone else's", encoding="utf-8")
    before = snapshot(w.game)
    e = expect(MISSING, engine.install, w.product, None, **w.kw())    # no --source, no source game found
    assert "Source One" in e.message and snapshot(w.game) == before
    expect(MISSING, w.install, ["p1"])                                # a pack without the core
    expect(MISSING, w.install, ["p1"], build=w.tmp / "nobuild")       # a pack not built
    expect(USAGE, w.install, ["tgt"])                                 # the target game is not a unit
    assert snapshot(w.game) == before
    r = w.install(dry_run=True)
    assert snapshot(w.game) == before and [u["unit"] for u in r["units"]] == ["base", "p1"]


def test_dev_only_pack(world):
    """A pack with "released": false: a player's installer leaves it out of all and refuses it by name; a dev run
    treats it as any other (REmix DESIGN #94)."""
    w = world
    w.reframework()
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][1]["released"] = False
    w.save(doc)
    F.write_json(w.build / "reframework/data/demo/p2/pack.json", {"pack": "p2"})
    r = w.install(dry_run=True)
    assert [u["unit"] for u in r["units"]] == ["base", "p1"]
    e = expect(USAGE, w.install, ["p2"], dry_run=True)
    assert "in development" in e.message
    r = w.install(dry_run=True, dev=True)
    assert [u["unit"] for u in r["units"]] == ["base", "p1", "p2"]
    assert [u["unit"] for u in w.status()["units"]] == ["base", "p1"]
    assert [u["unit"] for u in w.status(dev=True)["units"]] == ["base", "p1", "p2"]


def test_install_status_uninstall(world):
    w = world
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/autorun/other_mod.lua").write_text("-- someone else's", encoding="utf-8")
    base_files = len(w.product.core.files(None))
    assert base_files == 4      # demo_*.lua and demo/**/*.lua only

    # the core alone: needs no source game, the index lists no pack
    r = w.install(["base"], sources=None)
    index = json.loads((w.game / "reframework/data/demo/packs.json").read_text(encoding="utf-8"))
    assert [u["unit"] for u in r["units"]] == ["base"] and index["packs"] == []
    assert not (w.game / "natives").exists() and not (w.game / "reframework/data/demo/p1").exists()
    s = w.status()
    units = {u["unit"]: u for u in s["units"]}
    assert units["base"]["installed"] and not units["p1"]["installed"] and s["index"]["inStep"] and not s["problems"]

    # install all
    r = w.install()
    assert [u["unit"] for u in r["units"]] == ["base", "p1"]
    index = json.loads((w.game / "reframework/data/demo/packs.json").read_text(encoding="utf-8"))
    assert index["packs"] == ["p1"] and index["titles"] == {"p1": "Pack One"} and "debug" not in index
    assert index["product"] == "demo" and index["dev"] is False
    assert (w.game / "natives/stm/_Demo/p1/Weapon/cat.user.2").read_bytes() == b"catalog"
    assert (w.game / "reframework/autorun/demo/chars/state.lua").exists()
    assert not (w.game / "reframework/autorun/readme.txt").exists()
    m = w.record("p1")
    assert m["state"] == "installed" and len(m["files"]) == 4 and m["source"]["path"] == str(w.src1)
    assert all(f["sha256"] for f in m["files"]) and "natives" in m["dirs"] and m["productVersion"] == "1.0.0"
    assert "reframework/data/demo/packs.json" not in [f["path"] for f in m["files"]]
    s = w.status()
    units = {u["unit"]: u for u in s["units"]}
    assert units["base"]["files"] == base_files and units["p1"]["complete"] and units["p1"]["sourceGame"]["found"]
    assert s["index"]["inStep"] and not s["problems"] and s["installedVersion"] == "1.0.0"

    # a file not ours in the way
    F.write_json(w.build / "natives/stm/_Demo/p1/new.user.2", "new")
    (w.game / "natives/stm/_Demo/p1/new.user.2").write_bytes(b"player's")
    before = snapshot(w.game)
    e = expect(CONFLICT, w.install, ["p1"])
    assert "notOurs" in e.details["conflicts"]["p1"] and snapshot(w.game) == before
    (w.game / "natives/stm/_Demo/p1/new.user.2").unlink()
    (w.build / "natives/stm/_Demo/p1/new.user.2").unlink()

    # a changed file, with the source game gone: uninstall needs no source game
    shutil.rmtree(w.src1)
    (w.game / "reframework/data/demo/p1/pack.json").write_text('{"edited": true}', encoding="utf-8")
    p1 = next(u for u in w.status()["units"] if u["unit"] == "p1")
    assert p1["changed"] == ["reframework/data/demo/p1/pack.json"] and not p1["sourceGame"]["found"]
    expect(MISSING, w.install, ["p1"])
    before = snapshot(w.game)
    expect(CONFLICT, w.uninstall, ["p1"])
    assert snapshot(w.game) == before
    w.uninstall(["p1"], keep_changed=True)
    assert (w.game / "reframework/data/demo/p1/pack.json").exists() and not (w.game / "natives").exists()
    assert not (w.game / "reframework/data/nsm/demo/p1.json").exists()
    assert json.loads((w.game / "reframework/data/demo/packs.json").read_text(encoding="utf-8"))["packs"] == []
    expect(NOT_INSTALLED, w.uninstall, ["p1"])

    # reinstall over a kept file needs --force
    w.src1.mkdir()
    (w.src1 / "src1.exe").write_bytes(b"exe")
    expect(CONFLICT, w.install, ["p1"])
    r = w.install(["p1"], force=True)
    assert r["units"][0]["overwrites"] == 1
    assert (w.game / "reframework/data/demo/p1/pack.json").read_bytes() == b'{"pack": "p1"}'
    r = w.install(["all"])
    assert all(u["reinstall"] for u in r["units"])

    # the whole mod: packs first, player data and other mods kept
    (w.game / "reframework/data/demo/scores.json").write_text("{}", encoding="utf-8")
    (w.game / "reframework/data/demo_logs").mkdir(parents=True)
    (w.game / "reframework/data/demo_logs/log.json").write_text("{}", encoding="utf-8")
    (w.game / "reframework/autorun/demo_keys.lua").write_text("-- edited", encoding="utf-8")
    expect(CONFLICT, w.uninstall, ["base"])
    assert (w.game / "natives").exists()
    w.uninstall(["base"], force=True)
    # the file kept by --keep-changed was not ours when --force replaced it: its safety copy is put back (DESIGN #13)
    assert sorted(snapshot(w.game)) == ["dinput8.dll", "game.exe", "reframework/autorun/other_mod.lua",
                                        "reframework/data/demo/p1/pack.json", "reframework/data/demo/scores.json",
                                        "reframework/data/demo_logs/log.json"]
    assert (w.game / "reframework/data/demo/p1/pack.json").read_text(encoding="utf-8") == '{"edited": true}'
    (w.game / "reframework/data/demo/p1/pack.json").unlink()
    expect(NOT_INSTALLED, w.uninstall, ["base"])
    expect(NOT_INSTALLED, w.uninstall, ["all"])

    # purge
    w.install()
    expect(USAGE, w.uninstall, ["p1"], purge=True)
    w.uninstall(["all"], purge=True)
    assert sorted(snapshot(w.game)) == ["dinput8.dll", "game.exe", "reframework/autorun/other_mod.lua"]
    assert not (w.game / "reframework/data/demo").exists() and (w.game / "reframework").is_dir()
    assert not (w.game / "reframework/data/nsm").exists()


def test_unowned_build_file(world):
    w = world
    w.reframework()
    F.write_json(w.build / "natives/stm/_Demo_A0/old.user.2", "old")
    before = snapshot(w.game)
    e = expect(CONFLICT, w.install)
    assert e.details["files"] == ["natives/stm/_Demo_A0/old.user.2"] and snapshot(w.game) == before
    w.install(["base"])         # the core alone has no built files: the build isn't its business
    assert (w.game / "reframework/data/nsm/demo/base.json").exists()


def test_failure_half_way_is_taken_back(world, monkeypatch):
    w = world
    w.reframework()
    w.install(["base"])
    real, calls = F.copy_hashed, []

    def flaky(s, d):
        calls.append(d)
        if len(calls) == 3:
            raise OSError("disk full")
        return real(s, d)

    monkeypatch.setattr(F, "copy_hashed", flaky)
    before = snapshot(w.game)
    with pytest.raises(OSError):
        w.install(["p1"])
    assert snapshot(w.game) == before and not (w.game / "natives").exists()


def test_install_that_died_is_cleaned_by_uninstall(world):
    w = world
    w.reframework()
    w.install()
    path = w.game / "reframework/data/nsm/demo/p1.json"
    m = w.record("p1")
    m["state"] = "installing"
    for f in m["files"][2:]:
        f["size"] = f["sha256"] = None
        (w.game / f["path"]).unlink()
    path.write_text(json.dumps(m), encoding="utf-8")
    assert any("did not finish" in p for p in w.status()["problems"])
    w.uninstall(["p1"])
    assert not (w.game / "natives").exists()


def test_unknown_unit_can_be_uninstalled(world):
    """A unit installed by an installer that knows it, seen by one that doesn't: status lists it, uninstall removes it."""
    w = world
    w.reframework()
    w.install()
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"] = [p for p in doc["packs"] if p["id"] != "p1"]
    w.save(doc)
    u = next(x for x in w.status()["units"] if x["unit"] == "p1")
    assert u.get("unknown") and u["installed"] and u["title"] == "Pack One"
    w.uninstall(["p1"])
    assert not (w.game / "natives").exists()


def test_lock(world, monkeypatch):
    w = world
    w.reframework()
    lock = w.game / G.LOCK
    lock.write_text(json.dumps({"pid": 1234, "product": "other"}), encoding="utf-8")
    monkeypatch.setattr(G.games, "pid_alive", lambda pid: True)
    e = expect(BUSY, w.install, ["base"])
    assert "other" in e.message
    monkeypatch.setattr(G.games, "pid_alive", lambda pid: False)      # its process is gone: taken over
    w.install(["base"])
    assert not lock.exists()


def test_game_running(world, monkeypatch):
    w = world
    w.reframework()
    monkeypatch.setattr(engine.games, "game_running", lambda exe: exe == "game.exe")
    before = snapshot(w.game)
    expect(BUSY, w.install, ["base"])
    assert snapshot(w.game) == before
