"""The install engine (issue #1): install, uninstall, status and locate for one product's units (its core and its packs)
in its target game. Moved from REmix's remix_install/commands.py (REmix main 8dc7f3cf) and made game-agnostic: what
REmix read from units.json, its game profiles and its sheets now comes from the product file (DESIGN #8, #12).

Rules (REmix DESIGN #56, #57; nsm-kit DESIGN #13):
- Every check runs before the first write, so a refusal writes nothing. Nothing is written without the target game
  found (a game that isn't installed: status still works, issue #3).
- An install needs REFramework when the product names it, and for a pack, the pack's source game on this PC. A pack
  needs the core. Uninstall needs neither; uninstalling the core takes every pack first.
- Each unit has a record (reframework/data/nsm/<product>/<unit>.json) written before its first file, listing every file
  it wrote (size, sha256, mtimes), the folders it made and the safety copies it keeps. A reinstall writes only files
  that changed (REmix DESIGN #114). A failed or cancelled install takes the whole unit back out.
- A file in the way that isn't ours refuses; --force moves it into a safety copy that uninstall puts back. A file of
  ours changed since install refuses an uninstall (nothing removed) unless --keep-changed or --force.
- An older version never installs over a newer one unless allow_older (exit 9).
- Player data (the product's playerData) stays on uninstall unless purged with the whole mod.

Everything returns data and raises InstallError with an exit code (errors.py); the command line (cli.py) and the window
only show it."""
import hashlib
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nsm_installer import __version__, games
from nsm_installer import files as F
from nsm_installer.errors import (BUSY, CANCELLED, CONFLICT, FAILED, MISSING, NEWER, NO_SPACE, NOT_INSTALLED, USAGE,
                                  InstallError)
from nsm_installer.game import RECORD_FORMAT, Game, Lock
from nsm_installer.product import RECORDS, newer

INSTALL_THREADS = min(8, os.cpu_count() or 1)   # files copied and hashed at once (REmix #995)
SPARE = 2 << 30                                 # free space an install leaves on a drive on top of what it needs


def free_bytes(path):
    """Free bytes on the drive of path (its nearest folder that exists)."""
    p = Path(os.path.abspath(path))
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free


def drive(path):
    return Path(os.path.abspath(path)).drive.upper()


def default_build(product):
    """The build folder when none is given: <%LOCALAPPDATA%/dataFolder>/build (where it goes on which drive, and
    moving it, come with the build-step runner, issue #2)."""
    return games.app_data(product) / "build"


# ------------------------------------------------------------------ finding the game

def not_found_message(product, result):
    title = product.game_title(product.target)
    looked = "; ".join(result["tried"]) or "nowhere"
    return (f"{title} wasn't found on this PC (looked in: {looked}). Install it, or if it is in an unusual folder, "
            f"locate it (the window's Locate..., or --game-dir). Nothing was written.")


def find_target(product, game_dir=None):
    """The target game as a Game; InstallError(MISSING) when it isn't on this PC: no write ever goes ahead without it."""
    result = games.find(product, product.target, game_dir)
    if not result["found"]:
        raise InstallError(MISSING, not_found_message(product, result), game=product.target, tried=result["tried"])
    return Game(result["path"], product)


def _need_reframework(product, game):
    spec = product.reframework
    if spec is None:
        return
    if gone := game.reframework_missing():
        raise InstallError(MISSING, f"REFramework is not installed in {game.root} (missing: {', '.join(gone)}). "
                                    f"Install it first: download {spec['asset']} from {spec['page']}, then the window's "
                                    "Install (or the reframework command). Nothing was written.", missing=gone)
    if need := game.reframework_too_old():
        build = game.reframework_build() or {}
        raise InstallError(MISSING, f"REFramework in {game.root} is too old for {product.name} (built "
                                    f"{build.get('date') or 'unknown'}, needs a build from {need} or later). Update it "
                                    f"from {spec['page']}. Nothing was written.", minBuild=need, build=build)


def _not_running(product):
    exe = product.target_game["exe"]
    if games.game_running(exe):
        raise InstallError(BUSY, f"{Path(exe).name} is running; close the game first. Nothing was written.")


