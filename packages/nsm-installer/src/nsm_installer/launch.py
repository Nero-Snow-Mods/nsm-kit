"""The packaged installer's entry point (<Mod>.exe, DESIGN #4): Python's own embeddable package, its signed pythonw.exe
renamed to the mod's name, with sitecustomize.py (nsm_installer/packaged/) handing every start to this module. Moved
from REmix's tools/release/app.py (REmix main 8dc7f3cf); the product file in app/ beside the exe names the mod.

    <Mod>.exe                                   # double-clicked: the installer window (nsm_installer.window)
    <Mod>.exe status | install ... | uninstall ...     # the engine's command line (nsm-install), same options: output
                                                       # goes to the terminal it was started from, or to pipes
    <Mod>.exe run <script.py> [args]            # one of the mod's scripts (a build step, DESIGN #2), relative to app/
    <Mod>.exe run -m <module> [args]            # a module in lib/ or app/ (a traced build step: -m nsm_installer.trace)

A first argument starting with "-" is Python's own option (read before sitecustomize), so no command starts with one.
The exe has no console of its own: started from a terminal it writes to that one; every program it starts gets no
console window either (a flashing terminal "looks extremely sketchy", SJ, REmix #428); a start that fails shows one
message box and leaves the details in %LOCALAPPDATA%/<dataFolder>/<exe>-error.txt.
"""
import ctypes
import json
import os
import runpy
import sys
from pathlib import Path


def app_root():
    """files/app/ beside the exe (packaged: the product file and the mod's files, DESIGN #20), else the current
    folder."""
    if getattr(sys, "frozen", False):
        from nsm_installer import layout
        return layout.app(Path(sys.executable).resolve().parent)
    return Path.cwd()


def run(script, args):
    sys.argv = [str(script)] + list(args)
    sys.path.insert(0, str(Path(script).parent))
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as e:
        code = e.code
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return 1
        return code or 0
    return 0


def run_module(name, args, root):
    """python -m name args, with app/ on the path (as a script's folder is for run)."""
    sys.argv = [name] + list(args)
    sys.path.insert(0, str(root))
    try:
        runpy.run_module(name, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return 1
        return code or 0
    return 0


def attach_console():
    """The exe has no console: with no pipes given (typed in a terminal), write to the terminal it was started from.
    Started from Explorer there is none, and output is dropped."""
    if sys.stdout is not None and sys.stderr is not None:
        return          # pipes from the window or a test: use them
    if os.name == "nt" and ctypes.windll.kernel32.AttachConsole(-1):        # ATTACH_PARENT_PROCESS
        out = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = sys.stdout or out
        sys.stderr = sys.stderr or out
    else:
        sys.stdout = sys.stdout or open(os.devnull, "w")
        sys.stderr = sys.stderr or open(os.devnull, "w")


def full_speed(handle=None):
    """Opt a process (default: this one) out of Windows' power throttling: double-clicked from Explorer, a windowless
    program runs in Windows 11's efficiency mode, several times slower (REmix #1917). A process it starts doesn't
    inherit the opt-out."""
    if os.name != "nt":
        return
    try:
        class Throttle(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_uint32), ("ControlMask", ctypes.c_uint32), ("StateMask", ctypes.c_uint32)]
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        t = Throttle(1, 0x1, 0x0)       # control EXECUTION_SPEED, state off
        k32.SetProcessInformation(k32.GetCurrentProcess() if handle is None else int(handle), 4, ctypes.byref(t),
                                  ctypes.sizeof(t))
    except (OSError, AttributeError):
        pass


def programs_we_start():
    """Every program this process starts runs at full speed too (full_speed), also one that isn't ours and can't ask
    for it. With no console of our own (the window, or a step it runs) it gets none either: a program that wants one
    would open a visible one for a moment (REmix #428). None at all (DETACHED_PROCESS), not a hidden one
    (CREATE_NO_WINDOW): Windows starts a conhost.exe for each hidden one, in efficiency mode, and 20 small programs at
    once took 11 ms a start instead of 1.2. A program that itself starts console programs needs the hidden one, or
    theirs are seen: who starts it says so in its creationflags, which are kept."""
    if os.name != "nt":
        return
    import subprocess
    consoles = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS
    ours = 0 if ctypes.windll.kernel32.GetConsoleWindow() else subprocess.DETACHED_PROCESS
    init = subprocess.Popen.__init__

    def popen(self, *a, creationflags=0, **k):
        init(self, *a, creationflags=creationflags if creationflags & consoles else creationflags | ours, **k)
        full_speed(self._handle)
    subprocess.Popen.__init__ = popen


def main(args=None):
    root = app_root()
    args = sys.argv[1:] if args is None else args
    if args:
        attach_console()
    programs_we_start()
    full_speed()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass
    if (root / "nsm-product.json").is_file():
        os.environ.setdefault("NSM_PRODUCT", str(root / "nsm-product.json"))
    if args[:1] == ["run"]:
        if len(args) < 2 or (args[1] == "-m" and len(args) < 3):
            print(f"usage: {Path(sys.executable).name} run <script.py> | -m <module> [args]", file=sys.stderr)
            return 2
        if args[1] == "-m":
            return run_module(args[2], args[3:], root)
        script = Path(args[1])
        return run(script if script.is_absolute() else root / script, args[2:])
    if args:
        from nsm_installer import cli
        return cli.main(args)
    from nsm_installer import window
    return window.main([])


def error_file():
    """Where a failed start leaves its traceback: %LOCALAPPDATA%/<the product's dataFolder or id>/<exe>-error.txt."""
    folder = "nsm"
    try:
        d = json.loads((app_root() / "nsm-product.json").read_text(encoding="utf-8"))
        folder = d.get("dataFolder") or d.get("id") or folder
    except (OSError, ValueError, AttributeError):
        pass
    return (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / folder
            / f"{Path(sys.executable).stem}-error.txt")


def start():
    """main() for the packaged exe: a start that fails says so once, in a box of ours."""
    try:
        code = main()
    except BaseException as e:
        if isinstance(e, SystemExit):
            raise
        import traceback
        text = traceback.format_exc()
        if sys.stderr:
            print(text, file=sys.stderr, end="")
        elif getattr(sys, "frozen", False) and os.name == "nt":
            # the window failed to start: with no console the player would see nothing at all (REmix #1070)
            log = error_file()
            try:
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(text, encoding="utf-8")
            except OSError:
                log = None
            name = Path(sys.executable).stem
            ctypes.windll.user32.MessageBoxW(
                None, f"{name} could not start.\n\n" + text.strip().splitlines()[-1]
                + (f"\n\nThe details are in {log}" if log else ""), name, 0x10)
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    start()
