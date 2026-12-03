"""Built files hard linked to the build (REmix DESIGN #76) and the free-space check. Moved from REmix's
tools/check/install_cases/links.py and data.py (REmix main 8dc7f3cf); rebuilding is the build-step runner's (issue #2)."""
import os

from conftest import expect, snapshot
from nsm_installer import engine, game as G
from nsm_installer.errors import NO_SPACE


def test_links(world):
    w = world
    w.reframework()
    rel = "natives/stm/_Demo/p1/Weapon/cat.user.2"
    r = w.install(link=True)
    pack = next(u for u in r["units"] if u["unit"] == "p1")
    base = next(u for u in r["units"] if u["unit"] == "base")
    assert pack["linked"] == pack["files"] and base["linked"] == 0      # shipped files are always copied
    assert os.path.samefile(w.game / rel, w.build / rel) and os.stat(w.build / rel).st_nlink == 2
    r = w.install(["p1"], link=True)
    pack = r["units"][0]
    assert pack["written"] == 0 and pack["linked"] == pack["files"]     # a reinstall keeps the links
    r = w.install(["p1"], link=False)
    assert r["units"][0]["written"] == r["units"][0]["files"] and not os.path.samefile(w.game / rel, w.build / rel)
    r = w.install(["p1"], link=True)
    assert r["units"][0]["written"] == r["units"][0]["files"] and os.path.samefile(w.game / rel, w.build / rel)
    with open(w.build / rel, "ab") as f:        # a build step writing a still-linked file in place
        f.write(b" more")
    g = G.Game(w.game, w.product)
    assert not g.verify(g.record("p1"))["changed"]          # the build's own file: not 'changed'
    w.uninstall(["p1"])
    assert not (w.game / rel).exists() and (w.build / rel).is_file()


def test_space(world, monkeypatch):
    w = world
    w.reframework()
    size = sum(f.stat().st_size for f in (w.build / "natives").rglob("*") if f.is_file())
    w.install(["base"])
    monkeypatch.setattr(engine, "free_bytes", lambda path: (2 << 30) + 10)       # 10 bytes over the spare
    before = snapshot(w.game)
    e = expect(NO_SPACE, w.install, ["p1"], link=False)
    assert "copying" in e.message and e.details["needBytes"] > size and snapshot(w.game) == before
    r = w.install(["p1"], link=True, dry_run=True)           # linked from the same drive: needs nothing more
    assert r["units"][0]["unit"] == "p1"
    w.install(["base"])                                       # a reinstall copies nothing new: never refused