def _sources(sources, packs, known=()):
    """--source values -> {pack: folder}: "PATH" (only with one pack) or "pack=PATH" (a pack of the product that isn't
    being installed is ignored)."""
    out = {}
    for s in sources or ():
        pack, sep, path = s.partition("=")
        if sep and (pack in packs or pack in known):
            out[pack] = path
        elif len(packs) == 1:
            out[packs[0]] = s
        else:
            raise InstallError(USAGE, f"--source {s!r}: say which pack it is for (--source <pack>=<folder>)")
    return out


def unowned(product, build):
    """Build files no unit installs and the product doesn't ignore (REmix DESIGN #59: a build step writing outside its
    unit, or an old layout)."""
    if build is None or not Path(build).is_dir():
        return []
    roots = tuple(r.rstrip("/") + "/" for u in product.units() for r in u.built_roots())
    return sorted(rel for rel in F.walk(build, build)
                  if not rel.startswith(roots) and not any(F.matches(p, rel) for p in product.build_ignore))


# ------------------------------------------------------------------ installing one unit

def _restore(game, unit, rel):
    """Put back the safety copy of a file a unit replaced (DESIGN #13). True when it did. A never-loose file is never
    put back, and nothing is put back over a file that is there."""
    backup = game.backup_path(unit, rel)
    if not backup.is_file() or game.product.never_loose_why(rel) or (game.root / rel).exists():
        return False
    (game.root / rel).parent.mkdir(parents=True, exist_ok=True)
    os.replace(backup, game.root / rel)
    F.prune_empty_parents(game.root, [f"{game.product.backups}/{unit}/{rel}"], [game.product.backups])
    return True


def _kept(game, old, sources, link, origin):
    """{path: record entry} of an installed unit's files a reinstall leaves as they are (REmix DESIGN #114): the
    installed copy still has the size and mtime its install recorded, it is linked to its build file exactly when this
    install would link it, and its source is the one installed (same size and mtime, or else the same bytes)."""
    if not old or old.get("state") != "installed" or old.get("from") != origin:
        return {}
    kept = {}
    for e in old["files"]:
        rel = e["path"]
        if rel not in sources or e.get("sha256") is None or e.get("mtime") is None or not e.get("source"):
            continue
        src, built = sources[rel]
        dest, src_st = F.file_stat(game.root / rel), F.file_stat(src)
        if not dest or not src_st or F.stat_key(dest) != [e["size"], e["mtime"]]:
            continue
        linking = link and built
        if ((dest.st_ino, dest.st_dev) == (src_st.st_ino, src_st.st_dev) and dest.st_ino != 0) != linking:
            continue        # linked when this install copies, or the other way round
        now_src = F.stat_key(src_st)
        if now_src == e["source"]:
            kept[rel] = e
        elif now_src and now_src[0] == e["size"] and not linking and F.sha256(src) == e["sha256"]:
            kept[rel] = {**e, "source": now_src}
    return kept


def _take_out(game, unit, record, written):
    """A failed or cancelled install: the files it wrote (and kept) out, every safety copy back, its folders, its
    record."""
    for dest in written:
        dest.unlink(missing_ok=True)
    for rel in record.get("restore", []):
        _restore(game, unit, rel)
    game.record_path(unit).unlink(missing_ok=True)       # before its folders, so the records' folder can go too
    F.remove_empty_dirs(game.root, record["dirs"])


