"""Finding games on the player's PC (issue #5, DESIGN #14): a folder given on the command line, else the player's
remembered pick (Locate...), else Steam (every library), else Epic (its launcher's manifests), else the product's own
folders. A folder counts only with the game's exe in it. Also: Steam's own picture of a game, whether a game runs, and
the mod's settings in %LOCALAPPDATA%. Moved from REmix's remix_install/games.py and converter/pipeline/installs.py
(REmix main 8dc7f3cf); Epic and the remembered pick are new.

Every lookup goes through this module's own names (steam_roots, epic_manifests, app_data), so a test replaces one
with monkeypatch and the engine sees it."""
import os
import re
import subprocess
from pathlib import Path

from nsm_installer import files as F

SETTINGS = "settings.json"


# ------------------------------------------------------------------ the mod's own folder and settings

def app_data(product):
    """%LOCALAPPDATA%/<dataFolder>: the mod's settings and remembered game folders (and build data, issue #2). A
    folder of a former name (formerDataFolders, issue #53) is renamed to it first (adopt)."""
    return adopt(product, Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"))


def adopt(product, parent):
    """parent/<dataFolder>, after moving a folder of a former name there (formerDataFolders, issue #53: a mod renamed
    keeps the player's build, stamps, cache and settings). A rename: the same drive and instant, and files the game
    has hard-linked from the build stay linked. When the new folder is already there, what it lacks moves in from the
    old one. A rename that fails (a file held open) leaves the old folder in use as it is, never a second build: the
    old one is returned while the new one has nothing in it, and the next start tries again."""
    new = Path(parent) / product.data_folder
    for name in product.former_data_folders:
        old = Path(parent) / name
        if os.path.normcase(old) == os.path.normcase(new) or not old.is_dir():
            continue
        try:
            if not new.exists():
                os.rename(old, new)
                continue
            for part in old.iterdir():
                if not (new / part.name).exists():
                    os.rename(part, new / part.name)
        except OSError:
            if old.is_dir() and not (new.is_dir() and any(new.iterdir())):
                return old
            continue
        try:
            old.rmdir()             # only when emptied: what the new folder had its own of stays in the old one
        except OSError:
            pass
    return new


def settings(product):
    return F.read_json(app_data(product) / SETTINGS) or {}


def save_settings(product, data):
    F.write_json(app_data(product) / SETTINGS, data)


def remember(product, gid, folder):
    """Remember the player's pick of a game's folder (None forgets it)."""
    s = settings(product)
    picks = dict(s.get("games") or {})
    if folder is None:
        picks.pop(gid, None)
    else:
        picks[gid] = str(folder)
    save_settings(product, {**s, "games": picks})


# ------------------------------------------------------------------ Steam

def steam_roots():
    """Steam's install folders this PC names (registry), then its default one; not checked to exist."""
    roots = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    for name in ("SteamPath", "InstallPath"):
                        try:
                            roots.append(Path(winreg.QueryValueEx(k, name)[0]))
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    roots.append(Path(r"C:\Program Files (x86)\Steam"))
    return roots


def steam_libraries():
    """Every Steam library folder on this PC (Steam's libraryfolders.vdf in each Steam folder)."""
    libs = []
    for steam in steam_roots():
        vdf = Path(steam) / "steamapps" / "libraryfolders.vdf"
        found = [Path(steam)]
        if vdf.exists():
            found += [Path(p.replace("\\\\", "\\")) for p in
                      re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace"))]
        for lib in found:
            if lib.exists() and all(lib.resolve() != known.resolve() for known in libs):
                libs.append(lib)
    return libs


def steam_folder(app):
    """The folder Steam installed an app in (its appmanifest's installdir), in any library, or None."""
    for lib in steam_libraries():
        acf = lib / "steamapps" / f"appmanifest_{app}.acf"
        if acf.exists():
            m = re.search(r'"installdir"\s+"([^"]+)"', acf.read_text(encoding="utf-8", errors="replace"))
            if m:
                yield lib / "steamapps" / "common" / m.group(1)


def steam_art(game):
    """Steam's wide picture of a game (its library header) from Steam's own cache on this PC, or None: the window's
    pictures, never shipped (REmix #428). A game never installed usually has none: the window shows a placeholder."""
    app = game.get("steamAppId")
    if not app:
        return None
    for steam in steam_roots():
        cache = Path(steam) / "appcache" / "librarycache"
        for f in [cache / str(app) / "header.jpg", cache / str(app) / "library_header.jpg",
                  *sorted((cache / str(app)).glob("*/library_header.jpg")),
                  *sorted((cache / str(app)).glob("*/header.jpg")), cache / f"{app}_header.jpg"]:
            if f.is_file():
                return f
    return None


# ------------------------------------------------------------------ Epic

def epic_manifests():
    """Epic's launcher keeps one JSON .item per installed game here."""
    return Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData") / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"


def epic_folders(app_name=None, launch=None):
    """The folders Epic installed a game in: its manifests' InstallLocation, matched by AppName (or MainGameAppName),
    or by LaunchExecutable (case-insensitive; how OpenKH finds Kingdom Hearts' Epic install)."""
    d = epic_manifests()
    for item in sorted(d.glob("*.item")) if d.is_dir() else ():
        m = F.read_json(item)
        if not isinstance(m, dict) or not m.get("InstallLocation"):
            continue
        by_name = app_name is not None and app_name in (m.get("AppName"), m.get("MainGameAppName"))
        by_exe = launch is not None and str(m.get("LaunchExecutable", "")).replace("\\", "/").lower() == launch.lower()
        if by_name or by_exe:
            yield Path(m["InstallLocation"])


# ------------------------------------------------------------------ finding a game

def find(product, gid, override=None):
    """{"found": bool, "path": folder or None, "via": how, "tried": [places looked at]} for a game of the product:
    override (--game-dir / --source), the remembered pick, Steam, Epic, the product's folders."""
    game = product.games[gid]
    tried = []

    def ok(path, via):
        tried.append(str(path))
        if (Path(path) / game["exe"]).is_file():
            return {"found": True, "path": Path(path), "via": via, "tried": tried}
        return None

    if override:
        return ok(override, "given") or {"found": False, "path": None, "via": None, "tried": tried}
    picked = (settings(product).get("games") or {}).get(gid)
    candidates = ([(picked, "picked")] if picked else []) + \
                 ([(p, "steam") for p in steam_folder(game["steamAppId"])] if game.get("steamAppId") else []) + \
                 ([(p, "epic") for p in epic_folders(game.get("epicAppName"), game.get("epicLaunchExecutable"))]
                  if game.get("epicAppName") or game.get("epicLaunchExecutable") else []) + \
                 [(p, "folder") for p in game.get("folders", [])]
    for path, via in candidates:
        if r := ok(path, via):
            return r
    return {"found": False, "path": None, "via": None, "tried": tried}


def game_running(exe):
    """True when a process of that exe name runs (Windows; False elsewhere). exe may be a path in the game folder."""
    if os.name != "nt":
        return False
    exe = Path(exe).name
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH", "/FO", "CSV"], capture_output=True,
                             text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return f'"{exe.lower()}"' in out.lower()


def pid_alive(pid):
    """Whether a process id is still running (the install lock's owner)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259                                        # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False

