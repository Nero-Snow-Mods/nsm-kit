"""The product file (DESIGN #12): the examples check out; broken files are refused with every problem named; the schema
uses only keywords the checker implements; the validator command's exit codes."""
import copy
import json
from pathlib import Path

import pytest

from conftest import PRODUCT
from nsm_installer import product as products
from nsm_installer.errors import InstallError
from nsm_installer.schema_check import errors, unknown_keywords

EXAMPLES = sorted((Path(__file__).resolve().parents[3] / "examples").glob("*/nsm-product.json"))


def test_examples_check_out():
    assert len(EXAMPLES) >= 2
    for path in EXAMPLES:
        p = products.load(path)
        assert p.core.id and p.target in p.games


def test_schema_uses_only_implemented_keywords():
    assert unknown_keywords(products.schema()) == []
    assert errors({}, {"type": "object", "if": {}})[0].startswith("schema #: keyword 'if'")


def mutated(change):
    doc = copy.deepcopy(PRODUCT)
    change(doc)
    return products.check(doc)


BROKEN = {
    "no id": (lambda d: d.pop("id"), "'id' is missing"),
    "bad id": (lambda d: d.update(id="Demo Mod"), "doesn't match"),
    "bad version": (lambda d: d.update(version="1.0"), "doesn't match"),
    "newer format": (lambda d: d.update(format=2), "newer than this nsm-installer"),
    "unknown key": (lambda d: d.update(colour="red"), "unknown key 'colour'"),
    "unknown core key": (lambda d: d["core"].update(alnoe=True), "unknown key 'alnoe'"),
    "target not a game": (lambda d: d.update(target="nope"), "target 'nope' is not one of games"),
    "pack source not a game": (lambda d: d["packs"][0].update(sourceGame="nope"), "sourceGame 'nope'"),
    "pack built from the target": (lambda d: d["packs"][0].update(sourceGame="tgt"), "the target game itself"),
    "duplicate unit": (lambda d: d["packs"][1].update(id="p1"), "used twice"),
    "unit called all": (lambda d: d["packs"][1].update(id="all"), "reserved"),
    "absolute path": (lambda d: d["core"]["files"][0].update(to="C:/Games"), "doesn't match"),
    "parent path": (lambda d: d["core"]["files"][0].update(to="reframework/../.."), "doesn't match"),
    "both from and built": (lambda d: d["core"]["files"][0].update(built="x"), "unknown key 'built'"),
    "into the records": (lambda d: d["core"]["files"][0].update(to="reframework/data/nsm/demo"), "records"),
    "bad min build": (lambda d: d["reframework"].update(minBuild="11.03.2026"), "doesn't match"),
    "http link": (lambda d: d.update(links={"home": "http://example.com"}), "doesn't match"),
    "exe above the folder": (lambda d: d["games"]["tgt"].update(exe="../game.exe"), "doesn't match"),
    "exe with backslashes": (lambda d: d["games"]["tgt"].update(exe="bin\\game.exe"), "doesn't match"),
    "never loose without why": (lambda d: d.update(neverLoose=[{"pattern": "a/*"}]), "'why' is missing"),
    "pack without files": (lambda d: d.pop("packFiles"), "no files"),
    "odd placeholder": (lambda d: d["core"]["files"][0].update(to="reframework/{pack}"), "only placeholder"),
}


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_broken_product_files_are_refused(name):
    change, said = BROKEN[name]
    problems = mutated(change)
    assert problems and any(said in p for p in problems), problems


def test_the_good_one_checks_out():
    assert products.check(copy.deepcopy(PRODUCT)) == []


def test_load_names_every_problem(tmp_path):
    doc = copy.deepcopy(PRODUCT)
    doc.pop("id")
    doc["colour"] = "red"
    (tmp_path / "nsm-product.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(InstallError) as e:
        products.load(tmp_path)
    assert e.value.code == 2 and len(e.value.details["problems"]) == 2
    (tmp_path / "nsm-product.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(InstallError):
        products.load(tmp_path)
    with pytest.raises(InstallError):
        products.load(tmp_path / "nowhere")


def test_validator_command(tmp_path, capsys):
    assert products.main(["validate", *map(str, EXAMPLES)]) == 0
    assert "ok" in capsys.readouterr().out
    bad = tmp_path / "nsm-product.json"
    bad.write_text(json.dumps({**PRODUCT, "target": "nope"}), encoding="utf-8")
    assert products.main(["validate", str(bad), "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert not out["ok"] and "target 'nope'" in out["files"][str(bad)][0]


def test_versions():
    assert products.newer("1.10.0", "1.9.9") and products.newer("2.0.0", "2.0.0-beta.1")
    assert not products.newer("1.0.0", "1.0.0") and not products.newer("1.0.0-rc.1", "1.0.0")


def test_a_title_accent_must_be_part_of_its_text():
    """theme.title.accent is drawn inside theme.title.text (issue #20): one that isn't there is refused."""
    doc = json.loads(next(p for p in EXAMPLES if p.parent.name == "remix").read_text(encoding="utf-8"))
    ok = copy.deepcopy(doc)
    ok.setdefault("theme", {})["title"] = {"text": "REmix", "accent": "mix"}
    assert products.check(ok) == []
    bad = copy.deepcopy(doc)
    bad.setdefault("theme", {})["title"] = {"text": "REmix", "accent": "MIX"}
    assert any("theme.title" in e for e in products.check(bad))
