"""Packs shown and installed as one (issue #57, REmix DESIGN #435): a group installs piecewise (a pack whose source game
isn't found, and a part whose needs aren't met, are left out), uninstalls as its installed packs, is named by its title in
the index, and is listed in status with what each part still needs."""
import json

import pytest

from conftest import P2_FILES, expect, write
from nsm_installer import product as products
from nsm_installer.errors import MISSING, NOT_INSTALLED


class Groups:
    """p1 a pack of its own (parts a, b); p2 in group "g" (parts x, and y that needs p1's part a)."""

    def __init__(self, w):
        self.w = w
        w.reframework()
        write(w.build, P2_FILES)
        doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
        doc["groups"] = [{"id": "g", "title": "Costume Pack", "order": 5}]
        doc["packs"][0]["parts"] = [{"id": "a", "title": "Hero", "kind": "characters"},
                                    {"id": "b", "title": "Town", "kind": "stages"}]
        doc["packs"][1].update(group="g", title="Sub One")
        doc["packs"][1]["parts"] = [{"id": "x", "title": "Look X", "kind": "costumes"},
                                    {"id": "y", "title": "Hero: Look Y", "kind": "costumes", "needs": [["p1/a"]]}]
        w.save(doc)

    def p2(self):
        return self.w.record("p2")


@pytest.fixture
def gg(world):
    return Groups(world)


def test_a_group_installs_only_the_parts_whose_needs_are_met(gg):
    r = gg.w.install(["base", "g"])
    assert gg.p2()["parts"] == ["x"] and gg.p2()["waiting"] == ["y"]
    assert r["skipped"] == [{"unit": "p2", "part": "y", "title": "Hero: Look Y", "why": "needs",
                             "needs": ["Hero (Pack One)"]}]
    gg.w.install(["base", "p1", "g"])        # its host in the same install: in too
    assert gg.p2()["parts"] is None
    assert "waiting" not in gg.p2()
    gg.w.install(["base", "p2"], parts={"p2": ["y"]})     # unticked by the player: stays out of a group's install
    gg.w.install(["base", "g"])
    assert gg.p2()["parts"] == ["y"]


def test_the_index_names_a_groups_pack_by_the_group(gg):
    gg.w.install(["base", "p1", "g"])
    index = json.loads((gg.w.game / "reframework/data/demo/packs.json").read_text(encoding="utf-8"))
    assert index["titles"] == {"p1": "Pack One", "p2": "Costume Pack"}
    assert gg.p2()["title"] == "Sub One"


def test_a_pack_whose_game_is_missing_is_left_out_of_its_group(gg):
    (gg.w.src2 / "src2.exe").unlink()
    e = expect(MISSING, gg.w.install, ["base", "g"], sources=[f"p1={gg.w.src1}"])
    assert "nothing of Costume Pack can be installed" in e.message
    assert e.details["skipped"][0]["why"] == "sourceMissing"
    r = gg.w.install(None, sources=[f"p1={gg.w.src1}"])         # all: the group's pack left out, not refused
    assert [u["unit"] for u in r["units"]] == ["base", "p1"]
    assert r["skipped"][0]["unit"] == "p2"
    expect(MISSING, gg.w.install, ["base", "p2"], sources=[f"p1={gg.w.src1}"])     # named alone: as any pack


def test_a_group_with_no_part_that_can_go_in_is_refused(gg):
    doc = json.loads((gg.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][1]["parts"] = doc["packs"][1]["parts"][1:]
    gg.w.save(doc)
    e = expect(MISSING, gg.w.install, ["base", "g"])
    assert "Sub One: none of its parts can be played" in e.message
    assert not (gg.w.game / "natives/stm/_Demo/p2").exists()


def test_uninstalling_a_group_uninstalls_its_installed_packs(gg):
    expect(NOT_INSTALLED, gg.w.uninstall, ["g"])
    gg.w.install(["base", "g"])
    gg.w.uninstall(["g"])
    assert not (gg.w.game / "natives/stm/_Demo/p2").exists()
    assert (gg.w.game / "reframework/data/nsm/demo/base.json").exists()


def test_status_lists_groups_and_what_each_part_still_needs(gg):
    s = gg.w.status()
    assert s["groups"] == [{"id": "g", "title": "Costume Pack", "order": 5, "members": ["p2"]}]
    p2 = next(u for u in s["units"] if u["unit"] == "p2")
    assert p2["group"] == "g"
    assert [x["unmet"] for x in p2["parts"]] == [[], [["Hero (Pack One)"]]]
    gg.w.install(["base", "p1"], parts={"p1": ["a"]})
    p2 = next(u for u in gg.w.status()["units"] if u["unit"] == "p2")
    assert [x["unmet"] for x in p2["parts"]] == [[], []]


def test_a_group_hidden_with_its_packs(gg):
    doc = json.loads((gg.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][1]["released"] = False
    gg.w.save(doc)
    assert gg.w.status()["groups"] == []
    assert [g["members"] for g in gg.w.status(dev=True)["groups"]] == [["p2"]]


def test_the_product_file_checks_groups(gg):
    doc = json.loads((gg.w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["groups"].append({"id": "p1", "title": "Clash"})
    doc["packs"][0]["group"] = "nope"
    errs = products.check(doc)
    assert any("group id 'p1' is also a unit's id" in e for e in errs)
    assert any("group 'nope' is not one of groups" in e for e in errs)
