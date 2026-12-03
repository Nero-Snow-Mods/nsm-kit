"""The release workflow's check (tools/release_check.py): the tag against pyproject's version and the CHANGELOG."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import release_check  # noqa: E402


def package(root, version="0.1.1", changelog="## 0.1.1\nPlayers affected: yes\n- Fixed a thing\n\n## 0.1.0\nx\n"):
    folder = root / "packages" / "nsm-demo"
    folder.mkdir(parents=True)
    (folder / "pyproject.toml").write_text(f'[project]\nname = "nsm-demo"\nversion = "{version}"\n', encoding="utf-8")
    if changelog is not None:
        (folder / "CHANGELOG.md").write_text(changelog, encoding="utf-8")


def test_ok(tmp_path):
    package(tmp_path)
    assert release_check.check("nsm-demo-v0.1.1", tmp_path) == ["Players affected: yes", "- Fixed a thing"]


@pytest.mark.parametrize("tag, kw, msg", [
    ("nsm-demo-0.1.1", {}, "not <package>-v"),
    ("nsm-other-v0.1.1", {}, "no package"),
    ("nsm-demo-v0.1.1", {"version": "0.1.0"}, "version is '0.1.0'"),
    ("nsm-demo-v0.1.1", {"changelog": None}, "no CHANGELOG"),
    ("nsm-demo-v0.1.1", {"changelog": "## 0.1.0\nPlayers affected: no\n"}, "no '## 0.1.1' section"),
    ("nsm-demo-v0.1.1", {"changelog": "## 0.1.1\n- Fixed\n"}, "no 'Players affected:'"),
])
def test_refused(tmp_path, tag, kw, msg):
    package(tmp_path, **kw)
    with pytest.raises(ValueError, match=msg):
        release_check.check(tag, tmp_path)


def test_this_repo_versions_have_notes():
    """Every package's current version has its CHANGELOG section, so tagging it would pass."""
    import tomllib
    for py in (release_check.ROOT / "packages").glob("*/pyproject.toml"):
        with py.open("rb") as f:
            p = tomllib.load(f)["project"]
        assert release_check.check(f"{p['name']}-v{p['version']}")
