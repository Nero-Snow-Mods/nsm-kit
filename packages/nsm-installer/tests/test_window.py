"""The installer window (issue #3): its server's security (moved from REmix's tools/check/install_cases/window.py, REmix
main 8dc7f3cf), opening with no game installed (the window opens, Locate... is the only action, nothing installs),
the product file's look, words and credits, and Locate... remembering a folder."""
import http.client
import json
import re
import threading
import time
from importlib import resources

import pytest

from nsm_installer import product as products, window
from nsm_installer.errors import MISSING


class Running:
    """The window's server on the fake world, serving in a thread, with the page's own way of asking."""

    def __init__(self, w, key="the-runs-key"):
        self.api = window.Api(w.mod / "nsm-product.json")
        self.server, self.url = window.serve(self.api, key)
        self.port = self.server.server_address[1]
        self.key = key
        self.seen = 0
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def ask(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(method, path, body=body, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        r = c.getresponse()
        return r.status, r.read()

    def call(self, name, *args):
        status, body = self.ask("POST", f"/api/{name}", {"X-NSM-Key": self.key, "Content-Type": "application/json"},
                                json.dumps({"args": list(args)}).encode())
        assert status == 200, f"{name}: {status}"
        return json.loads(body)

    def done(self, timeout=60):
        """The result of the run started last (its onDone event, after the ones already seen)."""
        end = time.time() + timeout
        while time.time() < end:
            events, self.seen = self.api.poll(self.seen, wait=1)
            for fn, args in events:
                if fn == "onDone":
                    return args[0]
        raise AssertionError("no onDone")

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def no_game(world, monkeypatch, tmp_path):
    """The fake world with no game installed anywhere this PC's installer looks: no target, no source games."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "no-programdata"))
    for folder in (world.game, world.src1, world.src2):
        for f in folder.iterdir():
            f.unlink()
        folder.rmdir()
    return world


def test_only_our_page_may_call(world):
    r = Running(world)
    ours = {"X-NSM-Key": "the-runs-key", "Content-Type": "application/json"}
    try:
        status, page = r.ask("GET", "/?k=the-runs-key")
        assert status == 200 and b"the-runs-key" in page and b"__NSM_KEY__" not in page
        assert b"<title>Demo Mod</title>" in page and b"__NSM_TITLE__" not in page
        assert r.ask("GET", "/")[0] == 403 and r.ask("GET", "/?k=another")[0] == 403, "the page without the key"
        assert r.ask("POST", "/api/busy", ours, b'{"args": []}') == (200, b"false"), "a call with the key"
        assert r.ask("POST", "/api/busy", {}, b'{"args": []}')[0] == 403, "a call without the key"
        assert r.ask("POST", "/api/busy", {**ours, "Origin": "https://example.com"}, b"{}")[0] == 403, "another site"
        assert r.ask("POST", "/api/busy", {**ours, "Host": "example.com"}, b"{}")[0] == 403, "DNS rebinding"
        assert r.ask("POST", "/api/_run", ours, b"{}")[0] == 403, "a name not on the call list"
        assert r.ask("POST", "/api/closing", ours, b"{}")[0] == 403, "a name not on the call list"
        assert r.ask("GET", "/api/_poll")[0] == 404, "what happens, without the key"
        assert r.call("open", "https://example.com") is False, "an address from the page is never opened"
        assert r.call("open", "folder:C:/Windows") is False, "only the game's and build's folders open"
    finally:
        r.close()


def test_opens_with_no_game_installed(no_game):
    w = no_game
    before = sorted(p.relative_to(w.tmp).as_posix() for p in w.tmp.rglob("*"))
    r = Running(w)
    try:
        env = r.call("env")
        assert env["name"] == "Demo Mod" and env["error"] is None and env["version"] == "1.0.0"
        st = r.call("status")
        assert st["ok"] and st["game"]["found"] is False and st["game"]["title"] == "Target Game"
        assert st["game"]["art"] is None, "a game not on this PC has no picture: the page's placeholder"
        assert {g: v["locate"] for g, v in st["games"].items()} == {"tgt": True, "src1": True, "src2": True}
        assert any("wasn't found on this PC" in p for p in st["problems"])
        # every write is refused while the game isn't found, before anything runs
        for name, args in (("install", [["base", "p1"]]), ("uninstall", [["p1"]]), ("reframework", []),
                           ("remove_everything", []), ("reframework_check", [])):
            out = r.call(name, *args)
            assert out["ok"] is False and out["code"] == MISSING and "isn't installed on this PC" in out["error"], name
        assert r.call("busy") is False
        assert r.call("art", "tgt") is None
        # and the engine refuses too, if a call got past the window
        r.api._found = True
        assert r.call("install", ["base"]) is True
        result = r.done()
        assert result["ok"] is False and result["code"] == MISSING and "wasn't found" in result["error"]
    finally:
        r.close()
    after = sorted(p.relative_to(w.tmp).as_posix() for p in w.tmp.rglob("*"))
    assert [p for p in after if p not in before and not p.startswith("LocalAppData")] == [], "nothing written"


def test_page_with_no_game_installed(no_game):
    """The page itself, drawn by headless Edge: the game's title, a placeholder, "not installed on this PC", and
    Locate... as the only thing that can be pressed."""
    if not window.edge():
        pytest.skip("no Edge on this PC")
    r = Running(no_game)
    try:
        shown = window.self_check(r.api, r.url, timeout=60)
    finally:
        r.close()
    assert "Target Game" in shown["text"] and "isn't installed on this PC" in shown["text"], shown
    assert shown["placeholders"] >= 1 and shown["pictures"] == 0, shown
    assert shown["enabled"] and set(shown["enabled"]) == {"Locate..."}, shown
    assert shown["title"] == "Demo Mod" and shown["accent"] == window.THEME["accent"], shown


def test_look_words_and_credits_from_the_product(world):
    w = world
    (w.mod / "logo.png").write_bytes(b"\x89PNG fake")
    (w.mod / "NOTICE.txt").write_text("notice", encoding="utf-8")
    w.edit(theme={"accent": "#2266cc", "logo": "logo.png"}, links={"releases": "https://example.com/releases"},
           text={"packs.heading": "Missions", "link.releases": "Updates"},
           credits=[{"name": "Tool", "license": "MIT", "what": "does things", "url": "https://example.com/tool",
                     "notice": "NOTICE.txt"}])
    env = window.Api(w.mod / "nsm-product.json").env()
    assert env["theme"] == {**window.THEME, "accent": "#2266cc"}
    assert env["logo"].startswith("data:image/png;base64,")
    assert env["links"] == ["releases"] and env["text"]["link.releases"] == "Updates"
    assert env["text"]["packs.heading"] == "Missions" and env["text"]["looking"] == window.default_text()["looking"]
    assert env["credits"] == [{"name": "Tool", "what": "does things", "license": "MIT", "url": "https://example.com/tool",
                               "notice": True}]
    assert env["org"]["name"] == "Nero Snow Mods"
    assert env["title"] == {"text": "Demo Mod", "accent": None}        # no theme.title: the name, nothing accented


def test_title_with_an_accented_part(world):
    """theme.title (issue #20): the header's text and the part drawn in accentText, as REmix's "RE" white, "mix" red."""
    w = world
    w.edit(theme={"accentText": "#e3354f", "title": {"text": "REmix", "accent": "mix"}})
    assert window.Api(w.mod / "nsm-product.json").env()["title"] == {"text": "REmix", "accent": "mix"}
    if not window.edge():
        return
    r = Running(w)
    try:
        shown = window.self_check(r.api, r.url, timeout=60)
    finally:
        r.close()
    assert shown["header"] == "REmix" and shown["headerAccent"] == [["mix", "rgb(227, 53, 79)"]], shown


def test_string_table_is_complete_and_checked(world):
    """Every label the page and the server use is in window/text.json; a product's unknown key is refused."""
    text = window.default_text()
    page = resources.files("nsm_installer.window").joinpath("index.html").read_text(encoding="utf-8")
    server = resources.files("nsm_installer.window").joinpath("__init__.py").read_text(encoding="utf-8")
    used = set(re.findall(r'\bte?\("([\w.]+)"', page)) | set(re.findall(r'"((?:progress|reframework|badge|install|'
                                                                     r'game|core|space|remove|credits|log)\.\w+)"', page))
    used |= set(re.findall(r'self\.t\("([\w.]+)"', server)) | {"locate.pickTarget", "locate.pickSource"}
    assert used - set(text) == set()
    for words in text.values():
        assert not re.search(r"REmix|Resident Evil|RE4|Mercenaries|re4\.exe", words), words
    w = world
    w.edit(links={"home": "https://example.com"}, text={"link.home": "Home", "looking": "Searching..."})
    with pytest.raises(Exception) as e:
        w.edit(text={"packs.headng": "typo"})
    assert "packs.headng" in str(e.value)
    assert products.text_errors({"text": {"contents.characters": "Fighters"},
                                 "packs": [{"contents": {"characters": ["A"]}}]}) == []


def test_locate_remembers_the_folder(no_game, monkeypatch, tmp_path):
    w = no_game
    game = tmp_path / "Unusual" / "Target"
    game.mkdir(parents=True)
    (game / "game.exe").write_bytes(b"exe")
    picks = iter([str(tmp_path), str(game)])
    monkeypatch.setattr(window.dialogs, "pick_folder", lambda title: next(picks))
    r = Running(w)
    try:
        out = r.call("locate", "tgt")
        assert out["ok"] is False and "isn't Target Game's folder" in out["error"], "a folder without the exe"
        out = r.call("locate", "tgt")
        assert out["ok"] and out["located"]["found"], out
        st = r.call("status")
        assert st["game"]["found"] and st["game"]["path"] == str(game) and st["game"]["via"] == "picked"
        assert st["games"]["tgt"]["locate"] is False, "a found game shows no Locate..."
        assert r.call("locate", "nope") is None
    finally:
        r.close()


def test_page_with_the_game_found(world):
    """The page drawn with the game, REFramework and a pack's source game found: the rows a player installs from."""
    if not window.edge():
        pytest.skip("no Edge on this PC")
    from nsm_installer import engine
    w = world
    w.reframework()
    engine.locate(w.product, "tgt", w.game)
    engine.locate(w.product, "src1", w.src1)
    w.build.rename(w.tmp / "LocalAppData" / "DemoMod" / "build")     # where a player's build is: Pack One built
    r = Running(w)
    try:
        shown = window.self_check(r.api, r.url, timeout=60)
    finally:
        r.close()
    text = shown["text"]
    assert "Found" in text and str(w.game) in text and "Pack One" in text and "Pack Two" in text, shown
    assert "Source Two isn't installed on this PC" in text and "REFramework" in text, shown
    assert shown["enabled"].count("Locate...") == 1 and "checkbox" in shown["enabled"], shown
    assert "Remove everything" in shown["enabled"], shown
    assert "Delete build data" in shown["enabled"] and "Change..." in shown["enabled"], shown


def test_a_long_pack_list_scrolls_in_its_own_box(world):
    """Issue #42: the window is one column as tall as the window: the game at the top, the log and footer at the bottom,
    the packs between. Twenty packs scroll inside their own box and the page doesn't scroll; two packs fit with no
    scroll bar."""
    if not window.edge():
        pytest.skip("no Edge on this PC")
    from nsm_installer import engine
    w = world
    w.reframework()
    engine.locate(w.product, "tgt", w.game)
    shown = {}
    for n in (2, 20):
        w.edit(packs=[{"id": f"p{i}", "title": f"Pack {i}", "sourceGame": "src1", "order": i} for i in range(1, n + 1)])
        r = Running(w)
        try:
            shown[n] = window.self_check(r.api, r.url, timeout=60, size="1000,1100")
        finally:
            r.close()
        assert f"Pack {n}" in shown[n]["text"], shown[n]
    few, many = shown[2]["packList"], shown[20]["packList"]
    assert few["scrollHeight"] <= few["height"] + 1, few                  # fits: no scroll bar
    assert many["height"] >= 150 and many["scrollHeight"] > many["height"] * 1.5, many
    for n in (2, 20):
        page = shown[n]["page"]
        assert not page["scrolls"], page                                  # the window itself doesn't scroll
        assert page["height"] - 40 <= page["footerBottom"] <= page["height"], page    # the footer at the bottom
        assert page["gameTop"] < 120, page                                # the game at the top


def test_build_data_calls(world, monkeypatch, tmp_path):
    """Issue #15: Delete build data and Change... run delete-build and move-data (a unit of the product only, the
    folder picked here, never named by the page); Remove everything runs remove-everything, which leaves nothing."""
    from nsm_installer import engine
    w = world
    w.reframework()
    engine.locate(w.product, "tgt", w.game)
    data = tmp_path / "LocalAppData" / "DemoMod"
    w.build.rename(data / "build")
    picks = iter([None, str(tmp_path / "Moved")])
    monkeypatch.setattr(window.dialogs, "pick_folder", lambda title: next(picks))
    r = Running(w)
    try:
        assert r.call("status")["game"]["found"]
        out = r.call("delete_build", "--build=C:/Windows")
        assert out["ok"] is False and out["code"] == 2, "an option from the page is never passed on"
        assert r.call("move_data") is None, "nothing picked: nothing runs"
        assert r.call("move_data") is True
        result = r.done()
        assert result["ok"] and result["moved"]["to"] == str(tmp_path / "Moved" / "DemoMod"), result
        st = r.call("status")
        assert st["build"]["path"] == str(tmp_path / "Moved" / "DemoMod" / "build") and st["build"]["chosen"]
        assert next(u for u in st["units"] if u["unit"] == "p1")["built"]
        assert r.call("delete_build", "p1") is True
        result = r.done()
        assert result["ok"] and result["deleted"]["unit"] == "p1", result
        moved = tmp_path / "Moved" / "DemoMod"
        (moved / "cache").mkdir(parents=True, exist_ok=True)
        (moved / "cache" / "a.bin").write_bytes(b"c" * 10)        # the steps' cache: Clear (#25)
        assert r.call("status")["build"]["cacheBytes"] == 10
        assert r.call("clear_cache") is True
        result = r.done()
        assert result["ok"] and result["cleared"]["bytes"] == 10 and not (moved / "cache").exists(), result
        assert r.call("remove_everything") is True
        result = r.done()
        assert result["ok"] and result["left"] == [], result
        assert not data.exists() and not (tmp_path / "Moved" / "DemoMod").exists(), "nothing of the mod is left"
    finally:
        r.close()


def test_install_lists_the_packs_it_would_leave_behind(world):
    """Issue #48: Install with an older installed pack left out shows it, with why, Continue and Go back, in place of
    the install row, and installs nothing; the pack cards say what the source game is needed for."""
    if not window.edge():
        pytest.skip("no Edge on this PC")
    import json as js
    from conftest import P2_FILES, PRODUCT, write
    from nsm_installer import engine
    w = world
    w.reframework()
    write(w.build, P2_FILES)
    w.install()                                    # base, p1, p2 at 1.0.0
    packs = [dict(p) for p in PRODUCT["packs"]]
    packs[1]["worksWithFrom"] = "1.1.0"            # this release doesn't work with p2 1.0.0
    w.edit(version="1.1.0", packs=packs)
    engine.locate(w.product, "tgt", w.game)
    engine.locate(w.product, "src1", w.src1)
    engine.locate(w.product, "src2", w.src2)
    w.build.rename(w.tmp / "LocalAppData" / "DemoMod" / "build")
    before = w.record("p2")
    r = Running(w)
    try:
        shown = window.self_check(r.api, r.url, timeout=60, check="install:p1")
    finally:
        r.close()
    text = shown["text"]
    assert "Some installed packs will be uninstalled" in text and "Installed 1.0.0: not selected" in text, text
    assert "Continue" in shown["enabled"] and "Go back" in shown["enabled"], shown
    assert "is needed to build or update this pack, not to play it" in text, text
    assert w.record("p2") == before and w.record("base")["productVersion"] == "1.0.0"     # nothing installed


def test_a_packs_parts_page_and_the_pick_it_sends(world):
    """Issue #50: a pack with parts gets "Choose what to install"; its page lists each part with what it brings and its
    measured size; Done checks the pick with a dry run (an unplayable one comes back with code 11); Install sends the
    pick (--parts) and the record remembers it."""
    import json as js
    from test_parts import STEP, run
    from conftest import write
    from nsm_installer import engine
    w = world
    w.reframework()
    write(w.mod, {"fake/part_step.py": STEP})
    doc = js.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][0]["parts"] = [{"id": "a", "title": "Hero", "kind": "characters", "brings": ["Sword"]},
                                {"id": "b", "title": "Town", "kind": "stages", "needs": [["p2"]]}]
    doc["packs"][0]["steps"] = [run("a1", ["a"]), run("b1", ["b"]), run("shared")]
    w.save(doc)
    import os
    os.environ["FAKE_STEP_LOG"] = str(w.tmp / "ran")
    engine.locate(w.product, "tgt", w.game)
    engine.locate(w.product, "src1", w.src1)
    engine.locate(w.product, "src2", w.src2)
    w.build.rename(w.tmp / "LocalAppData" / "DemoMod" / "build")
    w.build = w.tmp / "LocalAppData" / "DemoMod" / "build"
    import shutil
    shutil.rmtree(w.build / "natives/stm/_Demo/p1")
    r = Running(w)
    try:
        assert r.call("status")["game"]["found"]      # as the page does first: the window knows the game is there
        bad = r.call("plan", ["base", "p1"], {"p1": ["b"]})
        assert bad["ok"] is False and bad["code"] == 11 and "Town needs Pack Two" in bad["error"], bad
        assert r.call("install", ["base", "p1"], False, {"p1": ["a"]}) is True
        assert r.done()["ok"] is True
        assert w.record("p1")["parts"] == ["a"]
        st = r.call("status")
        p1 = next(u for u in st["units"] if u["unit"] == "p1")
        assert p1["picked"] == ["a"] and [x["title"] for x in p1["parts"]] == ["Hero", "Town"]
        if window.edge():
            shown = window.self_check(r.api, r.url, timeout=60, check="parts:p1")
            text = shown["text"]
            assert "choose what to install: pack one" in text.lower() and "With Sword" in text and "Town" in text, text
            assert "Done" in shown["enabled"] and "Back" in shown["enabled"], shown
    finally:
        r.close()


def test_play_starts_the_game_only_when_free(world, monkeypatch):
    """PLAY (#52): through Steam with a steamAppId, else the exe; never while an install runs or the game runs."""
    from nsm_installer import engine, games
    w = world
    engine.locate(w.product, "tgt", w.game)
    api = window.Api(w.mod / "nsm-product.json")
    started = []
    monkeypatch.setattr(window.os, "startfile", lambda x: started.append(x), raising=False)
    assert api.play() is False                      # no status asked yet: the game isn't known
    api.status()
    monkeypatch.setattr(window.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    monkeypatch.setattr(games, "game_running", lambda exe: True)
    assert api.play() is False and not started
    monkeypatch.setattr(games, "game_running", lambda exe: False)
    api._proc = object()
    assert api.play() is False and not started
    api._proc = None
    exe = w.game / api.product.target_game["exe"]
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"")
    api.product.target_game.pop("steamAppId", None)
    assert api.play() is True and started[-1] == [str(exe)]
    api.product.target_game["steamAppId"] = 2050650
    assert api.play() is True and started[-1] == "steam://rungameid/2050650"
