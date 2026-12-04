"""REFramework (DESIGN #4): its build read from its DLL and a minimum build refused; installed from the player's own
download, a zip found in Downloads or picked, only its dinput8.dll written, never a downgrade or over another mod's
dinput8.dll, the old one kept as .bak, and never a network connection. Moved from REmix's
tools/check/install_cases/games.py and reframework.py (REmix main 8dc7f3cf)."""
import os
import socket
import time
import zipfile

import pytest

from conftest import expect, snapshot
from nsm_installer import game as G, reframework as rf
from nsm_installer.errors import BUSY, CONFLICT, FAILED, MISSING


def dll(date, tag="v1.5.9", commit="5bae4701396248a776c1de19f5be9552022295d5"):
    """A dinput8.dll laid out as REFramework's, built on date (YYYY-MM-DD)."""
    d = f"{date[8:]}.{date[5:7]}.{date[:4]}".encode()
    return (b"MZ" + b"\x00" * 64 + commit.encode() + b"\x00\x00Commit hash: {}\x00" + tag.encode() +
            b"\x00\x00Tag: {}\x00master\x00\x00Branch: {}\x00" + d + b"\x00\x00Build date: {}\x00\x0006:46\x00\x00"
            b"Build time: {}\x00")


def download(folder, name, new, age_days=0):
    """A zip as REFramework's release has it (the DLL and VR files we must leave out), age_days old."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("dinput8.dll", new)
        z.writestr("openvr_api.dll", b"vr")
        z.writestr("reframework/autorun/vr_crosshair.lua", b"-- vr")
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


@pytest.fixture
def offline(monkeypatch):
    """Any attempt to open a network connection fails the test (DESIGN #4)."""
    tried = []

    def refuse(sock, addr):
        tried.append(addr)
        raise OSError("offline")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    yield
    assert not tried, f"a network connection was opened: {tried}"


def test_build_read_from_the_dll_and_minimum(world):
    w = world
    blob = (b"MZ" + b"\x00" * 64 + b"REFramework entry\x00\x00\x00" + b"2f759483f498f9aeb92e79b7a22f20233d429b02\x00\x00\x00\x00"
            b"Commit hash: {}\x00v1.5.9.1\x00\x00\x00\x00Tag: {}\x00Commits past tag: {}\x00\x00master\x00\x00Branch: {}\x00\x00"
            b"Total commits: {}\x00\x0011.03.2026\x00\x00\x00\x00Build date: {}\x00\x0019:06\x00\x00\x00Build time: {}\x00")
    (w.game / "dinput8.dll").write_bytes(blob)
    g = G.Game(w.game, w.product)
    assert g.reframework_build() == {"tag": "v1.5.9.1", "commit": "2f759483f498f9aeb92e79b7a22f20233d429b02",
                                     "branch": "master", "time": "19:06", "date": "2026-03-11", "release": None}
    s = w.status()
    assert s["reframework"]["build"]["date"] == "2026-03-11" and not s["reframework"]["tooOld"]
    w.edit(reframework={**w.product.d["reframework"], "minBuild": "2026-04-01"})
    assert G.Game(w.game, w.product).reframework_too_old() == "2026-04-01" and w.status()["reframework"]["tooOld"]
    before = snapshot(w.game)
    e = expect(MISSING, w.install, ["base"])
    assert "too old" in e.message and snapshot(w.game) == before
    (w.game / "dinput8.dll").write_bytes(b"MZ" + b"\0" * 64)
    e = expect(MISSING, w.install, ["base"])
    assert "unknown" in e.message
    w.edit(reframework={**w.product.d["reframework"], "minBuild": "2026-03-11"})
    (w.game / "dinput8.dll").write_bytes(blob)
    assert G.Game(w.game, w.product).reframework_too_old() is None


def test_a_nightly_shown_by_its_date_and_commit(world, capsys):
    """#27: a nightly's DLL says the last release's tag (v1.5.9.1) though built since; v1.5.9.1's own build says v1.5.9.
    A build is named by its commit: a release's commit is that release, any other a nightly with its date and commit."""
    w = world
    nightly = G.reframework_build_of(dll("2026-12-03", tag="v1.5.9.1", commit="898a2848404dd38e103099e07f9bd23300672d5d"))
    assert nightly["release"] is None
    assert G.reframework_name(nightly) == "nightly, built 2026-12-03, 898a284"
    release = G.reframework_build_of(dll("2025-03-05", tag="v1.5.9", commit="5bae4701396248a776c1de19f5be9552022295d5"))
    assert release["release"] == "v1.5.9.1" and G.reframework_name(release) == "v1.5.9.1, built 2025-03-05"
    assert G.reframework_name(None) == "none"
    (w.game / "dinput8.dll").write_bytes(dll("2026-12-03", tag="v1.5.9.1", commit="898a2848404dd38e103099e07f9bd23300672d5d"))
    from nsm_installer import cli
    cli.main(["status", "--product", str(w.mod / "nsm-product.json"), "--game-dir", str(w.game)])
    out = capsys.readouterr().out
    assert "REFramework: yes, nightly, built 2026-12-03, 898a284" in out and "v1.5.9.1" not in out, out


def test_a_product_without_reframework(world):
    w = world
    w.edit(reframework=None)
    r = w.install(["base"])             # no dinput8.dll needed
    assert r["units"][0]["written"] == 4 and "reframework" not in w.status()


def test_download_install(world, offline, monkeypatch):
    w = world
    p, game, downloads = w.product, w.game, w.tmp / "Downloads"
    r = rf.reframework(p, game_dir=game, check=True, folder=downloads)
    assert r["state"] == "missing" and r["found"] is None and not r["offered"] and r["needed"]
    assert "praydog/REFramework" in r["page"] and not (game / "dinput8.dll").exists()
    e = expect(MISSING, rf.reframework, p, game_dir=game, folder=downloads)
    assert "TGT.zip" in e.message and not (game / "dinput8.dll").exists()
    # found in Downloads: only files named like the asset, recent, REFramework's; the newest build wins
    download(downloads, "OTHER.zip", dll("2025-09-01"))
    download(downloads, "TGT (1).zip", dll("2025-01-02"))
    download(downloads, "TGT.zip", dll("2025-03-05"))
    download(downloads, "TGT (2).zip", dll("2025-12-24"), age_days=90)    # too old to offer on its own
    (downloads / "TGT-broken.zip").write_bytes(b"not a zip")
    r = rf.reframework(p, game_dir=game, check=True, folder=downloads)
    assert r["found"]["path"].endswith("TGT.zip") and r["found"]["build"]["date"] == "2025-03-05" and r["offered"]
    r = rf.reframework(p, game_dir=game, folder=downloads)
    assert r["changed"] and r["backup"] is None and sorted(snapshot(game)) == ["dinput8.dll", "game.exe"]
    assert G.Game(game, p).reframework_build()["date"] == "2025-03-05"
    # the first install with only the DLL: REFramework never ran, no reframework/ folder
    out = w.install(["base"])
    assert out["units"][0]["written"] > 0 and (game / "reframework/autorun/demo/loader.lua").is_file()
    w.uninstall(["all"])
    assert sorted(snapshot(game)) == ["dinput8.dll", "game.exe"]
    # same and newer: nothing written, never a downgrade
    before = snapshot(game)
    assert rf.reframework(p, game_dir=game, folder=downloads)["state"] == "same" and snapshot(game) == before
    (game / "dinput8.dll").write_bytes(dll("2026-11-04", "v1.5.9.1", "f00d6bee"))
    before = snapshot(game)
    r = rf.reframework(p, game_dir=game, folder=downloads)
    assert r["state"] == "newer" and not r["changed"] and snapshot(game) == before
    # older: replaced from a picked zip (any name, any age), the old one kept as .bak; a picked dinput8.dll works too
    old = dll("2024-06-01", "v1.5.8")
    (game / "dinput8.dll").write_bytes(old)
    picked = download(w.tmp / "elsewhere", "REFramework-TGT.zip", dll("2025-12-24"), age_days=90)
    r = rf.reframework(p, picked, game_dir=game)
    assert r["changed"] and (game / "dinput8.dll.bak").read_bytes() == old
    assert G.Game(game, p).reframework_build()["date"] == "2025-12-24" and not (game / "dinput8.dll.nsm-new").exists()
    loose = w.tmp / "elsewhere" / "dinput8.dll"
    loose.write_bytes(dll("2026-01-10"))
    assert rf.reframework(p, loose, game_dir=game)["changed"]
    # another mod's dinput8.dll: refused, left alone
    (game / "dinput8.dll").write_bytes(b"MZ someone else's proxy")
    before = snapshot(game)
    e = expect(CONFLICT, rf.reframework, p, picked, game_dir=game)
    assert "isn't a REFramework build" in e.message and snapshot(game) == before
    (game / "dinput8.dll").unlink()
    (game / "dinput8.dll.bak").unlink()
    # picks that aren't REFramework's: nothing written
    before = snapshot(game)
    expect(FAILED, rf.reframework, p, downloads / "TGT-broken.zip", game_dir=game)
    fake = download(w.tmp / "elsewhere", "TGT.zip", b"MZ not REFramework")
    e = expect(FAILED, rf.reframework, p, fake, game_dir=game)
    assert "doesn't read as a REFramework build" in e.message and snapshot(game) == before
    # the game running: refused
    monkeypatch.setattr(rf.games, "game_running", lambda exe: True)
    expect(BUSY, rf.reframework, p, picked, game_dir=game)
    assert snapshot(game) == before
