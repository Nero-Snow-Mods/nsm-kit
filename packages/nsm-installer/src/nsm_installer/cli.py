"""nsm-install: the engine's command line (issue #1). Moved from REmix's tools/release/install.py (REmix main 8dc7f3cf).
The window (issue #3) and a mod's dev scripts shell out to it.

    nsm-install status                       # the game (found or not), REFramework, each unit; never fails for a
                                             # game that isn't installed (issue #3)
    nsm-install install                      # the core and every pack that has files (= install all)
    nsm-install install base pack1           # by id; an installed unit is reinstalled
    nsm-install install base group1          # a group's packs, piecewise: those whose game is found, the parts
                                             # whose needs are met (DESIGN #23); uninstall group1: its installed packs
    nsm-install install pack1 --source "D:/Games/Source Game"
                                             # a unit not built, or stale, is built first (--no-build: never)
    nsm-install build pack1 [--full]         # build only (DESIGN #15): the stale steps, or every one
    nsm-install build --full --record-times  # a reference build: its times and sizes into build.measured
    nsm-install build pack1 --step "pack1=step name"   # only that step (if stale) and the stale ones it needs (#65)
    nsm-install uninstall pack1              # one pack (needs no source game)
    nsm-install uninstall all --purge        # the whole mod, and its player data
    nsm-install delete-build pack1           # a unit's build and stamp (frees its space; the next install rebuilds)
    nsm-install delete-build all             # every build, the stamps and the steps' cache
    nsm-install move-data "D:/Games"         # the build data into D:/Games/<dataFolder>, remembered (issue #15)
    nsm-install clear-cache                  # the steps' cache only (issue #25): the next build is slower, nothing else
    nsm-install remove-everything            # uninstall all --purge, then every build and the remembered settings:
                                             # the tool leaves nothing (the window's Remove everything)
    nsm-install reframework [--check] [zip]  # REFramework from the player's own download, never online
    nsm-install locate <game> <folder>       # remember where a game is (the window's Locate...); --forget
    nsm-install validate                     # check the product file (also: nsm-product validate <file>)

Every command takes --product (default: $NSM_PRODUCT, else nsm-product.json in the current folder) and --json (one
JSON object on stdout; messages go to stderr). install and uninstall take --game-dir, --dry-run, --force and --dev;
install and build take --events (progress as JSON lines on stdout, ending with {"event": "result", ...}) and
--cancel-on-stdin (a line "cancel" on stdin, or stdin closing, cancels); install takes --link (built files hard
linked), --allow-older and --no-build; uninstall takes --keep-changed and --purge; remove-everything takes
--force, --keep-changed and --dry-run; delete-build, clear-cache and remove-everything take --build.

Exit codes (errors.py): 0 done; 1 failed (this run's writes taken back); 2 bad arguments or product file; 3 something
needed is missing (the game, REFramework, a source game, a build, the core); 4 not installed; 5 files in the way
(delete-build, move-data: a unit installed from the build, or build data already at the new place); 6 busy (the game,
another install, or a build using the build data); 7 cancelled; 8 not enough free space; 9 a newer version is
installed.
"""
import argparse
import json
import os
import sys
import threading
import time

from nsm_installer import engine, picks, product as products, reframework as rf
from nsm_installer.game import reframework_name
from nsm_installer.meter import Meter
from nsm_installer.errors import CANCELLED, FAILED, OK, USAGE, InstallError


def chosen_steps(given, units):
    """--step UNIT=NAME (repeated) as {unit: [names]}; None when none is given. A step of a unit the build doesn't
    name is a usage error (the build would ignore it)."""
    if not given:
        return None
    out = {}
    for g in given:
        uid, eq, name = g.partition("=")
        if not eq or not uid or not name:
            raise InstallError(USAGE, f"--step {g!r}: give it as UNIT=STEP NAME")
        out.setdefault(uid, []).append(name)
    if units and (other := sorted(set(out) - set(units))):
        raise InstallError(USAGE, f"--step names steps of {', '.join(other)}, which this build doesn't build")
    return out


