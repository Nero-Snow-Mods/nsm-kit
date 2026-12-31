"""`nsm-package`: a mod's portable zip (DESIGN #4, #18): dist/<zip>-<version>.zip, needing no Python on the player's PC.
Moved from Resident Evil REmix's tools/release/package.py (REmix main c41255ff); what goes in is the product file's
`package` section (docs/packaging.md), never a list in this file.

    nsm-package [--product nsm-product.json]                 # a release: the gate must pass
    nsm-package --test-packs p2,p3 [--installer <path>]      # a test package: <zip>-<version>-test.zip

A developer tool, run in the mod's repo on Windows with a 64-bit Python (pip and PowerShell needed); it goes online
for Python's embeddable package and the wheels. What it makes never does (DESIGN #4).

What goes in, laid out as layout.py says (DESIGN #20: at the top only the exe, the notices and what Windows loads beside
the exe; everything else under files/):
- Python's embeddable package for the Python doing the packaging (python.org's python-<v>-embed-amd64.zip, cached; its
  pythonw.exe and DLL checked to be signed by the Python Software Foundation), pythonw.exe renamed <exe>.exe and
  python.exe left out: the exe, Python's DLL and the vcruntime DLLs at the top, the rest in files/python/; the ._pth
  naming the standard library's zip, files/python/ and files/lib/; nsm-installer's packaged/sitecustomize.py in
  files/lib/, which hands every start to nsm_installer.launch (the window, the command line, `run <script>` for build
  steps).
- files/lib/: nsm-installer at the version the mod pins (`package.installer`, default requirements.txt), and the wheels in
  `package.requirements` for that Python on 64-bit Windows. Each must be in the product's credits (CLAUDE.md rule 5)
  and carry licence files; they go to files/app/third_party/<name>/.
- files/app/: the product file, with dev-only packs left out (`released: false`, unless --test-packs), and the mod's files
  (`package.files`) in the repo's layout, less `inHouse` patterns, a dev pack's own files (`packFiles`), and scripts
  in `onlyUsed` folders that no shipped build step runs and no shipped code imports. Our notes stripped (strip.py),
  then scanned for private words, user folders and pointers to in-house notes; our binaries for user folders.
- `package.add`: third-party tools and their notices, copied as they are into files/app/, each naming its credit.
- THIRD-PARTY-NOTICES.txt at the top: the mod's own notice, then every part and where its licence is.

Every check runs before the zip is written; a failed one stops packaging with what to fix. Then the package's own exe
is run (smoke): it validates its product file, answers status with no game, and imports everything in lib/.
"""
import argparse
import ast
import compileall
import json
import os
import platform
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import urllib.error
import urllib.request
import zipfile
from importlib import resources
from pathlib import Path

from nsm_installer import files as F, layout, pins, product as products, strip
from nsm_installer.errors import InstallError

EMBED = "https://www.python.org/ftp/python/{v}/python-{v}-embed-amd64.zip"
PSF = "Python Software Foundation"
INSTALLER = "nsm-installer"
SKIP_DIRS = {"__pycache__", ".git", ".venv", "node_modules"}
LICENCE_NAMES = re.compile(r"^(licen[cs]e|copying|notice|authors)", re.I)


class PackageError(RuntimeError):
    """Packaging stops: what to fix."""


def stop(text):
    raise PackageError(text)


# ------------------------------------------------------------------ what goes in

def settings(product):
    """The product's `package` section with its defaults."""
    pkg = product.d.get("package")
    if not pkg:
        stop(f"{product.root / 'nsm-product.json'} has no `package` section: docs/packaging.md says what goes in it")
    exe = pkg.get("exe") or product.data_folder
    return {"exe": exe, "zip": pkg.get("zip") or exe, "files": pkg["files"], "inHouse": pkg.get("inHouse", []),
            "onlyUsed": [p.rstrip("/") for p in pkg.get("onlyUsed", [])], "packFiles": pkg.get("packFiles", []),
            "requirements": pkg.get("requirements"), "installer": pkg.get("installer", "requirements.txt"),
            "check": pkg.get("check", []), "add": pkg.get("add", []), "keepNotes": pkg.get("keepNotes", []),
            "privateWords": pkg.get("privateWords"), "binaries": pkg.get("binaries", []),
            "notice": pkg.get("notice"), "export": pkg.get("export", {})}


def dev_packs(product, test_packs=()):
    """Packs left out of the player's installer: `released: false` (REmix DESIGN #94), unless a test package names them."""
    return sorted(p.id for p in product.packs.values() if not p.released and p.id not in test_packs)