def _install_unit(game, unit, plan, origin, log, link, progress, cancel, old, dev):
    """Write one unit's files and its record; on any error (or cancel) take the whole unit back out and re-raise."""
    product = game.product
    sources = plan["sources"]
    planned = sorted(sources)
    kept = _kept(game, old, sources, link, origin)
    restore = sorted(({r for r in (old or {}).get("restore", []) if r in sources} | set(plan["foreign"])))
    if old:     # files the unit no longer has: removed (their safety copies put back), then emptied folders
        gone = [e["path"] for e in old["files"] if e["path"] not in sources]
        for rel in gone:
            (game.root / rel).unlink(missing_ok=True)
            _restore(game, unit.id, rel)
        F.remove_empty_dirs(game.root, old.get("dirs", []))
        F.prune_empty_parents(game.root, gone, product.own_folders)
    parents = {p for rel in planned for p in F.parents(rel)}
    parents |= set(F.parents(f"{product.records}/x"))      # the records' folder, which the record below makes
    parents |= {p for rel in plan["foreign"] for p in F.parents(f"{product.backups}/{unit.id}/{rel}")}
    dirs = sorted({p for p in parents if not (game.root / p).exists()} |
                  {d for d in (old or {}).get("dirs", []) if (game.root / d).is_dir()},
                  key=lambda d: (len(Path(d).parts), d))
    record = {"format": RECORD_FORMAT, "writtenBy": f"nsm-installer {__version__}", "product": product.id,
              "productVersion": product.version, "unit": unit.id, "kind": unit.kind, "title": unit.title,
              "state": "installing", "installedAt": F.now(), "game": str(game.root), "from": origin,
              "dev": bool(dev), "dirs": dirs, "restore": restore,
              "files": [kept.get(rel) or {"path": rel, "size": None, "sha256": None} for rel in planned]}
    if plan.get("source"):
        record["source"] = {"game": unit.source_game, "path": str(plan["source"])}
    F.write_json(game.record_path(unit.id), record)        # first: a run that dies here leaves a record to undo
    done, linked, written, wrote = len(kept), 0, [], 0
    linked += sum(1 for rel in kept if link and sources[rel][1])
    if kept:
        log(f"  {unit.id}: {len(kept)} files unchanged, kept")

    def put(entry):
        """One file copied (or linked) and hashed into its record entry; on a worker thread."""
        dest, (src, built) = game.root / entry["path"], sources[entry["path"]]
        dest.parent.mkdir(parents=True, exist_ok=True)
        entry["source"] = F.stat_key(src)       # before the copy: a source changed during it is copied next time
        if link and built:
            entry["size"], entry["sha256"], was = F.link_hashed(src, dest)
        else:
            (entry["size"], entry["sha256"]), was = F.copy_hashed(src, dest), False
        entry["mtime"] = os.stat(dest).st_mtime_ns
        return was

    try:
        for rel in plan["foreign"]:             # safety copies of what is in the way, before anything is written
            backup = game.backup_path(unit.id, rel)
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(game.root / rel, backup)
        with ThreadPoolExecutor(INSTALL_THREADS) as pool:
            jobs = []
            for entry in record["files"]:
                if entry["path"] not in kept:
                    written.append(game.root / entry["path"])
                    jobs.append((entry, pool.submit(put, entry)))
            try:
                for entry, job in jobs:
                    linked += job.result()
                    wrote += entry["size"]
                    done += 1
                    n = done - len(kept)
                    if n % 100 == 0:
                        log(f"  {unit.id}: {done}/{len(planned)} files")
                    if progress and (n % 25 == 0 or done == len(planned)):
                        progress({"event": "files", "unit": unit.id, "done": done, "total": len(planned)})
                    if cancel is not None and cancel.is_set():
                        raise InstallError(CANCELLED, f"installing {unit.title} was cancelled; its files were taken "
                                                      "back out", unit=unit.id)
            except BaseException:
                pool.shutdown(wait=True, cancel_futures=True)   # nothing still writing when the unit is taken out
                raise
        if progress and not written:
            progress({"event": "files", "unit": unit.id, "done": done, "total": len(planned)})
        digest = hashlib.sha256("".join(f"{e['path']}\t{e['sha256']}\n" for e in record["files"]).encode())
        record.update(buildId=digest.hexdigest()[:16], linked=linked, state="installed")
        F.write_json(game.record_path(unit.id), record)
    except BaseException:
        _take_out(game, unit.id, record, written + [game.root / rel for rel in kept])
        raise
    return record, {"files": len(written), "bytes": wrote, "kept": len(kept)}


# ------------------------------------------------------------------ install

