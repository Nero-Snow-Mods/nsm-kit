"""`nsm-pins`: is a mod's copy of nsm-kit current? (DESIGN #6, #7, #16)

Reads a mod's requirements.txt, finds each nsm-kit pin (`<package> @ git+<nsm-kit url>@<package>-v<x.y.z>#...`) and
compares it with that package's tags (`git ls-remote --tags`, no token). For each newer version it prints the
version's section of the package's CHANGELOG.md at that tag, which is also the tag's release notes.

A developer tool (a mod's session start and release step), never part of a player's install: it goes online.

Exit codes: 0 every pin is current, or only a newer minor / major exists (printed as a warning); 1 a newer patch of a
pinned version exists (the release gate refuses); 2 a pin isn't a release tag, or the check couldn't run."""
import argparse
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

OK, NEWER_PATCH, CANNOT = 0, 1, 2
REPO = "https://github.com/Nero-Snow-Mods/nsm-kit"

# `name @ git+https://host/owner/nsm-kit(.git)@ref#subdirectory=...`
_PIN = re.compile(r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*@\s*git\+(?P<url>\S+?/nsm-kit)(?:\.git)?@(?P<ref>[^#\s]+)")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def version(text):
    """'1.2.3' -> (1, 2, 3); anything else (a pre-release, a branch) -> None."""
    m = _VERSION.match(text)
    return tuple(int(x) for x in m.groups()) if m else None


def show(v):
    return ".".join(map(str, v))


def read_pins(text):
    """The nsm-kit pins in a requirements.txt's text: [{name, url, ref, version or None}]."""
    out = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0]
        m = _PIN.match(line)
        if not m:
            continue
        name, ref = m["name"], m["ref"]
        prefix = f"{name}-v"
        out.append({"name": name, "url": m["url"], "ref": ref,
                    "version": version(ref[len(prefix):]) if ref.startswith(prefix) else None})
    return out


def ls_remote(url):
    """Every tag name in the repo at url (one `git ls-remote`, no token: nsm-kit is public)."""
    r = subprocess.run(["git", "ls-remote", "--tags", "--refs", url], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"git ls-remote {url} failed: {r.stderr.strip() or r.returncode}")
    return [line.split("refs/tags/", 1)[1] for line in r.stdout.splitlines() if "refs/tags/" in line]


def released(tags, package):
    """The released versions of package among the tag names, oldest first."""
    prefix = f"{package}-v"
    return sorted(v for t in tags if t.startswith(prefix) and (v := version(t[len(prefix):])))


def changelog_section(text, v):
    """The lines of a CHANGELOG.md's `## <version>` section (the release notes), stripped; None if there is none."""
    out, inside = [], False
    head = re.compile(rf"^##\s+v?{re.escape(v)}(?:\s|$)")
    for line in text.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = bool(head.match(line))
            continue
        if inside:
            out.append(line.rstrip())
    if not inside and not out:
        return None
    while out and not out[0]:
        out.pop(0)
    while out and not out[-1]:
        out.pop()
    return out


def fetch_notes(url, package, v):
    """The release notes of package v: its CHANGELOG.md section at the tag, read from GitHub's raw files."""
    owner_repo = url.split("github.com/", 1)[-1]
    raw = f"https://raw.githubusercontent.com/{owner_repo}/{package}-v{v}/packages/{package}/CHANGELOG.md"
    try:
        with urllib.request.urlopen(raw, timeout=30) as r:
            return changelog_section(r.read().decode("utf-8"), v)
    except (urllib.error.URLError, OSError):
        return None


def check(pins, tags_of=ls_remote, notes_of=fetch_notes, out=print):
    """Compare the pins with their packages' tags and print what's newer; the exit code."""
    if not pins:
        out("no nsm-kit pins in this requirements.txt")
        return OK
    code, tags_by_url = OK, {}
    for pin in pins:
        name, pinned = pin["name"], pin["version"]
        if pinned is None:
            out(f"{name}: pinned to {pin['ref']!r}, not a release tag ({name}-v<x.y.z>); pin a release (DESIGN #6)")
            code = max(code, CANNOT)
            continue
        if pin["url"] not in tags_by_url:
            try:
                tags_by_url[pin["url"]] = tags_of(pin["url"])
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                out(f"{name}: couldn't read the tags: {e}")
                code = max(code, CANNOT)
                continue
        versions = released(tags_by_url[pin["url"]], name)
        newer = [v for v in versions if v > pinned]
        if not newer:
            out(f"{name} {show(pinned)}: current")
            continue
        patch = [v for v in newer if v[:2] == pinned[:2]]
        if patch:
            out(f"{name} {show(pinned)}: newer patch {show(patch[-1])} (fixes): bump before a release")
            code = max(code, NEWER_PATCH)
        others = [v for v in newer if v[:2] != pinned[:2]]
        if others:
            kind = "major" if others[-1][0] != pinned[0] else "minor"
            out(f"{name} {show(pinned)}: newer {kind} {show(others[-1])}"
                + (" (the mod must change)" if kind == "major" else " (additions)"))
        for v in reversed(newer) if notes_of else []:
            notes = notes_of(pin["url"], name, show(v))
            out(f"  {name} {show(v)}:")
            for line in notes or ["(no release notes found)"]:
                out(f"    {line}" if line else "")
    return code


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="nsm-pins", description=__doc__.split("\n\n")[0])
    ap.add_argument("requirements", nargs="?", default="requirements.txt",
                    help="the mod's requirements.txt (default: ./requirements.txt)")
    ap.add_argument("--no-notes", action="store_true", help="don't fetch the newer versions' release notes")
    a = ap.parse_args(argv)
    path = Path(a.requirements)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        print(f"can't read {path}: {e}")
        return CANNOT
    return check(read_pins(text), notes_of=None if a.no_notes else fetch_notes)


if __name__ == "__main__":
    sys.exit(main())
