"""nsm-package and nsm-export (DESIGN #18) on a fake mod repo in a temp folder: what goes in and what stays out, the
release gate, the product file's names, stripping and leak scans, and REmix's packaging traps (docs/packaging.md).
The whole package (Python's embeddable package, pip, the exe's smoke test) runs only with NSM_PACKAGE_TEST=1: it goes
online and takes a minute."""
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from nsm_installer import export, launch, packager, product as products, steps, strip, window

HERE = Path(__file__).resolve()
KIT = HERE.parents[3]
INSTALLER_DIR = HERE.parents[1]
PIN = ("nsm-installer @ git+https://github.com/Nero-Snow-Mods/nsm-kit@nsm-installer-v0.1.0"
       "#subdirectory=packages/nsm-installer\n")

PRODUCT = {
    "format": 1, "id": "demo", "name": "Demo Mod", "version": "1.2.0", "dataFolder": "DemoMod",
    "games": {"tgt": {"name": "Target Game", "exe": "game.exe"}, "src1": {"name": "Source One", "exe": "src1.exe"},
              "src2": {"name": "Source Two", "exe": "src2.exe"}},
    "target": "tgt",
    "core": {"id": "base", "title": "Demo", "files": [
        {"from": "src/autorun", "to": "reframework/autorun", "include": ["demo_*.lua"]}]},
    "packFiles": [{"built": "natives/_Demo/{unit}"}],
    "packs": [
        {"id": "p1", "title": "Pack One", "sourceGame": "src1", "order": 1,
         "steps": [{"run": ["{python}", "tools/build/step_a.py", "{source}", "{build}/natives/_Demo/{unit}"]}]},
        {"id": "p2", "title": "Pack Two", "sourceGame": "src2", "order": 2, "released": False,
         "steps": [{"run": ["{python}", "tools/build/step_b.py", "{build}/natives/_Demo/{unit}"], "trace": True}]}],
    "credits": [{"name": "Some Tool", "what": "Converts things", "license": "MIT", "url": "https://example.org",
                 "notice": "third_party/some_tool/LICENSE.txt"}],
    "notes": "The demo mod.",
    "package": {
        "exe": "DemoMod",
        "files": ["src", "tools/build", "sheets", "LICENSE", "docs"],
        "inHouse": ["docs/**", "**/README.md", "sheets/design/**", "src/native/*.c"],
        "onlyUsed": ["tools/build"],
        "packFiles": ["sheets/{unit}/**"],
        "add": [{"from": "cache/some_tool", "to": "third_party/some_tool", "include": ["tool.exe", "LICENSE.txt"],
                 "credit": "Some Tool"}],
        "privateWords": "tools/private_words.json",
        "binaries": ["src/native/*.dll"],
        "export": {"files": ["tools/getters", "src/native"], "public": "public", "keepComments": ["src/native/*.c"]},
    },
}

FILES = {
    "src/autorun/demo_main.lua": "-- the main script\nlocal x = 1 -- one\nreturn x\n",
    "src/autorun/README.md": "about the scripts\n",
    "src/lib/convert.py": '"""Converts things."""\nimport json\n\n\ndef run():  # entry\n    return json.dumps(1)\n',
    "src/native/demo.dll": b"MZ\x00\x00 a dll of ours",
    "src/native/demo.c": "/* the helper (see docs/wiki/native.md) */\nint main(void) { return 0; }\n",
    "tools/build/step_a.py": "import helper\nimport sys\nprint(helper.X)\n",
    "tools/build/helper.py": "X = 1\n",
    "tools/build/step_b.py": "import only_b\n",
    "tools/build/only_b.py": "Y = 2\n",
    "tools/build/unused.py": "Z = 3\n",
    "tools/build/merc/__init__.py": "import helper\n",
    "tools/getters/get_tool.py": "# fetches the tool\nURL = 'https://example.org/tool.zip'\n",
    "tools/private_words.json": json.dumps({"words": ["secretname"], "people": ["Jo Author"],
                                            "paths": ["docs/wiki/"]}),
    "sheets/p1/rows.json": json.dumps({"notes": "what this is", "columns": {"a": "b"}, "rows": [{"a": 1}]}),
    "sheets/p2/rows.json": json.dumps({"rows": [{"a": 2}]}),
    "sheets/design/plan.json": json.dumps({"rows": []}),
    "docs/notes.md": "in-house notes\n",
    "LICENSE": "MIT\n",
    "cache/some_tool/tool.exe": b"MZ tool",
    "cache/some_tool/LICENSE.txt": "MIT, the tool's\n",
    "cache/some_tool/extra.dat": "not kept",
    "public/README.md": "# Demo Mod (public)\n",
    "requirements.txt": PIN,
}


