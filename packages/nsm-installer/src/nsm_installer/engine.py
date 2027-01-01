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
import contextlib
import hashlib
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nsm_installer import __version__, building, games, picks, steps
from nsm_installer import files as F
from nsm_installer.meter import Meter
from nsm_installer.errors import (BUSY, CANCELLED, CONFLICT, FAILED, LEAVES, MISSING, NEWER, NO_SPACE, NOT_INSTALLED,
                                  USAGE, InstallError)
from nsm_installer.game import RECORD_FORMAT, Game, Lock
from nsm_installer import product as products
from nsm_installer.product import RECORDS, newer

INSTALL_THREADS = min(8, os.cpu_count() or 1)   # files copied and hashed at once (REmix #995)
SPARE = 2 << 30                                 # free space an install leaves on a drive on top of what it needs


def free_bytes(path):
    """Free bytes on the drive of path (its nearest folder that exists)."""
    p = Path(os.path.abspath(path))
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free


drive = F.drive


def default_build(product, game_root=None):
    """The build folder when none is given (steps.default_build, REmix DESIGN #126): %LOCALAPPDATA%/<dataFolder>/build,
    or on the target game's drive when it is on another."""
    return steps.default_build(product, game_root)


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


def dlc_message(product, game, dlc):
    """A missing required DLC in plain words: what, and how to get it (issue #54)."""
    gname = product.target_game["name"]
    what = f"{dlc['name']} ({'a free ' if dlc['free'] else 'a '}DLC for {gname})"
    if dlc["disabled"] and not dlc["missing"]:
        how = (f"it is turned off in Steam: in your Steam library, right-click {gname}, Properties..., DLC, and tick "
               f"{dlc['name']}")
    else:
        where = " or ".join(f"{s['name']} ({s['url']})" for s in dlc["stores"])
        how = ("it isn't installed" + (f": get it from {where}, then install it with the game" if where else "")
               + (f" (in Steam: {gname}'s Properties..., DLC, ticked)" if dlc["steamAppId"] else ""))
    return f"{product.name} needs {what}, and {how}."


def _need_dlc(product, game):
    if gone := [d for d in game.dlc() if not d["ok"]]:
        raise InstallError(MISSING, " ".join(dlc_message(product, game, d) for d in gone) + " Nothing was written.",
                           dlc=gone)


def _need_own_files(game, units, present):
    """Another mod's copy of a file the mod can't run without (an ifAbsent item's `needed`, #70): refused before
    anything is built, --force or not (it is never replaced); the other mod stays as it is."""
    bad = [b for u in units if any(s.get("needed") for s in u.specs)
           for b in game.cant_run_beside(u, game.other_copies(u, present.get(u.id)))]
    if bad:
        raise InstallError(CONFLICT, " ".join(b["message"] for b in bad) + " Nothing was written.",
                           cantRunBeside=[f for b in bad for f in b["files"]])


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


def unowned(product, build, before=False):
    """Build files no unit installs and the product doesn't ignore (REmix DESIGN #59: a build step writing outside its
    unit, or an old layout). The files of a pack this release leaves out, known by its last build's stamp, aren't among
    them: they stay, installed by nobody, for a release that has the pack again. before: asked before the build, which
    takes away or replaces what a listed unit's own stamp names, so those files aren't either."""
    if build is None or not Path(build).is_dir():
        return []
    units = product.units()
    stray = [rel for rel in F.walk(build, build)
             if not any(u.owns_built(rel) for u in units) and not any(F.matches(p, rel) for p in product.build_ignore)]
    if not stray:
        return []
    listed = {u.id for u in units}
    known = set().union(*(files for uid, files in steps.stamped_files(build).items() if before or uid not in listed))
    return sorted(set(stray) - known)


def _no_strays(product, build, before=False):
    if stray := unowned(product, build, before):
        raise InstallError(CONFLICT, f"{len(stray)} files in {build} belong to no unit (e.g. {stray[0]}): a build step "
                                     "wrote outside its unit's folders, or the build is an old layout. Rebuild into a "
                                     "fresh folder. Nothing was written.", files=stray)


# ------------------------------------------------------------------ installing one unit

def _restore(game, unit, rel):
    """Put back the safety copy of a file a unit replaced (DESIGN #13). True when it did. A never-loose file is never
    put back, and nothing is put back over a file that is there."""
    backup, dest = F.long(game.backup_path(unit, rel)), game.at(rel)
    if not backup.is_file() or game.product.never_loose_why(rel) or dest.exists():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(backup, dest)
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


