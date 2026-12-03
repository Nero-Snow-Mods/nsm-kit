"""The release workflow's check (DESIGN #6, #7, #16): `python tools/release_check.py <package>-v<x.y.z> [--notes FILE]`.

Refuses the tag unless packages/<package>/pyproject.toml has that version and packages/<package>/CHANGELOG.md has a
`## <x.y.z>` section with a `Players affected:` line; writes that section (the release notes) to FILE."""
import argparse
import re
import sys
import tomllib
from pathlib import Path

from nsm_installer.pins import changelog_section, version

ROOT = Path(__file__).resolve().parent.parent
_TAG = re.compile(r"^(?P<package>[a-z0-9][a-z0-9-]*?)-v(?P<version>\d+\.\d+\.\d+)$")


def check(tag, root=ROOT):
    """The tag's release notes (lines); raises ValueError saying what's wrong."""
    m = _TAG.match(tag)
    if not m:
        raise ValueError(f"tag {tag!r} is not <package>-v<x.y.z>")
    package, v = m["package"], m["version"]
    folder = root / "packages" / package
    pyproject = folder / "pyproject.toml"
    if not pyproject.is_file():
        raise ValueError(f"no package {package!r} (no {pyproject.relative_to(root).as_posix()})")
    with pyproject.open("rb") as f:
        have = tomllib.load(f).get("project", {}).get("version")
    if have != v:
        raise ValueError(f"tag {tag} but {package}'s pyproject.toml version is {have!r}: bump it on main first")
    changelog = folder / "CHANGELOG.md"
    if not changelog.is_file():
        raise ValueError(f"{package} has no CHANGELOG.md")
    notes = changelog_section(changelog.read_text(encoding="utf-8"), v)
    if not notes:
        raise ValueError(f"{package}'s CHANGELOG.md has no '## {v}' section (what was fixed, whether players are "
                         "affected)")
    if not any(line.lower().startswith("players affected:") for line in notes):
        raise ValueError(f"{package}'s CHANGELOG.md section {v} has no 'Players affected:' line")
    assert version(v)
    return notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tag")
    ap.add_argument("--notes", help="write the release notes here")
    a = ap.parse_args(argv)
    try:
        notes = check(a.tag)
    except ValueError as e:
        print(f"::error::{e}")
        return 1
    if a.notes:
        Path(a.notes).write_text("\n".join(notes) + "\n", encoding="utf-8")
    print(f"{a.tag}: version and release notes OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