def write(base, files):
    for rel, data in files.items():
        p = Path(base) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())


@pytest.fixture
def mod(tmp_path):
    root = tmp_path / "mod"
    write(root, FILES)
    (root / "nsm-product.json").write_text(json.dumps(PRODUCT, indent=1), encoding="utf-8")
    return root


def load(root, change=None):
    doc = json.loads((root / "nsm-product.json").read_text(encoding="utf-8"))
    if change:
        change(doc)
        (root / "nsm-product.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    p = products.load(root / "nsm-product.json")
    return p, packager.settings(p)


# ------------------------------------------------------------------ what goes in

def test_selection(mod):
    p, pkg = load(mod)
    files, dev, held = packager.select(p, pkg)
    assert dev == ["p2"]
    assert "tools/build/step_a.py" in files and "tools/build/helper.py" in files     # run by p1, imported by step_a
    assert "tools/build/merc/__init__.py" in files                                  # a package in it ships whole
    for out in ("tools/build/step_b.py", "tools/build/only_b.py", "tools/build/unused.py",   # dev pack's, unused
                "sheets/p2/rows.json", "docs/notes.md", "src/autorun/README.md", "sheets/design/plan.json"):
        assert out not in files, out
    assert "docs/notes.md" in held and "sheets/design/plan.json" in held


def test_a_test_package_takes_its_dev_packs_whole(mod):
    p, pkg = load(mod)
    files, dev, _ = packager.select(p, pkg, test_packs=["p2"])
    assert dev == []
    assert {"tools/build/step_b.py", "tools/build/only_b.py", "sheets/p2/rows.json"} <= set(files)
    assert "tools/build/unused.py" not in files
    doc = packager.shipped_doc(p, dev, ["p2"])
    assert [x["released"] for x in doc["packs"] if x["id"] == "p2"] == [True]


def test_a_packs_own_tool_and_check_go_only_with_the_pack(mod):
    def tool(doc):
        doc["package"]["add"].append({"from": "cache/p2_tool", "to": "third_party/p2_tool", "credit": "Some Tool", "packs": ["p2"]})
        doc["package"]["check"] = [["{python}", "always.py"], {"run": ["{python}", "p2.py"], "packs": ["p2"]}]
    p, pkg = load(mod, tool)
    without = packager.for_packs(p, pkg, packager.dev_packs(p))
    assert len(without["add"]) == 1 and without["check"] == [["{python}", "always.py"]]
    with_it = packager.for_packs(p, pkg, packager.dev_packs(p, ["p2"]))
    assert len(with_it["add"]) == 2 and with_it["check"][1] == ["{python}", "p2.py"]
    pkg["add"][1]["packs"] = ["nobody"]
    with pytest.raises(packager.PackageError, match="nobody"):
        packager.for_packs(p, pkg, [])


def test_dev_only_steps_and_test_packs_in_the_shipped_product_file(mod):
    """#18: a step's `released: false` is left out of the player's product file and its script doesn't ship (onlyUsed),
    unless a test package names its pack, which ships whole. #22: a test pack is marked `test` (its steps get
    NSM_TEST)."""
    def dev_step(doc):
        doc["packs"][0]["steps"].append({"run": ["{python}", "tools/build/unused.py"], "released": False})
    p, pkg = load(mod, dev_step)
    assert len(p.unit("p1").steps) == 1 and len(p.unit("p1").all_steps) == 2
    assert len(products.load(mod / "nsm-product.json", dev=True).unit("p1").steps) == 2, "a --dev run has it"
    files, dev, _ = packager.select(p, pkg)
    assert "tools/build/unused.py" not in files
    doc = packager.shipped_doc(p, dev)
    p1 = next(x for x in doc["packs"] if x["id"] == "p1")
    assert len(p1["steps"]) == 1 and "test" not in p1 and products.check(doc) == []
    files, dev, _ = packager.select(p, pkg, test_packs=["p1", "p2"])
    assert {"tools/build/unused.py", "tools/build/step_b.py"} <= set(files)
    doc = packager.shipped_doc(p, dev, ["p1", "p2"])
    p1, p2 = (next(x for x in doc["packs"] if x["id"] == i) for i in ("p1", "p2"))
    assert len(p1["steps"]) == 2 and not any("released" in s for s in p1["steps"]), "a test pack's steps, released"
    assert p1["test"] is True and p2["test"] is True and p2["released"] is True and products.check(doc) == []
    shipped = products.Product(doc, mod)
    assert shipped.unit("p1").test and len(shipped.unit("p1").steps) == 2


def test_shipped_product_file(mod):
    p, pkg = load(mod)
    doc = packager.shipped_doc(p, ["p2"])
    assert "package" not in doc and [x["id"] for x in doc["packs"]] == ["p1"]
    assert products.check(doc) == []


def test_in_house_data_read_by_shipped_code_stops(mod):
    """REmix 2026-11-30: a sheet left out of the package was read by a build step, so only players' builds failed."""
    p, pkg = load(mod)
    write(mod, {"tools/build/helper.py": "# plan.json is only named here\nX = 1\n"})
    files, _, held = packager.select(p, pkg)
    assert packager.held_back_read(mod, files, held) == []      # a comment doesn't count
    write(mod, {"tools/build/helper.py": "import json\nX = json.load(open('sheets/design/plan.json'))\n"})
    assert packager.held_back_read(mod, files, held) == ["sheets/design/plan.json by tools/build/helper.py"]
    write(mod, {"tools/build/helper.py": "def rows(n): pass\nX = rows('plan')\n"})
    assert packager.held_back_read(mod, files, held) == ["sheets/design/plan.json by tools/build/helper.py"]


def test_the_package_holds_what_the_product_names(mod, tmp_path):
    p, pkg = load(mod)
    files, dev, _ = packager.select(p, pkg)
    app = tmp_path / "app"
    packager.copy_files(mod, files, app)
    doc = packager.shipped_doc(p, dev)
    assert packager.named_but_missing(doc, app) == ["credit 'Some Tool': third_party/some_tool/LICENSE.txt isn't in files/app/"]
    packager.add_third_party(mod, app, pkg, doc["credits"])
    assert packager.named_but_missing(doc, app) == []
    (app / "tools/build/step_a.py").unlink()
    (app / "src/autorun/demo_main.lua").unlink()
    assert sorted(packager.named_but_missing(doc, app)) == [
        "base: no file under src/autorun matching ['demo_*.lua']",
        "p1: step 'step_a.py' runs tools/build/step_a.py, which isn't in files/app/"]


def test_add_copies_only_the_kept_files_and_needs_each(mod, tmp_path):
    p, pkg = load(mod)
    app = tmp_path / "app"
    assert packager.add_third_party(mod, app, pkg, p.d["credits"]) == ["third_party/some_tool"]
    assert sorted(f.name for f in (app / "third_party/some_tool").iterdir()) == ["LICENSE.txt", "tool.exe"]
    (mod / "cache/some_tool/tool.exe").unlink()
    with pytest.raises(packager.PackageError, match="missing tool.exe"):
        packager.add_third_party(mod, tmp_path / "app2", pkg, p.d["credits"])


def test_only_one_exe_of_ours(tmp_path):
    """Antivirus and mod sites look at every exe: ours is the renamed pythonw.exe; pip's --target launchers are out."""
    write(tmp_path, {"DemoMod.exe": b"", "files/app/third_party/some_tool/tool.exe": b"",
                     "files/lib/bin/nsm-install.exe": b"", "files/app/tools/sneaky.exe": b""})
    assert packager.stray_exes(tmp_path, "DemoMod", ["third_party/some_tool"]) == [
        "files/app/tools/sneaky.exe", "files/lib/bin/nsm-install.exe"]
    # #40: our own built program (a mod's converter), named in package.binaries, ships
    write(tmp_path, {"files/app/bin/forge/forge.exe": b""})
    assert packager.stray_exes(tmp_path, "DemoMod", ["third_party/some_tool"], ["bin/forge/*.exe", "tools/*.dll"]) == [
        "files/app/tools/sneaky.exe", "files/lib/bin/nsm-install.exe"]


def test_product_rules_for_the_package(mod):
    def python_exe(d):
        d["package"]["exe"] = "pythonw"
    with pytest.raises(Exception, match="starts with 'python'"):
        load(mod, python_exe)

    def uncredited(d):
        d["package"]["exe"] = "DemoMod"
        d["package"]["add"][0]["credit"] = "Nobody"
    with pytest.raises(Exception, match="'Nobody' is not in credits"):
        load(mod, uncredited)


def test_examples_still_validate():
    for f in sorted((KIT / "examples").glob("*/nsm-product.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        assert products.check(doc) == [], f


# ------------------------------------------------------------------ the release gate (DESIGN #7)

def tags(*names):
    return lambda url: list(names)


def test_gate_refuses_a_release_with_a_newer_patch(mod):
    said = []
    with pytest.raises(packager.PackageError, match="newer patch"):
        packager.gate(mod / "requirements.txt", test=False, out=said.append,
                      tags_of=tags("nsm-installer-v0.1.0", "nsm-installer-v0.1.1"))
    line = packager.gate(mod / "requirements.txt", test=True, out=said.append,
                         tags_of=tags("nsm-installer-v0.1.0", "nsm-installer-v0.1.1"))
    assert line == PIN.strip()
    assert any("a test package goes on" in s for s in said)


def test_gate_passes_current_and_newer_minor(mod):
    out = []
    assert packager.gate(mod / "requirements.txt", False, out.append,
                         tags("nsm-installer-v0.1.0", "nsm-installer-v0.2.0")) == PIN.strip()
    assert any("newer minor" in s for s in out)


def test_gate_refuses_what_it_cant_check(mod):
    def offline(url):
        raise RuntimeError("offline")
    with pytest.raises(packager.PackageError, match="couldn't be checked"):
        packager.gate(mod / "requirements.txt", False, lambda s: None, offline)
    write(mod, {"requirements.txt": PIN.replace("@nsm-installer-v0.1.0", "@main")})
    with pytest.raises(packager.PackageError, match="couldn't be checked"):
        packager.gate(mod / "requirements.txt", False, lambda s: None, tags("nsm-installer-v0.1.0"))
    write(mod, {"requirements.txt": "numpy==2\n"})
    with pytest.raises(packager.PackageError, match="no nsm-installer pin"):
        packager.gate(mod / "requirements.txt", False, lambda s: None, tags())


# ------------------------------------------------------------------ stripping and leaks

def test_strip_python_keeps_lines_and_code():
    text = '"""Module doc\nover two lines."""\nimport os  # why\n\n\ndef f():\n    """Doc."""\n    return os.sep  # x\n'
    out = strip.strip_python(text)
    assert out.count("\n") == text.count("\n")
    assert "#" not in out and "Module doc" not in out and "return os.sep" in out


def test_strip_json_and_scrub():
    private = strip.Private(words=["secretname"], people=["Jo Author"], paths=["docs/wiki/"])
    text = json.dumps({"notes": "why", "columns": {}, "rows": [{"name": "a (Jo Author, docs/wiki/x.md)", "n": 1}]})
    assert json.loads(strip.strip_json(text, private)) == {"rows": [{"name": "a", "n": 1}]}


def test_leaks(tmp_path):
    private = strip.Private(words=["secretname"], people=["Jo Author"], paths=["docs/wiki/"])
    write(tmp_path, {"a.py": "x = 1\npath = 'C:/Users/someone/x'\n", "b.lua": "-- by Jo Author\n",
                     "c.json": '{"see": "docs/wiki/x.md"}', "d.txt": "secretname\n", "e.py": "ok = True\n"})
    rels = ["a.py", "b.lua", "c.json", "d.txt", "e.py"]
    assert [(f, n) for f, n, _ in strip.find_leaks(tmp_path, rels, private)] == [
        ("a.py", 2), ("b.lua", 1), ("c.json", 1), ("d.txt", 1)]
    assert [f for f, _, _ in strip.find_leaks(tmp_path, rels, private, allow_people=True)] == ["a.py", "c.json", "d.txt"]
    write(tmp_path, {"x.dll": b"MZ C:\\Users\\builder\\src\\x.c", "y.dll": "C:\\Users\\b".encode("utf-16-le"),
                     "z.dll": b"MZ clean"})
    assert [Path(f).name for f in strip.find_binary_leaks([tmp_path / n for n in ("x.dll", "y.dll", "z.dll")])] == [
        "x.dll", "y.dll"]


def test_private_words_file_never_ships(mod):
    p, pkg = load(mod, lambda d: d["package"]["files"].append("tools/private_words.json"))
    files, _, _ = packager.select(p, pkg)
    assert "tools/private_words.json" not in files


def test_notice_lists_every_part(mod):
    p, pkg = load(mod)
    text = packager.top_notice(p, pkg, "3.14.7", {"nsm-installer": "0.1.0", "numpy": "2.5.4"},
                               {"nsm-installer": "third_party/nsm-installer", "numpy": "third_party/numpy"})
    for want in ("Demo Mod 1.2.0", "DemoMod.exe", "Python 3.14.7", "nsm-installer 0.1.0", "numpy 2.5.4",
                 "Some Tool; Converts things; MIT", "files/app/third_party/some_tool/LICENSE.txt", "Microsoft Edge"):
        assert want in text, want


def test_top_modules(tmp_path):
    write(tmp_path, {"lib/numpy-2.5.4.dist-info/RECORD": "numpy/__init__.py,,\nnumpy.libs/x.dll,,\n"
                                                         "numpy-2.5.4.dist-info/METADATA,,\n../../bin/f2py.exe,,\n",
                     "lib/six-1.dist-info/RECORD": "six.py,,\nsix-1.dist-info/RECORD,,\n"})
    assert packager.top_modules(tmp_path / "lib") == ["numpy", "six"]


# ------------------------------------------------------------------ packaged runs (REmix's traps)

def test_a_packaged_step_runs_through_run(monkeypatch, tmp_path):
    """Packaged, {python} is <Mod>.exe, which reads its first argument as a command: a step's script and a traced
    step's -m go through `run`, else the exe takes the script for an unknown installer command."""
    p = products.load(packager_mod(tmp_path))
    ctx = steps.Context(p, p.unit("p2"), tmp_path / "build")
    step = p.unit("p2").steps[0]
    assert steps.command(ctx, step)[:3] == [sys.executable, "-m", "nsm_installer.trace"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert steps.command(ctx, step)[:4] == [sys.executable, "run", "-m", "nsm_installer.trace"]
    plain = dict(step, trace=False)
    assert steps.command(ctx, plain)[:3] == [sys.executable, "run", "tools/build/step_b.py"]    # from app/
    assert steps.command(ctx, {"run": ["tools/getters/get_tool.py"]})[0] == str(p.root / "tools/getters/get_tool.py")


def packager_mod(tmp_path):
    root = tmp_path / "m"
    write(root, FILES)
    (root / "nsm-product.json").write_text(json.dumps(PRODUCT), encoding="utf-8")
    return root / "nsm-product.json"


def test_run_module(tmp_path, monkeypatch, capsys):
    write(tmp_path, {"app/mymod.py": "import sys\nprint('ran', sys.argv[1:])\nsys.exit(3)\n"})
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert launch.run_module("mymod", ["a", "b"], tmp_path / "app") == 3
    assert "ran ['a', 'b']" in capsys.readouterr().out


def test_the_packaged_window_installs_with_hard_links(monkeypatch, tmp_path):
    """REmix #194: the packaged installer hard links a pack's built files (2 MB written, not 1.4 GB); in a checkout
    the window copies, as install does by default."""
    api = window.Api(packager_mod(tmp_path))
    started = []
    monkeypatch.setattr(api, "_no_game", lambda: None)
    monkeypatch.setattr(api, "_start", lambda args: started.append(args) or True)
    api.install(["p1"])
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    api.install(["p1"])
    assert "--link" not in started[0] and started[1][-1] == "--link"


# ------------------------------------------------------------------ nsm-export

def test_export(mod, tmp_path):
    dest = tmp_path / "public"
    (dest / ".git").mkdir(parents=True)
    (dest / ".git/HEAD").write_text("ref", encoding="utf-8")
    (dest / "stale.txt").write_text("from the last export", encoding="utf-8")
    export.export(mod / "nsm-product.json", dest, out=lambda s: None)
    got = {f.relative_to(dest).as_posix() for f in dest.rglob("*") if f.is_file()}
    assert {"README.md", "nsm-product.json", "tools/getters/get_tool.py", "src/native/demo.c", "tools/build/step_a.py",
            ".git/HEAD"} <= got
    for out in ("stale.txt", "docs/notes.md", "tools/build/unused.py", "sheets/p2/rows.json",
                "tools/private_words.json", "public/README.md"):
        assert out not in got, out
    assert (dest / "README.md").read_text(encoding="utf-8") == "# Demo Mod (public)\n"       # as it is
    assert "fetches" not in (dest / "tools/getters/get_tool.py").read_text(encoding="utf-8")   # stripped
    c = (dest / "src/native/demo.c").read_text(encoding="utf-8")
    assert "the helper" in c and "docs/wiki" not in c                    # comments kept, the aside out


def test_export_stops_on_a_leak_and_leaves_nothing(mod, tmp_path):
    write(mod, {"tools/build/helper.py": "X = 'secretname'\n"})
    dest = tmp_path / "public"
    with pytest.raises(packager.PackageError, match="secretname"):
        export.export(mod / "nsm-product.json", dest, out=lambda s: None)
    assert list(dest.iterdir()) == []


# ------------------------------------------------------------------ the whole package (online, opt-in)

@pytest.mark.skipif(os.environ.get("NSM_PACKAGE_TEST") != "1" or os.name != "nt",
                    reason="online and slow: set NSM_PACKAGE_TEST=1 (Windows)")
def test_whole_package(mod, tmp_path):
    minor = f"{sys.version_info[0]}.{sys.version_info[1]}"
    if not (INSTALLER_DIR / "src/nsm_installer/packaged/python" / f"incorporated-{minor}.txt").is_file():
        pytest.skip(f"no incorporated-{minor}.txt: package with a Python nsm-installer has Python's notices for")
    said = []
    try:
        z = packager.package(mod / "nsm-product.json", dist=tmp_path / "dist", installer=str(INSTALLER_DIR),
                             out=said.append, gate_tags=tags("nsm-installer-v0.1.0"))
    except packager.PackageError as e:
        if "no embeddable package" in str(e):
            pytest.skip(str(e))
        raise
    assert z.name == "DemoMod-1.2.0-test.zip"
    names = set(zipfile.ZipFile(z).namelist())
    for want in ("DemoMod/DemoMod.exe", "DemoMod/files/lib/sitecustomize.py", "DemoMod/THIRD-PARTY-NOTICES.txt",
                 "DemoMod/files/app/nsm-product.json", "DemoMod/files/app/VERSION",
                 "DemoMod/files/app/tools/build/step_a.py", "DemoMod/files/app/third_party/python/LICENSE.txt",
                 "DemoMod/files/app/third_party/python/INCORPORATED.txt",
                 "DemoMod/files/app/third_party/nsm-installer/LICENSE",
                 "DemoMod/files/app/third_party/some_tool/tool.exe", "DemoMod/files/lib/nsm_installer/__init__.py"):
        assert want in names, want
    for never in ("DemoMod/python.exe", "DemoMod/pythonw.exe", "DemoMod/files/python/python.exe",
                  "DemoMod/files/python/pythonw.exe", "DemoMod/files/app/docs/notes.md",
                  "DemoMod/files/app/tools/build/step_b.py", "DemoMod/files/app/tools/private_words.json"):
        assert never not in names, never
    assert not [n for n in names if n.startswith("DemoMod/files/lib/bin/")]
    # DESIGN #20: at the top, the exe, the notices, what Windows loads beside the exe, and files/
    short = f"python{sys.version_info[0]}{sys.version_info[1]}"
    top = {n.split("/")[1] for n in names if n.count("/") >= 1 and n.split("/")[1]}
    assert top == {"DemoMod.exe", "THIRD-PARTY-NOTICES.txt", f"{short}.dll", f"{short}._pth", "vcruntime140.dll",
                   "vcruntime140_1.dll", "files"}, top
    exe = tmp_path / "dist/DemoMod/DemoMod.exe"
    # REmix #1070: a zip downloaded in a browser marks every file it extracts; the exe and its DLLs must still run
    for f in (tmp_path / "dist/DemoMod").rglob("*"):
        if f.is_file() and f.suffix.lower() in (".exe", ".dll", ".pyd", ".zip"):
            with open(f"{f}:Zone.Identifier", "w", encoding="utf-8") as s:
                s.write("[ZoneTransfer]\nZoneId=3\n")
    assert packager.smoke(tmp_path / "dist/DemoMod", "DemoMod") == []
    r = subprocess.run([str(exe), "run", "tools/build/step_a.py"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout.strip() == "1", r.stdout + r.stderr
    # #39: only the package's own folders, never the player's user site-packages or the top folder; `run` puts the
    # script's own folder first, as Python does for a script
    pkg = tmp_path / "dist/DemoMod"
    (pkg / "files/app/tools/build/paths.py").write_text("import json, sys\nprint(json.dumps(sys.path))\n",
                                                        encoding="utf-8")
    r = subprocess.run([str(exe), "run", "tools/build/paths.py"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    got = [os.path.normcase(os.path.abspath(p)) for p in json.loads(r.stdout)]
    want = [pkg / "files/app/tools/build", pkg / f"files/python/{short}.zip", pkg / "files/python", pkg / "files/lib"]
    assert got == [os.path.normcase(str(p)) for p in want], got
