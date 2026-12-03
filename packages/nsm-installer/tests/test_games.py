"""Finding games (issue #5, DESIGN #14): through a fake Steam whose libraryfolders.vdf names a second library, through
a fake Epic launcher's manifests, and the player's remembered pick, which wins over the stores; a folder counts only
with the game's exe in it. Steam's case moved from REmix's tools/check/install_cases/games.py (REmix main 8dc7f3cf)."""
import json

from conftest import expect
from nsm_installer import engine, games
from nsm_installer.errors import MISSING, USAGE


def fake_steam(tmp, app, folder_name, exe):
    steam, lib = tmp / "Steam", tmp / "D" / "SteamLibrary"
    (steam / "steamapps").mkdir(parents=True)
    vdf = ['"libraryfolders"', "{"] + [f'\t"{i}"\n\t{{\n\t\t"path"\t\t{json.dumps(str(p))}\n\t}}'
                                         for i, p in enumerate((steam, lib))] + ["}"]     # escaped as Steam does
    (steam / "steamapps" / "libraryfolders.vdf").write_text("\n".join(vdf) + "\n", encoding="utf-8")
    game = lib / "steamapps" / "common" / folder_name
    game.mkdir(parents=True)
    (game / exe).write_bytes(b"exe")
    (lib / "steamapps" / f"appmanifest_{app}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{app}"\n\t"installdir"\t\t"{folder_name}"\n}}\n', encoding="utf-8")
    return steam, game


def fake_epic(tmp, app_name, folder, exe):
    d = tmp / "Epic" / "Manifests"
    d.mkdir(parents=True)
    folder.mkdir(parents=True)
    (folder / exe).write_bytes(b"exe")
    (d / "ABC123.item").write_text(json.dumps({"AppName": app_name, "DisplayName": "Game",
                                               "InstallLocation": str(folder), "LaunchExecutable": exe}),
                                   encoding="utf-8")
    (d / "broken.item").write_text("not json", encoding="utf-8")
    return d


def test_steam_finds_a_game_in_another_library(world, monkeypatch):
    w = world
    steam, game = fake_steam(w.tmp, 952060, "TGT", "game.exe")
    monkeypatch.setattr(games, "steam_roots", lambda: [steam])
    w.edit(games={**w.product.games, "tgt": {"name": "Target Game", "exe": "game.exe", "steamAppId": 952060}})
    r = games.find(w.product, "tgt")
    assert r["found"] and r["path"] == game and r["via"] == "steam"
    s = engine.status(w.product, build=w.build)
    assert s["game"]["found"] and s["game"]["path"] == str(game)
    (game / "game.exe").unlink()            # a folder counts only with the exe in it
    assert not games.find(w.product, "tgt")["found"]


def test_epic_finds_a_game(world, monkeypatch):
    w = world
    d = fake_epic(w.tmp, "Fig", w.tmp / "Epic Games" / "Source One", "src1.exe")
    monkeypatch.setattr(games, "epic_manifests", lambda: d)
    w.edit(games={**w.product.games, "src1": {"name": "Source One", "exe": "src1.exe", "epicAppName": "Fig"}})
    r = games.find(w.product, "src1")
    assert r["found"] and r["via"] == "epic" and r["path"] == w.tmp / "Epic Games" / "Source One"
    w.reframework()
    r = engine.install(w.product, None, game_dir=w.game, build=w.build)       # no --source: found through Epic
    assert next(u for u in r["units"] if u["unit"] == "p1")["source"] == str(w.tmp / "Epic Games" / "Source One")


def test_remembered_pick(world, monkeypatch):
    w = world
    steam, game = fake_steam(w.tmp, 1, "TGT", "game.exe")
    monkeypatch.setattr(games, "steam_roots", lambda: [steam])
    w.edit(games={**w.product.games, "tgt": {"name": "Target Game", "exe": "game.exe", "steamAppId": 1}})
    e = expect(MISSING, engine.locate, w.product, "tgt", w.tmp / "nowhere")
    assert "game.exe" in e.message and games.settings(w.product) == {}
    expect(USAGE, engine.locate, w.product, "nope", w.game)
    r = engine.locate(w.product, "tgt", w.game)
    assert r == {"game": "tgt", "found": True, "path": str(w.game), "via": "picked"}
    assert games.settings(w.product)["games"]["tgt"] == str(w.game)
    assert (w.tmp / "LocalAppData" / "DemoMod" / "settings.json").is_file()
    w.reframework()
    r = engine.install(w.product, ["base"], build=w.build)                   # no --game-dir: the pick
    assert r["game"] == str(w.game)
    (w.game / "game.exe").rename(w.game / "moved.exe")                        # the pick no longer holds the game
    assert games.find(w.product, "tgt")["via"] == "steam"
    (w.game / "moved.exe").rename(w.game / "game.exe")
    r = engine.locate(w.product, "tgt", forget=True)
    assert r["via"] == "steam" and "tgt" not in games.settings(w.product)["games"]