def watch_stdin(cancel, every=0.5):
    """--cancel-on-stdin: a front end cancels by writing "cancel", or by going away (stdin closes). On Windows the pipe
    is polled (PeekNamedPipe), never read while empty: a thread blocked reading stdin makes Windows hold every other use
    of that handle, and the build's steps, which inherit it, never started (REmix #428)."""
    if os.name != "nt":
        for line in sys.stdin:
            if line.strip() == "cancel":
                break
        cancel.set()
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    avail, got = wintypes.DWORD(), b""
    while not cancel.is_set():
        if not ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
            break           # closed: the front end went away
        if avail.value:
            got += os.read(sys.stdin.fileno(), avail.value)
            if b"cancel" in got:
                break
        time.sleep(every)
    cancel.set()


def human_status(s):
    g = s["game"]
    print(f"{g['title']}: " + (g["path"] if g["found"] else "NOT FOUND on this PC")
          + ("; the game is running" if g["running"] else ""))
    if r := s.get("reframework"):
        print("REFramework: " + ("yes" if r["installed"] else "MISSING (" + ", ".join(r["missing"]) + ")")
              + (f", {reframework_name(r['build'])}" if r.get("build") else "")
              + (" (too old)" if r["tooOld"] else ""))
    for u in s["units"]:
        line = f"  {u['unit']:<8} {u['title']}: "
        if u["installed"]:
            line += (f"installed {u['installedAt']}, {u['files']} files, version {u['version']}" if u["complete"]
                     else "INCOMPLETE install")
            if u["missing"] or u["changed"]:
                line += f"; {len(u['missing'])} missing, {len(u['changed'])} changed"
        else:
            line += "not installed"
        if sg := u.get("sourceGame"):
            line += f"; {sg['title']} {'at ' + sg['path'] if sg['found'] else 'NOT FOUND'}"
        if b := u.get("build"):
            line += "; " + ("current build" if b["current"] else "not built" if not b["built"] else
                            "build can't be checked" if b["current"] is None else "build stale")
            if b["current"] is not True:
                line += f" ({b['why']})"
        elif u["kind"] == "pack" and not u.get("unknown"):
            line += "; built" if u["built"] else "; not built"
        print(line)
    for p in s["problems"]:
        print(f"problem: {p}")
    for n in s["notices"]:
        print(f"note: {n['message']}")