def install(product, units=None, *, game_dir=None, build=None, sources=None, force=False, allow_older=False,
            dry_run=False, link=False, dev=False, log=lambda s: None, progress=None, cancel=None):
    """Install (or reinstall) units: the core's id, pack ids, or "all" (= nothing given: the core and every pack that
    has files). dev: a dev checkout's run (dev-only packs allowed, the index says so); a player's installer passes
    False and gets released packs only. link: a pack's built files hard linked to the build (on disk once, REmix
    DESIGN #76); shipped files are always copied. Every check runs before anything is written; returns a report."""
    build = Path(build) if build else default_build(product)
    game = find_target(product, game_dir)
    _need_reframework(product, game)
    present = game.installed()
    if (have := game.newest_version()) and newer(have, product.version) and not allow_older:
        raise InstallError(NEWER, f"{product.name} {have} is installed, newer than this installer's {product.version}. "
                                  "Use the newer installer, or install this older version on purpose (--allow-older). "
                                  "Nothing was written.", installed=have, version=product.version)
    wanted = list(units or ["all"])
    if "all" in wanted:
        every = [p.id for p in product.units()[1:] if (dev or p.released) and p.has_files(build)]
        wanted = [product.core.id] + every + [u for u in wanted if u not in ("all", product.core.id, *every)]
    for uid in wanted:
        u = product.unit(uid)
        if u is None:
            raise InstallError(USAGE, f"{uid!r} is not a unit of {product.name} (units: "
                                      f"{', '.join(x.id for x in product.units())})")
        if not u.is_core and not u.released and not dev:
            raise InstallError(USAGE, f"the {u.title} pack ({uid}) is still in development and not part of this "
                                      "release. Nothing was written.")
    todo = sorted({product.unit(u) for u in wanted}, key=lambda u: u.sort_key())
    packs = [u for u in todo if not u.is_core]
    given = _sources(sources, [p.id for p in packs], product.packs)
    found = {}
    for pack in packs:
        if pack.source_game is None:
            continue
        r = games.find(product, pack.source_game, given.get(pack.id))
        if not r["found"]:
            gtitle = product.game_title(pack.source_game)
            raise InstallError(MISSING, f"{gtitle} isn't installed on this PC (looked in: {'; '.join(r['tried'])}). "
                                        f"The {pack.title} pack is made from your own copy of it: install it, or "
                                        f"locate it (--source). Nothing was written.", pack=pack.id, tried=r["tried"])
        found[pack.id] = r["path"]
    if packs and product.core not in todo and product.core.id not in present:
        raise InstallError(MISSING, f"{product.core.title} is not installed; install it with the pack (install "
                                    f"{product.core.id} {' '.join(p.id for p in packs)}, or install all). Nothing was "
                                    "written.")
    if any(u.built_roots() for u in todo) and (stray := unowned(product, build)):
        raise InstallError(CONFLICT, f"{len(stray)} files in {build} belong to no unit (e.g. {stray[0]}): a build step "
                                     "wrote outside its unit's folders, or the build is an old layout. Rebuild into a "
                                     "fresh folder. Nothing was written.", files=stray)
    # what each unit writes, and what is in the way
    plan, conflicts = {}, {}
    claimed = {f["path"]: u for u, m in present.items() if u not in wanted for f in m["files"]}
    for unit in todo:
        srcs = unit.sources(build)
        if not srcs:
            raise InstallError(MISSING, f"{unit.title} ({unit.id}): nothing to install (not built in {build}). "
                                        "Nothing was written.", unit=unit.id)
        if loose := [(rel, why) for rel in srcs if (why := product.never_loose_why(rel))]:
            raise InstallError(FAILED, f"{unit.title} would install {loose[0][0]}, which must never be a loose file "
                                       f"({loose[0][1]}). Nothing was written.", files=[r for r, _ in loose])
        old = present.get(unit.id)
        mine = {f["path"] for f in old["files"]} if old else set()
        changed = game.verify(old)["changed"] if old else []
        theirs = [rel for rel in srcs if rel in claimed]
        foreign = [rel for rel in srcs if rel not in mine and rel not in claimed and (game.root / rel).exists()]
        if theirs:
            conflicts[unit.id] = {"ownedByOther": theirs}
        elif (changed or foreign) and not force:
            conflicts[unit.id] = {k: v for k, v in (("changed", changed), ("notOurs", foreign)) if v}
        plan[unit.id] = {"unit": unit, "sources": srcs, "reinstall": old is not None, "changed": changed,
                         "foreign": foreign, "source": found.get(unit.id)}
    if conflicts:
        lines = [f"{u}: {', '.join(f'{len(v)} {k}' for k, v in c.items())} (e.g. {next(iter(c.values()))[0]})"
                 for u, c in conflicts.items()]
        raise InstallError(CONFLICT, "files in the way, nothing was written:\n  " + "\n  ".join(lines) +
                           "\n'changed' = edited since install, 'notOurs' = not written by this installer; --force "
                           "overwrites them (a file not ours is kept as a safety copy and put back on uninstall).",
                           conflicts=conflicts)
    _space(game, plan, present, link, build)
    report = {"game": str(game.root), "build": str(build), "dryRun": dry_run, "version": product.version,
              "units": [{"unit": uid, "title": p["unit"].title, "files": len(p["sources"]), "reinstall": p["reinstall"],
                         "overwrites": len(p["changed"]) + len(p["foreign"]), "safetyCopies": len(p["foreign"]),
                         **({"source": str(p["source"])} if p["source"] else {})} for uid, p in plan.items()]}
    if dry_run:
        return report
    _not_running(product)
    if progress:
        progress({"event": "plan", "parts": [{"n": i + 1, "kind": "install", "unit": uid, "title": p["unit"].title,
                                              "files": len(p["sources"])} for i, (uid, p) in enumerate(plan.items())]})
    origin_of = lambda unit: {"product": str(product.root),         # noqa: E731
                              "build": str(build) if unit.built_roots() else None}
    with Lock(game.root, product):
        try:
            for n, (uid, p) in enumerate(plan.items(), 1):
                log(f"{uid}: {'reinstalling' if p['reinstall'] else 'installing'} {len(p['sources'])} files")
                if progress:
                    progress({"event": "part", "n": n, "of": len(plan), "unit": uid, "state": "start"})
                m, w = _install_unit(game, p["unit"], p, origin_of(p["unit"]), log, link, progress, cancel,
                                     present.get(uid), dev)
                if progress:
                    progress({"event": "part", "n": n, "of": len(plan), "unit": uid, "state": "done"})
                next(r for r in report["units"] if r["unit"] == uid).update(
                    buildId=m["buildId"], linked=m["linked"], written=w["files"], bytesWritten=w["bytes"],
                    unchanged=w["kept"])
        finally:        # the index lists what is installed, also when a unit failed half way
            if game.record(product.core.id) and product.index:
                report["index"] = game.write_index(dev)
    return report


