"""The build data commands (issue #15, DESIGN #19): delete-build, move-data, remove-everything, and the build lock that
keeps them from a running build. Cases from REmix's remix_install/data.py behaviour (REmix main 4a03708c^1), on the
fake world (conftest)."""
import json
import os
import shutil

from conftest import P1_FILES, expect, snapshot, tree, write
from test_build import b  # noqa: F401 (the fixture)
from test_cli import run
from nsm_installer import building, engine, games, steps
from nsm_installer.errors import BUSY, CONFLICT, NO_SPACE, OK, USAGE
from nsm_installer.game import Lock

def data(w):
    """The mod's own folder in the fake %LOCALAPPDATA% (the data folder while the game is on the same drive)."""
    return w.tmp / "LocalAppData" / "DemoMod"


def local_build(w):
    """The fake world's build moved to where a player's goes: %LOCALAPPDATA%/<dataFolder>/build, with a stamp and a
    cache beside it."""
    d = data(w)
    shutil.move(str(w.build), str(d / "build"))
    write(d, {"stamps/p1.json": "{}", "cache/textures/a.bin": b"cache" * 10})
    w.build = d / "build"
    return d


def install(w, units=("base", "p1"), **kw):
    """An install from the default build folder (none given), as the window's."""
    return engine.install(w.product, list(units), game_dir=w.game, sources=[f"p1={w.src1}"], **kw)


