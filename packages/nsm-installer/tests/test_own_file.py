"""Issue #68: a file of the mod's own in the game's top folder whose name another mod may use (a proxy DLL the game
loads itself): `to` ".", an ifAbsent item's `without` (told to the player) and `ours` (any copy of ours, record or no
record), and the product's `logs`, gone with the whole mod."""
import json
import shutil

import pytest
from conftest import PRODUCT, tree, write
from test_window import Running

from nsm_installer import cli, engine, product as products, window

DLL, INI, LOG = "proxy.dll", "reframework/data/demo/proxy.ini", "reframework/data/demo/proxy_log.txt"
MARK = "demo_proxy_apply"
OURS, OLDER, THEIRS = b"MZ v2 demo_proxy_apply", b"MZ v1 demo_proxy_apply", b"MZ another mod"
WITHOUT = "Everything in this version works without it."


@pytest.fixture
def w(world):
    write(world.mod / "src" / "early", {DLL: OURS, "proxy.ini": "on=1", "sources.txt": "not shipped"})
    core = json.loads(json.dumps(PRODUCT["core"]))
    core["files"] += [{"from": "src/early", "to": ".", "include": [DLL], "ifAbsent": True, "without": WITHOUT,
                       "ours": MARK},
                      {"from": "src/early", "to": "reframework/data/demo", "include": ["proxy.ini"]}]
    world.edit(core=core, logs=[LOG])
    world.reframework()
    return world


def base(status):
    return next(u for u in status["units"] if u["unit"] == "base")


def test_in_and_out_leaves_the_folder_as_it_was(w):
    before = tree(w.game)
    r = w.install(["base"])
    assert r["notices"] == [] and (w.game / DLL).read_bytes() == OURS and (w.game / INI).is_file()
    assert DLL in {f["path"] for f in w.record("base")["files"]}, "recorded with no ./ in front"
    write(w.game, {LOG: "done in 20 ms"})
    s = w.status()
    assert s["notices"] == [] and s["problems"] == [] and "leftAlone" not in base(s)
    assert w.uninstall(["base"])["logs"] == [LOG]
    assert tree(w.game) == before


def test_logs_go_but_player_data_stays(w):
    w.install(["base"])
    write(w.game, {LOG: "x", "reframework/data/demo/scores.json": "{}"})
    r = w.uninstall(["all"])
    assert r["logs"] == [LOG] and "purged" not in r
    assert not (w.game / LOG).exists() and (w.game / "reframework/data/demo/scores.json").is_file()


def test_logs_stay_while_the_core_does(w):
    w.install(["base", "p1"], build_units=False)
    write(w.game, {LOG: "x"})
    assert "logs" not in w.uninstall(["p1"]) and (w.game / LOG).exists()


def test_another_mods_copy_first(w):
    write(w.game, {DLL: THEIRS})
    before = tree(w.game)
    s = w.status()
    assert [n["files"] for n in s["notices"]] == [[DLL]], "told before anything is installed"
    assert w.install(["base"], dry_run=True)["notices"] == s["notices"]
    r = w.install(["base"])                 # no conflict, no --force
    assert r["notices"] == s["notices"] and WITHOUT in r["notices"][0]["message"]
    assert (w.game / DLL).read_bytes() == THEIRS and (w.game / INI).is_file()
    assert (w.game / "reframework/autorun/demo_main.lua").is_file(), "the rest of the mod is in"
    s = w.status()
    assert base(s)["leftAlone"] == [DLL] and s["problems"] == [] and len(s["notices"]) == 1
    w.install(["base"], force=True)         # not with --force either
    assert (w.game / DLL).read_bytes() == THEIRS
    w.uninstall(["base"], force=True)
    assert tree(w.game) == before


def test_another_mods_copy_after(w):
    w.install(["base"])
    write(w.game, {DLL: THEIRS})
    assert len(w.status()["notices"]) == 1
    assert len(w.install(["base"])["notices"]) == 1
    w.uninstall(["base"])
    assert (w.game / DLL).read_bytes() == THEIRS and not (w.game / INI).exists()


def test_the_other_mod_gone_a_repair_brings_ours(w):
    write(w.game, {DLL: THEIRS})
    w.install(["base"])
    (w.game / DLL).unlink()
    assert w.status()["notices"] == []
    assert w.install(["base"])["notices"] == [] and (w.game / DLL).read_bytes() == OURS
    w.uninstall(["base"])
    assert not (w.game / DLL).exists()