def _install_unit(game, unit, plan, origin, log, link, meter, cancel, old, dev):
    """Write one unit's files and its record; on any error (or cancel) take the whole unit back out and re-raise."""
    product = game.product
    sources = plan["sources"]
    planned = sorted(sources)
    kept = _kept(game, old, sources, link, origin)
    restore = sorted(({r for r in (old or {}).get("restore", []) if r in sources} | set(plan["foreign"])))
    if old:     # files the unit no longer has: removed (their safety copies put back), then emptied folders
        gone = [e["path"] for e in old["files"] if e["path"] not in sources and e["path"] not in plan.get("leftAlone", [])]
        for rel in gone:
            game.at(rel).unlink(missing_ok=True)
            _restore(game, unit.id, rel)
        F.remove_empty_dirs(game.root, old.get("dirs", []))
        F.prune_empty_parents(game.root, gone, product.own_folders)
    parents = {p for rel in planned for p in F.parents(rel)}
    parents |= set(F.parents(f"{product.records}/x"))      # the records' folder, which the record below makes
    parents |= {p for rel in plan["foreign"] for p in F.parents(f"{product.backups}/{unit.id}/{rel}")}
    dirs = sorted({p for p in parents if not game.at(p).exists()} |
                  {d for d in (old or {}).get("dirs", []) if game.at(d).is_dir()},
                  key=lambda d: (len(Path(d).parts), d))
    record = {"format": RECORD_FORMAT, "writtenBy": f"nsm-installer {__version__}", "product": product.id,
              "productVersion": product.version, "unit": unit.id, "kind": unit.kind, "title": unit.title,
              "state": "installing", "installedAt": F.now(), "game": str(game.root), "from": origin,
              "dev": bool(dev), "dirs": dirs, "restore": restore,
              "files": [kept.get(rel) or {"path": rel, "size": None, "sha256": None} for rel in planned]}
    if plan.get("source"):
        record["source"] = {"game": unit.source_game, "path": str(plan["source"])}
    if unit.parts:
        record["parts"] = unit.chosen       # the parts picked (#50), remembered for the next install; null: every one
        if getattr(unit, "waiting", None):
            record["waiting"] = unit.waiting    # left out of a group's install for their needs (#57): back once met
    F.write_json(game.record_path(unit.id), record)        # first: a run that dies here leaves a record to undo
    done, linked, written, wrote = len(kept), 0, [], 0
    linked += sum(1 for rel in kept if link and sources[rel][1])
    if kept:
        log(f"  {unit.id}: {len(kept)} files unchanged, kept")

    def put(entry):
        """One file copied (or linked) and hashed into its record entry; on a worker thread."""
        dest, (src, built) = game.at(entry["path"]), sources[entry["path"]]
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
            backup = F.long(game.backup_path(unit.id, rel))
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(game.at(rel), backup)
        with ThreadPoolExecutor(INSTALL_THREADS) as pool:
            jobs = []
            for entry in record["files"]:
                if entry["path"] not in kept:
                    written.append(game.at(entry["path"]))
                    jobs.append((entry, pool.submit(put, entry)))
            try:
                for entry, job in jobs:
                    linked += job.result()
                    wrote += entry["size"]
                    done += 1
                    n = done - len(kept)
                    if n % 100 == 0:
                        log(f"  {unit.id}: {done}/{len(planned)} files")
                    if meter and (n % 25 == 0 or done == len(planned)):
                        meter.files(unit.id, done, len(planned))
                    if cancel is not None and cancel.is_set():
                        raise InstallError(CANCELLED, f"installing {unit.title} was cancelled; its files were taken "
                                                      "back out", unit=unit.id)
            except BaseException:
                pool.shutdown(wait=True, cancel_futures=True)   # nothing still writing when the unit is taken out
                raise
        if meter and not written:
            meter.files(unit.id, done, len(planned))
        digest = hashlib.sha256("".join(f"{e['path']}\t{e['sha256']}\n" for e in record["files"]).encode())
        record.update(buildId=digest.hexdigest()[:16], linked=linked, state="installed")
        F.write_json(game.record_path(unit.id), record)
    except BaseException:
        _take_out(game, unit.id, record, written + [game.at(rel) for rel in kept])
        raise
    return record, {"files": len(written), "bytes": wrote, "kept": len(kept)}


# ------------------------------------------------------------------ install

