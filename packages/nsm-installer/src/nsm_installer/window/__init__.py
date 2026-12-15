"""The player's installer window (issue #3, DESIGN #4, #8): a front end on the engine's command line, the same for every
mod, branded by its nsm-product.json (name, theme, logo, links, string table, credits). Moved from REmix's
tools/release/gui.py (REmix main 8dc7f3cf) with REmix's names, links and texts replaced by the product file's.

    nsm-window [--product nsm-product.json] [--dev]      # from a checkout, or a mod's dev script
    <Mod>.exe                                            # packaged: double-clicked (nsm_installer.launch runs this)

The window is our page (window/index.html), served by this process on 127.0.0.1 only, at a port Windows picks, and
opened in an Edge app window (msedge --app: a plain window with the mod's name as its title, no address bar or tabs;
Edge is part of Windows 10 and 11), or in the default browser when there is no Edge. Nothing listens beyond this PC,
and only our page can talk to it: every call carries the key made for this run (in the page's address), a request
naming another host or origin is refused, and only the names in Api.CALLS can be called, so a website open in another
tab can't reach it. The window never goes online (DESIGN #4): links open in the player's browser.

It does no install work itself: every action is the command line (`nsm-install`, or the packaged exe given commands),
run hidden, and the window shows what it says: `status --json` for the rows, `install --events --cancel-on-stdin` for
the progress, `uninstall` / `reframework` / `locate` / `delete-build` / `move-data` / `remove-everything` with --json. So the window, the tests and a player typing commands
run the same engine. The page asks /api/_poll for what happens (log lines, progress, a run's result); when it stops
asking for CLOSE_AFTER seconds (the window was closed), a running install is cancelled (its stdin closed: it takes back
what it wrote) and the program ends. Started again while it runs, it brings the running one's window to the front.

A target game that isn't installed (issue #3): the window still opens and shows the game's title, a placeholder for its
picture and that it isn't on this PC, with Locate... as the only action. Every call that would write (install,
uninstall, REFramework, remove everything) is refused here until status has found the game, and the engine refuses
any write without it too (engine.find_target).
"""
import argparse
import base64
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from nsm_installer import games, product as products
from nsm_installer.errors import MISSING, InstallError
from nsm_installer.window import dialogs

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CLOSE_AFTER = 20        # seconds without the page asking: the window was closed
SIZE = "1000,920"      # the window opened at this size (it grows to fit, never past the screen); the check draws at it too
FIRST_ASK = 120         # seconds for the window to open and ask at all, else the program ends
# Nero Snow Mods' name in every mod's window (DESIGN #8); its GitHub page's link comes later (issue #3)
ORG = {"name": "Nero Snow Mods", "url": None}
# The default look: REmix's (dark, red accent). A product's theme overrides accent, accentText and background.
THEME = {"accent": "#c8102e", "accentText": "#e3354f", "background": "#111214"}


def default_text():
    """The window's string table in English (window/text.json): every label the page shows, by key."""
    return json.loads(resources.files("nsm_installer.window").joinpath("text.json").read_text(encoding="utf-8"))


def page_source():
    return resources.files("nsm_installer.window").joinpath("index.html").read_text(encoding="utf-8")


def frozen():
    return getattr(sys, "frozen", False)


def cli():
    """The command line: this same program given commands (packaged, nsm_installer.launch), else nsm-install."""
    if frozen():
        return [sys.executable]
    return [sys.executable, "-m", "nsm_installer"]


def in_zip_temp():
    """True when Windows runs us out of a zip without extracting it (REmix #472): the program sits in a temp folder
    named for the zip (Explorer's Temp1_<name>.zip, WinRAR's Rar$*, 7-Zip's 7z*), and our files beside it may be
    missing or deleted when the window closes. Not any folder under %TEMP%: a player may extract there (REmix #532)."""
    if not frozen():
        return False
    exe = Path(sys.executable).resolve()
    return any(p.name.lower().endswith(".zip") or p.name.startswith(("Rar$", "7z")) for p in exe.parents)


def data_url(path):
    """A picture file as a data: URL (the page can't read files), or None."""
    path = Path(path)
    kinds = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp", ".svg": "svg+xml"}
    kind = kinds.get(path.suffix.lower())
    if not kind or not path.is_file():
        return None
    return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()