def wanted(entry, dev):
    """Whether an `add` or `check` entry goes with this package: it names no `packs`, or one of them is in."""
    packs = entry.get("packs") if isinstance(entry, dict) else None
    return packs is None or any(p not in dev for p in packs)


def for_packs(product, pkg, dev):
    """The settings without the `add` and `check` entries of left-out packs."""
    for key in ("add", "check"):
        if bad := sorted({p for e in pkg[key] if isinstance(e, dict) for p in e.get("packs", [])} - set(product.packs)):
            stop(f"package.{key} names no pack of the product: {', '.join(bad)}")
    return {**pkg, "add": [a for a in pkg["add"] if wanted(a, dev)],
            "check": [c["run"] if isinstance(c, dict) else c for c in pkg["check"] if wanted(c, dev)]}


def in_house(rel, pkg):
    """A path that never ships, whatever `files` says (REmix DESIGN #180): `inHouse`, and the private words file."""
    return any(F.matches(p, rel) for p in pkg["inHouse"]) or rel == pkg["privateWords"]


def left_out(rel, pkg, dev):
    """A dev-only pack's own file (`packFiles` with {unit} its id)."""
    return any(F.matches(p.replace("{unit}", d), rel) for p in pkg["packFiles"] for d in dev)


def listed(root, pkg):
    """Every file `files` names, repo-relative posix, sorted: a folder whole, less caches and VCS folders."""
    out = set()
    for spec in pkg["files"]:
        p = root / spec
        if p.is_file():
            out.add(Path(spec).as_posix())
        elif p.is_dir():
            for dirpath, dirs, names in os.walk(p):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                out.update(Path(dirpath, n).relative_to(root).as_posix() for n in names)
        else:
            stop(f"package.files names {spec}, which isn't in {root}")
    return sorted(out)


def step_paths(product, units, test_packs=()):
    """Repo-relative paths named in the shipped units' build steps (a program, a script after {python}, any argument
    that is a path in the product's folder): a dev-only step's (#18) only in a test pack, which ships whole."""
    out = set()
    for u in units:
        for s in u.all_steps if u.id in test_packs else u.steps:
            for arg in s["run"]:
                rel = arg.removeprefix("{product}/").replace("{unit}", u.id)
                if "{" not in rel and (product.root / rel).is_file():
                    out.add(Path(rel).as_posix())
    return out


def _imports(text):
    """The top-level module names a Python file imports absolutely."""
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.module.split(".")[0]


def used_only(root, pkg, files, product, units, test_packs=()):
    """files less the scripts directly in an `onlyUsed` folder that no shipped unit's step runs and no shipped Python
    file imports (REmix's player_scripts: a dev pack's step stays out until it is released)."""
    folders = pkg["onlyUsed"]
    if not folders:
        return files

    def top(rel):
        parent = rel.rpartition("/")[0]
        return parent in folders and rel.endswith(".py")
    scripts = {rel for rel in files if top(rel)}
    by_name = {}
    for rel in scripts:
        by_name.setdefault(Path(rel).stem, set()).add(rel)
    todo = [rel for rel in files if rel.endswith(".py") and rel not in scripts] + sorted(step_paths(product, units, test_packs)
                                                                                        & scripts)
    keep = set()
    seen = set()
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        if rel in scripts:
            keep.add(rel)
        try:
            names = set(_imports((root / rel).read_text(encoding="utf-8")))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in names:
            todo += sorted(by_name.get(n, ()))
    return [rel for rel in files if rel not in scripts or rel in keep]


def select(product, pkg, test_packs=()):
    """(the files app/ holds, repo-relative; the dev packs left out; the in-house files left out)."""
    root, dev = product.root, dev_packs(product, test_packs)
    every = listed(root, pkg)
    held = [rel for rel in every if in_house(rel, pkg)]
    files = [rel for rel in every if not in_house(rel, pkg) and not left_out(rel, pkg, dev)]
    shipped_units = [u for u in product.units() if u.id not in dev]
    return used_only(root, pkg, files, product, shipped_units, test_packs), dev, held