def install(product, units=None, *, game_dir=None, build=None, sources=None, force=False, allow_older=False,
            dry_run=False, link=False, dev=False, build_units=True, accept_removals=False, parts=None,
            log=lambda s: None, progress=None, cancel=None):
    """Install (or reinstall) units: the core's id, pack ids, or "all" (= nothing given: the core and every pack that
    has files or build steps). dev: a dev checkout's run (dev-only packs allowed, the index says so); a player's
    installer passes False and gets released packs only. link: a pack's built files hard linked to the build (on disk
    once, REmix DESIGN #76); shipped files are always copied. A unit with build steps that isn't built, or is stale, is
    built first (steps.py, DESIGN #15: only its stale steps) unless build_units=False; a unit whose last build didn't
    finish is never installed. progress: a listener for the meter's events (meter.py). Every check runs before
    anything is written to the game (a build writes only the build folder); returns a report.
    An installed pack this install leaves as it is and that is older than this release works with (its worksWithFrom,
    DESIGN #21) refuses the install (LEAVES, the packs listed) unless accept_removals: then it is uninstalled once the
    build has succeeded, before anything is installed. A pack is never installed over an older core: the core comes
    along. parts: {pack: [part ids] or None for every part}, the parts picked (#50); a pack not named keeps the pick
    its install record remembers. A pick that isn't playable is refused (UNPLAYABLE) before anything is built."""
    game = find_target(product, game_dir)
    build = Path(build) if build else default_build(product, game.root)
    _need_reframework(product, game)
    _need_dlc(product, game)
    present = game.installed()
    if (have := game.newest_version()) and newer(have, product.version) and not allow_older:
        raise InstallError(NEWER, f"{product.name} {have} is installed, newer than this installer's {product.version}. "
                                  "Use the newer installer, or install this older version on purpose (--allow-older). "
                                  "Nothing was written.", installed=have, version=product.version)
    wanted = list(units or ["all"])
    loose = set()           # packs a group (or "all") brought in: installed piecewise (#57)
    if "all" in wanted:
        every = [p.id for p in product.units()[1:] if (dev or p.released) and (p.steps or p.has_files(build))]
        loose |= {i for i in every if product.unit(i).group and i not in wanted}
        wanted = [product.core.id] + every + [u for u in wanted if u not in ("all", product.core.id, *every)]
    named_groups = [g for g in wanted if g in product.groups]
    for gid in named_groups:
        members = [u.id for u in product.members(gid) if dev or u.released]
        if not members:
            raise InstallError(USAGE, f"{product.groups[gid]['title']} ({gid}) has no pack in this release. Nothing "
                                      "was written.")
        loose |= {i for i in members if i not in wanted}
        wanted = [u for u in wanted if u != gid] + [i for i in members if i not in wanted]
    for uid in wanted:
        u = product.unit(uid)
        if u is None:
            raise InstallError(USAGE, f"{uid!r} is not a unit of {product.name} (units: "
                                      f"{', '.join(x.id for x in product.units())})")
        if not u.is_core and not u.released and not dev:
            raise InstallError(USAGE, f"the {u.title} pack ({uid}) is still in development and not part of this "
                                      "release. Nothing was written.")
    core_rec = present.get(product.core.id)
    if (core_rec and product.core.id not in wanted and any(not product.unit(u).is_core for u in wanted)
            and core_rec.get("productVersion") != product.version):
        wanted.append(product.core.id)          # a pack never goes in over an older (or other) core
        log(f"{product.core.id}: installed {core_rec.get('productVersion')}, updated with the packs")
    if product.core.id in wanted or core_rec:     # the packs that go with the core (withCore, #50)
        for p in product.units()[1:]:
            if p.with_core and (dev or p.released) and p.id not in wanted and (product.core.id in wanted
                                                                              or p.id not in present):
                wanted.append(p.id)
    todo = sorted({product.unit(u) for u in wanted}, key=lambda u: u.sort_key())
    todo = picks.choose(product, todo, present, parts)
    given = _sources(sources, [u.id for u in todo if not u.is_core], product.packs)
    skipped = []
    if loose:
        todo, skipped = picks.piecewise(product, todo, loose, present,
                                        lambda u: games.find(product, u.source_game, given.get(u.id))["found"])
        for s in skipped:
            log(f"{s['unit']}: {s['title']} left out ({s['why']}: {' or '.join(s['needs']) or 'none of its parts can be played'})")
        if named_groups and not any(u.group in named_groups for u in todo):
            said = "; ".join(f"{s['title']} needs {' or '.join(s['needs'])}" if s["needs"] else
                             f"{s['title']}: none of its parts can be played" for s in skipped)
            raise InstallError(MISSING, f"nothing of {', '.join(product.groups[g]['title'] for g in named_groups)} can "
                                        f"be installed here: {said}. Nothing was written.", skipped=skipped)
    _need_own_files(game, [product.core] + [u for u in todo if not u.is_core], present)
    packs = [u for u in todo if not u.is_core]
    found = {}
    for pack in packs:
        if pack.source_game is None:
            continue
        r = games.find(product, pack.source_game, given.get(pack.id))
        if not r["found"]:
            gtitle = product.game_title(pack.source_game)
            had = present.get(pack.id)
            repick = had is not None and picks.remembered(pack, had) != pack.chosen
            raise InstallError(MISSING, f"{gtitle} isn't installed on this PC (looked in: {'; '.join(r['tried'])}). "
                                        + (f"Changing which parts of {pack.title} are installed builds them from your "
                                           f"own copy of {gtitle}: install it, or locate it (--source). Uninstalling "
                                           "the whole pack doesn't need it. Nothing was written." if repick else
                                           f"The {pack.title} pack is made from your own copy of it: install it, or "
                                           f"locate it (--source). Nothing was written."), pack=pack.id,
                               tried=r["tried"], repick=repick)
        found[pack.id] = r["path"]
    picks.check(product, todo, present)
    if packs and product.core not in todo and product.core.id not in present:
        raise InstallError(MISSING, f"{product.core.title} is not installed; install it with the pack (install "
                                    f"{product.core.id} {' '.join(p.id for p in packs)}, or install all). Nothing was "
                                    "written.")
    removals = left_behind(product, game, present, [u.id for u in todo], given, dev)
    if removals and not accept_removals and not dry_run:
        names = "; ".join(f"{r['title']} {r['version'] or '?'} ({REASONS[r['reason']]})" for r in removals)
        raise InstallError(LEAVES, f"{len(removals)} installed pack(s) are older than this version of {product.name} "
                                   f"works with and are not being updated: {names}. Continuing uninstalls them once "
                                   "the build has finished (saves and settings stay): install them too, or run again "
                                   "with --accept-removals. Nothing was written.", removals=removals)
    builds, ctxs = _builds(product, game, build, todo, found, build_units, log)
    _build_space(product, game, build, builds, present, link)
    if dry_run and builds:
        return {"game": str(game.root), "build": str(build), "dryRun": True, "version": product.version,
                "builds": {u: st["why"] for u, st in builds.items()}, "removals": removals, "skipped": skipped,
                "units": [{"unit": u.id, "title": u.title, "files": None, "reinstall": u.id in present, "overwrites": 0,
                           **({"parts": u.chosen} if u.parts else {}),
                           **({"source": str(found[u.id])} if u.id in found else {})} for u in todo]}
    meter = Meter(progress) if progress else None
    if meter:
        meter.plan([steps.meter_part(ctxs[u], st) for u, st in builds.items()] +
                   [{"kind": "install", "unit": u.id, "title": u.title, "files": None} for u in todo])
    uses = not dry_run and (builds or any(u.built_roots() for u in todo))
    try:
        with steps.build_lock(product, build, make=bool(builds)) if uses else contextlib.nullcontext():
            report = _build_and_install(product, game, build, todo, builds, ctxs, present, found, force, dry_run,
                                        link, dev, log, meter, cancel, removals)
            report["skipped"] = skipped
    except InstallError as e:
        if meter:
            meter.finish(ok=False, cancelled=e.code == CANCELLED)
        raise
    except BaseException:
        if meter:
            meter.finish(ok=False)
        raise
    if meter:
        meter.finish(ok=True)
    return report


def _builds(product, game, build, todo, found, build_units, log):
    """({unit: its steps.state()} of the units to build first: not built or stale; {unit: its steps.Context}).
    build_units=False builds nothing, but still refuses a unit whose last build didn't finish (REmix #192)."""
    builds, ctxs = {}, {}
    for unit in todo:
        if not unit.steps:
            continue
        ctxs[unit.id] = ctx = steps.Context(product, unit, build, game.root, found.get(unit.id))
        st = steps.state(ctx) if build_units else None
        if st is None or st["current"] is not False:
            if half := steps.unfinished(build, unit.id):
                raise InstallError(FAILED, f"{unit.title}'s last build stopped at step {half[0]} and never finished, "
                                           "so it is incomplete: build it again. Nothing was written.", unit=unit.id,
                                   unfinished=half)
            continue
        builds[unit.id] = st
        log(f"{unit.id}: {st['why']}; building it first")
    return builds, ctxs


