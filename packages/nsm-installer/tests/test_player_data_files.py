"""Issue #29: playerData names a file or a pattern, not only a folder (KH2 Sora's progress.json, in a folder his pack
installs into): kept on uninstall, deleted with the whole mod by --purge, its emptied folders with it."""
import json

from conftest import PRODUCT, write
from nsm_installer import product as products


def setup(w):
    w.edit(playerData=["reframework/data/demo/p1/progress.json", "reframework/data/demo/**/*.sav",
                       "reframework/data/demo_logs"])
    w.reframework()
    w.install()
    write(w.game, {"reframework/data/demo/p1/progress.json": "{}", "reframework/data/demo/p1/a/slot1.sav": "s",
                   "reframework/data/demo/notes.txt": "not player data", "reframework/data/demo_logs/log.txt": "l"})


def test_validates(world):
    doc = json.loads(json.dumps(PRODUCT))
    doc["playerData"] = ["reframework/data/demo/p1/progress.json", "reframework/data/**/*.sav"]
    assert products.check(doc) == []
    doc["playerData"] = ["../outside.json"]
    assert products.check(doc)


def test_kept_on_uninstall(world):
    w = world
    setup(w)
    w.uninstall(["all"])
    for rel in ("reframework/data/demo/p1/progress.json", "reframework/data/demo/p1/a/slot1.sav",
                "reframework/data/demo_logs/log.txt"):
        assert (w.game / rel).is_file()


def test_purged_with_the_whole_mod(world):
    w = world
    setup(w)
    r = w.uninstall(["all"], purge=True)
    assert sorted(r["purged"]) == ["reframework/data/demo/p1/a/slot1.sav", "reframework/data/demo/p1/progress.json",
                                   "reframework/data/demo_logs/log.txt"]
    assert not (w.game / "reframework/data/demo/p1").exists()          # emptied, inside ownFolders
    assert (w.game / "reframework/data/demo/notes.txt").is_file()       # not player data, not ours: stays
    assert not (w.game / "reframework/data/demo_logs").exists()
