"""Run a Python build step and report the files it read (DESIGN #15). Moved from REmix's src/installer/step_trace.py
(REmix main 8dc7f3cf, its DESIGN #70): REmix's in-place and item-cache parts (its #710, memo) are left out.

    python -m nsm_installer.trace <script.py> [args ...]

A product file step with "trace": true runs through this (steps.py). The script runs as `python <script.py> [args]`
would (its folder first on sys.path, as __main__); a Python audit hook sees every file it opens (open, os.open, shutil
copies, renames), and a path only checked (os.stat, os.path.exists / isfile / getsize / getmtime) counts as read too,
there or not, as does a folder listed (glob, iterdir, os.listdir). When it ends, however it ends, one @@nsm line
(protocol.py) gives the runner the absolute paths of the files it read, the modules it imported (an import from a
cached .pyc opens no .py), the folders it listed and the files it wrote (#72); the standard
library, site-packages and nsm_installer itself are left out. The runner sorts them into the product's files (hashed), the build's (dependencies between steps) and the
games' (size and time), and ignores the rest. A step's worker process run under this tracer too reports its own reads
on the same stdout."""
import os
import runpy
import sys

from nsm_installer import layout, protocol

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
reads, listed, written = set(), set(), set()
_isdir = os.path.isdir      # the real one, before main() wraps it


def plain(p):
    """p without Windows' \\\\?\\ prefix (a step writing through it for deep paths), so it compares with the roots."""
    if p.startswith("\\\\?\\UNC\\"):
        return "\\\\" + p[8:]
    return p[4:] if p.startswith("\\\\?\\") else p


def _path(p):
    if isinstance(p, int) or p is None:
        return None
    try:
        return plain(os.path.abspath(os.fsdecode(os.fspath(p))))
    except (TypeError, ValueError):
        return None


def _hook(event, args):
    if event == "open":
        p = _path(args[0])
        if p is not None:
            mode, flags = args[1], args[2]
            wrote = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & WRITE_FLAGS)
            (written if wrote else reads).add(p)
    elif event in ("os.listdir", "os.scandir"):
        p = _path(args[0] if args and args[0] is not None else ".")
        if p is not None:
            listed.add(p)
    elif event in ("shutil.copyfile", "shutil.copytree"):
        if src := _path(args[0]):
            reads.add(src)
        if event == "shutil.copyfile" and (dest := _path(args[1])):
            written.add(dest)
    elif event == "os.rename":          # os.replace too: a file written under a temp name first
        if dest := _path(args[1]):
            written.add(dest)


def _probing(fn):
    """fn (os.stat, os.path.exists, ...) recording the path it looks at as read: a step that only checks whether
    another step's file is there depends on it too (REmix #193). No audit event covers these."""
    def probe(p, *args, **kw):
        q = _path(p)
        if q is not None and not _isdir(q):     # a folder checked (mkdir exist_ok) is not a dependency
            reads.add(q)
        return fn(p, *args, **kw)
    return probe


def _outside(p, skip):
    return not any(p == s or p.startswith(s + os.sep) for s in skip)


def _ours(p, root, libs, python):
    """Is p a file of the step's own (the product's, a game's, the build's), not Python's or the installer's? The
    packages (site-packages, a package's lib/) and nsm_installer never are; anything under the product's folder is
    (issue #19: packaged, sys.prefix is the package's folder, which holds app/, the product's); the rest of Python's
    own folders never are."""
    if not _outside(p, libs):
        return False
    if root and not _outside(p, {root}):
        return True
    return _outside(p, python)


def report():
    root = os.environ.get("NSM_PRODUCT_ROOT")
    root = os.path.abspath(root) if root else None
    python = {os.path.abspath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix)}
    libs = {os.path.abspath(p) for p in sys.path if "site-packages" in p}
    libs |= {os.path.join(p, *layout.LIB.split("/")) for p in python}    # a package's lib/: wheels, nsm-installer
    libs.add(os.path.dirname(os.path.abspath(__file__)))           # nsm_installer: the installer's, not the step's
    mods = {_path(getattr(m, "__file__", None)) for m in list(sys.modules.values())}
    got = sorted(p for p in reads | mods if p and _ours(p, root, libs, python) and "__pycache__" not in p)
    # what it wrote in the product's folder (a cache, a generated file): not an edit made during the build (#72)
    wrote = sorted(p for p in written if root and _ours(p, root, libs, python) and not _outside(p, {root}))
    protocol.say({"read": got, "listed": sorted(p for p in listed if _ours(p, root, libs, python)),
                  **({"wrote": wrote} if wrote else {})}, always=True)


def main():
    if len(sys.argv) < 2:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    script = os.path.abspath(sys.argv[1])
    sys.argv = [script] + sys.argv[2:]
    sys.path[0] = os.path.dirname(script)
    reads.add(script)
    sys.addaudithook(_hook)
    os.stat = _probing(os.stat)
    for name in ("exists", "lexists", "isfile", "getsize", "getmtime"):
        setattr(os.path, name, _probing(getattr(os.path, name)))
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        code = e.code
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return 1
        return code or 0
    finally:
        report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