def parts_args(parts):
    """--parts arguments for the packs whose parts the player picked on their page (#50)."""
    return [a for uid, ids in sorted((parts or {}).items()) if ids for a in ("--parts", f"{uid}={','.join(ids)}")]


def fill(text, **values):
    """A string table entry with its {placeholders} filled; unknown ones are left as they are."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), text)


def shop_url(product, key):
    """A store's page named by where it sits (#56), never an address from the page: game:<gid>:<i>, dlc:<n>:<i> (the
    target game's requiredDlc), part:<pack>:<kind>:<n>:<i> (a pack's contents entry). None when the key names
    nothing."""
    kind, *at = str(key).split(":")
    spec = None
    try:
        if kind == "game" and len(at) == 2:
            spec = product.games.get(at[0])
        elif kind == "dlc" and len(at) == 2:
            spec = (product.target_game.get("requiredDlc") or [])[int(at[0])]
        elif kind == "part" and len(at) == 4:
            spec = (product.unit(at[0]).contents.get(at[1]) or [])[int(at[2])]
        found = products.stores(spec)[int(at[-1])] if spec is not None else None
    except (AttributeError, IndexError, ValueError, TypeError):
        return None
    return found["url"] if found else None


class Api:
    """What the page calls (POST /api/<name>, only the names in CALLS); what happens comes back through _events."""
    CALLS = {"env", "status", "locate", "art", "busy", "plan", "install", "uninstall", "reframework_check", "reframework_pick",
             "reframework", "remove_everything", "delete_build", "clear_cache", "move_data", "cancel", "get_log", "open", "report", "play"}

    def __init__(self, product_path, dev=False):
        self.product_path = str(Path(product_path).resolve())
        self.dev = dev
        self.product = None
        self.error = None
        try:
            self.product = products.load(self.product_path, dev=dev)
        except InstallError as e:           # the page says so; the window still opens
            self.error = e.message
        self.text = {**default_text(), **((self.product.d.get("text") or {}) if self.product else {})}
        self._proc = None
        self._lock = threading.Lock()
        self._log = []
        self._events = []            # [[page function, args]] in order; the page asks for those after the ones it has
        self._new = threading.Condition()
        self._found = False          # the target game, as the last status found it: nothing writes without it
        self._folders = set()        # folders the page may open (the game's, the build's), from the last status
        self.last_ask = None         # when the page last asked (None: not yet)
        self.shown = None            # what the page showed, in the window check (report)
        self.drawn = threading.Event()

    @property
    def name(self):
        return self.product.name if self.product else "nsm"

    def t(self, key, **values):
        return fill(self.text.get(key, key), name=self.name, **values)

    # ---- to the page ------------------------------------------------------------------------------------------
    def _js(self, fn, *args):
        with self._new:
            self._events.append([fn, list(args)])
            self._new.notify_all()

    def _say(self, line):
        self._log.append(line)
        self._js("onLog", line)

    def poll(self, since, wait=5.0):
        """(events after the first `since`, how many there are now), waiting up to `wait` seconds for one."""
        self.last_ask = time.time()
        with self._new:
            if len(self._events) <= since:
                self._new.wait(wait)
            return self._events[since:], len(self._events)

    # ---- the command line ---------------------------------------------------------------------------------------
    def _common(self):
        return ["--product", self.product_path] + (["--dev"] if self.dev else [])

    def _json(self, args):
        """Run one command with --json; its result object (errors are objects too, with ok false)."""
        r = subprocess.run(cli() + args + self._common() + ["--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        for line in r.stderr.splitlines():
            self._log.append(line)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"ok": False, "code": r.returncode, "error": (r.stderr or r.stdout).strip()[-800:]
                    or f"the installer stopped (exit {r.returncode})"}

    def _no_game(self):
        """The refusal of a write while the target game isn't found (issue #3), or None when it is."""
        if self._found:
            return None
        title = self.product.game_title(self.product.target) if self.product else "the game"
        return {"ok": False, "code": MISSING, "error": self.t("game.notInstalled", game=title)}

    # ---- called by the page -------------------------------------------------------------------------------------
    def env(self):
        """Who we are and how we look: the product's name, version, theme, logo, links, string table, credits."""
        p = self.product
        d = p.d if p else {}
        theme = {**THEME, **{k: v for k, v in (d.get("theme") or {}).items() if k in THEME}}
        logo = (d.get("theme") or {}).get("logo")
        title = (d.get("theme") or {}).get("title") or {}
        return {"name": self.name, "title": {"text": title.get("text") or self.name, "accent": title.get("accent")}, "version": p.version if p else None, "error": self.error, "zipTemp": in_zip_temp(),
                "frozen": frozen(), "theme": theme, "logo": data_url(p.root / logo) if p and logo else None,
                "links": sorted(d.get("links") or {}), "text": self.text, "org": ORG,
                "credits": [{k: c.get(k) for k in ("name", "what", "license", "url")} | {"notice": bool(c.get("notice"))}
                            for c in d.get("credits") or []]}

    def status(self):
        if self.product is None:
            return {"ok": False, "code": 2, "error": self.error}
        st = self._json(["status", "--quick"])
        game = st.get("game") or {}
        self._found = bool(st.get("ok") and game.get("found"))
        self._folders = {f for f in (game.get("path"), (st.get("build") or {}).get("path")) if f}
        self._game = game if self._found else None
        return st

    def play(self):
        """PLAY (#52): start the target game, through Steam when it has a Steam app id (so Steam's own launch runs),
        else its exe in its folder. Refused while anything runs here or the game already runs; the page also greys it
        out until the core is installed. Returns whether it started."""
        g, p = getattr(self, "_game", None), self.product
        if p is None or not g or self._proc is not None or games.game_running(g["exe"]):
            return False
        app = p.target_game.get("steamAppId")
        if app:
            os.startfile(f"steam://rungameid/{int(app)}")
        else:
            exe = Path(g["path"]) / g["exe"]
            if not exe.is_file():
                return False
            subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True)
        self._say(f"> play: {g['title']}")
        return True

    def locate(self, gid):
        """Locate...: a folder the player picks for a game of the product, remembered by `nsm-install locate` (DESIGN
        #14). Returns the command's result, or None when nothing was picked."""
        if self.product is None or gid not in self.product.games:
            return None
        g = self.product.games[gid]
        key = "locate.pickTarget" if gid == self.product.target else "locate.pickSource"
        folder = dialogs.pick_folder(self.t(key, game=g["name"], exe=g["exe"]))
        if not folder:
            return None
        out = self._json(["locate", gid, folder])
        self._say(f"> locate {gid} {folder}: " + ("found" if out.get("ok") else out.get("error") or "failed"))
        return out

    def art(self, gid):
        """Steam's wide picture of a game on this PC as a data: URL, or None (from Steam's own cache, never shipped;
        a game never installed has none: the page shows a placeholder)."""
        if self.product is None or gid not in self.product.games:
            return None
        f = games.steam_art(self.product.games[gid])
        return data_url(f) if f else None

    def busy(self):
        return self._proc is not None

    def plan(self, units, parts=None):
        """What installing units would do, nothing written or built (install --dry-run): its "removals" are the packs
        it would leave behind that this release doesn't work with (DESIGN #21), for the page to list before it starts;
        a pick of parts that isn't playable comes back refused (code 11, #50). parts: {pack: [part ids]}."""
        return self._no_game() or self._json(["install", *units, "--dry-run", *parts_args(parts)])

    def install(self, units, accept_removals=False, parts=None):
        """Install (and build) units, streaming progress events to the page; ends with onDone(result). accept_removals:
        the player saw the packs left behind and went on (DESIGN #21)."""
        # packaged, built files are hard linked from the build, not copied (REmix #194: 2 MB written, not 1.4 GB); a
        # build on another drive than the game falls back to copies, and a step never rewrites a linked file in place
        link = ["--link"] if frozen() else []
        accept = ["--accept-removals"] if accept_removals else []
        return self._no_game() or self._start(["install", *units, "--events", "--cancel-on-stdin", *link, *accept,
                                                *parts_args(parts)])

    def uninstall(self, units):
        return self._no_game() or self._start(["uninstall", *units, "--json"])

    def reframework_check(self):
        """REFramework in the game, and a download of it found in Downloads: nothing written, never online."""
        return self._no_game() or self._json(["reframework", "--check"])

    def reframework_pick(self):
        """A REFramework download the player picks (its release zip, or the file itself), starting in Downloads."""
        if self.product is None or not self.product.reframework:
            return None
        from nsm_installer.reframework import downloads_folder
        spec = self.product.reframework
        return dialogs.pick_file(self.t("reframework.pickTitle", asset=spec["asset"]),
                                 [(f"REFramework ({spec['asset']}, {spec['file']})", f"*.zip;{spec['file']}"),
                                  ("*.*", "*.*")], downloads_folder())

    def reframework(self, path=None):
        """Install REFramework from the player's download: path, else the one found in Downloads."""
        return self._no_game() or self._start(["reframework", *([path] if path else []), "--json"])

    def remove_everything(self):
        """Uninstall the whole mod with its player data, then delete every build and the remembered settings: the tool
        leaves nothing (`remove-everything`, issue #15)."""
        return self._no_game() or self._start(["remove-everything", "--json"])

    def delete_build(self, unit):
        """Delete Build data: a unit's build and stamp (`delete-build`); only a unit of the product, never an option."""
        if self.product is None or self.product.unit(str(unit)) is None:
            return {"ok": False, "code": 2, "error": f"{unit!r} is not a unit of {self.name}"}
        return self._no_game() or self._start(["delete-build", str(unit), "--json"])

    def clear_cache(self):
        """Clear: the steps' cache only (`clear-cache`, issue #25); the next build is slower, nothing else changes."""
        return self._no_game() or self._start(["clear-cache", "--json"])

    def move_data(self):
        """The build data's Change...: a folder the player picks, the data moved into <it>/<dataFolder> (`move-data`,
        REmix #472). None when nothing was picked, False when something else runs; the result comes as onDone."""
        if refused := self._no_game():
            return refused
        if self._proc is not None:
            return False
        folder = dialogs.pick_folder(self.t("space.pickFolder", folder=self.product.data_folder))
        if not folder:
            return None
        return self._start(["move-data", folder, "--json"])

    def cancel(self):
        with self._lock:
            if self._proc and not isinstance(self._proc, bool) and self._proc.stdin:
                try:
                    self._proc.stdin.write("cancel\n")
                    self._proc.stdin.flush()
                except OSError:
                    pass
        return True

    def get_log(self):
        return "\n".join(self._log[-4000:])

    def report(self, shown):
        """The window check (self_check): what the page shows once it has drawn the games."""
        self.shown = shown
        self.drawn.set()
        return True

    def open(self, what):
        """Something we name, never an address from the page: a product link by key, REFramework's page, the org's
        page, a credit's page or notice, a game's store page, or the game's or build's folder in Explorer."""
        p = self.product
        d = p.d if p else {}
        kind, _, arg = str(what).partition(":")
        url = None
        if kind == "link":
            url = (d.get("links") or {}).get(arg)
        elif kind == "reframework" and p and p.reframework:
            url = p.reframework["page"]
        elif kind == "org":
            url = ORG["url"]
        elif kind == "store" and p and arg in p.games:
            url = p.games[arg].get("storeUrl")
        elif kind == "shop" and p:
            url = shop_url(p, arg)
        elif kind in ("credit", "notice") and arg.isdigit() and int(arg) < len(d.get("credits") or []):
            c = d["credits"][int(arg)]
            if kind == "credit":
                url = c.get("url")
            elif c.get("notice") and (p.root / c["notice"]).is_file():
                os.startfile(p.root / c["notice"])
                return True
        elif kind == "folder" and arg in self._folders and Path(arg).is_dir():
            os.startfile(arg)
            return True
        if url and url.startswith("https://"):
            webbrowser.open(url)
            return True
        return False

    # ---- runs ---------------------------------------------------------------------------------------------------
    def _start(self, args):
        return self._start_steps([args], events="--events" in args)

    def _start_steps(self, steps, events=False):
        with self._lock:
            if self._proc is not None:
                return False
            self._proc = True        # taken until the thread has its process
        threading.Thread(target=self._run, args=(steps, events), daemon=True).start()
        return True

    def _run(self, steps, events):
        result = None
        try:
            for args in steps:
                self._say("> nsm-install " + " ".join(args))
                proc = subprocess.Popen(cli() + args + self._common(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                        bufsize=1, creationflags=NO_WINDOW)
                with self._lock:
                    self._proc = proc
                err = threading.Thread(target=lambda: [self._say(line.rstrip()) for line in proc.stderr], daemon=True)
                err.start()
                out = []
                for line in proc.stdout:
                    if events and line.startswith("{"):
                        try:
                            e = json.loads(line)
                        except ValueError:
                            self._say(line.rstrip())
                            continue
                        if e.get("event") == "result":
                            result = e
                        else:
                            self._js("onEvent", e)
                    else:
                        out.append(line)
                code = proc.wait()
                err.join(5)
                if not events:
                    try:
                        result = json.loads("".join(out))
                    except ValueError:
                        result = {"ok": False, "code": code, "error": "".join(out).strip()[-800:]
                                  or f"the installer stopped (exit {code})"}
                if result is None:
                    result = {"ok": code == 0, "code": code, "error": None if code == 0 else f"exit {code}"}
                if not result.get("ok") and result.get("code") != 4:     # 4: not installed, fine in a removal
                    break
        except Exception as e:      # never leave the page waiting
            result = {"ok": False, "code": 1, "error": f"{type(e).__name__}: {e}"}
        finally:
            with self._lock:
                self._proc = None
        self._js("onDone", result)

    def closing(self):
        """The window is gone: cancel a running install (closing its stdin does it) and let it take its files back."""
        with self._lock:
            proc = self._proc if not isinstance(self._proc, bool) else None
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(60)
            except subprocess.TimeoutExpired:
                pass


def _html(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


class Page(BaseHTTPRequestHandler):
    """Our page and its calls, for our own window only (the run's key, our own host and origin)."""
    api = key = origin = None

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", kind="application/json"):
        try:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:     # the window closed while we answered
            pass

    def _ours(self, key):
        """Our host, our origin (when the browser names one) and the run's key: else refused."""
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return (host == self.origin.split("//", 1)[1] and (origin is None or origin == self.origin)
                and hmac.compare_digest(key or "", self.key))

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/":
            if not self._ours((q.get("k") or [""])[0]):
                return self._send(403, f"{self.api.name}: open {self.api.name} to see this window".encode("utf-8"),
                                  "text/plain; charset=utf-8")
            page = page_source().replace("__NSM_TITLE__", _html(self.api.name)).replace("__NSM_KEY__", self.key)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        if url.path == "/api/_poll" and self._ours(self.headers.get("X-NSM-Key")):
            events, n = self.api.poll(int((q.get("since") or ["0"])[0]))
            return self._send(200, json.dumps({"events": events, "next": n}).encode("utf-8"))
        if url.path == "/api/_ping" and self._ours(self.headers.get("X-NSM-Key")):
            return self._send(200, b'{"ok": true}')
        self._send(404, b"")

    def do_POST(self):
        name = self.path.split("/api/", 1)[1] if self.path.startswith("/api/") else ""
        if not self._ours(self.headers.get("X-NSM-Key")) or name not in Api.CALLS:
            return self._send(403, b"")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            args = json.loads(self.rfile.read(n) or b"{}").get("args", []) if n < 1 << 20 else None
            result = getattr(self.api, name)(*args)
        except Exception as e:      # the page always gets an answer
            result = {"ok": False, "code": 1, "error": f"{type(e).__name__}: {e}"}
        self._send(200, json.dumps(result).encode("utf-8"))


def serve(api, key=None):
    """A server for the page on 127.0.0.1 (a port Windows picks), not yet serving: (server, the page's address)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    server.daemon_threads = True
    port = server.server_address[1]
    Page.api, Page.key, Page.origin = api, key or secrets.token_urlsafe(24), f"http://127.0.0.1:{port}"
    return server, f"{Page.origin}/?k={Page.key}"


def edge():
    """msedge.exe (part of Windows 10 and 11), or None."""
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
                    path = winreg.QueryValue(k, None)
                    if path and Path(path).is_file():
                        return path
            except OSError:
                pass
    except ImportError:
        pass
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        path = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and path.is_file():
            return str(path)
    return shutil.which("msedge")


def open_window(url):
    """Our page in an Edge app window, or the default browser without Edge."""
    browser = edge()
    if browser:
        subprocess.Popen([browser, f"--app={url}", f"--window-size={SIZE}", "--no-first-run",
                          "--no-default-browser-check"], creationflags=NO_WINDOW)
    else:
        webbrowser.open(url)


def running_file(api):
    """{"port", "key", "pid"} of this mod's running window."""
    who = api.product.id if api.product else "nsm"
    return Path(tempfile.gettempdir()) / f"nsm-{who}-window.json"


def already_running(api):
    """The running window's address when this mod's window is already open (its running file answers), else None."""
    try:
        r = json.loads(running_file(api).read_text(encoding="utf-8"))
        c = http.client.HTTPConnection("127.0.0.1", int(r["port"]), timeout=2)
        c.request("GET", "/api/_ping", headers={"X-NSM-Key": r["key"], "Host": f"127.0.0.1:{r['port']}"})
        if c.getresponse().status == 200:
            return f"http://127.0.0.1:{r['port']}/?k={r['key']}"
    except (OSError, ValueError, KeyError):
        pass
    return None


def watch(api, server, started):
    """End the program once the window is gone: no ask for CLOSE_AFTER seconds (or none at all in FIRST_ASK)."""
    while True:
        time.sleep(2)
        last = api.last_ask
        if (last is None and time.time() - started > FIRST_ASK) or (last and time.time() - last > CLOSE_AFTER):
            api.closing()
            server.shutdown()
            return


def self_check(api, url, timeout=90, size=SIZE, check="1"):
    """The page drawn by Edge with no window (headless, its own empty profile) reports what it shows (report): the
    window itself tested, not only the command line (REmix #428). Returns {"seconds", "edge", ...what the page
    reported}; {"edge": None} without Edge on this PC. check "install:<units>": those packs ticked and Install
    pressed first (a test of what Install shows: the packs it would leave behind, #48)."""
    t0, browser = time.time(), edge()
    shown = {"text": "(no Edge on this PC)"}
    if browser:
        # Edge's helper processes can hold the profile a while after it is killed (CI, 2026-12-03): leave the rest
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            proc = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run",
                                     f"--window-size={size}", f"--user-data-dir={profile}", url + "&check=" + check],
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            api.drawn.wait(timeout)
            shown = api.shown or {"text": f"(the page didn't draw in {timeout} s)"}
            proc.kill()
            proc.wait(30)
            time.sleep(2)       # Edge's helpers let go of the profile folder
    return {"seconds": round(time.time() - t0, 1), **shown, "edge": browser}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nsm-window", description=__doc__.split("\n")[0])
    ap.add_argument("--product", default=os.environ.get("NSM_PRODUCT") or "nsm-product.json",
                    help="the mod's nsm-product.json (or its folder)")
    ap.add_argument("--dev", action="store_true", help="a dev checkout's run: dev-only packs too")
    ap.add_argument("--check", metavar="FILE", default=os.environ.get("NSM_WINDOW_CHECK"),
                    help="draw the page in headless Edge and write what it shows to FILE as JSON (the release check)")
    a = ap.parse_args(argv)
    product = Path(a.product)
    api = Api(product / "nsm-product.json" if product.is_dir() else product, dev=a.dev)
    dialogs.TITLE = api.name
    if not a.check and (url := already_running(api)):
        # the window is open: bring it to the front rather than open a second one on the same run (REmix, SJ
        # 2026-11-30); only when it can't be found (closed, the program still finishing) is the page opened again
        if not dialogs.bring_to_front():
            open_window(url)
        return 0
    server, url = serve(api)
    running = running_file(api)
    if a.check:
        def check():
            out = self_check(api, url)
            Path(a.check).write_text(json.dumps(out, indent=1), encoding="utf-8")
            server.shutdown()
        threading.Thread(target=check, daemon=True).start()
    else:
        try:
            running.write_text(json.dumps({"port": server.server_address[1], "key": Page.key, "pid": os.getpid()}),
                               encoding="utf-8")
        except OSError:
            pass
        threading.Thread(target=watch, args=(api, server, time.time()), daemon=True).start()
        open_window(url)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        if not a.check:
            try:
                if json.loads(running.read_text(encoding="utf-8")).get("pid") == os.getpid():
                    running.unlink()
            except (OSError, ValueError):
                pass
    return 0
