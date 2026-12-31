"""A mod's nsm-product.json (DESIGN #8, #12): loading, checking (the schema, then the rules a schema can't say) and the
Product the engine reads. `nsm-product validate <file>...` is the validator command.

Everything a game, mod or pack has of its own is here as data; the engine has no REmix, RE4, DMC5 or Requiem in it."""
import argparse
import copy
import json
import os
import re
import sys
from importlib import resources
from pathlib import Path

from nsm_installer import files as F
from nsm_installer.errors import USAGE, InstallError
from nsm_installer.schema_check import errors as schema_errors

FORMAT = 1                      # the product file format this installer reads
RECORDS = "reframework/data/nsm"  # every nsm product's records: <RECORDS>/<product id>/ (DESIGN #13)


def schema():
    return json.loads(resources.files("nsm_installer").joinpath("schema/nsm-product.schema.json")
                      .read_text(encoding="utf-8"))


STORE_HOSTS = {"store.steampowered.com": "Steam", "store.epicgames.com": "Epic Games Store",
               "www.epicgames.com": "Epic Games Store", "www.gog.com": "GOG", "apps.microsoft.com": "Microsoft Store",
               "www.xbox.com": "Xbox"}


def stores(spec):
    """Where a game, a DLC or a pack's character or stage can be bought or got (issue #56): [{name, url}], from its
    `stores`, else its `storeUrl` (named by its host), else its `steamAppId`'s Steam page. Only stores whose copy the
    mod works with belong in the product file: a link is a promise that the copy bought there will do."""
    if not isinstance(spec, dict):
        return []
    if spec.get("stores"):
        return [{"name": s["name"], "url": s["url"]} for s in spec["stores"]]
    if url := spec.get("storeUrl"):
        host = re.sub(r"^https://([^/]+).*$", r"\1", url).lower()
        return [{"name": STORE_HOSTS.get(host, host), "url": url}]
    if spec.get("steamAppId"):
        return [{"name": "Steam", "url": f"https://store.steampowered.com/app/{spec['steamAppId']}/"}]
    return []


def _semver(v):
    """'1.2.3' or '1.2.3-beta.1' -> a sortable key; a pre-release sorts before its release."""
    core, _, pre = v.partition("-")
    return tuple(int(x) for x in core.split(".")), (0, pre) if pre else (1, "")


def newer(a, b):
    """Whether version a is newer than version b (both product versions)."""
    return _semver(a) > _semver(b)


