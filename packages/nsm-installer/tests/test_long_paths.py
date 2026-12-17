"""Issue #34: with Windows' long paths off (the default), a plain path of 260 characters or more is not found. A file
not ours whose own path fits, but whose safety copy's path (reframework/data/nsm/<product>/backup/<unit>/<path>, about
40 characters more) doesn't, stopped an install halfway. Every file operation in the game goes through the extended
form (files.long). The test runs with long paths off simulated: the OS calls refuse a plain path of 260 or more, as
Windows does with them off (this PC and CI may have them on)."""
import builtins
import contextlib
import io
import os
import sys

import pytest

from conftest import expect, tree, write
from nsm_installer.errors import CONFLICT

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows' path limit")
LIMIT = 260


def too_long(p):
    try:
        s = os.fspath(p)
    except TypeError:
        return False            # a file descriptor
    s = s.decode() if isinstance(s, bytes) else s
    return len(os.path.abspath(s)) >= LIMIT and not s.startswith("\\\\?\\")


@contextlib.contextmanager
def long_paths_off(monkeypatch):
    """os, os.path and open refuse a plain path of 260 characters or more, as Windows does with long paths off."""
    def refuse(fn, answer=None):
        def call(*a, **k):
            if any(too_long(x) for x in a[:2] if isinstance(x, (str, bytes, os.PathLike))):
                if answer is not None:
                    return answer
                raise FileNotFoundError(2, "The system cannot find the path specified (long paths off)", str(a[0]))
            return fn(*a, **k)
        return call
    with monkeypatch.context() as m:
        for name in ("stat", "lstat", "mkdir", "rmdir", "unlink", "remove", "replace", "rename", "link", "scandir",
                     "listdir", "utime", "chmod"):
            m.setattr(os, name, refuse(getattr(os, name)))
        for name in ("exists", "lexists", "isdir", "isfile"):
            m.setattr(os.path, name, refuse(getattr(os.path, name), answer=False))
        m.setattr(builtins, "open", refuse(builtins.open))
        m.setattr(io, "open", refuse(io.open))
        yield


def deep(world, room):
    """A core file whose installed path in the game is `room` characters short of 260."""
    w = world
    top = len(str(w.game / "reframework/autorun/demo/x.lua"))
    folder = "d" * 40
    parts = []
    while top + sum(len(p) + 1 for p in parts) + len(folder) + 1 < LIMIT - room:
        parts.append(folder)
    last = LIMIT - room - top - sum(len(p) + 1 for p in parts) - 1
    if last > 0:
        parts.append("e" * last)
    rel = "/".join(["reframework/autorun/demo", *parts, "x.lua"])
    assert len(str(w.game / rel)) == LIMIT - room, len(str(w.game / rel))
    write(w.mod / "src/autorun", {rel.removeprefix("reframework/autorun/"): "-- ours"})
    return rel


def test_a_safety_copy_past_260_characters(world, monkeypatch):
    w = world
    w.reframework()
    rel = deep(w, room=4)
    write(w.game, {rel: "-- a hand copy"})
    before = tree(w.game)
    with long_paths_off(monkeypatch):
        e = expect(CONFLICT, w.install, ["base"])
        assert rel in e.details["conflicts"]["base"]["notOurs"]
        r = w.install(["base"], force=True)
    assert r["units"][0]["safetyCopies"] == 1
    assert (w.game / rel).read_text(encoding="utf-8") == "-- ours"
    copy = w.game / "reframework/data/nsm/demo/backup/base" / rel
    assert len(str(copy)) > LIMIT and copy.read_text(encoding="utf-8") == "-- a hand copy"
    with long_paths_off(monkeypatch):
        st = w.status()
        assert next(u for u in st["units"] if u["unit"] == "base")["safetyCopies"] == [rel]
        r = w.uninstall(["base"])
    assert r["units"][0]["restored"] == [rel]
    assert tree(w.game) == before           # the hand copy back, every folder we made gone


def test_installed_files_past_260_characters(world, monkeypatch):
    """Our own files deep in the game (a path of 260 or more): installed, checked, reinstalled and uninstalled."""
    w = world
    w.reframework()
    rel = deep(w, room=-30)                 # 30 past the limit
    assert len(str(w.game / rel)) >= LIMIT
    before = tree(w.game)
    with long_paths_off(monkeypatch):
        w.install(["base"])
        st = w.status()
        base = next(u for u in st["units"] if u["unit"] == "base")
        assert base["missing"] == [] and base["changed"] == [], base
        w.install(["base"])
        w.uninstall(["base"])
    assert tree(w.game) == before


def test_a_built_file_past_260_characters_is_there(tmp_path, monkeypatch):
    """REmix #2779: a step's deep build file (260 or more) was called missing, so the step was stale on every build."""
    from nsm_installer import steps
    rel = "/".join(["d" * 40] * 7 + ["x.user.2"])
    f = tmp_path / rel
    assert len(str(f)) >= LIMIT
    os.makedirs("\\\\?\\" + str(f.parent), exist_ok=True)
    with open("\\\\?\\" + str(f), "w", encoding="utf-8") as h:
        h.write("built")
    rec = {"writes": [rel, "gone.user.2"]}
    with long_paths_off(monkeypatch):
        assert steps.missing_writes(tmp_path, rec) == ["gone.user.2"]