def test_product_folders_last(world):
    w = world
    w.edit(games={**w.product.games, "tgt": {"name": "Target Game", "exe": "game.exe",
                                              "folders": [str(w.tmp / "nope"), str(w.game)]}})
    r = games.find(w.product, "tgt")
    assert r["found"] and r["via"] == "folder" and r["tried"] == [str(w.tmp / "nope"), str(w.game)]


def test_steam_art(world, monkeypatch):
    w = world
    steam = w.tmp / "Steam"
    pic = steam / "appcache" / "librarycache" / "77" / "abc" / "library_header.jpg"
    pic.parent.mkdir(parents=True)
    pic.write_bytes(b"jpg")
    monkeypatch.setattr(games, "steam_roots", lambda: [steam])
    assert games.steam_art({"steamAppId": 77}) == pic
    assert games.steam_art({"steamAppId": 78}) is None and games.steam_art({}) is None


def test_status_offers_locate_only_for_missing_games(world):
    """Every game not found, the target too, gets Locate... in the window; a found one doesn't (DESIGN #14)."""
    w = world
    s = engine.status(w.product, build=w.build, sources=[f"p1={w.src1}"])
    g = s["games"]
    assert g["tgt"]["role"] == "target" and g["tgt"]["locate"] and not g["tgt"]["found"]
    assert g["src1"]["found"] and not g["src1"]["locate"] and g["src1"]["via"] == "given"
    assert g["src2"]["role"] == "source" and g["src2"]["locate"]
    engine.locate(w.product, "tgt", w.game)
    engine.locate(w.product, "src2", w.src2)
    g = engine.status(w.product, build=w.build)["games"]
    assert not g["tgt"]["locate"] and g["tgt"]["via"] == "picked" and not g["src2"]["locate"]
    assert g["src1"]["locate"]           # nothing given or picked for it now


def test_exe_in_a_subfolder(world, monkeypatch):
    """A game whose exe isn't at its folder's top (DmC: Binaries/Win32/DMC-DevilMayCry.exe): Steam's folder is the
    game's folder, found by the exe below it."""
    w = world
    steam, game = fake_steam(w.tmp, 220440, "DmC", "readme.txt")
    (game / "Binaries/Win32").mkdir(parents=True)
    (game / "Binaries/Win32/dmc.exe").write_bytes(b"exe")
    monkeypatch.setattr(games, "steam_roots", lambda: [steam])
    w.edit(games={**w.product.games, "src2": {"name": "Source Two", "exe": "Binaries/Win32/dmc.exe",
                                               "steamAppId": 220440}})
    r = games.find(w.product, "src2")
    assert r["found"] and r["path"] == game
    assert engine.locate(w.product, "src2", game)["found"]
    expect(MISSING, engine.locate, w.product, "src2", game / "Binaries")


def test_epic_by_launch_executable(world, monkeypatch):
    """Epic's AppName isn't always known; its manifest's LaunchExecutable finds the game too (as OpenKH does), and the
    folder still counts only with the game's own exe in it."""
    w = world
    folder = w.tmp / "Epic Games" / "KH_1.5_2.5"
    d = fake_epic(w.tmp, "SomeHash", folder, "Launcher.exe")
    (folder / "src1.exe").write_bytes(b"exe")
    monkeypatch.setattr(games, "epic_manifests", lambda: d)
    w.edit(games={**w.product.games, "src1": {"name": "Source One", "exe": "src1.exe",
                                               "epicLaunchExecutable": "launcher.exe"}})
    r = games.find(w.product, "src1")
    assert r["found"] and r["via"] == "epic" and r["path"] == folder
    (folder / "src1.exe").unlink()
    assert not games.find(w.product, "src1")["found"]