def rule_errors(doc):
    """What the schema can't say: ids that point somewhere, unique units, the records' folder kept free."""
    out = []
    games = doc.get("games", {})
    if doc.get("target") not in games:
        out.append(f"target {doc.get('target')!r} is not one of games ({', '.join(games)})")
    title = (doc.get("theme") or {}).get("title")
    if isinstance(title, dict) and isinstance(title.get("accent"), str) and isinstance(title.get("text"), str) \
            and title["accent"] not in title["text"]:
        out.append(f"theme.title: accent {title['accent']!r} is not part of its text {title['text']!r}")
    units = [doc.get("core", {})] + list(doc.get("packs", []))
    ids = [u.get("id") for u in units]
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        out.append(f"unit id {i!r} is used twice")
    for i in ids:
        if i in ("all",):
            out.append(f"unit id {i!r} is reserved (the command line's 'all')")
    gids = [g.get("id") for g in doc.get("groups", [])]
    for i in sorted({i for i in gids if gids.count(i) > 1}):
        out.append(f"group id {i!r} is used twice")
    for i in sorted(set(gids) & set(ids)):
        out.append(f"group id {i!r} is also a unit's id")
    for i in gids:
        if i in ("all",):
            out.append(f"group id {i!r} is reserved (the command line's 'all')")
    for p in doc.get("packs", []):
        if "group" in p and p["group"] not in gids:
            out.append(f"pack {p.get('id')!r}: group {p['group']!r} is not one of groups")
        if "group" in p and p.get("withCore"):
            out.append(f"pack {p.get('id')!r}: a pack that goes with the core (withCore) is in no group")
    for p in doc.get("packs", []):
        sg = p.get("sourceGame")
        if sg is not None and sg not in games:
            out.append(f"pack {p.get('id')!r}: sourceGame {sg!r} is not one of games")
        if sg is not None and sg == doc.get("target"):
            out.append(f"pack {p.get('id')!r}: its sourceGame is the target game itself")
        wwf = p.get("worksWithFrom")
        if isinstance(wwf, str) and isinstance(doc.get("version"), str):
            try:
                if newer(wwf, doc["version"]):
                    out.append(f"pack {p.get('id')!r}: worksWithFrom {wwf} is newer than the product's version "
                               f"{doc['version']}")
            except ValueError:
                out.append(f"pack {p.get('id')!r}: worksWithFrom {wwf!r} is not a version (1.2.3)")
        if "files" not in p and not doc.get("packFiles"):
            out.append(f"pack {p.get('id')!r}: no files (give it files, or give the product packFiles)")
    if "files" in doc.get("core", {}) and not doc["core"]["files"]:
        out.append("core: files is empty")
    paths = []
    for u in units:
        for spec in u.get("files", doc.get("packFiles", []) if u is not doc.get("core") else []):
            paths.append((u.get("id"), spec.get("to") or spec.get("built") or ""))
    if doc.get("index"):
        paths.append(("index", doc["index"]["path"]))
    for who, rel in paths:
        rel = rel.replace("{unit}", "x")
        if rel.lower() == RECORDS or rel.lower().startswith(RECORDS + "/"):
            out.append(f"{who}: {rel} is inside {RECORDS}/, the installers' records")
    for u in units:
        for spec in u.get("files", []):
            for key in ("to", "built", "from"):
                if "{" in spec.get(key, "").replace("{unit}", ""):
                    out.append(f"{u.get('id')}: {spec[key]}: the only placeholder is {{unit}}")
        for spec in u.get("files", []):
            for key in ("without", "ours", "needed"):
                if spec.get(key) and not spec.get("ifAbsent"):
                    out.append(f"{u.get('id')}: {spec.get('from')}: {key} is only for an ifAbsent item (#68)")
    mine = [f.rstrip("/").lower() for f in doc.get("ownFolders", []) + doc.get("playerData", [])]
    for rel in doc.get("logs", []):     # deleted without asking: a wildcard may only reach what is this mod's own
        top = F.literal_prefix(rel).lower()
        if any(c in rel for c in "*?") and not any(top == m or top.startswith(m + "/") for m in mine):
            out.append(f"logs: {rel} is a pattern outside ownFolders and playerData: it could delete other mods' files")
    built = [(u.get("id"), s["built"].replace("{unit}", u.get("id") or "x").rstrip("/"), bool(s.get("include")))
             for u in units for s in u.get("files", doc.get("packFiles", []) if u is not doc.get("core") else [])
             if "built" in s]
    for i, (a, ra, ia) in enumerate(built):
        for b, rb, ib in built[i + 1:]:
            if a != b and (ra == rb or rb.startswith(ra + "/") or ra.startswith(rb + "/")) and not (ia and ib and ra == rb):
                out.append(f"{a} and {b}: built roots {ra} and {rb} overlap; units share a built folder only by the "
                           "same root, each with include (#32)")
    for u in units:
        out += step_errors(u, u is not doc.get("core") and u.get("sourceGame") is not None)
    out += part_errors(doc)
    out += text_errors(doc)
    out += package_errors(doc)
    return out


def package_errors(doc):
    """The package section (nsm-package, DESIGN #18): an exe name sitecustomize.py won't take for Python itself, and
    every third-party tool `add` copies credited."""
    pkg = doc.get("package")
    if not pkg:
        return []
    out = []
    exe = pkg.get("exe") or doc.get("dataFolder") or doc.get("id") or ""
    if exe.lower().startswith("python"):
        out.append(f"package: the exe {exe!r} starts with 'python', which a packaged start is told from: name it after the mod")
    credits = {c.get("name") for c in doc.get("credits", [])}
    for a in pkg.get("add", []):
        if a.get("credit") not in credits:
            out.append(f"package.add {a.get('from')}: credit {a.get('credit')!r} is not in credits (CLAUDE.md rule 5)")
    return out