def held_back_read(root, files, held, private=strip.NOBODY):
    """['<file> by <shipped file>'] for in-house data files that shipped code names (by file name, or its stem quoted):
    a checkout has every file, so only a player's build would fail (REmix 2026-11-30: a sheet left out, read by a build
    step). Comments and docstrings don't count."""
    data = [rel for rel in held if Path(rel).suffix.lower() not in (".py", ".md", ".txt", "")]
    if not data:
        return []
    out = []
    for rel in files:
        if not rel.endswith(".py"):
            continue
        try:
            text = strip.strip_python((root / rel).read_text(encoding="utf-8").replace("\r\n", "\n"), rel)
        except (strip.StripError, SyntaxError, UnicodeDecodeError):
            continue
        for d in data:
            name, stem = Path(d).name, Path(d).stem
            if re.search(rf"(?<![\w.-]){re.escape(name)}\b|[\"']{re.escape(stem)}[\"']", text):
                out.append(f"{d} by {rel}")
    return out


def shipped_doc(product, dev, test_packs=()):
    """The product file as the player's installer reads it: dev packs out, dev-only steps out (#18), test packs as
    released and marked `test` (their steps get NSM_TEST, #22) with every step of theirs, no package section."""
    doc = json.loads(json.dumps(product.d))
    doc.pop("package", None)
    doc.pop("$schema", None)
    doc["packs"] = [p for p in doc.get("packs", []) if p["id"] not in dev]
    for u in [doc["core"], *doc["packs"]]:
        test = u["id"] in test_packs
        if test:
            u["released"] = u["test"] = True
        if "steps" in u:
            u["steps"] = [{k: v for k, v in s.items() if k != "released"} for s in u["steps"]
                          if test or s.get("released", True)]
        if "parts" in u:    # dev-only parts out (#50), and what names them: steps' parts, other parts' needs
            gone = {p["id"] for p in u["parts"] if not test and p.get("released") is False}
            u["parts"] = [{k: v for k, v in p.items() if k != "released"} for p in u["parts"] if p["id"] not in gone]
            # a step only for dev-only parts goes with them; one for others too keeps those
            u["steps"] = [s for s in u.get("steps", []) if not s.get("parts") or set(s["parts"]) - gone]
            for s in u["steps"]:
                if "parts" in s:
                    s["parts"] = [i for i in s["parts"] if i not in gone]
            if not u["parts"]:
                u.pop("parts")
            gone_refs = {f"{u['id']}/{i}" for i in gone}
            for other in [doc["core"], *doc["packs"]]:
                for p in other.get("parts", []):
                    if "needs" in p:
                        p["needs"] = [[r for r in g if r not in gone_refs] for g in p["needs"]]
    kept = {u["id"] for u in [doc["core"], *doc["packs"]]}
    for u in doc["packs"]:          # needs naming a dev pack left out: that alternative goes (#50)
        for p in u.get("parts", []):
            if "needs" in p:
                p["needs"] = [[r for r in g if r.split("/")[0] in kept] for g in p["needs"]]
    # a group (#57) with none of its packs left: out with them
    doc["groups"] = [g for g in doc.get("groups", []) if any(p.get("group") == g["id"] for p in doc["packs"])]
    if not doc["groups"]:
        doc.pop("groups")
    if not doc["packs"]:
        doc.pop("packs")
    return doc


def named_but_missing(doc, app):
    """What the shipped product file names that app/ doesn't hold: [text]. The window and the engine read these on the
    player's PC: a unit's shipped files, its steps' programs and scripts, the logo, credits' notices, the measured
    times."""
    out = []
    shipped = products.Product(doc, app)
    for u in shipped.units():
        for s in u.specs:
            if "from" in s and not u.files_from(s):
                out.append(f"{u.id}: no file under {s['from']}" + (f" matching {s['include']}" if s.get("include") else ""))
        for s in u.steps:
            first = s["run"][1] if s["run"][0] == "{python}" and len(s["run"]) > 1 else s["run"][0]
            rel = first.removeprefix("{product}/").replace("{unit}", u.id)
            looks_local = "{" not in rel and ("/" in rel or rel.endswith((".py", ".exe", ".bat", ".cmd")))
            if looks_local and not (app / rel).is_file():
                out.append(f"{u.id}: step {products.step_name(s)!r} runs {rel}, which isn't in {layout.APP}/")
    logo = (doc.get("theme") or {}).get("logo")
    for what, rel in ([("theme.logo", logo)] if logo else []) + [
            (f"credit {c['name']!r}", c["notice"]) for c in doc.get("credits", []) if c.get("notice")] + (
            [("build.measured", doc["build"]["measured"])] if (doc.get("build") or {}).get("measured") else []):
        if not (app / rel).is_file():
            out.append(f"{what}: {rel} isn't in {layout.APP}/")
    return out


# ------------------------------------------------------------------ the release gate (DESIGN #7)