def _build_and_install(product, game, build, todo, builds, ctxs, present, found, force, dry_run, link, dev, log,
                       meter, cancel, removals=()):
    """Build the units that need it (the game untouched), then the install's own checks and writes: first the packs
    left behind are uninstalled (removals, accepted by the player), then the units are installed."""
    if builds:
        steps.writable(build)
    for uid in builds:
        log(f"{uid}: building {product.unit(uid).title} from your games")
    if builds:
        _no_strays(product, build, before=True)
        building.build_units([ctxs[uid] for uid in builds], log, meter=meter, cancel=cancel)
    if not dry_run:
        todo = todo + _followers(product, game, build, todo, present, found, log, cancel)
    present = game.installed() if builds else present
    wanted = [u.id for u in todo]
    if any(u.built_roots() for u in todo):
        _no_strays(product, build)
    # what each unit writes, and what is in the way
    plan, conflicts = {}, {}
    going = {r["unit"] for r in removals}
    claimed = {f["path"]: u for u, m in present.items() if u not in wanted and u not in going for f in m["files"]}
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
        check = game.verify(old) if old else {"changed": [], "handedOver": []}
        changed = check["changed"]
        # ifAbsent files (#28): another copy there (anyone's, or one of ours another mod has changed since) stays
        left = sorted(rel for rel in srcs if unit.if_absent(rel) and (rel in check["handedOver"] or (
            rel not in mine and (rel in claimed or (game.at(rel).exists() and not game.own_copy(unit, rel))))))
        if left:
            srcs = {rel: s for rel, s in srcs.items() if rel not in left}
            log(f"{unit.id}: {len(left)} files already in the game, left alone (e.g. {left[0]})")
        theirs = [rel for rel in srcs if rel in claimed]
        foreign = [rel for rel in srcs if rel not in mine and rel not in claimed and game.at(rel).exists()
                   and not game.own_copy(unit, rel)]        # ours with its record lost (#68): simply replaced
        if theirs:
            conflicts[unit.id] = {"ownedByOther": theirs}
        elif (changed or foreign) and not force:
            conflicts[unit.id] = {k: v for k, v in (("changed", changed), ("notOurs", foreign)) if v}
        plan[unit.id] = {"unit": unit, "sources": srcs, "reinstall": old is not None, "changed": changed,
                         "foreign": foreign, "leftAlone": left, "source": found.get(unit.id)}
    if conflicts:
        lines = [f"{u}: {', '.join(f'{len(v)} {k}' for k, v in c.items())} (e.g. {next(iter(c.values()))[0]})"
                 for u, c in conflicts.items()]
        raise InstallError(CONFLICT, "files in the way, nothing was written:\n  " + "\n  ".join(lines) +
                           "\n'changed' = edited since install, 'notOurs' = not written by this installer; --force "
                           "overwrites them (a file not ours is kept as a safety copy and put back on uninstall).",
                           conflicts=conflicts)
    _space(game, plan, present, link, build)
    report = {"game": str(game.root), "build": str(build), "dryRun": dry_run, "version": product.version,
              "builds": {u: st["why"] for u, st in builds.items()}, "removals": list(removals),
              "notices": [n for p in plan.values() for n in game.going_without(p["unit"], p["leftAlone"])],
              "units": [{"unit": uid, "title": p["unit"].title, "files": len(p["sources"]), "reinstall": p["reinstall"],
                         "overwrites": len(p["changed"]) + len(p["foreign"]), "safetyCopies": len(p["foreign"]),
                         **({"leftAlone": p["leftAlone"]} if p["leftAlone"] else {}),
                         **({"parts": p["unit"].chosen} if p["unit"].parts else {}),
                         **({"source": str(p["source"])} if p["source"] else {})} for uid, p in plan.items()]}
    if dry_run:
        return report
    _not_running(product)
    origin_of = lambda unit: {"product": str(product.root),         # noqa: E731
                              "build": str(build) if unit.built_roots() else None}
    with Lock(game.root, product):
        try:
            if going:
                report["removed"] = _remove_left(game, present, removals, log)
            for n, (uid, p) in enumerate(plan.items(), 1):
                log(f"{uid}: {'reinstalling' if p['reinstall'] else 'installing'} {len(p['sources'])} files")
                if meter:
                    meter.part("install", uid, "start")
                    meter.files(uid, 0, len(p["sources"]))
                m, w = _install_unit(game, p["unit"], p, origin_of(p["unit"]), log, link, meter, cancel,
                                     present.get(uid), dev)
                if meter:
                    meter.part("install", uid, "done")
                next(r for r in report["units"] if r["unit"] == uid).update(
                    buildId=m["buildId"], linked=m["linked"], written=w["files"], bytesWritten=w["bytes"],
                    unchanged=w["kept"])
        finally:        # the index lists what is installed, also when a unit failed half way
            if game.record(product.core.id) and product.index:
                report["index"] = game.write_index(dev)
    return report


def _followers(product, game, build, todo, present, found, log, cancel):
    """The installed packs of this version, not being installed, whose last build read or listed another unit's built
    files that have changed since (#50, REmix #2544: a pack that makes something for every pack it finds): rebuilt
    (their stale steps) now and reinstalled with the install, with the parts they have. One whose source game isn't
    found is left as it is, said in the log."""
    out, ids = [], {u.id for u in todo}
    for uid, rec in present.items():
        unit = product.unit(uid)
        if unit is None or uid in ids or unit.is_core or not unit.steps or rec.get("productVersion") != product.version:
            continue
        unit = unit.choose(picks.remembered(unit, rec))
        stamp = steps.read_stamp(build, uid) or {}
        if not any((r.get("reads") or {}).get("build") or r.get("buildListings") for r in stamp.get("steps", [])):
            continue
        source = None
        if unit.source_game:
            r = games.find(product, unit.source_game, (rec.get("source") or {}).get("path"))
            if not r["found"]:
                log(f"{uid}: uses files of the packs being installed, but {product.game_title(unit.source_game)} "
                    "isn't found: left as it is")
                continue
            source = r["path"]
        ctx = steps.Context(product, unit, build, game.root, source)
        st = steps.state(ctx)
        if st["current"] is not False:
            continue
        log(f"{uid}: {st['why']}; building it again with the packs being installed")
        steps.build(ctx, log, cancel=cancel)
        found[uid] = source
        out.append(unit)
    return out


REASONS = {"notSelected": "not selected", "sourceMissing": "its game wasn't found",
           "notInRelease": "not in this release"}


def left_behind(product, game, present, wanted, given=None, dev=False):
    """The installed packs an install of `wanted` leaves as they are and that this release doesn't work with
    (DESIGN #21): a pack older than its worksWithFrom (a pack without one works at any version), or one this release
    doesn't have (or doesn't offer to players). Each {"unit", "title", "version", "reason", "changed"}: reason
    notSelected, sourceMissing (its source game isn't found, so it couldn't have been picked) or notInRelease;
    changed: its files the player changed since install, which stay when it is uninstalled."""
    out = []
    for uid, m in present.items():
        if uid == product.core.id or uid in wanted:
            continue
        unit, have = product.unit(uid), m.get("productVersion")
        if unit is None or (not unit.released and not dev):
            reason = "notInRelease"
        elif have == product.version or unit.works_with_from is None:
            continue
        elif have and not newer(unit.works_with_from, have):
            continue
        elif unit.source_game and not games.find(product, unit.source_game, (given or {}).get(uid))["found"]:
            reason = "sourceMissing"
        else:
            reason = "notSelected"
        out.append({"unit": uid, "title": (unit.title if unit else None) or m.get("title") or uid, "version": have,
                    "reason": reason, "changed": game.verify(m, True)["changed"]})
    return out


