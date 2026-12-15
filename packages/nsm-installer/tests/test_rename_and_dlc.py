"""A renamed data folder (formerDataFolders, issue #53): the player's old folder is renamed to the new name with its
build, stamps, cache and settings, wherever it is (%LOCALAPPDATA%, the game drive's root, the player's pick); a
rename that fails leaves the old one in use. Required DLC (requiredDlc, issue #54): checked before every install,
missing files and a DLC unticked in Steam both refuse it, and status says what is missing."""
import os

from conftest import expect
from nsm_installer import engine, games, steps
from nsm_installer.errors import MISSING


def renamed(w, old="OldMod"):
    w.edit(dataFolder="NewMod", formerDataFolders=[old])


def test_local_folder_is_renamed_with_everything(world):
    w = world
    local = w.tmp / "LocalAppData"
    old = local / "OldMod"
    (old / "build" / "x").mkdir(parents=True)
    (old / "build" / "x" / "f.bin").write_bytes(b"built")
    (old / "stamps").mkdir()
    (old / "settings.json").write_text('{"games": {"tgt": "C:/G"}}', encoding="utf-8")
    renamed(w)
    assert games.app_data(w.product) == local / "NewMod"
    assert not old.exists()
    assert (local / "NewMod" / "build" / "x" / "f.bin").read_bytes() == b"built"
    assert games.settings(w.product)["games"]["tgt"] == "C:/G"
    assert steps.data_folder(w.product) == local / "NewMod"


def test_new_folder_already_there_takes_what_it_lacks(world):
    w = world
    local = w.tmp / "LocalAppData"
    (local / "OldMod" / "build").mkdir(parents=True)
    (local / "OldMod" / "settings.json").write_text("{}", encoding="utf-8")
    (local / "NewMod").mkdir(parents=True)
    (local / "NewMod" / "settings.json").write_text('{"keep": 1}', encoding="utf-8")
    renamed(w)
    new = games.app_data(w.product)
    assert (new / "build").is_dir() and games.settings(w.product) == {"keep": 1}
    assert [p.name for p in (local / "OldMod").iterdir()] == ["settings.json"]     # the new one's own wins


def test_failed_rename_keeps_using_the_old_folder(world, monkeypatch):
    w = world
    local = w.tmp / "LocalAppData"
    (local / "OldMod" / "build").mkdir(parents=True)
    renamed(w)

    def held(a, b):
        raise PermissionError(32, "in use")
    monkeypatch.setattr(os, "rename", held)
    assert games.app_data(w.product) == local / "OldMod"        # no second build in an empty new folder
    monkeypatch.undo()


def test_chosen_folder_is_renamed_and_remembered(world):
    w = world
    pick = w.tmp / "Games" / "OldMod"
    (pick / "build").mkdir(parents=True)
    renamed(w)
    games.save_settings(w.product, {"dataFolder": str(pick)})
    got = steps.data_folder(w.product)
    assert got == w.tmp / "Games" / "NewMod" and (got / "build").is_dir() and not pick.exists()
    assert games.settings(w.product)["dataFolder"] == str(got)


def test_no_former_names_changes_nothing(world):
    w = world
    (w.tmp / "LocalAppData" / "Other").mkdir(parents=True)
    w.edit(dataFolder="NewMod")
    assert games.app_data(w.product).name == "NewMod" and (w.tmp / "LocalAppData" / "Other").is_dir()


def dlc_world(w, acf_user=""):
    """The game under a fake steamapps/common, its appmanifest beside it, and one required free DLC."""
    common = w.tmp / "lib" / "steamapps" / "common"
    common.mkdir(parents=True)
    game = common / "Game"
    w.game.rename(game)
    w.game = game
    (common.parent / "appmanifest_100.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"100"\n\t"UserConfig"\n\t{{\n\t\t"language"\t\t"english"\n{acf_user}\t}}\n}}\n',
        encoding="utf-8")
    tgt = w.product.d["target"]
    g = {**w.product.games[tgt], "steamAppId": 100,
         "requiredDlc": [{"name": "Extra Mode", "free": True, "steamAppId": 101, "files": ["dlc/extra_101.pak"]}]}
    w.edit(games={**w.product.games, tgt: g})
    w.reframework()


def test_missing_dlc_refuses_install(world):
    w = world
    dlc_world(w)
    before = sorted(p.relative_to(w.game) for p in w.game.rglob("*"))
    e = expect(MISSING, w.install, ["base"])
    assert "Extra Mode" in e.message and "free DLC" in e.message and "store.steampowered.com/app/101/" in e.message
    assert sorted(p.relative_to(w.game) for p in w.game.rglob("*")) == before        # nothing written
    s = w.status()
    assert s["dlc"][0]["missing"] == ["dlc/extra_101.pak"] and not s["dlc"][0]["ok"] and s["dlc"][0]["message"]
    (w.game / "dlc").mkdir()
    (w.game / "dlc" / "extra_101.pak").write_bytes(b"pak")
    assert w.status()["dlc"][0]["ok"]
    w.install(["base"])


def test_dlc_turned_off_in_steam_refuses_install(world):
    w = world
    dlc_world(w, '\t\t"DisabledDLC"\t\t"99,101"\n')
    (w.game / "dlc").mkdir()
    (w.game / "dlc" / "extra_101.pak").write_bytes(b"pak")      # the file is still there, but Steam has it unticked
    e = expect(MISSING, w.install, ["base"])
    assert "turned off in Steam" in e.message
    assert w.status()["dlc"][0]["disabled"]


def test_no_required_dlc_no_row(world):
    w = world
    assert w.status()["dlc"] == []