def text_errors(doc):
    """The string table's keys are the window's (window/text.json), or a label of the product's own: `link.<key>` for
    one of its links, `contents.<kind>` for a kind of pack contents. A misspelt key would never show."""
    known = set(json.loads(resources.files("nsm_installer.window").joinpath("text.json").read_text(encoding="utf-8")))
    known |= {f"link.{k}" for k in doc.get("links") or {}}
    known |= {f"contents.{k}" for p in doc.get("packs", []) for k in p.get("contents") or {}}
    return [f"text: {k!r} is not a label of the window (window/text.json), a link's or a contents kind's"
            for k in doc.get("text") or {} if k not in known]


def part_errors(doc):
    """A pack's parts (issue #50): unique ids, each step's parts its own pack's, every part built by some step, and
    needs that name a unit or a unit's part."""
    out = []
    units = {u.get("id"): u for u in [doc.get("core", {})] + list(doc.get("packs", []))}
    for uid, u in units.items():
        ids = [p.get("id") for p in u.get("parts") or []]
        for i in sorted({i for i in ids if ids.count(i) > 1}):
            out.append(f"{uid}: part {i!r} is listed twice")
        used = set()
        for n, s in enumerate(u.get("steps", []), 1):
            for i in s.get("parts") or []:
                used.add(i)
                if i not in ids:
                    out.append(f"{uid}: step {n} is for part {i!r}, which the unit doesn't list")
        for i in ids:
            if i not in used and u.get("steps") and next(p for p in u["parts"] if p.get("id") == i).get("released", True):
                out.append(f"{uid}: part {i!r} has no step of its own (give a step its id in parts)")
        if ids and u is doc.get("core"):
            out.append("core: the core has no parts (a pack's parts are picked; the core installs whole)")
        for p in u.get("parts") or []:
            for group in p.get("needs") or []:
                for ref in group:
                    unit, _, part = ref.partition("/")
                    other = units.get(unit)
                    if other is None:
                        out.append(f"{uid}: part {p.get('id')!r} needs {ref!r}: no unit {unit!r}")
                    elif part and part not in [q.get("id") for q in other.get("parts") or []]:
                        out.append(f"{uid}: part {p.get('id')!r} needs {ref!r}: {unit} has no part {part!r}")
    return out


STEP_PLACEHOLDERS = ("python", "product", "build", "target", "source", "unit")


def step_errors(unit, has_source):
    """A unit's build steps (DESIGN #15): known placeholders, {source} only in a pack with a source game, a traced step
    that is a Python script, and no step twice (a step is known by its command line and its name)."""
    out, names, runs = [], set(), set()
    for n, s in enumerate(unit.get("steps", []), 1):
        where = f"{unit.get('id')}: step {n}"
        texts = list(s.get("run", [])) + list(s.get("reads", []))
        for t in texts:
            for name in re.findall(r"\{([^{}]*)\}", t):
                if name not in STEP_PLACEHOLDERS:
                    out.append(f"{where}: {{{name}}} in {t!r} is not a placeholder ({', '.join(STEP_PLACEHOLDERS)})")
                elif name == "source" and not has_source:
                    out.append(f"{where}: {{source}} in {t!r}, but {unit.get('id')} has no sourceGame")
        if s.get("trace") and (s.get("run", [""])[0] != "{python}" or len(s.get("run", [])) < 2):
            out.append(f"{where}: a traced step runs {{python}} <script.py> ...")
        key = json.dumps(s.get("run"))
        if key in runs:
            out.append(f"{where}: the same command line as an earlier step")
        runs.add(key)
        name = step_name(s)
        if name in names:
            out.append(f"{where}: the name {name!r} is used twice (give each step a name)")
        names.add(name)
    return out