def hold(folder, pid=None):
    """A build lock in folder, as a running build leaves it (pid: whose; default this process, which is alive)."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / steps.BUILD_LOCK).write_text(json.dumps({"pid": pid or os.getpid(), "product": "demo", "at": "now"}),
                                           encoding="utf-8")


def test_delete_build(world):
    w = world
    w.reframework()
    write(w.tmp, {"stamps/p1.json": "{}", "stamps/p2.json": "{}", "cache/c.bin": b"c"})
    w.install(["base", "p1"])
    before = tree(w.tmp)
    e = expect(CONFLICT, engine.delete_build, w.product, "p1", game_dir=w.game, build=w.build)
    assert "uninstall it first" in e.message and e.details["installed"] == ["p1"] and tree(w.tmp) == before, \
        "a pack installed from the build: refused, nothing deleted"
    expect(CONFLICT, engine.delete_build, w.product, "all", game_dir=w.game, build=w.build)
    expect(USAGE, engine.delete_build, w.product, "nope", game_dir=w.game, build=w.build)
    expect(USAGE, engine.delete_build, w.product, "base", game_dir=w.game, build=w.build)   # nothing built
    assert tree(w.tmp) == before
    w.uninstall(["p1"])
    out = engine.delete_build(w.product, "p1", game_dir=w.game, build=w.build)
    left = snapshot(w.build)
    assert not any(k.startswith(("natives", "reframework/data/demo/p1")) for k in left), left
    assert "reframework/data/demo/packs.json" in left, "a file of no unit stays (only delete-build all takes it)"
    assert not (w.tmp / "stamps/p1.json").exists() and (w.tmp / "stamps/p2.json").exists(), "only its own stamp"
    assert out["bytes"] == sum(len(v) for v in P1_FILES.values()) + 2 and out["unit"] == "p1"
    assert not (w.build / "natives").exists(), "the emptied folders above its build go too"
    out = engine.delete_build(w.product, "all", game_dir=w.game, build=w.build)
    assert not w.build.exists() and not (w.tmp / "stamps").exists() and not (w.tmp / "cache").exists()
    assert w.tmp.is_dir() and w.game.is_dir(), "a build given by --build: its parent isn't ours, it stays"
    assert engine.delete_build(w.product, "all", game_dir=w.game, build=w.build)["bytes"] == 0, "nothing left: fine"


def test_delete_build_without_the_game(world):
    """A data folder of ours emptied by delete-build all goes too; no game on this PC is fine (nothing installed)."""
    w = world
    d = local_build(w)
    out = engine.delete_build(w.product, "all", game_dir=w.tmp / "NoGame")
    assert not d.exists() and str(d) in out["removed"], out


def test_the_build_lock(b, monkeypatch):
    """A build (and an install reading the build) holds the lock; move-data and delete-build refuse while it is held
    by a live process, and take over one whose process is gone."""
    w = b.w
    seen = []
    real = building.build_units

    def watching(ctxs, *a, **kw):
        seen.append((ctxs[0].build.parent / steps.BUILD_LOCK).is_file())
        return real(ctxs, *a, **kw)
    monkeypatch.setattr(building, "build_units", watching)
    w.install(["base", "p1"])
    assert seen == [True] and not (w.build.parent / steps.BUILD_LOCK).exists(), "held while building, then gone"
    engine.build(w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"], full=True)
    assert seen == [True, True] and not (w.build.parent / steps.BUILD_LOCK).exists()
    w.uninstall(["p1"])
    hold(w.build.parent)
    before = tree(w.tmp)
    e = expect(BUSY, engine.delete_build, w.product, "p1", game_dir=w.game, build=w.build)
    assert "a build or install is using the build data" in e.message and tree(w.tmp) == before
    e = expect(BUSY, engine.build, w.product, ["p1"], game_dir=w.game, build=w.build, sources=[f"p1={w.src1}"],
               full=True)
    hold(w.build.parent, pid=999999)        # a build that died
    engine.delete_build(w.product, "p1", game_dir=w.game, build=w.build)
    assert not (w.build / "natives/stm/_Demo/p1").exists() and not (w.build.parent / steps.BUILD_LOCK).exists()


def test_move_data(world, monkeypatch):
    w = world
    w.reframework()
    d = local_build(w)
    games.remember(w.product, "tgt", w.game)
    install(w, link=True)
    st = engine.status(w.product, game_dir=w.game)
    assert st["build"]["path"] == str(d / "build") and st["build"]["movable"] and not st["build"]["chosen"]
    before = snapshot(d)
    # another drive with a pack installed from the build (linked): refused, nothing moved, no folder made
    drives = {"new": "E:"}
    monkeypatch.setattr(engine, "drive", lambda p: drives["new"] if "Elsewhere" in str(p) else "C:")
    e = expect(CONFLICT, engine.move_data, w.product, w.tmp / "Elsewhere", game_dir=w.game)
    assert "would leave two copies" in e.message and snapshot(d) == before and not (w.tmp / "Elsewhere").exists()
    # the same drive: a rename, the game's links stay
    drives["new"] = "C:"
    out = engine.move_data(w.product, w.tmp / "Elsewhere", game_dir=w.game)
    new = w.tmp / "Elsewhere" / "DemoMod"
    assert out["moved"] and out["from"] == str(d) and out["to"] == str(new), out
    assert out["bytes"] == sum(len(v) for k, v in before.items() if k != "settings.json"), out
    assert sorted(p.name for p in new.iterdir()) == ["build", "cache", "stamps"]
    assert sorted(p.name for p in d.iterdir()) == ["settings.json"], "%LOCALAPPDATA%'s folder keeps the settings"
    assert games.settings(w.product)["dataFolder"] == str(new) and steps.data_folder(w.product, w.game) == new
    st = engine.status(w.product, game_dir=w.game, quick=True)
    assert st["build"]["path"] == str(new / "build") and st["build"]["chosen"]
    assert all(u["installed"] and not u["changed"] for u in st["units"] if u["unit"] in ("base", "p1"))
    assert st["units"][1]["built"], "the build moved with it"
    # again: the same place is nothing to do; a folder named for the mod is used as it is
    assert engine.move_data(w.product, w.tmp / "Elsewhere", game_dir=w.game)["moved"] is False
    w.uninstall(["all"])
    engine.move_data(w.product, w.tmp / "Third" / "demomod", game_dir=w.game)
    assert (w.tmp / "Third" / "demomod" / "build").is_dir() and not new.exists(), "a picked folder emptied: gone"
    # build data already at the new place, or no room on another drive: refused, nothing moved
    write(w.tmp / "Full" / "DemoMod", {"build/x": "x"})
    expect(CONFLICT, engine.move_data, w.product, w.tmp / "Full", game_dir=w.game)
    monkeypatch.setattr(engine, "drive", lambda p: "E:" if "Fourth" in str(p) else "C:")
    monkeypatch.setattr(engine, "free_bytes", lambda p: 1 << 30)
    e = expect(NO_SPACE, engine.move_data, w.product, w.tmp / "Fourth", game_dir=w.game)
    assert not (w.tmp / "Fourth").exists() and (w.tmp / "Third" / "demomod" / "build").is_dir()
    hold(w.tmp / "Third" / "demomod")
    expect(BUSY, engine.move_data, w.product, w.tmp / "Fifth", game_dir=w.game)
    assert not (w.tmp / "Fifth").exists()


def test_remove_everything(world):
    w = world
    w.reframework()
    game_before = tree(w.game)
    d = local_build(w)
    games.remember(w.product, "tgt", w.game)
    write(d, {"DemoMod-error.txt": "a failed start"})
    install(w, link=True)
    write(w.game, {"reframework/data/demo/scores.json": "{}", "reframework/data/demo_logs/a.log": "log"})
    # a changed file: refused before anything is written
    (w.game / "reframework/autorun/demo_main.lua").write_text("-- edited", encoding="utf-8")
    everything = tree(w.tmp)
    expect(CONFLICT, engine.remove_everything, w.product, game_dir=w.game)
    assert tree(w.tmp) == everything, "refused: nothing written, the build data kept"
    plan = engine.remove_everything(w.product, game_dir=w.game, force=True, dry_run=True)
    assert tree(w.tmp) == everything and [u["unit"] for u in plan["units"]] == ["p1", "base"]
    # a build running: refused too
    hold(d)
    expect(BUSY, engine.remove_everything, w.product, game_dir=w.game, force=True)
    (d / steps.BUILD_LOCK).unlink()
    assert tree(w.tmp) == everything
    out = engine.remove_everything(w.product, game_dir=w.game, force=True)
    assert tree(w.game) == game_before, "the game as it was before the mod"
    assert not d.exists(), "the data folder, with the settings in it, is gone"
    assert out["left"] == [] and out["bytes"] > 0 and out["purged"], out
    # again, with nothing installed and nothing built: fine
    out = engine.remove_everything(w.product, game_dir=w.game)
    assert out["units"] == [] and out["removed"] == []


def test_remove_everything_leaves_what_isnt_ours(world):
    """Only what the installer writes goes: anything else in the data folder is reported as left, never deleted."""
    w = world
    w.reframework()
    d = local_build(w)
    write(d, {"notes.txt": "the player's"})
    out = engine.remove_everything(w.product, game_dir=w.game)
    assert out["units"] == [] and sorted(p.name for p in d.iterdir()) == ["notes.txt"]
    assert out["left"] == [str(d / "notes.txt")]


def test_command_line_build_data(world):
    w = world
    w.reframework()
    d = local_build(w)
    g = ["--game-dir", str(w.game)]
    p = run(w, "delete-build", "p1", "--json", *g)
    out = json.loads(p.stdout)
    assert p.returncode == OK and out["deleted"]["unit"] == "p1" and not (d / "stamps/p1.json").exists(), p.stderr
    p = run(w, "delete-build", "nope", *g)
    assert p.returncode == USAGE
    p = run(w, "move-data", str(w.tmp / "Moved"), *g)
    assert p.returncode == OK and "build data moved to" in p.stdout, p.stdout + p.stderr
    p = run(w, "status", "--json", *g)
    assert json.loads(p.stdout)["build"]["path"] == str(w.tmp / "Moved" / "DemoMod" / "build")
    p = run(w, "remove-everything", "--dry-run", *g)
    assert p.returncode == OK and "would delete the build data" in p.stdout
    p = run(w, "remove-everything", "--json", *g)
    out = json.loads(p.stdout)
    assert p.returncode == OK and out["ok"] and not (w.tmp / "Moved" / "DemoMod").exists() and not d.exists(), out


def test_lock_names_what_holds_it(tmp_path, world):
    hold(tmp_path)
    e = expect(BUSY, Lock(tmp_path, world.product, steps.BUILD_LOCK, busy="busy here", stale=None).__enter__)
    assert e.message.startswith("busy here (demo")


def test_clear_cache(world):
    """Issue #25: clear-cache deletes only the steps' cache (NSM_CACHE, beside the build); status gives its size (the
    window's Build cache row shows only when there is one). Refused while a build holds the data folder; needs no game,
    and an installed pack built from the build doesn't stop it (nothing installed comes from the cache)."""
    w = world
    w.reframework()
    d = local_build(w)
    install(w)
    st = engine.status(w.product, game_dir=w.game)
    assert st["build"]["cacheBytes"] == 50, st["build"]
    hold(d)
    before = tree(w.tmp)
    expect(BUSY, engine.clear_cache, w.product, game_dir=w.game)
    assert tree(w.tmp) == before
    (d / steps.BUILD_LOCK).unlink()
    built = snapshot(d / "build")
    out = engine.clear_cache(w.product, game_dir=w.game)
    assert out == {"bytes": 50, "path": str(d / "cache")} and not (d / "cache").exists()
    assert snapshot(d / "build") == built and (d / "stamps/p1.json").is_file(), "the build and stamps stay"
    assert engine.status(w.product, game_dir=w.game)["build"]["cacheBytes"] == 0
    assert engine.clear_cache(w.product, game_dir=w.tmp / "NoGame")["bytes"] == 0, "no game, no cache: fine"
    p = run(w, "clear-cache", "--game-dir", str(w.game))
    assert p.returncode == OK and "cleared the cache" in p.stdout, p.stdout + p.stderr