def _remove_left(game, present, removals, log):
    """Uninstall the packs an install leaves behind (removals, accepted), under the install's lock and after its
    build: their files go, the ones the player changed stay (as uninstall --keep-changed), player data stays."""
    out, gone = [], set()
    present = game.installed()
    for r in removals:
        uid = r["unit"]
        if uid not in present:
            continue
        check = game.verify(present[uid])
        keep = set(check["changed"]) | set(check["handedOver"])
        log(f"{uid}: uninstalling it (older than this version works with: {REASONS[r['reason']]})"
            + (f", keeping {len(check['changed'])} changed files" if check["changed"] else ""))
        gone.add(uid)
        done = _uninstall_unit(game, uid, present[uid], keep, {u: m for u, m in present.items() if u not in gone})
        out.append({"unit": uid, "reason": r["reason"], **done})
    return out


def _build_space(product, game, build, builds, present, link):
    """Refuse (NO_SPACE) before anything is built when a drive hasn't room (REmix DESIGN #126): building a unit takes
    its measured size (build.measured) less what of it is built already, on the build's drive; a unit installed for
    the first time takes its size again on the game's drive unless its files are linked from the same drive. Each
    drive keeps SPARE free on top."""
    need, why, where = {}, {}, {}

    def add(path, n, what):
        d = drive(path) or str(path)
        need[d] = need.get(d, 0) + n
        why.setdefault(d, []).append(what)
        where.setdefault(d, path)
    for uid in builds:
        unit = product.unit(uid)
        full = product.measured(uid).get("bytes") or 0
        have = steps.unit_bytes(build, unit)
        if full > have:
            add(build, full - have, f"building {unit.title}")
        if uid not in present and not (link and drive(build) == drive(game.root)):
            add(game.root, max(full, have), f"copying {unit.title} into the game")
    for d, n in need.items():
        free = free_bytes(where[d])
        if free < n + SPARE:
            gb = lambda b: f"{b / (1 << 30):.1f} GB"     # noqa: E731
            raise InstallError(NO_SPACE, f"not enough free space on {d}: {' and '.join(why[d])} needs about "
                                         f"{gb(n + SPARE)} there (with {gb(SPARE)} to spare) and {gb(free)} is free. "
                                         "Free some space. Nothing was written.", drive=d, needBytes=n + SPARE,
                               freeBytes=free)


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


# ------------------------------------------------------------------ build

def build(product, units=None, *, game_dir=None, build=None, sources=None, full=False, record_times=False, dev=False,
          parts=None, only=None, as_built=False, log=lambda s: None, meter=None, cancel=None):
    """Build units from their steps without installing (DESIGN #15): the stale steps, or every one with full. units:
    ids (default: every unit with build steps; dev-only packs only with dev). Each pack's source game must be found;
    the target game too when its steps read it. record_times: then write their times and sizes into the product's
    build.measured (a reference build). only: {unit id: [step names]}, a build of chosen steps of those units (#65,
    DESIGN #24): of their stale steps, the chosen ones and the stale ones they wait for; steps they leave stale that
    use their files are left not done (each unit's report "left"); as_built: the chosen steps take their inputs as
    built (an earlier step only when its files aren't there). Writes only the build folder; returns a report."""
    only = only or {}
    if only and full:
        raise InstallError(USAGE, "a full build runs every step: chosen steps (--step) and --full don't go together")
    target = games.find(product, product.target, game_dir)
    root = target["path"] if target["found"] else None
    build = Path(build) if build else default_build(product, root)
    wanted = list(units or [u.id for u in product.units() if u.steps and (dev or u.is_core or u.released)])
    todo = []
    for uid in wanted:
        u = product.unit(uid)
        if u is None or not u.steps:
            raise InstallError(USAGE, f"{uid!r} is not a unit of {product.name} with build steps (those: "
                                      f"{', '.join(x.id for x in product.units() if x.steps) or 'none'})")
        todo.append(u)
    # the parts picked (#50): given, else the pick installed, else the last build's (its stamp), else every part
    installed = Game(root, product).installed() if root else {}
    last = {u.id: {"parts": (steps.read_stamp(build, u.id) or {}).get("parts")} for u in todo}
    todo = picks.choose(product, todo, {**last, **installed}, parts)
    given = _sources(sources, [u.id for u in todo if not u.is_core], product.packs)
    ctxs = {}
    for u in todo:
        source = None
        if u.source_game:
            r = games.find(product, u.source_game, given.get(u.id))
            if not r["found"]:
                raise InstallError(MISSING, f"{product.game_title(u.source_game)} isn't installed on this PC (looked in: "
                                            f"{'; '.join(r['tried'])}); {u.title} is built from it. Nothing was built.",
                                   pack=u.id, tried=r["tried"])
            source = r["path"]
        ctxs[u.id] = ctx = steps.Context(product, u, build, root, source)
        if ctx.missing():
            raise InstallError(MISSING, not_found_message(product, target).replace("Nothing was written.",
                                                                                   "Nothing was built."))
    states = {uid: steps.state(ctx) for uid, ctx in ctxs.items()}
    run = [uid for uid in ctxs if full or states[uid]["current"] is not True or states[uid]["unfinished"]]
    report = {"build": str(build), "units": []}
    if meter:
        meter.plan([steps.meter_part(ctxs[uid], None if full else states[uid], only.get(uid), as_built) for uid in run])
    try:
        with steps.build_lock(product, build, make=True) if run else contextlib.nullcontext():
            stamps = building.build_units([ctxs[uid] for uid in run], log, full, meter, cancel, only, as_built) if run else {}
            for uid in ctxs:
                if uid not in run:
                    report["units"].append({"unit": uid, "why": states[uid]["why"], "ran": [], "seconds": 0})
                    continue
                report["units"].append({"unit": uid, "why": "a full build" if full else states[uid]["why"],
                                        "ran": stamps[uid]["ran"], "seconds": stamps[uid]["seconds"],
                                        **({"left": stamps[uid]["left"]} if "left" in stamps[uid] else {})})
    except InstallError as e:
        if meter:
            meter.finish(ok=False, cancelled=e.code == CANCELLED)
        raise
    if meter:
        meter.finish(ok=True)
    if record_times:
        report["recorded"] = steps.record_times(product, build, todo)
    return report


# ------------------------------------------------------------------ uninstall