def step_name(step):
    """A step as the player reads it: its name, else the program and its own switches, without the placeholders'
    values (REmix's pack_build.describe)."""
    if step.get("name"):
        return step["name"]
    run = step["run"]
    first = next((a for a in run if a != "{python}" and not a.startswith("-")), run[0])
    out = [Path(first).name]
    for j, a in enumerate(run[run.index(first) + 1:], run.index(first) + 1):
        nxt = run[j + 1] if j + 1 < len(run) else ""
        if "{" not in a and not (a.startswith("--") and "{" in nxt):
            out.append(a)
    return " ".join(out)


def check(doc):
    """Every problem with a product file's content: the schema's, then the rules'. Empty when it is fine."""
    if not isinstance(doc, dict):
        return ["the product file should be a JSON object"]
    if isinstance(doc.get("format"), int) and doc["format"] > FORMAT:
        return [f"format {doc['format']} is newer than this nsm-installer reads ({FORMAT}): update nsm-installer"]
    out = schema_errors(doc, schema())
    return out or rule_errors(doc)


class Unit:
    """The core or a pack, as the engine uses it."""

    def __init__(self, product, d, kind):
        self.product, self.d, self.kind = product, d, kind
        self.id, self.title = d["id"], d["title"]
        self.source_game = d.get("sourceGame")
        self.order = d.get("order")
        self.released = d.get("released", True)
        self.with_core = bool(d.get("withCore"))     # installed and uninstalled with the core (#50)
        self.group = d.get("group")                  # the group it is shown and installed in (#57), or None
        self.test = d.get("test", False)          # a dev pack shipped in a test package: its steps get NSM_TEST (#22)
        self.contents = d.get("contents")
        # the oldest product version of this pack this release still works with (DESIGN #21): an older one left out
        # of an install is listed and uninstalled; None: any version works
        self.works_with_from = d.get("worksWithFrom")
        specs = d.get("files") if "files" in d else (product.d.get("packFiles", []) if kind == "pack" else [])
        # "to": "." is the game's own folder: paths there have no folder part (#68)
        put = lambda v: v.replace("{unit}", self.id) if isinstance(v, str) else v    # noqa: E731
        self.specs = [{k: [put(x) for x in v] if isinstance(v, list) else put(v) for k, v in s.items()} for s in specs]
        for s in self.specs:
            if "to" in s:
                s["to"] = "" if s["to"].rstrip("/") == "." else s["to"].rstrip("/") + "/"
        self.all_steps = list(d.get("steps", []))     # its build steps (steps.py, DESIGN #15), dev-only ones too
        # the steps a build runs: a dev-only step (`released: false`, #18) only in a dev checkout's --dev run
        self.steps = [s for s in self.all_steps if product.dev or s.get("released", True)]
        # its parts a player may pick (issue #50); chosen: the ids picked, None when every part is (a whole pack)
        self.parts = [p for p in d.get("parts") or [] if product.dev or p.get("released", True)]
        self.chosen = None

    def part_ids(self):
        return [p["id"] for p in self.parts]

    def choose(self, ids):
        """This unit with only these parts picked: a copy whose steps are the shared ones and those of a picked part.
        None, or every part: the whole unit. InstallError(USAGE) for an id it doesn't have, or an empty pick."""
        if ids is None or not self.parts:
            return self
        ids = list(dict.fromkeys(ids))
        if bad := [i for i in ids if i not in self.part_ids()]:
            raise InstallError(USAGE, f"{self.title} ({self.id}) has no part {bad[0]!r} (its parts: "
                                      f"{', '.join(self.part_ids())})")
        if not ids:
            raise InstallError(USAGE, f"no part of {self.title} picked: pick one at least, or uninstall the pack")
        if set(ids) == set(self.part_ids()):
            return self
        u = copy.copy(self)
        u.chosen = [i for i in self.part_ids() if i in ids]
        u.steps = [s for s in self.steps if not s.get("parts") or set(s["parts"]) & set(ids)]
        return u

    @property
    def is_core(self):
        return self.kind == "core"

    def built_roots(self):
        return [s["built"] for s in self.specs if "built" in s]

    def owns_built(self, rel):
        """Whether a build file (relative to the build) is this unit's: under one of its built roots, and matching that
        item's include when it has one (a root shared with other units by file name, issue #32)."""
        for s in self.specs:
            if "built" in s:
                root = s["built"].rstrip("/") + "/"
                if rel.startswith(root) and (not s.get("include") or
                                             any(F.matches(p, rel[len(root):]) for p in s["include"])):
                    return True
        return False

    def built_files(self, build):
        """{path in the build (= in the game): file} of this unit's built files."""
        out = {}
        for s in self.specs if build is not None else ():
            if "built" in s:
                root = s["built"].rstrip("/")
                out.update((rel, p) for rel, p in F.walk(Path(build) / root, build).items()
                           if not s.get("include") or any(F.matches(q, rel[len(root) + 1:]) for q in s["include"]))
        return out

    def built_parts(self, build):
        """What clearing this unit's build deletes: its own roots whole, and in a root it shares by include (#32) only
        its matching files."""
        out = []
        for s in self.specs:
            if "built" in s and not s.get("include"):
                out.append(Path(build) / s["built"])
            elif "built" in s:
                root = s["built"].rstrip("/")
                out += [p for rel, p in F.walk(Path(build) / root, build).items()
                        if any(F.matches(q, rel[len(root) + 1:]) for q in s["include"])]
        return out

    def sources(self, build):
        """{path in the game: (the file to install, whether it is a built one)} of this unit: its shipped files (from
        the product folder) and its built ones (from the build folder, which an install may hard link)."""
        out = {}
        for s in self.specs:
            if "built" in s:
                continue
            src = self.product.root / s["from"]
            for rel, path in F.walk(src, src).items():
                if not s.get("include") or any(F.matches(p, rel) for p in s["include"]):
                    out[s["to"] + rel] = (path, False)
        out.update((rel, (p, True)) for rel, p in self.built_files(build).items())
        return dict(sorted(out.items()))

    def if_absent(self, rel):
        """The shipped files item with ifAbsent rel comes from, or None (issue #28): a piece other mods may also have,
        installed only where nothing is, and left alone once another copy is there. Its `without` says what the player
        goes without then, its `ours` is a text in the file that marks any copy as this mod's own (#68)."""
        for s in self.specs:
            if s.get("ifAbsent") and "from" in s:
                to = s["to"]
                if rel.startswith(to) and (not s.get("include") or any(F.matches(p, rel[len(to):])
                                                                        for p in s["include"])):
                    return s
        return None

    def files(self, build):
        """{path in the game: the file to install}."""
        return {rel: p for rel, (p, _) in self.sources(build).items()}

    def has_files(self, build):
        """Any file of the unit: stops at the first."""
        if self.built_files(build):
            return True
        return any(self.files_from(s) for s in self.specs if "from" in s)

    def files_from(self, s):
        src = self.product.root / s["from"]
        return any(not s.get("include") or any(F.matches(p, rel) for p in s["include"]) for rel in F.walk(src, src))

    def sort_key(self):
        return (not self.is_core, self.order if isinstance(self.order, int) else 1 << 30, self.id)


