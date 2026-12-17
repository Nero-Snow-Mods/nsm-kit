"""Parts of a pack a player picks (issue #50, REmix #2540): which parts an install or build uses, and whether a pick is
playable. A pack's parts are data (its `parts` in the product file, each step's `parts`); the engine runs the shared
steps and the picked parts' steps (product.Unit.choose, steps.py).

The pick of a unit: the one given (`--parts <unit>=a,b`), else the one remembered in its install record (`parts`),
else every part. Every part picked is the whole pack: its record says `parts: null`, as a pack without parts."""
from nsm_installer.errors import UNPLAYABLE, USAGE, InstallError


def parse(given):
    """{unit: [part ids]} from the command line's --parts values ("re9=a,b"; "re9=all" for every part)."""
    out = {}
    for v in given or ():
        uid, sep, ids = v.partition("=")
        if not sep or not uid:
            raise InstallError(USAGE, f"--parts {v!r}: give <unit>=<part>,<part> (or <unit>=all)")
        out[uid] = None if ids.strip() == "all" else [i.strip() for i in ids.split(",") if i.strip()]
    return out


def remembered(unit, record):
    """The parts an installed unit's record says were picked, as the unit still has them; None: every part."""
    ids = (record or {}).get("parts")
    if ids is None or not unit.parts:
        return None
    ids = [i for i in ids if i in unit.part_ids()]       # a part this release no longer has
    return ids or None


def choose(product, todo, present, given=None):
    """The units to install or build, each with its pick (Unit.choose). given: {unit: ids or None}; one for a unit not
    in todo, or for a unit with no parts, is refused."""
    given = dict(given or {})
    ids = {u.id for u in todo}
    for uid in given:
        u = product.unit(uid)
        if u is None or uid not in ids:
            raise InstallError(USAGE, f"--parts names {uid!r}, which this run doesn't install or build")
        if not u.parts:
            raise InstallError(USAGE, f"{u.title} ({uid}) has no parts to pick: it installs whole")
    out = []
    for u in todo:
        pick = given[u.id] if u.id in given else remembered(u, present.get(u.id))
        out.append(u.choose(pick))
    return out


def has(product, ref, todo, present):
    """Whether a needs alternative is met: a unit being installed or installed, or <unit>/<part> picked in it."""
    uid, _, part = ref.partition("/")
    mine = next((u for u in todo if u.id == uid), None)
    if mine is not None:
        return not part or mine.chosen is None or part in mine.chosen
    rec = present.get(uid)
    if not rec or rec.get("state") not in (None, "installed"):
        return False
    return not part or rec.get("parts") is None or part in rec["parts"]


def title_of(product, ref):
    uid, _, part = ref.partition("/")
    u = product.unit(uid)
    if u is None:
        return ref
    if not part:
        return u.title
    p = next((q for q in u.parts if q["id"] == part), None)
    return f"{p['title'] if p else part} ({u.title})"


def unplayable(product, todo, present):
    """[{"unit", "part", "title", "needs": [titles of one group's alternatives]}] of the picked parts whose needs aren't
    met, in todo (chosen units) with what is installed."""
    out = []
    for u in todo:
        for p in u.parts:
            if u.chosen is not None and p["id"] not in u.chosen:
                continue
            for group in p.get("needs") or []:
                if not any(has(product, r, todo, present) for r in group):
                    out.append({"unit": u.id, "part": p["id"], "title": p["title"],
                                "needs": [title_of(product, r) for r in group]})
    return out


def check(product, todo, present):
    """Refuse (UNPLAYABLE) a pick that isn't playable, before anything is built."""
    bad = unplayable(product, todo, present)
    if bad:
        said = "; ".join(f"{b['title']} needs {' or '.join(b['needs'])}" for b in bad)
        raise InstallError(UNPLAYABLE, f"the parts picked can't be played: {said}. Pick what they need too. Nothing "
                                       "was built or written.", unplayable=bad)


def met(product, part, todo, present):
    """Whether every needs group of a part is met (has) with todo and what is installed."""
    return all(any(has(product, r, todo, present) for r in group) for group in part.get("needs") or [])


def unmet(product, part, todo, present):
    """[[titles of one group's alternatives]] of a part's needs groups not met: what a notice says to add."""
    return [[title_of(product, r) for r in group] for group in part.get("needs") or []
            if not any(has(product, r, todo, present) for r in group)]


def piecewise(product, todo, loose, present, found):
    """A group's packs installed piecewise (#57): of the packs in todo whose ids are in loose (those a group or "all"
    brought in, not named one by one), a pack whose source game isn't found is left out, and of the rest only the parts
    whose needs are met (with todo and what is installed) are picked; a pack with none left is left out. A part left out
    for its needs is remembered as waiting (the record's `waiting`) and comes back in a later such install once they are
    met, while a part the player unticked stays out. found(unit):
    whether its source game is found. Returns (todo, skipped): skipped [{"unit", "part", "title", "why", "needs"}]."""
    keep, skipped = [], []
    for u in todo:
        if u.id not in loose:
            keep.append(u)
            continue
        if u.source_game and not found(u):
            skipped.append({"unit": u.id, "part": None, "title": u.title, "why": "sourceMissing",
                            "needs": [product.game_title(u.source_game)]})
            continue
        if not u.parts:
            keep.append(u)
            continue
        ids, waiting = [], []
        back = set((present.get(u.id) or {}).get("waiting") or [])
        for p in u.parts:
            if u.chosen is not None and p["id"] not in u.chosen and p["id"] not in back:
                continue
            if met(product, p, todo, present):
                ids.append(p["id"])
            else:
                need = unmet(product, p, todo, present)
                waiting.append(p["id"])
                skipped.append({"unit": u.id, "part": p["id"], "title": p["title"], "why": "needs",
                                "needs": need[0]})
        if ids:
            keep.append(product.unit(u.id).choose(ids))
            if waiting:         # a pick of some parts: its own copy (Unit.choose), never the product's unit
                keep[-1].waiting = waiting
        else:
            skipped.append({"unit": u.id, "part": None, "title": u.title, "why": "noPart", "needs": []})
    return keep, skipped
