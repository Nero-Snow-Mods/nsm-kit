"""A found game folder and what one product installed in it (DESIGN #13): the per-unit records in
reframework/data/nsm/<product>/<unit>.json, checking installed files, REFramework's build, the index file and the
install lock. Moved from REmix's remix_install/games.py (REmix main 8dc7f3cf)."""
import json
import os
import re
import sys
import time
from pathlib import Path

from nsm_installer import __version__, games
from nsm_installer import product as products
from nsm_installer import files as F
from nsm_installer.errors import BUSY, FAILED, InstallError

RECORD_FORMAT = 1               # a record with a newer format is never acted on
LOCK = ".nsm-install.lock"      # in the game folder while any nsm installer writes there (every product shares it)
LOCK_STALE = 15 * 60            # a lock older than this, or whose process is gone, was left by a run that died


class Game:
    """A game folder and what the product installed in it."""

    def __init__(self, path, product):
        self.root = Path(path)
        self.product = product
        self.records = self.root / product.records

    def record_path(self, unit):
        return self.records / f"{unit}.json"

    def at(self, *rel):
        """A path in the game in Windows' extended form, for a file operation (#34: long paths off)."""
        return F.long(self.root.joinpath(*rel))

    def backup_path(self, unit, rel):
        return self.root / self.product.backups / unit / rel

    def record(self, unit):
        path = self.record_path(unit)
        if not path.exists():
            return None
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise InstallError(FAILED, f"{path} is not readable JSON ({e}); fix or remove it by hand") from e
        if m.get("format", 0) > RECORD_FORMAT:
            raise InstallError(FAILED, f"{path} was written by a newer installer (record format {m.get('format')}); "
                                       f"use that installer")
        return m

    def installed(self):
        """{unit: record}: the core first, then packs in load order (unknown ones last, by id)."""
        units = [p.stem for p in self.records.glob("*.json")] if self.records.is_dir() else []
        known = {u.id: u.sort_key() for u in self.product.units()}
        units.sort(key=lambda u: known.get(u, (True, 1 << 31, u)))
        return {u: self.record(u) for u in units}

    def newest_version(self):
        """The newest product version among the installed units' records, or None."""
        from nsm_installer.product import newer
        best = None
        for m in self.installed().values():
            v = m.get("productVersion")
            if v and (best is None or newer(v, best)):
                best = v
        return best

    # ---------------------------------------------------------------- REFramework

    def reframework_build(self):
        """REFramework's build read from its dinput8.dll: {"tag", "commit", "branch", "date", "time"} or None."""
        spec = self.product.reframework
        try:
            return reframework_build_of((self.root / spec["file"]).read_bytes()) if spec else None
        except OSError:
            return None

    def reframework_missing(self):
        spec = self.product.reframework
        return [] if not spec else [name for name in spec["required"] if not (self.root / name).exists()]

    def dlc(self):
        """The target game's required DLC (requiredDlc, issue #54), each {name, free, steamAppId, storeUrl, missing:
        [its files not in the game], disabled: unticked in Steam, ok}. Steam's appmanifest for the game sits two folders
        up (steamapps/common/<game>); an unticked DLC is listed in its UserConfig DisabledDLC."""
        game = self.product.target_game
        need = game.get("requiredDlc") or []
        if not need:
            return []
        disabled = set()
        acf = self.root.parent.parent / f"appmanifest_{game.get('steamAppId')}.acf"
        if game.get("steamAppId") and acf.is_file():
            try:
                for m in re.finditer(r'"DisabledDLC"\s+"([^"]*)"', acf.read_text(encoding="utf-8", errors="replace")):
                    disabled |= {int(x) for x in re.findall(r"\d+", m.group(1))}
            except OSError:
                pass
        out = []
        for d in need:
            app = d.get("steamAppId")
            missing = [f for f in d["files"] if not (self.root / f).is_file()]
            off = bool(app) and app in disabled
            out.append({"name": d["name"], "free": bool(d.get("free")), "steamAppId": app,
                        "stores": products.stores(d), "missing": missing, "disabled": off,
                        "ok": not missing and not off})
        return out

    def reframework_too_old(self):
        """The minimum build date when REFramework's build is older or can't be read, else None."""
        need = (self.product.reframework or {}).get("minBuild")
        if not need:
            return None
        build = self.reframework_build()
        return need if not build or not build.get("date") or build["date"] < need else None

    # ---------------------------------------------------------------- files

    def verify(self, record, quick=False):
        """{"missing": [...], "changed": [...]} for a record's files (quick: by size only). A file whose size and mtime
        are still the ones its install recorded is unchanged without reading it (REmix DESIGN #114); a file still hard
        linked to its build file is the build's own (REmix DESIGN #76). A changed file of an ifAbsent item is "handedOver",
        not "changed": another mod's copy of a shared third-party piece now, which this product leaves alone (#28); unless
        the item's `ours` marks it as this mod's own (another build of it, #68): then it is neither, ours to replace."""
        missing, changed, handed = [], [], []
        unit = self.product.unit(record.get("unit"))
        build = Path(record["from"]["build"]) if record.get("linked") and record.get("from", {}).get("build") else None
        for f in record["files"]:
            path = self.at(f["path"])
            st = F.file_stat(path)
            if st is None:
                missing.append(f["path"])
            elif f.get("sha256") is None:
                continue                  # an install that died before this file was done: nothing to compare
            elif f.get("mtime") is not None and F.stat_key(st) == [f["size"], f["mtime"]]:
                continue
            elif build and F.linked_to(path, build / f["path"]):
                continue
            elif st.st_size != f["size"] or (not quick and F.sha256(path) != f["sha256"]):
                if unit is None or not unit.if_absent(f["path"]):
                    changed.append(f["path"])
                elif not self.own_copy(unit, f["path"]):
                    handed.append(f["path"])
        return {"missing": missing, "changed": changed, "handedOver": handed}

    def own_copy(self, unit, rel):
        """Whether the file at rel is this mod's own copy, record or no record: its ifAbsent item's `ours` text is in it
        (#68: a player who deletes reframework/ loses the records, not a file in the game's top folder)."""
        mark = (unit.if_absent(rel) or {}).get("ours")
        try:
            return bool(mark) and mark.encode() in self.at(rel).read_bytes()
        except OSError:
            return False

    def other_copies(self, unit, record, handed=None):
        """The unit's ifAbsent files another mod's copy of is in the game: one no record of ours lists, or ours changed
        since by another mod (handed: verify's handedOver, read here when not given); never a copy of this mod's own."""
        rels = [rel for rel in unit.files(None) if unit.if_absent(rel)]
        if not rels:
            return []
        mine = {f["path"] for f in record["files"]} if record else set()
        if handed is None:
            handed = self.verify(record)["handedOver"] if record else []
        return sorted(set(handed) | {rel for rel in rels if rel not in mine and self.at(rel).exists()
                                     and not self.own_copy(unit, rel)})

    def cant_run_beside(self, unit, left):
        """[{unit, files, message}] for files of `left` the mod can't run without (their item's `needed`, #70)."""
        rels = [rel for rel in left if (unit.if_absent(rel) or {}).get("needed")]
        if not rels:
            return []
        game, name = self.product.target_game["name"], self.product.name
        more = " ".join(dict.fromkeys(t for r in rels if (t := unit.if_absent(r).get("without"))))
        return [{"unit": unit.id, "files": rels, "message": f"{', '.join(rels)} in {game}'s folder is another mod's, and "
                 f"{name} can't run beside it." + (f" {more}" if more else "")}]

    def going_without(self, unit, left):
        """[{unit, files, without, message}] for files left alone as another mod's (`left`) whose item says what the
        player goes without then (#68): told, never a problem, since the rest of the mod works (a `needed` one is
        cant_run_beside's)."""
        by = {}
        for rel in left:
            item = unit.if_absent(rel) or {}
            if item.get("without") and not item.get("needed"):
                by.setdefault(item["without"], []).append(rel)
        game, name = self.product.target_game["name"], self.product.name
        return [{"unit": unit.id, "files": rels, "without": text,
                 "message": f"{', '.join(rels)} in {game}'s folder is another mod's, so {name} leaves it alone. {text}"}
                for text, rels in by.items()]

    def claimed(self):
        """{path: unit} of every file this product's records list."""
        return {f["path"]: u for u, m in self.installed().items() for f in m["files"]}

    def found(self, pattern):
        """Files in the game matching a pattern (walking only below its literal folders)."""
        top = F.literal_prefix(pattern)
        base = self.root / top
        if not base.is_dir():
            return []
        return sorted(f"{top}/{rel}" if top else rel for rel in F.walk(base, base)
                      if F.matches(pattern, f"{top}/{rel}" if top else rel))

    # ---------------------------------------------------------------- the index file

    def write_index(self, dev=False):
        """The product's index file from what is installed: its packs in load order and their titles (REmix
        DESIGN #58); "dev" when installed from a dev checkout (the mod's scripts may show dev-only things)."""
        if not self.product.index:
            return None
        packs = [u for u in self.installed() if u != self.product.core.id]
        records = self.installed()
        data = {"writtenBy": f"nsm-installer {__version__}", "product": self.product.id,
                "version": self.product.version, "packs": packs,
                # a pack in a group by the group's title: one line for the group in a mod's boot list (#57)
                "titles": {u: self.product.shown_title(self.product.unit(u)) if self.product.unit(u)
                           else records[u].get("title", u) for u in packs}, "dev": bool(dev)}
        F.write_json(self.root / self.product.index, data)
        return data

    def read_index(self):
        return F.read_json(self.root / self.product.index) if self.product.index else None