def _space(game, plan, present, link, build):
    """Refuse (NO_SPACE) before anything is written when the game's drive hasn't room for the files a first install
    copies (linked built files on the build's drive take no room). The space a build takes comes with issue #2."""
    need = 0
    for uid, p in plan.items():
        if uid in present:
            continue
        for rel, (src, built) in p["sources"].items():
            if not (link and built and drive(build) == drive(game.root)):
                st = F.file_stat(src)
                need += st.st_size if st else 0
    if not need:
        return
    free = free_bytes(game.root)
    if free < need + SPARE:
        gb = lambda b: f"{b / (1 << 30):.1f} GB"     # noqa: E731
        raise InstallError(NO_SPACE, f"not enough free space on {drive(game.root) or game.root}: copying the mod into "
                                     f"the game needs about {gb(need + SPARE)} there (with {gb(SPARE)} to spare) and "
                                     f"{gb(free)} is free. Free some space. Nothing was written.",
                           needBytes=need + SPARE, freeBytes=free)


# ------------------------------------------------------------------ uninstall

def _uninstall_unit(game, unit, record, keep, others):
    """Remove a unit's files (all but `keep`), put back its safety copies, remove its emptied folders and its record.
    others: {unit: record} of the units still installed after this one; folders this unit's install made that still
    hold something are handed to them, so whichever goes last removes them (REmix #1924)."""
    product = game.product
    removed = []
    for f in record["files"]:
        path = game.root / f["path"]
        if f["path"] in keep or not path.is_file():
            continue
        path.unlink()
        removed.append(f["path"])
    restored = [rel for rel in record.get("restore", []) if _restore(game, unit, rel)]
    left_copies = [rel for rel in record.get("restore", []) if game.backup_path(unit, rel).is_file()]
    dirs = F.remove_empty_dirs(game.root, record.get("dirs", []))
    dirs += F.prune_empty_parents(game.root, removed, product.own_folders)
    left = [d for d in record.get("dirs", []) if (game.root / d).is_dir()]
    for other, m in (others or {}).items():
        new = sorted(set(m.get("dirs", [])) | set(left), key=lambda d: (len(Path(d).parts), d))
        if left and new != m.get("dirs", []):
            m["dirs"] = new
            F.write_json(game.record_path(other), m)
    game.record_path(unit).unlink()
    out = {"removed": len(removed), "dirs": len(dirs), "kept": sorted(keep), "restored": restored}
    if left_copies:
        out["safetyCopiesLeft"] = [str(game.backup_path(unit, rel)) for rel in left_copies]
    return out