def test_ours_with_its_record_lost(w):
    before = tree(w.game)
    w.install(["base"])
    write(w.game, {DLL: OLDER})
    shutil.rmtree(w.game / "reframework")   # the player deleted it, records and all
    assert w.status()["notices"] == [], "our own copy is no other mod's"
    r = w.install(["base"])                 # and nothing in the way
    assert r["units"][0]["safetyCopies"] == 0 and (w.game / DLL).read_bytes() == OURS
    w.uninstall(["base"])
    assert tree(w.game) == before


def test_another_build_of_ours_is_replaced_and_removed(w):
    w.install(["base"])
    write(w.game, {DLL: OLDER})
    s = w.status()
    assert s["problems"] == [] and s["notices"] == [] and "leftAlone" not in base(s)
    w.install(["base"])
    assert (w.game / DLL).read_bytes() == OURS
    write(w.game, {DLL: OLDER})
    w.uninstall(["base"])
    assert not (w.game / DLL).exists()


def test_a_changed_config_still_asks(w):
    from conftest import expect
    from nsm_installer.errors import CONFLICT
    w.install(["base"])
    write(w.game, {INI: "on=0"})
    expect(CONFLICT, w.uninstall, ["base"])
    w.uninstall(["base"], keep_changed=True)
    assert (w.game / INI).read_text(encoding="utf-8") == "on=0"


def test_a_kept_file_is_never_a_log(w):
    w.edit(logs=["reframework/data/demo/proxy*"])
    w.install(["base"])
    write(w.game, {INI: "on=0", LOG: "x"})
    assert w.uninstall(["base"], keep_changed=True)["logs"] == [LOG]
    assert (w.game / INI).is_file()


def test_the_rules(w):
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    assert products.check(doc) == []
    del doc["core"]["files"][1]["ifAbsent"]
    assert len([e for e in products.check(doc) if "only for an ifAbsent item" in e]) == 2, "without and ours"
    doc["logs"] = ["*.log", "reframework/data/demo/*.log", "proxy_log.txt"]
    assert [e for e in products.check(doc) if e.startswith("logs:")] == [
        "logs: *.log is a pattern outside ownFolders and playerData: it could delete other mods' files"]


def test_the_command_line_says_it(w, capsys):
    write(w.game, {DLL: THEIRS})
    where = ["--product", str(w.mod), "--game-dir", str(w.game), "--build", str(w.build)]
    for cmd in (["install", "base"], ["status"]):
        assert cli.main([*cmd, *where]) == 0
        assert f"note: {DLL} in Target Game's folder is another mod's, so Demo Mod leaves it alone. {WITHOUT}" \
            in capsys.readouterr().out, cmd


def test_the_window_says_it(w):
    if not window.edge():
        pytest.skip("no Edge on this PC")
    write(w.game, {DLL: THEIRS})
    engine.locate(w.product, "tgt", w.game)     # the window finds the game itself
    r = Running(w)
    try:
        shown = window.self_check(r.api, r.url, timeout=60)
    finally:
        r.close()
    assert f"{DLL} in the folder of Target Game is another mod's, so Demo Mod leaves it alone. {WITHOUT}" in shown["text"]


def needs_it(w):
    core = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))["core"]
    core["files"][1] |= {"needed": True, "without": "Take that mod out, then install again."}
    w.edit(core=core)


def test_needed_refuses_before_a_build(w, monkeypatch):
    """#70: the mod can't run beside another mod's copy: nothing built, nothing written, --force or not."""
    from conftest import expect
    from nsm_installer import engine as e
    from nsm_installer.errors import CONFLICT
    needs_it(w)
    monkeypatch.setattr(e, "_builds", lambda *a, **k: pytest.fail("got as far as the builds"))
    write(w.game, {DLL: THEIRS})
    before = tree(w.game)
    for kw in ({}, {"force": True}, {"dry_run": True}):
        err = expect(CONFLICT, w.install, ["base", "p1"], **kw)
        assert "Demo Mod can't run beside it. Take that mod out" in err.message
        assert err.details["cantRunBeside"] == [DLL]
    assert tree(w.game) == before
    s = w.status()
    assert s["notices"] == [] and any("can't run beside it" in p for p in s["problems"])


def test_needed_after_ours_then_out(w):
    from conftest import expect
    from nsm_installer.errors import CONFLICT
    needs_it(w)
    w.install(["base"])
    assert w.status()["problems"] == []
    w.install(["base"])
    write(w.game, {DLL: OLDER})             # another build of ours is no other mod's
    w.install(["base"])
    write(w.game, {DLL: THEIRS})
    assert any("can't run beside it" in p for p in w.status()["problems"])
    expect(CONFLICT, w.install, ["base"])
    expect(CONFLICT, w.install, ["p1"])     # a pack goes on the same core
    w.uninstall(["base"])
    assert (w.game / DLL).read_bytes() == THEIRS and not (w.game / INI).exists()