class Product:
    """A loaded, checked nsm-product.json. root: the folder it is in (shipped files are relative to it)."""

    def __init__(self, d, root, dev=False):
        self.d, self.root, self.dev = d, Path(root), dev
        self.id, self.name, self.version = d["id"], d["name"], d["version"]
        self.games = d["games"]
        self.target = d["target"]
        self.core = Unit(self, d["core"], "core")
        self.packs = {p["id"]: Unit(self, p, "pack") for p in d.get("packs", [])}
        # packs shown and installed as one (#57): {id: {"id", "title", "order", "description"}}
        self.groups = {g["id"]: g for g in d.get("groups", [])}
        rf = d.get("reframework")
        self.reframework = None if rf is None else {"file": "dinput8.dll", **rf}
        if self.reframework is not None:
            self.reframework.setdefault("required", [self.reframework["file"]])
        self.records = f"{RECORDS}/{self.id}"
        self.backups = f"{self.records}/backup"
        self.index = (d.get("index") or {}).get("path")
        self.player_data = d.get("playerData", [])
        self.logs = d.get("logs", [])       # what the mod writes that no one keeps: gone with the whole mod (#68)
        self.own_folders = d.get("ownFolders", [])
        self.shared = d.get("shared", [])
        self.never_loose = d.get("neverLoose", [])
        self.build_ignore = d.get("build", {}).get("ignore", [])
        self.measured_file = d.get("build", {}).get("measured")
        self.build_jobs = d.get("build", {}).get("jobs", 1)     # how many of a unit's steps may run at once (#13)
        self.build_together = d.get("build", {}).get("together", False)     # units built side by side (#82)
        self.data_folder = d.get("dataFolder") or self.id
        self.former_data_folders = d.get("formerDataFolders", [])     # renamed to data_folder when found (#53)

    def measured(self, uid):
        """What a reference build measured for a unit (build.measured): {"seconds": {step name: s}, "waits": {step name: [step names]}, "bytes": n}, or
        {} (no file, or none for the unit)."""
        if not self.measured_file:
            return {}
        return (F.read_json(self.root / self.measured_file) or {}).get(uid) or {}

    @property
    def target_game(self):
        return self.games[self.target]

    def unit(self, uid):
        return self.core if uid == self.core.id else self.packs.get(uid)

    def units(self):
        return [self.core, *sorted(self.packs.values(), key=Unit.sort_key)]

    def members(self, gid):
        """A group's packs, in load order."""
        return [u for u in self.units()[1:] if u.group == gid]

    def shown_title(self, unit):
        """A pack's title where the player sees one name for it: its group's for a pack in a group (the index file's
        titles, a mod's boot list: one line for the group, #57)."""
        return self.groups[unit.group]["title"] if unit.group in self.groups else unit.title

    def game_title(self, gid):
        return self.games.get(gid, {}).get("name", gid)

    def never_loose_why(self, rel):
        return next((n["why"] for n in self.never_loose if F.matches(n["pattern"], rel)), None)


