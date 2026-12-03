"""The command line (nsm-install), run as a process on the fake world: exit codes, --json, --events, status without the
game. Moved from the end of REmix's tools/check/install_cases/units.py (REmix main 8dc7f3cf)."""
import json
import os
import subprocess
import sys

from nsm_installer.errors import MISSING, NOT_INSTALLED, OK, USAGE


def run(w, *args):
    env = {**os.environ, "LOCALAPPDATA": str(w.tmp / "LocalAppData"), "PYTHONIOENCODING": "utf8",
           "PROGRAMDATA": str(w.tmp / "no-programdata")}
    return subprocess.run([sys.executable, "-m", "nsm_installer", *args, "--product", str(w.mod)],
                          capture_output=True, text=True, encoding="utf-8", env=env)


def test_command_line(world):
    w = world
    w.reframework()
    g = ["--game-dir", str(w.game)]
    p = run(w, "uninstall", "p1", "--json", *g)
    out = json.loads(p.stdout)
    assert p.returncode == NOT_INSTALLED and out["ok"] is False and out["code"] == NOT_INSTALLED
    p = run(w, "install", "--events", "--build", str(w.build), "--source", str(w.src1), "p1", "base", *g)
    lines = [json.loads(x) for x in p.stdout.splitlines()]
    assert p.returncode == OK, p.stdout + p.stderr
    assert lines[0]["event"] == "plan" and lines[-1]["event"] == "result" and lines[-1]["ok"]
    assert {"part", "files"} <= {x["event"] for x in lines}
    p = run(w, "status", "--json", "--quick", "--build", str(w.build), *g)
    out = json.loads(p.stdout)
    assert p.returncode == OK and out["units"][0]["unit"] == "base" and out["units"][0]["installed"]
    p = run(w, "status", *g)
    assert p.returncode == OK and "Target Game:" in p.stdout and "installed" in p.stdout
    p = run(w, "uninstall", "all", *g)
    assert p.returncode == OK and "uninstalled base" in p.stdout
    p = run(w, "validate")
    assert p.returncode == OK and "ok (demo 1.0.0)" in p.stdout


def test_command_line_without_the_game(world):
    """Issue #3: status exits 0 and says the game wasn't found; an install exits 3."""
    w = world
    nowhere = str(w.tmp / "NoGame")
    p = run(w, "status", "--json", "--game-dir", nowhere)
    out = json.loads(p.stdout)
    assert p.returncode == OK and out["game"]["found"] is False and out["problems"]
    p = run(w, "status", "--game-dir", nowhere)
    assert p.returncode == OK and "NOT FOUND" in p.stdout
    p = run(w, "install", "--game-dir", nowhere)
    assert p.returncode == MISSING and "wasn't found" in p.stderr


def test_command_line_bad_product(world):
    (world.mod / "nsm-product.json").write_text("{}", encoding="utf-8")
    p = run(world, "status", "--json")
    assert p.returncode == USAGE and json.loads(p.stdout)["problems"]
