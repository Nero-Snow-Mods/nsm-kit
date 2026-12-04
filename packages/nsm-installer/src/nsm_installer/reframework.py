"""REFramework installed from the player's own download (DESIGN #4; REmix DESIGN #284): the installer never goes online.
The window opens REFramework's release page in the browser; the player downloads the product's reframework.asset there
(a stable release's per-game zip, RE4.zip or DMC5.zip; a nightly's REFramework.zip, one zip for every game since the
monolithic build, #27) and the installer writes from it only the one file (dinput8.dll) into the game.
A recent copy in Downloads is found and offered. Never a downgrade, never over a dinput8.dll that isn't REFramework;
the old one is kept as <file>.bak. Moved from REmix's remix_install/reframework.py (REmix main 8dc7f3cf)."""
import os
import time
import zipfile
from pathlib import Path

from nsm_installer import games
from nsm_installer.errors import BUSY, CONFLICT, FAILED, MISSING, USAGE, InstallError
from nsm_installer.game import Lock, reframework_build_of, reframework_name

RECENT_DAYS = 30            # a download older than this isn't offered on its own (the player can still pick it)
MAX_ZIP = 200 << 20         # REFramework's zips are ~30 MB; anything far bigger isn't one


def downloads_folder():
    """The player's Downloads folder (Windows' known folder, so a moved one is found too), or None."""
    try:
        import ctypes
        from ctypes import wintypes
        guid = (ctypes.c_byte * 16).from_buffer_copy(bytes.fromhex("90e24d373f126545916439c4925e467b"))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, wintypes.HANDLE(0), ctypes.byref(out)) == 0:
            path = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return path
    except (AttributeError, OSError, ValueError):
        pass
    path = Path.home() / "Downloads"
    return path if path.is_dir() else None


def read_download(path, spec):
    """(the file's bytes, its build) from a downloaded zip (its top-level file only: the zip's other files, such as VR
    ones, are left out) or the file itself. Raises InstallError when it isn't a REFramework build."""
    path = Path(path)
    if not path.is_file():
        raise InstallError(MISSING, f"{path} isn't there. Nothing was written.")
    if path.suffix.lower() == ".dll":
        new = path.read_bytes()
    else:
        try:
            with zipfile.ZipFile(path) as z:
                new = z.read(spec["file"])
        except (zipfile.BadZipFile, KeyError, OSError):
            raise InstallError(FAILED, f"{path.name} isn't REFramework's {spec['asset']} (no {spec['file']} at its top): "
                                       f"download {spec['asset']} from {spec['page']}. Nothing was written.") from None
    build = reframework_build_of(new)
    if not build:
        raise InstallError(FAILED, f"the {spec['file']} in {path.name} doesn't read as a REFramework build. Nothing was "
                                   "written.")
    return new, build


def find_download(spec, folder=None, now=None):
    """The newest REFramework download for this game in Downloads (folder: another to look in), modified in the last
    RECENT_DAYS: {"path", "build"}, or None. Only files named like the asset (RE4.zip, "RE4 (1).zip") are opened."""
    folder = Path(folder) if folder else downloads_folder()
    if not folder or not folder.is_dir():
        return None
    stem, now = Path(spec["asset"]).stem.lower(), now or time.time()
    best = None
    for f in folder.glob("*.zip"):
        try:
            st = f.stat()
        except OSError:
            continue
        if not f.name.lower().startswith(stem) or st.st_size > MAX_ZIP or now - st.st_mtime > RECENT_DAYS * 86400:
            continue
        try:
            _, build = read_download(f, spec)
        except InstallError:
            continue
        key = (build.get("date") or "", st.st_mtime)
        if best is None or key > best[0]:
            best = (key, {"path": str(f), "build": build})
    return best[1] if best else None


def compare(present, build, new):
    """What the game's file is next to the one offered: missing, older, same, newer, or unknown (a file that isn't a
    REFramework build we can read: another mod's, never replaced)."""
    if not present:
        return "missing"
    if not build or not build.get("date"):
        return "unknown"
    if not new or not new.get("date"):
        return "same"
    return "older" if build["date"] < new["date"] else "same" if build["date"] == new["date"] else "newer"


def reframework(product, path=None, *, game_dir=None, check=False, folder=None, log=lambda s: None):
    """Check (check=True: nothing written, the window's row) or install REFramework into the target game from a
    download: path (a zip or the file itself), else the newest one found in Downloads. Installs only when REFramework
    is missing or older than the download; otherwise says so and writes nothing. Returns a report dict."""
    from nsm_installer.engine import find_target
    spec = product.reframework
    if spec is None:
        raise InstallError(USAGE, f"{product.name} doesn't use REFramework (no reframework in its product file)")
    game = find_target(product, game_dir)
    dll = game.root / spec["file"]
    build = game.reframework_build()
    found = find_download(spec, folder) if path is None else None
    report = {"game": str(game.root), "installed": build, "page": spec["page"], "asset": spec["asset"],
              "found": found, "needed": not dll.exists() or bool(game.reframework_too_old()), "changed": False,
              "minBuild": spec.get("minBuild")}
    if check:
        report["state"] = compare(dll.exists(), build, found["build"]) if found else (
            "missing" if not dll.exists() else "installed")
        report["offered"] = report["state"] in ("missing", "older") and bool(found)
        return report
    if path is None:
        if not found:
            raise InstallError(MISSING, f"no REFramework download found in Downloads: download {spec['asset']} from "
                                        f"{spec['page']}, then pick it. Nothing was written.", **report)
        path = found["path"]
    new, got = read_download(path, spec)
    state = compare(dll.exists(), build, got)
    report.update(state=state, offered=state in ("missing", "older"), picked=str(path))
    if state in ("same", "newer"):
        return report
    if state == "unknown":
        raise InstallError(CONFLICT, f"the {spec['file']} in {game.root} isn't a REFramework build this installer can "
                                     "read (another mod's?), so it was left alone. Remove it yourself if it is an old "
                                     "REFramework, then try again. Nothing was written.", **report)
    exe = product.target_game["exe"]
    if games.game_running(exe):
        raise InstallError(BUSY, f"{Path(exe).name} is running; close the game first. Nothing was written.")
    with Lock(game.root, product):
        backup = None
        tmp = dll.with_name(dll.name + ".nsm-new")
        tmp.write_bytes(new)
        try:
            if dll.exists():
                backup = dll.with_name(dll.name + ".bak")
                backup.write_bytes(dll.read_bytes())
            os.replace(tmp, dll)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise InstallError(FAILED, f"couldn't write {dll} ({e}). If an antivirus blocked it, allow the file and "
                                       "try again.") from None
    log(f"REFramework ({reframework_name(got)}) installed from {Path(path).name}: {dll}"
        + (f" (the old one kept as {backup.name})" if backup else ""))
    report.update(changed=True, build=got, backup=str(backup) if backup else None,
                  state="installed", needed=False, offered=False)
    return report