def _uninstall_unit(game, unit, record, keep, others):
    """Remove a unit's files (all but `keep`), put back its safety copies, remove its emptied folders and its record.
    others: {unit: record} of the units still installed after this one; folders this unit's install made that still
    hold something are handed to them, so whichever goes last removes them (REmix #1924)."""
    product = game.product
    removed = []
    for f in record["files"]:
        path = game.at(f["path"])
        if f["path"] in keep or not path.is_file():
            continue
        path.unlink()
        removed.append(f["path"])
    restored = [rel for rel in record.get("restore", []) if _restore(game, unit, rel)]
    left_copies = [rel for rel in record.get("restore", []) if F.long(game.backup_path(unit, rel)).is_file()]
    dirs = F.remove_empty_dirs(game.root, record.get("dirs", []))
    dirs += F.prune_empty_parents(game.root, removed, product.own_folders)
    left = [d for d in record.get("dirs", []) if game.at(d).is_dir()]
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
    for gid in [g for g in wanted if g in product.groups]:     # a group: its packs installed (#57)
        mine = {u.id for u in product.members(gid) if u.id in present}
        if not mine:
            raise InstallError(NOT_INSTALLED, f"no pack of {product.groups[gid]['title']} is installed in {game.root}; "
                                              "nothing to remove.", installed=list(present))
        wanted = (wanted - {gid}) | mine
    for uid in sorted(wanted):
        if uid not in present:
            u = product.unit(uid)
            what = product.name if uid == core else f"the {u.title if u else uid} pack ({uid})"
            raise InstallError(NOT_INSTALLED, f"{what} is not installed in {game.root}; nothing to remove.",
                               installed=list(present))
    if core in wanted:
        wanted |= set(present)          # the core goes last, every pack before it
    elif bound := sorted(u for u in wanted if (x := product.unit(u)) and x.with_core):
        raise InstallError(USAGE, f"{', '.join(product.unit(u).title for u in bound)} goes with {product.core.title}: "
                                  f"uninstall {core} to remove it. Nothing was removed.")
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
            keep |= set(checks[uid]["handedOver"])      # another mod's copy of an ifAbsent file now (#28)
            log(f"{uid}: removing {len(present[uid]['files'])} files" + (f", keeping {len(keep)} changed" if keep else ""))
            done.add(uid)
            r = _uninstall_unit(game, uid, present[uid], keep, {u: m for u, m in present.items() if u not in done})
            made |= {d for d in present[uid].get("dirs", []) if game.at(d).is_dir()}
            next(x for x in report["units"] if x["unit"] == uid).update(r)
        if game.record(core):
            report["index"] = game.write_index(dev)
        else:
            if product.index:
                game.at(product.index).unlink(missing_ok=True)
                F.prune_empty_parents(game.root, [product.index], product.own_folders)
            kept = {rel for x in report["units"] for rel in x.get("kept", [])}
            report["logs"] = _purge(game, product.logs, kept)
            if purge:
                report["purged"] = _purge(game, product.player_data)
            # ours only (the records' folders, the player data's), never REFramework's own reframework/ folders
            F.remove_empty_dirs(game.root, [product.backups, product.records, RECORDS, *product.player_data,
                                             *product.logs])
            F.remove_empty_dirs(game.root, made)      # then folders our installs made that only held those
    return report


def _purge(game, folders, keep=()):
    """Delete the player data, or the mod's logs (#68): its folders whole, its files and the files its patterns match
    (#29), but never one of `keep`; only once no unit is installed. The folders a file sat in go too while empty, inside the product's ownFolders."""
    gone = []
    for rel in folders:
        d = game.at(rel)
        pattern = any(c in rel for c in "*?")
        if pattern or d.is_file():
            files = game.found(rel) if pattern else [rel]
            files = [f for f in files if f not in keep]
            for f in files:
                game.at(f).unlink()
                gone.append(f)
            F.prune_empty_parents(game.root, files, game.product.own_folders)
            continue
        for f in sorted(d.rglob("*"), key=lambda p: -len(p.parts)) if d.is_dir() else ():
            rel = f.relative_to(game.at()).as_posix()
            if f.is_file() and rel not in keep:
                f.unlink()
                gone.append(rel)
            elif f.is_dir() and not any(f.iterdir()):
                f.rmdir()
    return gone


# ------------------------------------------------------------------ build data (issue #15)

def _size(path):
    """Bytes of the files under path (or of path, a file); 0 when it isn't there."""
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def _rmtree(path):
    """Delete a folder (or file) of ours whole, read-only files too; its bytes."""
    path = Path(path)
    size = _size(path)
    if path.is_dir():
        def clear(fn, p, exc):          # a read-only file (a tool's output) is ours to delete too
            os.chmod(p, 0o666)
            fn(p)
        shutil.rmtree(path, onexc=clear)
    elif path.exists():
        path.unlink()
    return size


def _data_of(product, build, game_root):
    """(the build folder, its data folder, whether that is ours to remove when emptied): --build given, its parent is
    any folder (a dev checkout's), never removed; else the data folder steps.data_folder picks."""
    if build:
        return Path(build), Path(build).parent, False
    folder = steps.data_folder(product, game_root)
    return folder / "build", folder, True


def _built_installed(product, game, uids):
    """The units of uids installed in the game whose files come from the build (with --link they are the build's
    files: deleting or moving the build would free nothing, REmix #472)."""
    if game is None:
        return []
    present = game.installed()
    return [u for u in uids if u in present and product.unit(u) and product.unit(u).built_roots()]


def _prune(folder, ours):
    """Remove folder when it is empty and ours (a data folder this tool named); True when it did."""
    if ours and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        return True
    return False


