"""A reinstall writes only what changed (REmix DESIGN #114), and uninstalls leave the game folder as it was, whatever
the order (REmix #1924). Moved from REmix's tools/check/install_cases/reinstall.py and folders.py (REmix main
8dc7f3cf)."""
import json
import os
import shutil

from conftest import P2_FILES, expect, tree, write
from nsm_installer.errors import CONFLICT


def test_reinstall_writes_only_what_changed(world):
    w = world
    w.reframework()
    w.install()
    path = w.game / "reframework/data/nsm/demo/p1.json"

    def again(**extra):
        r = w.install(["p1"], **extra)
        return r["units"][0], json.loads(path.read_text(encoding="utf-8"))

    def mtimes():
        return {p: os.stat(p).st_mtime_ns for p in w.game.rglob("*") if p.is_file()
                and p.parent != path.parent and p.name != "packs.json"}

    first = w.record("p1")
    before = mtimes()
    u, m = again()
    assert u["written"] == 0 and u["unchanged"] == 4 and u["bytesWritten"] == 0 and mtimes() == before
    assert m["buildId"] == first["buildId"] and m["files"] == first["files"]
    cat = w.build / "natives/stm/_Demo/p1/Weapon/cat.user.2"
    cat.write_bytes(b"catalog 2")
    u, m = again()
    assert u["written"] == 1 and u["bytesWritten"] == 9 and m["buildId"] != first["buildId"]
    assert (w.game / cat.relative_to(w.build)).read_bytes() == b"catalog 2"
    cat.write_bytes(b"catalog 3")      # same size, other bytes
    u, m = again()
    assert u["written"] == 1 and (w.game / cat.relative_to(w.build)).read_bytes() == b"catalog 3"
    full = m
    cat.write_bytes(b"catalog 3")      # written again by a rebuild, same bytes: a read, not a write
    u, m = again()
    entry = next(f for f in m["files"] if f["path"].endswith("cat.user.2"))
    assert u["written"] == 0 and m["buildId"] == full["buildId"] and entry["source"][1] == os.stat(cat).st_mtime_ns
    new = w.build / "natives/stm/_Demo/p1/Weapon/new/more.user.2"
    write(w.build, {new.relative_to(w.build).as_posix(): b"more"})
    u, m = again()
    assert u["written"] == 1 and u["files"] == 5 and (w.game / new.relative_to(w.build)).is_file()
    assert "natives/stm/_Demo/p1/Weapon/new" in m["dirs"]
    shutil.rmtree(new.parent)
    u, m = again()
    assert u["written"] == 0 and u["files"] == 4 and not (w.game / new.relative_to(w.build)).parent.exists()
    assert "natives/stm/_Demo/p1/Weapon/new" not in m["dirs"] and len(m["files"]) == 4
    pack = w.game / "reframework/data/demo/p1/pack.json"
    pack.write_text('{"edited": 1}', encoding="utf-8")
    expect(CONFLICT, w.install, ["p1"])
    u, m = again(force=True)
    assert u["written"] == 1 and u["overwrites"] == 1 and u["safetyCopies"] == 0 and pack.read_bytes() == b'{"pack": "p1"}'
    os.utime(pack, ns=(1, 1))       # touched, same bytes: not a change in the way, still written again
    u, m = again()
    assert u["written"] == 1 and u["overwrites"] == 0 and m["buildId"] == full["buildId"]
    m["files"][0].pop("mtime")      # a record without mtimes: its files are written once more
    path.write_text(json.dumps(m), encoding="utf-8")
    u, m = again()
    assert u["written"] == 1 and u["unchanged"] == 3


def _two_packs(w):
    w.reframework()
    (w.game / "reframework/autorun").mkdir(parents=True)
    (w.game / "reframework/data").mkdir()          # REFramework's own, made on its first boot
    write(w.build, P2_FILES)


def test_uninstall_in_any_order_leaves_the_game_as_before(world):
    w = world
    _two_packs(w)
    before = tree(w.game)
    for first in (["p1"], ["p2"], None):
        w.install()
        assert (w.game / "natives/stm/_Demo/p1").is_dir() and (w.game / "natives/stm/_Demo/p2").is_dir()
        if first:
            w.uninstall(first)
            other = "p2" if first == ["p1"] else "p1"
            assert (w.game / f"natives/stm/_Demo/{other}").is_dir()
            assert not (w.game / f"natives/stm/_Demo/{first[0]}").exists()
        w.uninstall(["all"], purge=True)
        assert tree(w.game) == before, sorted(set(tree(w.game)) - set(before))
    # every pack uninstalled, the core kept: the pack roots they made go too
    w.install()
    w.uninstall(["p1"])
    w.uninstall(["p2"])
    assert not [p for p in tree(w.game) if p.startswith("natives")]
    w.uninstall(["all"], purge=True)
    assert tree(w.game) == before


def test_refamework_never_booted_folders_go_too(world):
    """REFramework's dinput8.dll only (no reframework/ yet): the install makes reframework/ and its data/ for the core's
    scripts and the records; uninstalling everything takes them too (REmix #1924)."""
    w = world
    _two_packs(w)
    shutil.rmtree(w.game / "reframework")
    before = tree(w.game)
    w.install()
    w.uninstall(["all"], purge=True)
    assert tree(w.game) == before, sorted(set(tree(w.game)) - set(before))
    # without --purge the player data stays, and the folders holding it
    w.install()
    (w.game / "reframework/data/demo/scores.json").write_text("{}", encoding="utf-8")
    w.uninstall(["all"])
    assert sorted(set(tree(w.game)) - set(before)) == ["reframework", "reframework/data", "reframework/data/demo",
                                                       "reframework/data/demo/scores.json"]
