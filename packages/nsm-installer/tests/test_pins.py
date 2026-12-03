"""nsm-pins (DESIGN #7): pins read from a requirements.txt, compared with tags from a faked `git ls-remote`."""
import subprocess

import pytest

from nsm_installer import pins

URL = "https://github.com/Nero-Snow-Mods/nsm-kit"


def req(*refs, name="nsm-installer"):
    return "\n".join(f"{name} @ git+{URL}@{r}#subdirectory=packages/{name}" for r in refs)


def run(text, tags, notes=None):
    lines, asked = [], []

    def notes_of(url, package, v):
        asked.append(v)
        return (notes or {}).get(v)

    code = pins.check(pins.read_pins(text), tags_of=lambda url: list(tags), notes_of=notes_of, out=lines.append)
    return code, "\n".join(lines), asked


def test_reads_only_nsm_kit_pins():
    text = "\n".join([
        "# the mod's requirements",
        "requests==2.32.0",
        f"nsm-installer @ git+{URL}.git@nsm-installer-v0.1.0#subdirectory=packages/nsm-installer  # pinned",
        f"nsm-other @ git+{URL}@main#subdirectory=packages/nsm-other",
        "thing @ git+https://github.com/someone/else@v1.0.0",
    ])
    got = pins.read_pins(text)
    assert [(p["name"], p["ref"], p["version"]) for p in got] == [
        ("nsm-installer", "nsm-installer-v0.1.0", (0, 1, 0)), ("nsm-other", "main", None)]
    assert got[0]["url"] == URL


def test_current():
    code, out, asked = run(req("nsm-installer-v0.2.1"), ["nsm-installer-v0.1.0", "nsm-installer-v0.2.1"])
    assert code == pins.OK and "nsm-installer 0.2.1: current" in out and asked == []


def test_newer_patch_fails_with_notes():
    tags = ["nsm-installer-v0.1.0", "nsm-installer-v0.1.1", "nsm-installer-v0.1.2", "other-v9.0.0"]
    notes = {"0.1.2": ["Players affected: yes", "- Fixed an uninstall"], "0.1.1": ["Players affected: no"]}
    code, out, asked = run(req("nsm-installer-v0.1.0"), tags, notes)
    assert code == pins.NEWER_PATCH
    assert "newer patch 0.1.2" in out and "- Fixed an uninstall" in out
    assert asked == ["0.1.2", "0.1.1"]


def test_newer_minor_or_major_only_warns():
    code, out, _ = run(req("nsm-installer-v0.1.0"), ["nsm-installer-v0.1.0", "nsm-installer-v0.2.0"])
    assert code == pins.OK and "newer minor 0.2.0" in out and "(no release notes found)" in out
    code, out, _ = run(req("nsm-installer-v1.4.0"), ["nsm-installer-v2.0.0"])
    assert code == pins.OK and "newer major 2.0.0" in out


def test_patch_and_minor_both_newer_still_fails():
    code, out, _ = run(req("nsm-installer-v0.1.0"), ["nsm-installer-v0.1.1", "nsm-installer-v0.2.0"])
    assert code == pins.NEWER_PATCH and "newer patch 0.1.1" in out and "newer minor 0.2.0" in out


def test_prerelease_and_odd_tags_ignored():
    code, out, _ = run(req("nsm-installer-v0.1.0"), ["nsm-installer-v0.1.1-rc.1", "nsm-installer-vx", "v0.9.0"])
    assert code == pins.OK and "current" in out


def test_pin_not_a_release_tag():
    code, out, _ = run(req("main"), ["nsm-installer-v0.1.0"])
    assert code == pins.CANNOT and "not a release tag" in out


def test_no_pins():
    code, out, _ = run("requests==2.0\n", [])
    assert code == pins.OK and "no nsm-kit pins" in out


def test_ls_remote_failure():
    lines = []

    def broken(url):
        raise RuntimeError("git ls-remote failed: offline")

    code = pins.check(pins.read_pins(req("nsm-installer-v0.1.0")), tags_of=broken, notes_of=None, out=lines.append)
    assert code == pins.CANNOT and "offline" in lines[0]


def test_ls_remote_parses_git_output(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=(
            "aaaa\trefs/tags/nsm-installer-v0.1.0\nbbbb\trefs/tags/nsm-installer-v0.1.1\n"), stderr="")

    monkeypatch.setattr(pins.subprocess, "run", fake_run)
    assert pins.ls_remote(URL) == ["nsm-installer-v0.1.0", "nsm-installer-v0.1.1"]
    assert seen["cmd"] == ["git", "ls-remote", "--tags", "--refs", URL]

    monkeypatch.setattr(pins.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 128, stdout="", stderr="fatal: no repo"))
    with pytest.raises(RuntimeError, match="no repo"):
        pins.ls_remote(URL)


def test_main_reads_the_file(tmp_path, monkeypatch, capsys):
    f = tmp_path / "requirements.txt"
    f.write_text(req("nsm-installer-v0.1.0"), encoding="utf-8")
    real = pins.check
    monkeypatch.setattr(pins, "check", lambda p, **kw: real(p, **kw, tags_of=lambda url: ["nsm-installer-v0.1.3"]))
    assert pins.main([str(f), "--no-notes"]) == pins.NEWER_PATCH
    assert "newer patch 0.1.3" in capsys.readouterr().out
    assert pins.main([str(tmp_path / "missing.txt")]) == pins.CANNOT


def test_changelog_section():
    text = "# x\n\n## 0.1.1\nPlayers affected: yes\n- fix\n\n## 0.1.0\nPlayers affected: no\n"
    assert pins.changelog_section(text, "0.1.1") == ["Players affected: yes", "- fix"]
    assert pins.changelog_section(text, "0.1.0") == ["Players affected: no"]
    assert pins.changelog_section(text, "0.1") is None
    assert pins.changelog_section(text, "0.2.0") is None