# REFramework's releases by their commit (github.com/praydog/REFramework/tags, 2026-12-04; #27). A build's own `Tag:`
# is the last tag its tree knew, not what it is: a nightly says v1.5.9.1, and v1.5.9.1's own build says v1.5.9 (it
# was built before the tag). So a build is a release only when its commit is the release's; any other is a nightly.
# A release made after this list shows as a nightly (its date and commit), never as a wrong tag: add it here.
RELEASES = {
    "5bae4701396248a776c1de19f5be9552022295d5": "v1.5.9.1",
    "702e9733349645db378ebf5892487a0a9ac89a9b": "v1.5.9",
    "470fe85d2946c2e1ebf0c4b653e244cf6675ec79": "v1.5.8",
    "d4777c5e6fdcc35066dccf192c1a37f79aa26428": "v1.5.7",
    "7bd947df30988398e3ce2e3429ca5518b7eeb9e1": "v1.5.6",
    "d83a779fb9a93a18235df7fc972e86b5f1e93fa5": "v1.5.5",
    "41f927bb3841bd9d1143ced79c81e0a888eb620c": "v1.5.4",
    "1ed9f31177926139e7fc19e8b851c3fb85c34658": "v1.5.3",
    "9f479eae9c017763d9e33822fa323644576b5dfa": "v1.5.2",
    "8bca45890f3f27942c1eda3bfc9bce0b023e1d79": "v1.5.1",
}