def installer_requirement(text):
    """The nsm-installer pin's line in a requirements file (`nsm-installer @ git+...@nsm-installer-v<x.y.z>#...`)."""
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if re.match(rf"{INSTALLER}\s*@", line, re.I):
            return line
    return None


def gate(req_file, test, out=print, tags_of=pins.ls_remote):
    """nsm-pins on the mod's requirements: a release stops on a newer patch (1) or a check that didn't run (2); a test
    package only says so. Returns the nsm-installer requirement line."""
    try:
        text = Path(req_file).read_text(encoding="utf-8")
    except OSError as e:
        stop(f"can't read {req_file} (the nsm-installer pin, package.installer): {e}")
    line = installer_requirement(text)
    if line is None and not test:
        stop(f"{req_file} has no {INSTALLER} pin: add `{INSTALLER} @ git+{pins.REPO}@{INSTALLER}-v<x.y.z>"
             f"#subdirectory=packages/{INSTALLER}`")
    out("nsm-pins:")
    code = pins.check(pins.read_pins(text), tags_of=tags_of, notes_of=None, out=lambda s: out("  " + s))
    if code != pins.OK:
        why = "a newer patch of a pinned nsm-kit package exists: bump it first" if code == pins.NEWER_PATCH else \
            "the pins couldn't be checked (a pin that isn't a release tag, or offline)"
        if not test:
            stop(f"the release gate refuses (DESIGN #7): {why}")
        out(f"  a test package goes on: {why}")
    return line


# ------------------------------------------------------------------ the runtime

def signer(path):
    """(Windows' verdict on a file's signature, its signer's name), read with PowerShell's Get-AuthenticodeSignature."""
    cmd = ("$s = Get-AuthenticodeSignature -LiteralPath $env:NSM_SIGNED; "
           "\"$($s.Status)|$($s.SignerCertificate.GetNameInfo('SimpleName', $false))\"")
    # Windows PowerShell started from PowerShell 7 (CI's shell) inherits its PSModulePath and can't load the module
    # Get-AuthenticodeSignature is in: start it with Windows PowerShell's own
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True,
                       env={**env, "NSM_SIGNED": str(path)})
    status, _, name = r.stdout.strip().partition("|")
    if not status:
        return f"unread: {r.stderr.strip()[-300:] or r.returncode}", name
    return status, name


def embed_zip(cache, v=None):
    """Python's embeddable package for this Python, downloaded once into cache."""
    v = v or platform.python_version()
    path = Path(cache) / f"python-{v}-embed-amd64.zip"
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading Python {v}'s embeddable package from python.org")
    part = path.with_suffix(".part")
    try:
        urllib.request.urlretrieve(EMBED.format(v=v), part)
    except urllib.error.HTTPError as e:
        stop(f"python.org has no embeddable package for Python {v} ({e.code}): security-only releases ship source "
             "only. Package with a Python that has one (python.org's Windows downloads list it)")
    part.replace(path)
    return path


def runtime(dest, exe, cache):
    """Python's embeddable package into dest's files/python/, signed by the PSF; pythonw.exe as <exe>.exe and the DLLs
    Windows loads beside it at the top, python.exe out; the ._pth at the top and sitecustomize.py in files/lib/.
    Returns the Python version."""
    if platform.architecture()[0] != "64bit" or os.name != "nt":
        stop("package on Windows with a 64-bit Python (the embeddable package is the amd64 one)")
    v = platform.python_version()
    zip_path = embed_zip(cache, v)
    py = layout.python(dest)
    py.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(py)
    short = f"python{sys.version_info[0]}{sys.version_info[1]}"
    for f in (py / "pythonw.exe", py / f"{short}.dll"):
        status, who = signer(f)
        if status != "Valid" or who != PSF:
            stop(f"{f.name} in {zip_path} isn't signed by the {PSF} ({status}, {who!r}): delete it and package again")
    (py / "pythonw.exe").rename(dest / f"{exe}.exe")
    (py / "python.exe").unlink()
    (py / f"{short}._pth").unlink()
    for name in layout.top_files(short):
        if not (py / name).is_file():
            stop(f"{name} isn't in {zip_path}: delete it and package again")
        (py / name).rename(dest / name)
    (dest / f"{short}._pth").write_text(layout.pth(short), encoding="utf-8")
    lib = layout.lib(dest)
    lib.mkdir(parents=True)
    (lib / "sitecustomize.py").write_bytes(
        resources.files("nsm_installer").joinpath("packaged/sitecustomize.py").read_bytes())
    return v