def uninstall(product, units, *, game_dir=None, force=False, keep_changed=False, purge=False, dry_run=False, dev=False,
              log=lambda s: None):
    """Uninstall units (the core's id or "all" = the whole mod, every pack first; or pack ids). Needs no source game and
    no REFramework. A unit not installed, or a changed file (unless force / keep_changed), refuses: nothing removed."""
    game = find_target(product, game_dir)
    present = game.installed()
    core = product.core.id
    wanted = set(units or ())
    if not wanted:
        raise InstallError(USAGE, f"say what to uninstall: a pack id, {core}, or all")
    if "all" in wanted:
        if not present:
            raise InstallError(NOT_INSTALLED, f"{product.name} is not installed in {game.root}; nothing to remove.")
        wanted = (wanted - {"all"}) | set(present)
    for uid in sorted(wanted):
        if uid not in present:
            u = product.unit(uid)
            what = product.name if uid == core else f"the {u.title if u else uid} pack ({uid})"
            raise InstallError(NOT_INSTALLED, f"{what} is not installed in {game.root}; nothing to remove.",
                               installed=list(present))
    if core in wanted:
        wanted |= set(present)          # the core goes last, every pack before it
    if purge and set(present) - wanted:
        raise InstallError(USAGE, f"--purge removes player data with the whole mod: uninstall {core} (or all)")
    order = [u for u in present if u in wanted]
    order = [u for u in order if u != core] + ([core] if core in order else [])
    checks = {u: game.verify(present[u]) for u in order}
    changed = {u: c["changed"] for u, c in checks.items() if c["changed"]}
    if changed and not (force or keep_changed):
        lines = [f"{u}: {len(c)} changed (e.g. {c[0]})" for u, c in changed.items()]
        raise InstallError(CONFLICT, "files changed since they were installed, nothing was removed:\n  " +
                           "\n  ".join(lines) + "\n--keep-changed removes the rest and leaves those; --force deletes "
                                               "them too.", changed=changed)
    report = {"game": str(game.root), "dryRun": dry_run,
              "units": [{"unit": u, "files": len(present[u]["files"]), "missing": len(checks[u]["missing"]),
                         "changed": checks[u]["changed"]} for u in order]}
    if dry_run:
        return report
    _not_running(product)
    with Lock(game.root, product):
        done, made = set(), set()
        for uid in order:
            keep = set(changed.get(uid, [])) if keep_changed and not force else set()
            log(f"{uid}: removing {len(present[uid]['files'])} files" + (f", keeping {len(keep)} changed" if keep else ""))
            done.add(uid)
            r = _uninstall_unit(game, uid, present[uid], keep, {u: m for u, m in present.items() if u not in done})
            made |= {d for d in present[uid].get("dirs", []) if (game.root / d).is_dir()}
            next(x for x in report["units"] if x["unit"] == uid).update(r)
        if game.record(core):
            report["index"] = game.write_index(dev)
        else:
            if product.index:
                (game.root / product.index).unlink(missing_ok=True)
                F.prune_empty_parents(game.root, [product.index], product.own_folders)
            if purge:
                report["purged"] = _purge(game, product.player_data)
            # ours only (the records' folders, the player data's), never REFramework's own reframework/ folders
            F.remove_empty_dirs(game.root, [product.backups, product.records, RECORDS, *product.player_data])
            F.remove_empty_dirs(game.root, made)      # then folders our installs made that only held those
    return report