def reframework_build_of(data):
    """REFramework's build from a dinput8.dll's bytes: {"tag", "commit", "branch", "date" (YYYY-MM-DD), "time",
    "release" (the release it is, by its commit: RELEASES; None for a nightly)}, or None.
    The DLL has no version resource; its startup log lines are format strings, each value a NUL-ended string just
    before its own ("v1.5.9.1\\0...Tag: {}") (REmix DESIGN #126)."""
    def before(label):
        at = data.find(label)
        if at < 0:
            return None
        end = at
        while end > 0 and data[end - 1] == 0:      # the padding between the value and its label
            end -= 1
        start = data.rfind(b"\0", 0, end) + 1
        value = data[start:end]
        return value.decode("ascii") if value and len(value) < 64 and value.isascii() else None
    out = {"tag": before(b"Tag: {}"), "commit": before(b"Commit hash: {}"), "branch": before(b"Branch: {}"),
           "time": before(b"Build time: {}")}
    date = before(b"Build date: {}")            # DD.MM.YYYY
    if date and re.fullmatch(r"\d\d\.\d\d\.\d{4}", date):
        out["date"] = f"{date[6:]}-{date[3:5]}-{date[:2]}"
    if not (out.get("date") or out.get("tag")):
        return None
    out["release"] = RELEASES.get((out.get("commit") or "").lower())
    return out


def reframework_name(build):
    """How a build is shown (#27): a release as its tag and date ("v1.5.9.1, built 2025-03-05"), any other as a nightly
    with its date and short commit ("nightly, built 2026-12-03, 898a284"), never by its stale `Tag:`."""
    if not build:
        return "none"
    head = build.get("release") or "nightly"
    parts = [head, build.get("date") and f"built {build['date']}",
             None if build.get("release") else (build.get("commit") or "")[:7]]
    return ", ".join(p for p in parts if p)


class Lock:
    """One install, uninstall or REFramework install at a time per game folder, across every nsm product (or, with
    another name, one use of a build data folder at a time: steps.BuildLock). A lock whose process is gone, or older
    than LOCK_STALE, is taken over."""

    def __init__(self, game_root, product, name=LOCK, busy="another install is running in this game folder",
                 stale=LOCK_STALE):
        self.path = Path(game_root) / name
        self.product = product
        self.busy, self.stale = busy, stale      # stale None: only a lock whose process is gone is taken over

    def __enter__(self):
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                cur = F.read_json(self.path) or {}
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    continue
                if games.pid_alive(cur.get("pid")) and (self.stale is None or age < self.stale):
                    raise InstallError(BUSY, f"{self.busy} ({cur.get('product') or '?'}"
                                             f", since {cur.get('at') or '?'}); try again when it is done. Nothing "
                                             "was written.", lock=str(self.path)) from None
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps({"pid": os.getpid(), "product": self.product.id, "at": F.now(),
                                    "argv": sys.argv[1:3]}))
            return self
        raise InstallError(BUSY, f"the lock {self.path} could not be taken. Nothing was written.")

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)