def pip(*args):
    import importlib.util
    if importlib.util.find_spec("pip") is None:
        stop(f"pip isn't in this Python ({sys.executable}): nsm-package installs lib/ with it (`python -m ensurepip`, "
             "or `uv pip install pip` in a uv venv)")
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "--quiet", *args], check=True)


def libraries(dest, installer, requirements, credits):
    """lib/: nsm-installer (a requirement line or a folder) built as a wheel, then the mod's requirements as the wheels
    for this Python on 64-bit Windows: no compiler, the same files every time. Each must be credited and carry
    licence files. Returns {dist name: version}."""
    lib = layout.lib(dest)
    with tempfile.TemporaryDirectory() as tmp:
        pip("wheel", "--no-deps", "--wheel-dir", tmp, installer)
        wheels = list(Path(tmp).glob("*.whl"))
        pip("install", "--no-deps", "--no-compile", "--target", str(lib), *map(str, wheels))
    if requirements:
        pip("install", "--no-deps", "--no-compile", "--only-binary=:all:", "--platform", "win_amd64",
            "--implementation", "cp", "--python-version", f"{sys.version_info[0]}.{sys.version_info[1]}",
            "--target", str(lib), "-r", str(requirements))
    # console-script launchers pip writes for --target (exes of pip's, and numpy's helpers): never run here, and the
    # zip's only exe of ours is the renamed pythonw.exe
    shutil.rmtree(lib / "bin", ignore_errors=True)
    found = {}
    for d in lib.glob("*.dist-info"):
        name, ver = d.name[:-len(".dist-info")].rsplit("-", 1)
        found[norm(name)] = (name, ver, d)
    if norm(INSTALLER) not in found:
        stop(f"{INSTALLER} didn't install into lib/ from {installer}")
    named = {norm(c["name"]) for c in credits}
    if uncredited := sorted(found[n][0] for n in found if n != norm(INSTALLER) and n not in named):
        stop(f"lib/ holds packages not in the product's credits: {', '.join(uncredited)} (CLAUDE.md rule 5: add each, "
             "with its licence)")
    for n, (name, _, d) in found.items():
        if not licence_files(d):
            stop(f"{d.name} has no licence files")
    return {n: found[n][1] for n in sorted(found)}


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def licence_files(dist_info):
    lic = dist_info / "licenses"
    if lic.is_dir() and any(f.is_file() for f in lic.rglob("*")):
        return [f for f in lic.rglob("*") if f.is_file()]
    return [f for f in dist_info.iterdir() if f.is_file() and LICENCE_NAMES.match(f.name)]


def runtime_notices(dest, app, py):
    """Python's LICENSE.txt and the notices of what it incorporates, and each lib/ package's licence files, into
    files/app/third_party/ (REmix #287). Returns {part: its folder in files/app/}."""
    third = app / "third_party"
    lic = layout.python(dest) / "LICENSE.txt"
    if not lic.is_file():
        stop("Python's LICENSE.txt is missing from the embeddable package")
    minor = ".".join(py.split(".")[:2])
    inc = resources.files("nsm_installer").joinpath(f"packaged/python/incorporated-{minor}.txt")
    if not inc.is_file():
        stop(f"nsm-installer has no packaged/python/incorporated-{minor}.txt for this Python: make it from that "
             "version's Doc/license.rst (as the 3.14 one says at its top), or package with a Python that has one")
    (third / "python").mkdir(parents=True, exist_ok=True)
    shutil.move(str(lic), third / "python" / "LICENSE.txt")
    (third / "python" / "INCORPORATED.txt").write_bytes(inc.read_bytes())
    out = {"python": "third_party/python"}
    for d in sorted(layout.lib(dest).glob("*.dist-info")):
        name = norm(d.name[:-len(".dist-info")].rsplit("-", 1)[0])
        base = d / "licenses" if (d / "licenses").is_dir() else d
        for f in licence_files(d):
            to = third / name / f.relative_to(base)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, to)
        out[name] = f"third_party/{name}"
    return out