def main(argv=None):
    if os.name == "nt":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="nsm-install", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--product", default=os.environ.get("NSM_PRODUCT") or "nsm-product.json",
                        help="the mod's nsm-product.json (or its folder)")
    common.add_argument("--json", action="store_true", help="one JSON object on stdout")
    common.add_argument("--game-dir", help="the target game's folder, when it isn't found on its own")
    common.add_argument("--dev", action="store_true", help="a dev checkout's run: dev-only packs too")
    building = argparse.ArgumentParser(add_help=False)
    building.add_argument("--build", help="the build folder (default: %%LOCALAPPDATA%%/<mod>/build)")
    building.add_argument("--source", action="append", help="a source game's folder: PATH or <pack>=PATH")
    building.add_argument("--parts", action="append", metavar="PACK=A,B",
                          help="the parts of a pack to install or build (PACK=all: every part); default: the parts "
                               "installed, else every part")
    st = sub.add_parser("status", parents=[common, building], help="what is installed")
    st.add_argument("--quick", action="store_true", help="compare files by size only (no hashing)")
    ins = sub.add_parser("install", parents=[common, building], help="install or reinstall units")
    ins.add_argument("units", nargs="*", help="the core's id, pack ids, group ids (piecewise, DESIGN #23), or all (the default)")
    ins.add_argument("--force", action="store_true", help="overwrite files changed since install or not ours "
                                                          "(those are kept as safety copies)")
    ins.add_argument("--allow-older", action="store_true", help="install even over a newer version")
    ins.add_argument("--dry-run", action="store_true", help="check and plan only")
    ins.add_argument("--link", action="store_true", help="hard link built files instead of copying them")
    ins.add_argument("--no-build", action="store_true", help="never build: a unit not built is refused")
    ins.add_argument("--accept-removals", action="store_true",
                     help="uninstall the installed packs older than this release works with that this install leaves "
                          "out (listed with exit 10 otherwise), once the build has succeeded")
    bu = sub.add_parser("build", parents=[common, building], help="build units from their steps, without installing")
    bu.add_argument("units", nargs="*", help="the core's id or pack ids (default: every unit with build steps)")
    bu.add_argument("--full", action="store_true", help="rerun every step, not only the stale ones")
    bu.add_argument("--step", action="append", metavar="UNIT=NAME",
                    help="build only this step of the unit (its name, as status and the stamp give it; repeat for "
                         "more), and the stale steps it needs; later steps using its files are left for the next "
                         "build (DESIGN #24)")
    bu.add_argument("--as-built", action="store_true",
                    help="with --step: the chosen steps take their inputs as built; an earlier stale step runs only "
                         "when its files aren't there (DESIGN #24)")
    bu.add_argument("--record-times", action="store_true",
                    help="afterwards, write the steps' times and the units' sizes into the product's build.measured")
    for p in (ins, bu):
        p.add_argument("--events", action="store_true", help="progress as JSON lines on stdout, then the result")
        p.add_argument("--cancel-on-stdin", action="store_true",
                       help='cancel on a line "cancel" on stdin or when stdin closes (for front ends)')
    un = sub.add_parser("uninstall", parents=[common], help="remove units")
    un.add_argument("units", nargs="+", help="pack ids, the core's id (the whole mod), or all")
    un.add_argument("--force", action="store_true", help="also delete files changed since install")
    un.add_argument("--keep-changed", action="store_true", help="leave files changed since install, remove the rest")
    un.add_argument("--purge", action="store_true", help="with the whole mod: also its player data")
    un.add_argument("--dry-run", action="store_true", help="check and plan only")
    db = sub.add_parser("delete-build", parents=[common], help="delete a unit's build (frees its space)")
    db.add_argument("unit", help="a unit with build steps, or all (every build, the stamps and the cache)")
    db.add_argument("--build", help="the build folder (default: the data folder's build)")
    cc = sub.add_parser("clear-cache", parents=[common], help="delete the steps' cache (the next build is slower)")
    cc.add_argument("--build", help="the build folder (default: the data folder's build); its cache is beside it")
    mv = sub.add_parser("move-data", parents=[common], help="move the build data to <folder>/<dataFolder>")
    mv.add_argument("folder", help="where the data folder goes (a folder named for the mod is made in it)")
    rm = sub.add_parser("remove-everything", parents=[common],
                        help="uninstall all --purge, then every build and the remembered settings")
    rm.add_argument("--build", help="the build folder (default: the data folder's build)")
    rm.add_argument("--force", action="store_true", help="also delete files changed since install")
    rm.add_argument("--keep-changed", action="store_true", help="leave files changed since install, remove the rest")
    rm.add_argument("--dry-run", action="store_true", help="check and plan only")
    r = sub.add_parser("reframework", parents=[common], help="install REFramework from the player's own download")
    r.add_argument("zip", nargs="?", help="REFramework's zip (or its dinput8.dll); default: the newest in Downloads")
    r.add_argument("--check", action="store_true", help="only say what is installed and what was found")
    r.add_argument("--downloads", help="look for the download here instead of the Downloads folder")
    lo = sub.add_parser("locate", parents=[common], help="remember where a game is")
    lo.add_argument("game", help="a game id of the product")
    lo.add_argument("folder", nargs="?")
    lo.add_argument("--forget", action="store_true", help="forget the remembered folder")
    sub.add_parser("validate", parents=[common], help="check the product file")
    a = ap.parse_args(argv)

    events = getattr(a, "events", False)
    a.json = a.json or events
    say = (lambda m: print(m, file=sys.stderr)) if a.json else print
    cancel = threading.Event()
    progress = (lambda e: print(json.dumps(e), flush=True)) if events else None
    if getattr(a, "cancel_on_stdin", False):
        threading.Thread(target=watch_stdin, args=(cancel,), daemon=True).start()
    try:
        prod = products.load(a.product, dev=getattr(a, "dev", False))
        if a.cmd == "validate":
            out = {"product": prod.id, "version": prod.version}
        elif a.cmd == "status":
            out = engine.status(prod, game_dir=a.game_dir, build=a.build, sources=a.source, quick=a.quick, dev=a.dev)
        elif a.cmd == "install":
            try:
                out = engine.install(prod, a.units, game_dir=a.game_dir, build=a.build, sources=a.source,
                                     force=a.force, allow_older=a.allow_older, dry_run=a.dry_run, link=a.link,
                                     dev=a.dev, build_units=not a.no_build, accept_removals=a.accept_removals,
                                     parts=picks.parse(a.parts), log=say, progress=progress, cancel=cancel)
            except KeyboardInterrupt:
                cancel.set()
                raise InstallError(CANCELLED, "cancelled") from None
        elif a.cmd == "build":
            try:
                out = engine.build(prod, a.units, game_dir=a.game_dir, build=a.build, sources=a.source, full=a.full,
                                   record_times=a.record_times, dev=a.dev, parts=picks.parse(a.parts),
                                   only=chosen_steps(a.step, a.units), as_built=a.as_built, log=say,
                                   meter=Meter(progress) if progress else None, cancel=cancel)
            except KeyboardInterrupt:
                cancel.set()
                raise InstallError(CANCELLED, "cancelled") from None
        elif a.cmd == "uninstall":
            out = engine.uninstall(prod, a.units, game_dir=a.game_dir, force=a.force, keep_changed=a.keep_changed,
                                   purge=a.purge, dry_run=a.dry_run, dev=a.dev, log=say)
        elif a.cmd == "delete-build":
            out = {"deleted": engine.delete_build(prod, a.unit, game_dir=a.game_dir, build=a.build)}
        elif a.cmd == "clear-cache":
            out = {"cleared": engine.clear_cache(prod, game_dir=a.game_dir, build=a.build)}
        elif a.cmd == "move-data":
            out = {"moved": engine.move_data(prod, a.folder, game_dir=a.game_dir)}
        elif a.cmd == "remove-everything":
            out = engine.remove_everything(prod, game_dir=a.game_dir, build=a.build, force=a.force,
                                           keep_changed=a.keep_changed, dry_run=a.dry_run, dev=a.dev, log=say)
        elif a.cmd == "reframework":
            out = {"reframework": rf.reframework(prod, a.zip, game_dir=a.game_dir, check=a.check, folder=a.downloads,
                                                 log=say)}
        else:
            if not a.forget and not a.folder:
                raise InstallError(USAGE, "give the game's folder, or --forget")
            out = {"located": engine.locate(prod, a.game, a.folder, forget=a.forget)}
    except InstallError as e:
        if events:
            print(json.dumps({"event": "result", "ok": False, "code": e.code, "error": e.message, **e.details}))
        elif a.json:
            print(json.dumps({"ok": False, "code": e.code, "error": e.message, **e.details}, indent=1))
        else:
            print(f"error: {e.message}", file=sys.stderr)
        return e.code
    except Exception as e:      # an install already took back what it wrote (engine._install_unit)
        if a.json:
            print(json.dumps({**({"event": "result"} if events else {}), "ok": False, "code": FAILED,
                              "error": f"{type(e).__name__}: {e}"}, indent=None if events else 1))
            return FAILED
        raise
    if events:
        print(json.dumps({"event": "result", "ok": True, "code": OK, **out}))
    elif a.json:
        print(json.dumps({"ok": True, "code": OK, **out}, indent=1))
    elif a.cmd == "status":
        human_status(out)
    elif a.cmd == "validate":
        print(f"{a.product}: ok ({out['product']} {out['version']})")
    elif a.cmd == "reframework":
        r = out["reframework"]
        have = r.get("build") or r.get("installed") or {}
        now = reframework_name(have)
        got = r.get("found") or {}
        offer = f"; found {got['path']} ({reframework_name(got['build'])})" if got else ""
        print(f"REFramework: {now}{offer}: "
              + {"installed": "installed" if r["changed"] else "in place", "missing": "missing",
                 "older": "older than the download, an update is offered", "same": "the same as the download",
                 "newer": "newer than the download, left alone"}[r["state"]]
              + ("" if got or r["changed"] else f" (download {r['asset']} from {r['page']})"))
    elif a.cmd == "build":
        for u in out["units"]:
            print(f"{u['unit']}: " + (f"built ({u['why']}), steps {', '.join(map(str, u['ran']))} ran in {u['seconds']} s"
                                      if u["ran"] else f"current ({u['why']})")
                  + (f"; left for the next build: steps {', '.join(map(str, u['left']))}" if u.get("left") else ""))
        if out.get("recorded"):
            print(f"recorded times and sizes in {out['recorded']['path']}")
    elif a.cmd == "delete-build":
        d = out["deleted"]
        print(f"deleted {'all build data' if d['unit'] == 'all' else f'the {d['unit']} build'}: "
              f"{d['bytes'] / (1 << 30):.1f} GB freed")
    elif a.cmd == "clear-cache":
        c = out["cleared"]
        print(f"cleared the cache ({c['path']}): {c['bytes'] / (1 << 20):.0f} MB freed")
    elif a.cmd == "move-data":
        m = out["moved"]
        print(f"build data {'moved' if m['moved'] else 'now goes'} to {m['to']}"
              + (f" ({m['bytes'] / (1 << 30):.1f} GB)" if m["moved"] else ""))
    elif a.cmd == "remove-everything":
        verb = "would remove" if out["dryRun"] else "removed"
        for u in out["units"]:
            print(f"{verb} {u['unit']}: {u['files']} files")
        if out["dryRun"]:
            print("would delete the build data and settings in " + ", ".join(out["folders"]))
        else:
            print(f"deleted the build data and settings: {out['bytes'] / (1 << 30):.1f} GB freed")
            for p in out["left"]:
                print(f"left (not ours): {p}")
    elif a.cmd == "locate":
        lo = out["located"]
        print(f"{lo['game']}: " + (f"{lo['path']} ({lo['via']})" if lo["found"] else "not found"))
    else:
        verb = "would " + a.cmd if out["dryRun"] else a.cmd + "ed"
        for u in out["units"]:
            extra = ""
            if a.cmd == "install":
                extra = (f" (built first: {out['builds'][u['unit']]})" if u["unit"] in out.get("builds", {}) else "")
                extra += (" (reinstall)" if u["reinstall"] else "") + (f", from {u['source']}" if "source" in u else "")
                extra += f", overwriting {u['overwrites']}" if u["overwrites"] else ""
                extra += f", {u['written']} written, {u['unchanged']} unchanged" if "written" in u else ""
            elif u.get("kept"):
                extra = f", kept {len(u['kept'])} changed files"
            print(f"{verb} {u['unit']}: {u['files'] if u['files'] is not None else 'its'} files{extra}")
        for n in out.get("notices", []):
            print(f"note: {n['message']}")
        if out.get("purged") is not None:
            print(f"purged {len(out['purged'])} files of player data")
    return OK


if __name__ == "__main__":
    sys.exit(main())
