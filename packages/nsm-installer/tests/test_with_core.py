"""A pack that goes with the core (withCore, issue #50, REmix's own content): installed whenever the core is,
uninstalled only with it, shown on the core's row."""
import json

from conftest import expect
from nsm_installer.errors import USAGE


def bind(w):
    doc = json.loads((w.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][0]["withCore"] = True
    w.save(doc)


def test_the_core_brings_it(world):
    world.reframework()
    bind(world)
    r = world.install(["base"])
    assert [u["unit"] for u in r["units"]] == ["base", "p1"]
    assert world.record("p1")["unit"] == "p1"


def test_an_install_without_it_adds_it_once(world):
    world.reframework()
    world.install(["base"])                     # an older install made without it
    world.uninstall(["p1"]) if (world.game / "reframework/data/nsm/demo/p1.json").exists() else None
    bind(world)
    r = world.install(["base"])
    assert "p1" in [u["unit"] for u in r["units"]]


def test_it_goes_only_with_the_core(world):
    world.reframework()
    bind(world)
    world.install(["base"])
    expect(USAGE, world.uninstall, ["p1"])
    assert (world.game / "reframework/data/nsm/demo/p1.json").exists()
    world.uninstall(["base"])
    assert not (world.game / "reframework/data/nsm/demo/p1.json").exists()


def test_status_marks_it(world):
    world.reframework()
    bind(world)
    st = world.status()
    assert next(u for u in st["units"] if u["unit"] == "p1").get("withCore") is True
    assert not next(u for u in st["units"] if u["unit"] == "p2").get("withCore")


def test_a_notice_reaches_the_window(world):
    doc = json.loads((world.mod / "nsm-product.json").read_text(encoding="utf-8"))
    doc["packs"][1]["notice"] = "Needs the DLC; {name} gives nothing you don't own."
    world.save(doc)
    st = world.status()
    assert next(u for u in st["units"] if u["unit"] == "p2")["notice"] == \
        f"Needs the DLC; {world.product.name} gives nothing you don't own."