def top_notice(product, pkg, py, dists, where):
    """THIRD-PARTY-NOTICES.txt: the mod's own notice (`package.notice`), then every part shipped or run and where its
    licence is."""
    head = ""
    if pkg["notice"]:
        head = (product.root / pkg["notice"]).read_text(encoding="utf-8").strip() + "\n\n"
    exe = f"{pkg['exe']}.exe"
    lines = [f"{product.name} {product.version}.", "",
             f"{exe} is the Python Software Foundation's own pythonw.exe from Python's embeddable package, renamed; "
             f"{layout.LIB}/sitecustomize.py starts nsm-installer ({layout.LIB}/nsm_installer).", "",
             "Third-party software shipped here, and where each licence is:", "",
             f"- Python {py} (python.org's embeddable package: {exe}, the python DLLs and .pyd files, the standard "
             f"library's zip; PSF License Version 2): {layout.APP}/third_party/python/LICENSE.txt, which also holds "
             "the licences of what the Windows build of Python links in and Microsoft's terms for its distributable "
             f"code (the vcruntime140 DLLs), and {layout.APP}/third_party/python/INCORPORATED.txt with the licences of "
             "the other software in Python."]
    for name, ver in dists.items():
        lines.append(f"- {name} {ver} ({layout.LIB}/): {layout.APP}/{where.get(norm(name), 'third_party/' + norm(name))}/")
    for c in product.d.get("credits", []):
        bits = [c["name"]] + ([c["what"]] if c.get("what") else []) + [c["license"]]
        lic = f": {layout.APP}/{c['notice']}" if c.get("notice") else ""
        url = f" ({c['url']})" if c.get("url") else ""
        lines.append(f"- {'; '.join(bits)}{url}{lic}")
    lines += ["- The window is shown by Microsoft Edge, part of Windows; none of it is shipped here."]
    body = "\n".join(textwrap.fill(line, 116, subsequent_indent="  ") if line else "" for line in lines)
    return head + body + "\n"


# ------------------------------------------------------------------ the steps

def run_checks(product, pkg):
    """`package.check`: the mod's own programs that say its tools are the official ones, its helpers built, ...: a
    non-zero exit stops packaging."""
    for cmd in pkg["check"]:
        args = [a.replace("{python}", sys.executable).replace("{product}", str(product.root)) for a in cmd]
        if not os.path.isabs(args[0]) and (product.root / args[0]).is_file():
            args[0] = str(product.root / args[0])
        r = subprocess.run(args, cwd=product.root)
        if r.returncode != 0:
            stop(f"package.check {' '.join(cmd)} failed (exit {r.returncode})")


def copy_files(root, files, app):
    for rel in files:
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, app / rel)


def strip_ours(app, files, pkg, private):
    """Our notes out of the copies (strip.py), less `keepNotes`. Returns {suffix: count}."""
    done = {}
    for rel in files:
        if any(F.matches(p, rel) for p in pkg["keepNotes"]):
            continue
        kind = strip.strip_file(app / rel, rel, private)
        if kind:
            done[kind] = done.get(kind, 0) + 1
    return done


def add_third_party(root, app, pkg, credits):
    """`package.add`: tools and notices copied as they are into app/<to>. Returns the folders they went to."""
    names = {c["name"] for c in credits}
    out = []
    for a in pkg["add"]:
        if a["credit"] not in names:
            stop(f"package.add {a['from']}: credit {a['credit']!r} isn't in the product's credits")
        src = root / a["from"]
        if not src.is_dir():
            stop(f"package.add: {a['from']} isn't there ({a['credit']}): get the tool, then package again")
        got = [rel for rel in F.walk(src, src) if not a.get("include") or any(F.matches(p, rel) for p in a["include"])]
        if not got:
            stop(f"package.add: nothing in {a['from']} matches {a.get('include')} ({a['credit']})")
        if want := [p for p in a.get("include", []) if not any(c in p for c in "*?") and p not in got]:
            stop(f"package.add: {a['from']} is missing {', '.join(want)} ({a['credit']})")
        for rel in got:
            to = app / a["to"] / rel
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, to)
        out.append(a["to"].rstrip("/"))
    return out


def stray_exes(dest, exe, added, binaries=()):
    """Exes other than <exe>.exe, the third-party tools `add` put in, and our own built programs named in `binaries`
    (#40: a mod's converters; scanned for user folders like every binary there). Antivirus and mod sites look at every
    exe, so each must be one of those."""
    out = []
    for f in dest.rglob("*.exe"):
        rel = f.relative_to(dest).as_posix()
        if rel == f"{exe}.exe" or any(rel.startswith(f"{layout.APP}/{a}/") for a in added):
            continue
        if rel.startswith(f"{layout.APP}/") and any(F.matches(p, rel[len(layout.APP) + 1:]) for p in binaries):
            continue
        out.append(rel)
    return sorted(out)