def _purge(game, folders):
    """Delete the player-data folders whole: only once no unit is installed."""
    gone = []
    for rel in folders:
        d = game.root / rel
        for f in sorted(d.rglob("*"), key=lambda p: -len(p.parts)) if d.is_dir() else ():
            if f.is_file():
                f.unlink()
                gone.append(f.relative_to(game.root).as_posix())
            elif f.is_dir() and not any(f.iterdir()):
                f.rmdir()
    return gone


# ------------------------------------------------------------------ status and locate

def status(product, *, game_dir=None, build=None, sources=None, quick=False, dev=False):
    """Everything a front end shows: the target game (found or not: never raises for that, issue #3), REFramework, and
    per unit installed or not (complete, files missing or changed), its source game found or not, built or not."""
    build = Path(build) if build else default_build(product)
    tg = product.target_game
    result = games.find(product, product.target, game_dir)
    art = games.steam_art(tg)
    out = {"product": {"id": product.id, "name": product.name, "version": product.version},
           "game": {"id": product.target, "title": tg["name"], "exe": tg["exe"], "found": result["found"],
                    "path": str(result["path"]) if result["found"] else None, "via": result["via"],
                    "tried": result["tried"], "art": str(art) if art else None, "storeUrl": tg.get("storeUrl"),
                    "running": games.game_running(tg["exe"]) if result["found"] else False},
           "build": {"path": str(build), "exists": build.is_dir()},
           "core": {"id": product.core.id, "alone": product.core.d.get("alone", True)},
           "units": [], "problems": []}
    game = Game(result["path"], product) if result["found"] else None
    given_all = _sources(sources, [p.id for p in product.units()[1:]], product.packs) if sources else {}
    out["games"] = _games_status(product, {product.target: result}, given_all)
    if game is None:
        out["problems"].append(not_found_message(product, result).replace(" Nothing was written.", ""))
    if product.reframework:
        spec = product.reframework
        out["reframework"] = {"page": spec["page"], "asset": spec["asset"], "minBuild": spec.get("minBuild"),
                              "installed": False, "missing": spec["required"], "build": None, "tooOld": False}
        if game:
            out["reframework"].update(installed=not game.reframework_missing(), missing=game.reframework_missing(),
                                      build=game.reframework_build(), tooOld=bool(game.reframework_too_old()))
    present = game.installed() if game else {}
    pack_ids = [p.id for p in product.units()[1:]]
    given = _sources(sources, pack_ids, product.packs) if sources else {}
    for unit in product.units():
        m = present.get(unit.id)
        if not unit.is_core and not unit.released and not dev and m is None:
            continue                        # a dev-only pack isn't offered to players
        u = {"unit": unit.id, "kind": unit.kind, "title": unit.title, "installed": m is not None,
             "released": unit.released}
        if not unit.is_core:
            u["built"] = unit.has_files(build)
            u["contents"] = unit.contents
            if unit.source_game:
                r = games.find(product, unit.source_game, given.get(unit.id))
                sg = product.games[unit.source_game]
                a = games.steam_art(sg)
                u["sourceGame"] = {"id": unit.source_game, "title": sg["name"], "found": r["found"],
                                   "path": str(r["path"]) if r["found"] else None, "tried": r["tried"],
                                   "art": str(a) if a else None, "storeUrl": sg.get("storeUrl")}
        out["units"].append(_unit_status(game, u, m, quick, out["problems"]))
    for uid, m in present.items():          # installed by an installer that knows a unit this one doesn't
        if product.unit(uid) is None:
            u = {"unit": uid, "kind": m.get("kind", "pack"), "title": m.get("title") or uid, "installed": True,
                 "unknown": True}
            out["units"].append(_unit_status(game, u, m, quick, out["problems"]))
    if game:
        _game_problems(product, game, present, out)
    return out