def load(path, dev=False):
    """The Product of an nsm-product.json; InstallError(USAGE) naming every problem when it doesn't check out. dev: a
    dev checkout's --dev run, whose builds run dev-only steps too (#18)."""
    path = Path(path)
    if path.is_dir():
        path = path / "nsm-product.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise InstallError(USAGE, f"no product file at {path} ({e.strerror or e})", path=str(path)) from None
    except ValueError as e:
        raise InstallError(USAGE, f"{path} is not readable JSON ({e})", path=str(path)) from None
    if problems := check(doc):
        raise InstallError(USAGE, f"{path} doesn't check out:\n  " + "\n  ".join(problems), path=str(path),
                           problems=problems)
    return Product(doc, path.parent, dev)


def main(argv=None):
    """nsm-product validate <file>...: exit 0 when every file checks out, 2 otherwise (each problem on a line)."""
    if os.name == "nt" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="nsm-product", description="Check nsm-product.json files (nsm-kit DESIGN #12).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check product files against the schema and its rules")
    v.add_argument("files", nargs="+")
    v.add_argument("--json", action="store_true", help="one JSON object on stdout")
    sub.add_parser("schema", help="print the schema")
    a = ap.parse_args(argv)
    if a.cmd == "schema":
        print(json.dumps(schema(), indent=1))
        return 0
    results = {}
    for f in a.files:
        try:
            load(f)
            results[f] = []
        except InstallError as e:
            results[f] = e.details.get("problems") or [e.message]
    if a.json:
        print(json.dumps({"ok": not any(results.values()), "files": results}, indent=1))
    else:
        for f, problems in results.items():
            print(f"{f}: " + ("ok" if not problems else f"{len(problems)} problem(s)"))
            for p in problems:
                print(f"  {p}")
    return USAGE if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
