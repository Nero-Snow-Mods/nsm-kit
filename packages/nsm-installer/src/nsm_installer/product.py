"""A mod's nsm-product.json (DESIGN #8, #12): loading, checking (the schema, then the rules a schema can't say) and the
Product the engine reads. `nsm-product validate <file>...` is the validator command.

Everything a game, mod or pack has of its own is here as data; the engine has no REmix, RE4, DMC5 or Requiem in it."""
import argparse
import json
import os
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
    units = [doc.get("core", {})] + list(doc.get("packs", []))
    ids = [u.get("id") for u in units]
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        out.append(f"unit id {i!r} is used twice")
    for i in ids:
        if i in ("all",):
            out.append(f"unit id {i!r} is reserved (the command line's 'all')")
    for p in doc.get("packs", []):
        sg = p.get("sourceGame")
        if sg is not None and sg not in games:
            out.append(f"pack {p.get('id')!r}: sourceGame {sg!r} is not one of games")
        if sg is not None and sg == doc.get("target"):
            out.append(f"pack {p.get('id')!r}: its sourceGame is the target game itself")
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
    return out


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
        self.contents = d.get("contents")
        specs = d.get("files") if "files" in d else (product.d.get("packFiles", []) if kind == "pack" else [])
        self.specs = [{k: v.replace("{unit}", self.id) if isinstance(v, str) else v for k, v in s.items()}
                      for s in specs]

    @property
    def is_core(self):
        return self.kind == "core"

    def built_roots(self):
        return [s["built"] for s in self.specs if "built" in s]

    def sources(self, build):
        """{path in the game: (the file to install, whether it is a built one)} of this unit: its shipped files (from
        the product folder) and its built ones (from the build folder, which an install may hard link)."""
        out = {}
        for s in self.specs:
            if "built" in s:
                if build is not None:
                    out.update((rel, (p, True)) for rel, p in F.walk(Path(build) / s["built"], build).items())
                continue
            src = self.product.root / s["from"]
            for rel, path in F.walk(src, src).items():
                if not s.get("include") or any(F.matches(p, rel) for p in s["include"]):
                    out[f"{s['to'].rstrip('/')}/{rel}"] = (path, False)
        return dict(sorted(out.items()))

    def files(self, build):
        """{path in the game: the file to install}."""
        return {rel: p for rel, (p, _) in self.sources(build).items()}

    def has_files(self, build):
        """Any file of the unit: stops at the first."""
        for s in self.specs:
            if "built" in s:
                for _, _, names in os.walk(Path(build) / s["built"]) if build is not None else ():
                    if names:
                        return True
            elif self.files_from(s):
                return True
        return False

    def files_from(self, s):
        src = self.product.root / s["from"]
        return any(not s.get("include") or any(F.matches(p, rel) for p in s["include"]) for rel in F.walk(src, src))

    def sort_key(self):
        return (not self.is_core, self.order if isinstance(self.order, int) else 1 << 30, self.id)


class Product:
    """A loaded, checked nsm-product.json. root: the folder it is in (shipped files are relative to it)."""

    def __init__(self, d, root):
        self.d, self.root = d, Path(root)
        self.id, self.name, self.version = d["id"], d["name"], d["version"]
        self.games = d["games"]
        self.target = d["target"]
        self.core = Unit(self, d["core"], "core")
        self.packs = {p["id"]: Unit(self, p, "pack") for p in d.get("packs", [])}
        rf = d.get("reframework")
        self.reframework = None if rf is None else {"file": "dinput8.dll", **rf}
        if self.reframework is not None:
            self.reframework.setdefault("required", [self.reframework["file"]])
        self.records = f"{RECORDS}/{self.id}"
        self.backups = f"{self.records}/backup"
        self.index = (d.get("index") or {}).get("path")
        self.player_data = d.get("playerData", [])
        self.own_folders = d.get("ownFolders", [])
        self.shared = d.get("shared", [])
        self.never_loose = d.get("neverLoose", [])
        self.build_ignore = d.get("build", {}).get("ignore", [])
        self.data_folder = d.get("dataFolder") or self.id

    @property
    def target_game(self):
        return self.games[self.target]

    def unit(self, uid):
        return self.core if uid == self.core.id else self.packs.get(uid)

    def units(self):
        return [self.core, *sorted(self.packs.values(), key=Unit.sort_key)]

    def game_title(self, gid):
        return self.games.get(gid, {}).get("name", gid)

    def never_loose_why(self, rel):
        return next((n["why"] for n in self.never_loose if F.matches(n["pattern"], rel)), None)


def load(path):
    """The Product of an nsm-product.json; InstallError(USAGE) naming every problem when it doesn't check out."""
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
    return Product(doc, path.parent)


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