def compile_all(dest, app):
    """Bytecode beside each file, compiled here once (REmix: else every build worker compiles on a player's first
    build, all at once). Unchecked hashes (the files never change after packaging); each records its path relative to
    the package, never this PC's (REmix #1881)."""
    for folder in (layout.lib(dest), app):
        if not compileall.compile_dir(folder, quiet=1, workers=os.cpu_count() or 1, stripdir=str(dest),
                                      invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH):
            stop(f"some Python files in {folder.name}/ didn't compile")
    here = [str(dest).encode(), str(dest).replace("\\", "/").encode()]
    if leaks := strip.find_binary_leaks(list(app.rglob("*.pyc"))) + [
            f for f in layout.lib(dest).rglob("*.pyc") if any(h in f.read_bytes() for h in here)]:
        stop(f"a user folder path in compiled bytecode: {leaks[0]}")
    return sum(1 for _ in dest.rglob("*.pyc"))


def top_modules(lib):
    """The importable top-level names of lib/'s packages (from each RECORD)."""
    out = set()
    for d in lib.glob("*.dist-info"):
        rec = d / "RECORD"
        for line in rec.read_text(encoding="utf-8").splitlines() if rec.is_file() else ():
            path = line.split(",", 1)[0]
            first = path.split("/", 1)[0]
            if "/" in path and not first.endswith((".dist-info", ".data", ".libs")) and first not in ("..", "bin"):
                name = first
            elif "/" not in path and path.endswith(".py"):
                name = path[:-3]
            else:
                continue
            if name.isidentifier() and name != "__pycache__":
                out.add(name)
    return sorted(out)


