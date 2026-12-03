"""The fake world the engine's tests run in, all in a temp folder (never a real game): a mod's product folder with its
core's scripts and an nsm-product.json, the target game with REFramework, a pack's source game, and a build. Moved from
REmix's tools/check/install_cases/fake.py (REmix main 8dc7f3cf), with REmix's names replaced by neutral ones."""
import json
from pathlib import Path

import pytest

from nsm_installer import engine, games, product as products
from nsm_installer.errors import InstallError

PRODUCT = {
    "format": 1, "id": "demo", "name": "Demo Mod", "version": "1.0.0", "dataFolder": "DemoMod",
    "games": {
        "tgt": {"name": "Target Game", "exe": "game.exe"},
        "src1": {"name": "Source One", "exe": "src1.exe"},
        "src2": {"name": "Source Two", "exe": "src2.exe"},
    },
    "target": "tgt",
    "reframework": {"asset": "TGT.zip", "page": "https://github.com/praydog/REFramework/releases/latest",
                    "minBuild": None},
    "core": {"id": "base", "title": "Demo", "alone": False, "files": [
        {"from": "src/autorun", "to": "reframework/autorun", "include": ["demo_*.lua", "demo/**/*.lua"]}]},
    "packFiles": [{"built": "natives/stm/_Demo/{unit}"}, {"built": "natives/stm/streaming/_Demo/{unit}"},
                  {"built": "reframework/data/demo/{unit}"}],
    "packs": [{"id": "p1", "title": "Pack One", "sourceGame": "src1", "order": 1},
              {"id": "p2", "title": "Pack Two", "sourceGame": "src2", "order": 2}],
    "build": {"ignore": ["reframework/data/demo/packs.json"]},
    "ownFolders": ["natives/stm/_Demo", "natives/stm/streaming/_Demo", "reframework/data/demo"],
    "index": {"path": "reframework/data/demo/packs.json"},
    "playerData": ["reframework/data/demo", "reframework/data/demo_logs"],
}

CORE_FILES = {"demo_main.lua": "-- main", "demo_keys.lua": "-- keys", "demo/loader.lua": "-- loader",
              "demo/chars/state.lua": "-- state", "readme.txt": "not ours to install", "other.lua": "-- not matched"}
P1_FILES = {"natives/stm/_Demo/p1/Weapon/cat.user.2": b"catalog",
            "natives/stm/_Demo/p1/Character/ch.mesh.1": b"mesh" * 100,
            "natives/stm/streaming/_Demo/p1/Character/t.tex.1": b"tex" * 50,
            "reframework/data/demo/p1/pack.json": b'{"pack": "p1"}'}
P2_FILES = {"natives/stm/_Demo/p2/Weapon/b.user.2": b"b",
            "natives/stm/streaming/_Demo/p2/Character/t.tex.1": b"t",
            "reframework/data/demo/p2/pack.json": b'{"pack": "p2"}'}


def write(base, files):
    for rel, data in files.items():
        p = Path(base) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


def tree(folder):
    """Every file and folder under folder, files with their bytes."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() if p.is_file() else None for p in Path(folder).rglob("*")}


def expect(code, fn, *args, **kw):
    """(the InstallError) when fn raises one with this code; fails the test otherwise."""
    with pytest.raises(InstallError) as e:
        fn(*args, **kw)
    assert e.value.code == code, f"exit {e.value.code}, wanted {code}: {e.value.message}"
    return e.value


class World:
    def __init__(self, tmp):
        self.tmp = tmp
        self.mod, self.game, self.src1, self.src2, self.build = (tmp / "mod", tmp / "Game", tmp / "Source1",
                                                                  tmp / "Source2", tmp / "build")
        write(self.mod / "src" / "autorun", CORE_FILES)
        self.save(PRODUCT)
        self.game.mkdir()
        (self.game / "game.exe").write_bytes(b"exe")
        self.src1.mkdir()
        (self.src1 / "src1.exe").write_bytes(b"exe")
        self.src2.mkdir()
        (self.src2 / "src2.exe").write_bytes(b"exe")
        write(self.build, P1_FILES)
        write(self.build, {"reframework/data/demo/packs.json": json.dumps({"packs": ["p1"], "debug": 8}).encode()})
        self.product = products.load(self.mod)

    def save(self, doc):
        (self.mod / "nsm-product.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        self.product = products.load(self.mod) if (self.mod / "nsm-product.json").exists() else None

    def edit(self, **changes):
        """The product file with these top-level keys changed (None removes one)."""
        doc = json.loads((self.mod / "nsm-product.json").read_text(encoding="utf-8"))
        for k, v in changes.items():
            if v is None:
                doc.pop(k, None)
            else:
                doc[k] = v
        self.save(doc)

    def reframework(self):
        (self.game / "dinput8.dll").write_bytes(b"dll")

    def kw(self, **more):
        return {"game_dir": self.game, "build": self.build, **more}

    def install(self, units=None, **kw):
        return engine.install(self.product, units, **{**self.kw(sources=[f"p1={self.src1}", f"p2={self.src2}"]),
                                                      **kw})

    def uninstall(self, units, **kw):
        return engine.uninstall(self.product, units, game_dir=self.game, **kw)

    def status(self, **kw):
        return engine.status(self.product, **{**self.kw(sources=[f"p1={self.src1}", f"p2={self.src2}"]), **kw})

    def record(self, unit):
        return json.loads((self.game / "reframework/data/nsm/demo" / f"{unit}.json").read_text(encoding="utf-8"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The fake world, with no real Steam, Epic, game process or %LOCALAPPDATA% able to change a result."""
    monkeypatch.setattr(games, "steam_roots", lambda: [])
    monkeypatch.setattr(games, "epic_manifests", lambda: tmp_path / "no-epic")
    monkeypatch.setattr(games, "game_running", lambda exe: False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    return World(tmp_path)