def delete_build(product, unit, *, game_dir=None, build=None):
    """Delete a unit's build (its built folders and stamp: the next install builds it from the start), or with "all"
    every build, its stamps and the steps' cache (NSM_CACHE), and the data folder when that leaves it empty (REmix's
    "Delete build data", #428, #472). Refused while a unit it deletes is installed from the build (uninstall it
    first) or while a build or install uses it (exit 6). Needs no game: one not found has nothing installed."""
    target = games.find(product, product.target, game_dir)
    game = Game(target["path"], product) if target["found"] else None
    build, folder, ours = _data_of(product, build, target["path"] if target["found"] else None)
    builds = [u.id for u in product.units() if u.steps or u.built_roots()]
    if unit == "all":
        uids = builds
    elif product.unit(unit) is None or unit not in builds:
        raise InstallError(USAGE, f"{unit!r} is not a unit of {product.name} that is built (those: "
                                  f"{', '.join(builds) or 'none'}), or all")
    else:
        uids = [unit]
    if installed := _built_installed(product, game, uids):
        titles = ", ".join(product.unit(u).title for u in installed)
        raise InstallError(CONFLICT, f"{titles} is installed from this build data (its files in the game come from "
                                     "it); uninstall it first. Nothing was deleted.", installed=installed)
    gone, removed = 0, []
    with steps.build_lock(product, build):
        if unit == "all":
            for part in steps.DATA:
                p = build if part == "build" else folder / part
                if p.exists():
                    gone += _rmtree(p)
                    removed.append(str(p))
        else:
            roots = product.unit(unit).built_roots()
            for part in product.unit(unit).built_parts(build):     # a shared root (#32): only the unit's files
                if part.exists():
                    gone += _rmtree(part)
                    removed.append(str(part))
            F.prune_empty_parents(build, [f"{r.rstrip('/')}/x" for r in roots], {r.split("/")[0] for r in roots})
            stamp = steps.stamp_path(build, unit)
            if stamp.exists():
                gone += _rmtree(stamp)
                removed.append(str(stamp))
    if unit == "all" and _prune(folder, ours):
        removed.append(str(folder))
    return {"unit": unit, "bytes": gone, "path": str(build), "removed": removed}


def clear_cache(product, *, game_dir=None, build=None):
    """Delete the steps' cache (NSM_CACHE, `cache` beside the build; issue #25): it only speeds up the next build, so
    nothing installed or built needs it. Refused while a build or install uses the data folder (exit 6). Needs no
    game."""
    target = games.find(product, product.target, game_dir)
    build, folder, _ = _data_of(product, build, target["path"] if target["found"] else None)
    cache = build.parent / "cache"
    gone = 0
    with steps.build_lock(product, build):
        if cache.exists():
            gone = _rmtree(cache)
    return {"bytes": gone, "path": str(cache)}


def move_data(product, dest, *, game_dir=None):
    """The window's build data "Change..." (REmix #472): the data folder becomes <dest>/<dataFolder> (dest itself when
    it has that name), remembered in settings.json; build data already there (build, stamps, cache) moves along, a
    rename on one drive, a copy and delete across drives. Refused (nothing moved) while a build or install uses it
    (6), when the new place already has build data (5), when moving to another drive with a unit installed from the
    build (5: its files in the game are the build's, so the move would leave two copies; uninstall it, move, install
    again), or when that drive hasn't room (8)."""
    target = games.find(product, product.target, game_dir)
    game = Game(target["path"], product) if target["found"] else None
    old = steps.data_folder(product, target["path"] if target["found"] else None)
    new = Path(os.path.abspath(dest))
    if new.name.lower() != product.data_folder.lower():
        new = new / product.data_folder
    out = {"from": str(old), "to": str(new), "bytes": 0, "moved": False}
    if os.path.normcase(old) == os.path.normcase(new):
        return out
    parts = [d for d in steps.DATA if (old / d).exists()]
    if busy := [d for d in steps.DATA if (new / d).exists() and (not (new / d).is_dir() or any((new / d).iterdir()))]:
        raise InstallError(CONFLICT, f"{new} already has build data in it ({', '.join(busy)}); pick another folder. "
                                     "Nothing was moved.", folder=str(new))
    size = sum(_size(old / d) for d in parts)
    across = drive(old) != drive(new)
    if parts and across and (installed := _built_installed(product, game, [u.id for u in product.units()])):
        titles = ", ".join(product.unit(u).title for u in installed)
        raise InstallError(CONFLICT, f"{titles} is installed from the build data (its files in the game are the "
                                     f"build's); moving it to {drive(new) or new} would leave two copies. Uninstall it "
                                     "first, move, then install again. Nothing was moved.", installed=installed)
    if parts and across and (free := free_bytes(new)) < size + SPARE:
        gb = lambda b: f"{b / (1 << 30):.1f} GB"     # noqa: E731
        raise InstallError(NO_SPACE, f"not enough free space on {drive(new) or new}: the build data is {gb(size)} and "
                                     f"{gb(free)} is free (with {gb(SPARE)} to spare). Nothing was moved.",
                           needBytes=size + SPARE, freeBytes=free)
    with steps.build_lock(product, old / "build"):
        steps.writable(new)         # after every refusal: a refused move makes no folder
        moved = []
        try:
            for d in parts:
                if (new / d).is_dir():
                    (new / d).rmdir()           # an empty one, checked above
                shutil.move(str(old / d), str(new / d))
                moved.append(d)
        except OSError as e:        # a copy across drives that failed: what was copied goes, the rest stays where it was
            for d in parts:
                if d not in moved and (new / d).exists() and (old / d).exists():
                    _rmtree(new / d)
            raise InstallError(FAILED, f"moving the build data to {new} failed ({e.strerror or e}); "
                                       f"{', '.join(moved) or 'nothing'} moved, the rest is still in {old}. The data "
                                       "folder wasn't changed.", moved=moved) from None
    games.save_settings(product, {**games.settings(product), "dataFolder": str(new)})
    _prune(old, True)           # ours: the data folder this tool picked (%LOCALAPPDATA%'s holds the settings)
    return {**out, "bytes": size, "moved": bool(parts)}