def smoke(dest, exe):
    """Run the package's own exe: validate its product file, status with no game (one JSON object, exit 0: status
    works without the game, DESIGN #11), and import every lib/ package inside it. [problems]."""
    out = []
    path = str(dest / f"{exe}.exe")
    with tempfile.TemporaryDirectory() as tmp:
        env = {**{k: v for k, v in os.environ.items() if k != "NSM_PRODUCT"}, "LOCALAPPDATA": tmp}
        r = subprocess.run([path, "validate"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
        if r.returncode != 0:
            out.append(f"{exe}.exe validate: exit {r.returncode}: {(r.stdout + r.stderr).strip()[-400:]}")
        empty = Path(tmp) / "no-game"
        empty.mkdir()
        r = subprocess.run([path, "status", "--json", "--game-dir", str(empty)], capture_output=True, text=True,
                           encoding="utf-8", env=env, timeout=120)
        try:
            ok = r.returncode == 0 and isinstance(json.loads(r.stdout), dict)
        except ValueError:
            ok = False
        if not ok:
            out.append(f"{exe}.exe status --json with no game: exit {r.returncode} (want 0 and one JSON object): "
                       f"{(r.stdout + r.stderr).strip()[-400:]}")
        script = Path(tmp) / "inside.py"
        mods = top_modules(layout.lib(dest))
        script.write_text("import importlib, sys\n"
                          f"for m in {mods!r}:\n    importlib.import_module(m)\n"
                          "print('ok', sys.executable)\n", encoding="utf-8")
        r = subprocess.run([path, "run", str(script)], capture_output=True, text=True, encoding="utf-8", env=env,
                           timeout=300)
        if r.returncode != 0 or "ok" not in r.stdout:
            out.append(f"{exe}.exe run (importing {', '.join(mods)}): exit {r.returncode}: "
                       f"{(r.stdout + r.stderr).strip()[-400:]}")
    return out


def git_version(root):
    r = subprocess.run(["git", "describe", "--always", "--dirty", "--tags"], cwd=root, capture_output=True, text=True)
    return r.stdout.strip() or None


def package(product_file, dist=None, cache=None, test_packs=(), installer=None, keep_notes=False, run_smoke=True,
            out=print, gate_tags=pins.ls_remote):
    """Make dist/<zip>/ and dist/<zip>-<version>[-test].zip. Returns the zip's path."""
    product = products.load(product_file)
    root, pkg = product.root, settings(product)
    test = bool(test_packs or installer or keep_notes)
    if bad := [p for p in test_packs if p not in product.packs]:
        stop(f"--test-packs: no pack {', '.join(bad)} in the product")
    if test:
        out(f"a test package{': ' + ', '.join(test_packs) + ' go in whole' if test_packs else ''}")
    line = gate(root / pkg["installer"], test, out=out, tags_of=gate_tags)
    installer = installer or line
    if installer is None:
        stop("no nsm-installer to ship: pin it in package.installer's file, or give --installer")
    pkg = for_packs(product, pkg, dev_packs(product, test_packs))
    run_checks(product, pkg)
    private = strip.Private.load(root / pkg["privateWords"] if pkg["privateWords"] else None)
    files, dev, held = select(product, pkg, test_packs)
    if dev:
        out(f"left out, still in development: {', '.join(dev)}")
    if read := held_back_read(root, files, held, private):
        stop(f"an in-house file is read by shipped code: {read[0]} (ship it: take it out of package.inHouse)")
    doc = shipped_doc(product, dev, test_packs)
    dist = Path(dist) if dist else root / "dist"
    dest = dist / pkg["zip"]
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    cache = Path(cache) if cache else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "nsm-kit" / "python-embed"
    py = runtime(dest, pkg["exe"], cache)
    out(f"Python {py}'s embeddable package (signed by the {PSF}), pythonw.exe as {pkg['exe']}.exe")
    dists = libraries(dest, installer, root / pkg["requirements"] if pkg["requirements"] else None,
                      product.d.get("credits", []))
    out(f"{layout.LIB}/: {', '.join(f'{n} {v}' for n, v in dists.items())}")
    app = layout.app(dest)
    copy_files(root, files, app)
    (app / "nsm-product.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ours = files + ["nsm-product.json"]
    if not keep_notes:
        out(f"our notes stripped: {strip_ours(app, ours, pkg, private)}")
    leaks = strip.find_leaks(app, files, private) + strip.find_leaks(app, ["nsm-product.json"], private,
                                                                    allow_people=True)     # credits may name people
    if leaks:
        stop("names, paths or private notes left in the package (strip them, or take the file out):\n" + "\n".join(
            f"  {f}:{n}: {text}" for f, n, text in leaks[:20]))
    ours_bin = [app / rel for rel in files if any(F.matches(p, rel) for p in pkg["binaries"])]
    if leaks := strip.find_binary_leaks(ours_bin):
        stop(f"a user folder path in a binary of ours: {leaks[0]} (rebuild it without the path)")
    added = add_third_party(root, app, pkg, product.d.get("credits", []))
    if missing := named_but_missing(doc, app):
        stop("the product file names files the package doesn't hold:\n" + "\n".join(f"  {m}" for m in missing))
    where = runtime_notices(dest, app, py)
    (dest / "THIRD-PARTY-NOTICES.txt").write_text(top_notice(product, pkg, py, dists, where), encoding="utf-8")
    if stray := stray_exes(dest, pkg["exe"], added, pkg["binaries"]):
        stop(f"exes in the package that aren't {pkg['exe']}.exe, a credited tool (package.add) or our own program "
             f"(package.binaries): {', '.join(stray)}")
    out(f"compiled: {compile_all(dest, app)} files (bytecode beside each file)")
    ver = git_version(root)
    stamp = product.version + (f" ({ver})" if ver else "")
    (app / "VERSION").write_text(stamp + "\n", encoding="utf-8")
    if run_smoke and (problems := smoke(dest, pkg["exe"])):
        stop("the package's own exe failed its smoke test:\n" + "\n".join(f"  {p}" for p in problems))
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    out(f"{dest} ({size >> 20} MB): {len(files)} app files")
    name = f"{pkg['zip']}-{product.version}" + ("-test" if test else "")
    z = Path(shutil.make_archive(str(dist / name), "zip", dist, pkg["zip"]))
    out(f"zip: {z} ({z.stat().st_size >> 20} MB)")
    return z


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="nsm-package", description=__doc__.split("\n")[0])
    ap.add_argument("--product", default=os.environ.get("NSM_PRODUCT") or "nsm-product.json",
                    help="the mod's product file (default: $NSM_PRODUCT, else ./nsm-product.json)")
    ap.add_argument("--dist", help="where the package and zip go (default: dist/ beside the product file)")
    ap.add_argument("--cache", help="where Python's embeddable packages are kept (default: %%LOCALAPPDATA%%/nsm-kit/)")
    ap.add_argument("--test-packs", default="", help="a test package: these dev packs (p2,p3) go in, as released")
    ap.add_argument("--installer", help="a test package: this nsm-installer (a folder or a requirement) instead of the pin")
    ap.add_argument("--keep-notes", action="store_true",
                    help="leave our notes in (to check a stripped package builds the same files); never for a release")
    ap.add_argument("--no-smoke", action="store_true", help="don't run the package's exe at the end")
    a = ap.parse_args(argv)
    try:
        package(a.product, a.dist, a.cache, [p for p in a.test_packs.split(",") if p], a.installer, a.keep_notes,
                not a.no_smoke)
    except (PackageError, InstallError, strip.StripError) as e:
        print(f"nsm-package: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"nsm-package: {' '.join(map(str, e.cmd[:6]))} ... failed (exit {e.returncode})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
