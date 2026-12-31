"""File work for the engine: hashing, copying and hard linking through a temp name, stat keys, walking a folder, path
patterns, writing JSON, removing emptied folders. Moved from REmix's remix_install/files.py (REmix main 8dc7f3cf)."""
import datetime
import hashlib
import json
import os
import re
import stat
import sys
from functools import lru_cache
from pathlib import Path

CHUNK = 1 << 20
TMP = ".nsm-tmp"        # suffix of a file being written; never left behind


def long(p):
    """p in Windows' extended form (no 260-character limit; REmix #759: a deep build path passed 260; #34: a safety
    copy's path in the game). Every file operation under a game or build folder goes through it: with Windows' long
    paths off, a plain path of 260 characters or more is not found. Elsewhere p."""
    if sys.platform != "win32":
        return Path(p)
    s = os.path.abspath(os.fspath(p))
    return Path(s if s.startswith("\\\\?\\") else "\\\\?\\" + s)


def sha256(path):
    h = hashlib.sha256()
    with open(long(path), "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def copy_hashed(src, dest):
    """Copy src to dest through a temp file (a half-written file never sits at dest); returns (size, sha256)."""
    src, dest = long(src), long(dest)
    tmp = dest.with_name(dest.name + TMP)
    h, size = hashlib.sha256(), 0
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while chunk := fi.read(CHUNK):
                h.update(chunk)
                fo.write(chunk)
                size += len(chunk)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return size, h.hexdigest()


def link_hashed(src, dest):
    """dest as a hard link to src (on disk once, REmix DESIGN #76), through a temp name; a copy where the two are on
    different drives or the drive can't link. Returns (size, sha256, linked)."""
    src, dest = long(src), long(dest)
    tmp = dest.with_name(dest.name + TMP)
    tmp.unlink(missing_ok=True)
    try:
        os.link(src, tmp)
    except OSError:
        return (*copy_hashed(src, dest), False)
    try:
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return Path(src).stat().st_size, sha256(src), True


def linked_to(path, src):
    """Whether the installed file at path is the build's own file src (hard linked)."""
    try:
        return os.path.samefile(long(path), long(src))
    except OSError:
        return False


def file_stat(path):
    """os.stat of a regular file, or None (missing, or a folder)."""
    try:
        st = os.stat(long(path))
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def stat_key(path):
    """[size, mtime_ns] of a file, or None: what a reinstall compares to skip an unchanged file (REmix DESIGN #114)."""
    st = path if isinstance(path, os.stat_result) else file_stat(path)
    return [st.st_size, st.st_mtime_ns] if st else None


def walk(folder, base):
    """{path relative to base, posix: Path} of every file under folder (os.walk: several times faster than rglob)."""
    out, folder, base = {}, os.fspath(long(folder)), os.fspath(long(base))
    for dirpath, _, names in os.walk(folder):
        rel = os.path.relpath(dirpath, base).replace(os.sep, "/")
        plain = dirpath[4:] if dirpath.startswith("\\\\?\\") else dirpath
        for name in names:
            if name.endswith(TMP):
                continue
            p = Path(plain, name)
            out[f"{rel}/{name}" if rel != "." else name] = long(p) if len(str(p)) >= 260 else p
    return out


def walk_keys(folder):
    """{path relative to folder, posix: [size, mtime_ns]} of every file under folder, as walk and stat_key give them,
    but read from the folders' own lists instead of asking for each file (#45: a build of 23,000 files is looked over
    twice a step). On Windows a hard linked file written through its other name may show its old size and time here
    until it is opened: fine for telling what was written under this folder's own names."""
    out, todo = {}, [(os.fspath(long(folder)), "")]
    while todo:
        path, rel = todo.pop()
        try:
            entries = list(os.scandir(path))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir():
                    if not e.is_symlink() and not e.is_junction():      # as os.walk: never into a linked folder
                        todo.append((e.path, f"{rel}{e.name}/"))
                elif e.is_file() and not e.name.endswith(TMP):
                    st = e.stat()
                    out[rel + e.name] = [st.st_size, st.st_mtime_ns]
            except OSError:
                continue
    return out


@lru_cache(maxsize=512)
def _pattern(pattern):
    """A path pattern as a regex: `**/` any folders (none too), `*` any name part, `?` one character; case-insensitive
    as Windows paths are."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:[^/]+/)*", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z", re.I)


def matches(pattern, rel):
    """Whether a relative posix path matches a path pattern (`_pattern`)."""
    return bool(_pattern(pattern).match(rel))


def wild(pattern):
    return any(c in pattern for c in "*?")


@lru_cache(maxsize=1024)
def any_of(patterns):
    """A test whether a path matches one of these patterns (a tuple), as `matches`: plain names are looked up at once,
    for a step may name more than a thousand files."""
    names = frozenset(p.lower() for p in patterns if not wild(p))
    others = tuple(p for p in patterns if wild(p))
    return lambda rel: rel.lower() in names or any(matches(p, rel) for p in others)


def literal_prefix(pattern):
    """The folders of a pattern before its first wildcard ("natives/x64/ui" for "natives/x64/ui/**/ui2121.gui.*")."""
    parts = []
    for part in pattern.split("/")[:-1]:
        if any(c in part for c in "*?"):
            break
        parts.append(part)
    return "/".join(parts)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + TMP)
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path):
    """A JSON file's content, or None when it is missing or not JSON."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def remove_empty_dirs(root, rels):
    """Remove these folders (relative to root) when empty, deepest first; returns the ones removed."""
    gone = []
    for rel in sorted(set(rels), key=lambda r: -len(Path(r).parts)):
        d = long(Path(root) / rel)
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            gone.append(rel)
    return gone


def prune_empty_parents(root, rels, ours):
    """Remove the folders the files `rels` (relative to root) sat in, and their parents, while empty, walking up only
    inside one of `ours` (folders relative to root, inclusive: never above the top one). A folder that holds anything
    ends its walk; one already gone is walked past (REmix #1924). Returns the folders removed."""
    tops = [Path(o) for o in ours]
    gone = []
    for rel in rels:
        d = Path(rel).parent
        while any(t == d or t in d.parents for t in tops):
            full = long(Path(root) / d)
            if full.is_dir():
                if any(full.iterdir()):
                    break
                full.rmdir()
                gone.append(d.as_posix())
            if d in tops:
                break
            d = d.parent
    return gone


def parents(rel):
    """The folders above a relative path, outermost first ("a", "a/b" for "a/b/c")."""
    parts = rel.split("/")[:-1]
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]


def drive(path):
    """The drive of a path ("C:"), upper case; "" where there are no drives."""
    return Path(os.path.abspath(path)).drive.upper()


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")