def _games_status(product, known, given):
    """Every game of the product, found or not (DESIGN #14): the window shows Locate... for each with "locate": true,
    the target game and any pack's source game alike (an unusual folder, another store)."""
    out = {}
    for gid, g in product.games.items():
        pack = next((p.id for p in product.packs.values() if p.source_game == gid and p.id in given), None)
        r = known.get(gid) or games.find(product, gid, given.get(pack) if pack else None)
        art = games.steam_art(g)
        out[gid] = {"title": g["name"], "role": "target" if gid == product.target else "source",
                    "found": r["found"], "path": str(r["path"]) if r["found"] else None, "via": r["via"],
                    "tried": r["tried"], "art": str(art) if art else None, "storeUrl": g.get("storeUrl"),
                    "locate": not r["found"]}
    return out


def _unit_status(game, u, m, quick, problems):
    if m:
        check = game.verify(m, quick)
        u.update({"complete": m.get("state") == "installed", "version": m.get("productVersion"),
                  "buildId": m.get("buildId"), "installedAt": m.get("installedAt"), "files": len(m["files"]),
                  "missing": check["missing"], "changed": check["changed"], "safetyCopies": m.get("restore", [])})
        if not u["complete"]:
            problems.append(f"{u['unit']}: an install did not finish; install it again or uninstall it")
        if check["missing"] or check["changed"]:
            problems.append(f"{u['unit']}: {len(check['missing'])} files missing, {len(check['changed'])} changed "
                            "since install")
    return u


def _game_problems(product, game, present, out):
    installed = game.newest_version()
    out["installedVersion"] = installed
    out["newerInstalled"] = bool(installed and newer(installed, product.version))
    if out["newerInstalled"]:
        out["problems"].append(f"{product.name} {installed} is installed, newer than this installer's "
                               f"{product.version}")
    claimed = game.claimed()
    out["foreignShared"] = [{"path": rel, "what": s.get("what")} for s in product.shared for rel in game.found(s["pattern"])
                            if rel not in claimed]
    for f in out["foreignShared"]:
        out["problems"].append(f"{f['path']} ({f['what'] or 'a shared file'}) is another mod's copy: only "
                               f"{product.name} should write it")
    out["neverLoose"] = [{"path": rel, "why": n["why"]} for n in product.never_loose for rel in game.found(n["pattern"])]
    for f in out["neverLoose"]:
        out["problems"].append(f"{f['path']} should not be in the game as a loose file: {f['why']}")
    if present.get(product.core.id) and product.index:
        index = game.read_index()
        want = [u for u in present if u != product.core.id]
        in_step = index is not None and index.get("packs") == want
        out["index"] = {"path": product.index, "packs": index.get("packs") if index else None, "inStep": in_step}
        if not in_step:
            out["problems"].append(f"{product.index} doesn't list the installed packs; install any unit again to "
                                   "rewrite it")
    rf = out.get("reframework")
    if present and rf and not rf["installed"]:
        out["problems"].append(f"REFramework is missing: {product.name} is installed but will not run")
    elif present and rf and rf["tooOld"]:
        out["problems"].append(f"REFramework is older than {product.name} needs (a build from {rf['minBuild']} or "
                               "later): update it")
    versions = {m.get("productVersion") for m in present.values()}
    if len(versions) > 1:
        out["problems"].append(f"units from different versions are installed ({', '.join(sorted(map(str, versions)))})")


def locate(product, gid, folder=None, forget=False):
    """Remember the player's pick of a game's folder (the window's Locate...), once its exe is there; forget=True drops
    it. Returns the game's find() result afterwards."""
    if gid not in product.games:
        raise InstallError(USAGE, f"{gid!r} is not a game of {product.name} ({', '.join(product.games)})")
    game = product.games[gid]
    if forget:
        games.remember(product, gid, None)
    else:
        if not folder or not (Path(folder) / game["exe"]).is_file():
            raise InstallError(MISSING, f"{folder} isn't {game['name']}'s folder (no {game['exe']} in it). Nothing "
                                        "was remembered.", folder=str(folder))
        games.remember(product, gid, Path(os.path.abspath(folder)))
    r = games.find(product, gid)
    return {"game": gid, "found": r["found"], "path": str(r["path"]) if r["found"] else None, "via": r["via"]}