def remove_everything(product, *, game_dir=None, build=None, force=False, keep_changed=False, dry_run=False,
                      dev=False, log=lambda s: None):
    """The window's Remove everything (issue #15, REmix #472): the whole mod uninstalled with its player data
    (uninstall all --purge), then every build, its stamps and cache, the remembered settings (settings.json: the
    games' folders, the data folder's pick) and a failed start's error file, and the data folders once empty, so the
    tool leaves nothing. Every check (the uninstall's, the game not running, no build running) runs before the first
    write. Nothing installed is fine: then only the data goes."""
    game = find_target(product, game_dir)
    present = game.installed()
    report = {"game": str(game.root), "dryRun": dry_run, "units": [], "removed": [], "bytes": 0}
    if present:     # its checks, nothing written: changed files (5), not installed
        report.update({k: v for k, v in uninstall(product, ["all"], game_dir=game_dir, force=force,
                                                  keep_changed=keep_changed, purge=True, dry_run=True).items()
                       if k == "units"})
    local = games.app_data(product)
    build, folder, ours = _data_of(product, build, game.root)
    folders = list(dict.fromkeys([folder, local]))
    report["folders"] = [str(f) for f in folders]
    if dry_run:
        return report
    _not_running(product)
    with contextlib.ExitStack() as locks:
        for f in folders:           # no build, install or move of this mod's data while it goes
            locks.enter_context(steps.build_lock(product, f / "build"))
        if present:
            done = uninstall(product, ["all"], game_dir=game_dir, force=force, keep_changed=keep_changed, purge=True,
                             dev=dev, log=log)
            report["units"], report["purged"] = done["units"], done.get("purged", [])
        for f in folders:
            for part in steps.DATA:
                p = build if part == "build" and f == folder else f / part
                if p.exists():
                    log(f"deleting {p}")
                    report["bytes"] += _rmtree(p)
                    report["removed"].append(str(p))
    for p in [local / games.SETTINGS, *sorted(local.glob("*-error.txt"))]:
        if p.exists():
            p.unlink()
            report["removed"].append(str(p))
    for f in folders:
        if _prune(f, ours or f == local):
            report["removed"].append(str(f))
    report["left"] = [str(p) for f in folders if f.is_dir() and (ours or f == local) for p in sorted(f.iterdir())]
    return report


# ------------------------------------------------------------------ status and locate

def status(product, *, game_dir=None, build=None, sources=None, quick=False, dev=False):
    """Everything a front end shows: the target game (found or not: never raises for that, issue #3), REFramework, and
    per unit installed or not (complete, files missing or changed), its source game found or not, built or not, and for
    a unit with build steps whether its build is current (steps.state: "build")."""
    tg = product.target_game
    result = games.find(product, product.target, game_dir)
    movable = not build         # move-data moves the data folder; a build given by --build stays where it is
    build = Path(build) if build else default_build(product, result["path"] if result["found"] else None)
    art = games.steam_art(tg)
    out = {"product": {"id": product.id, "name": product.name, "version": product.version},
           "game": {"id": product.target, "title": tg["name"], "exe": tg["exe"], "found": result["found"],
                    "path": str(result["path"]) if result["found"] else None, "via": result["via"],
                    "tried": result["tried"], "art": str(art) if art else None, "storeUrl": tg.get("storeUrl"),
                    "stores": products.stores(tg),
                    "running": games.game_running(tg["exe"]) if result["found"] else False},
           "build": {"path": str(build), "exists": build.is_dir(), "drive": drive(build),
                     "freeBytes": free_bytes(build),
                     "sameDrive": bool(result["found"]) and drive(build) == drive(result["path"]),
                     "movable": movable, "chosen": bool(games.settings(product).get("dataFolder")),
                     "cacheBytes": _size(build.parent / "cache")},       # the steps' cache (#25): 0 when none
           "core": {"id": product.core.id, "alone": product.core.d.get("alone", True)},
           "units": [], "problems": [], "notices": []}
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
    if game:
        out["dlc"] = [{**d, "message": None if d["ok"] else dlc_message(product, game, d)}
                      for d in game.dlc()]          # required DLC (#54): the window's row for each
    present = game.installed() if game else {}
    pack_ids = [p.id for p in product.units()[1:]]
    given = _sources(sources, pack_ids, product.packs) if sources else {}
    for unit in product.units():
        m = present.get(unit.id)
        if not unit.is_core and not unit.released and not dev and m is None:
            continue                        # a dev-only pack isn't offered to players
        u = {"unit": unit.id, "kind": unit.kind, "title": unit.title, "installed": m is not None,
             "released": unit.released, "bytes": product.measured(unit.id).get("bytes"),
             "worksWithFrom": unit.works_with_from}
        if unit.with_core:
            u["withCore"] = True            # shown on the core's row, never as a pack to tick (#50)
        if unit.group:
            u["group"] = unit.group         # shown on its group's page, not in the pack list (#57)
        source = None
        if not unit.is_core:
            u["built"] = unit.has_files(build)
            u["contents"] = unit.contents
            if unit.source_game:
                r = games.find(product, unit.source_game, given.get(unit.id))
                sg = product.games[unit.source_game]
                a = games.steam_art(sg)
                u["sourceGame"] = {"id": unit.source_game, "title": sg["name"], "found": r["found"],
                                   "path": str(r["path"]) if r["found"] else None, "tried": r["tried"],
                                   "art": str(a) if a else None, "storeUrl": sg.get("storeUrl"),
                                   "stores": products.stores(sg)}
                source = r["path"] if r["found"] else None
        if unit.parts:          # the parts a player may pick (#50), each with its measured size and time
            sizes = steps.part_sizes(product, unit)
            # unmet: what its needs lack with what is installed now, for the notice that says which pack to add (#57)
            u["parts"] = [{**{k: p[k] for k in ("id", "title", "kind", "brings", "needs") if k in p},
                           **sizes.get(p["id"], {}), "unmet": picks.unmet(product, p, [], present)}
                          for p in unit.parts]
            u["shared"] = sizes.get("")
            u["picked"] = picks.remembered(unit, m)
            unit = unit.choose(u["picked"])
        if unit.steps:
            ctx = steps.Context(product, unit, build, game.root if game else None, source)
            u["build"] = steps.state(ctx)
            u["built"] = u["build"]["built"]
            if u["build"]["unfinished"]:
                out["problems"].append(f"{unit.id}: its last build stopped at step {u['build']['unfinished'][0]}; "
                                       "install it again to finish the build")
        out["units"].append(_unit_status(game, u, m, quick, out["problems"]))
        if game:        # before an install too: the player knows before he installs (#68)
            left = u.get("leftAlone", []) if m else game.other_copies(unit, None)
            out["notices"] += game.going_without(unit, left)
            out["problems"] += [b["message"] for b in game.cant_run_beside(unit, left)]
    shown = {u["unit"] for u in out["units"]}
    out["groups"] = [{"id": gid, "title": g["title"], "order": g.get("order"),
                      **({"description": g["description"]} if g.get("description") else {}),
                      "members": [u.id for u in product.members(gid) if u.id in shown]}
                     for gid, g in product.groups.items() if any(u.id in shown for u in product.members(gid))]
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
        unit = game.product.unit(u["unit"])
        left = game.other_copies(unit, m, check["handedOver"]) if unit else sorted(check["handedOver"])
        if left:
            u["leftAlone"] = left           # ifAbsent files another copy of is in the game (#28)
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
