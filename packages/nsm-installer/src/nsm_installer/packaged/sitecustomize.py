"""<Mod>.exe's start (DESIGN #4): the packaged installer is Python's own embeddable package, its signed pythonw.exe
renamed to the mod's name. The packager (issue #4) puts this file in files/lib/ (DESIGN #20), where Python runs it
(found through the ._pth file, with `import site`) before anything else, and here it hands the start to
nsm_installer.launch: no arguments opens the window, a command runs the command line, `run <script>` one of the mod's
scripts. Python reads a first argument starting with "-" as its own option before this file runs, so our commands never
start with one.
Moved from REmix's tools/release/sitecustomize.py (REmix main 8dc7f3cf): the mod is any exe with
files/app/nsm-product.json beside it, not REmix.exe by name. Not imported from the package: it is a file the packager
copies. files/app is nsm_installer.layout.APP, spelled here because nothing is imported yet."""
import os
import sys

_here = os.path.dirname(sys.executable)
if (not os.path.basename(sys.executable).lower().startswith("python")
        and os.path.isfile(os.path.join(_here, "files", "app", "nsm-product.json"))):
    sys.frozen = True           # what our code checks for "the packaged app" (as under PyInstaller, REmix #1898)
    # Only the package's own folders (#39): site has already added the player's user site-packages
    # (%APPDATA%\Python\Python3XY\site-packages, which the ._pth can't turn off), where their own numpy or Pillow
    # would be found before ours in files/lib. Whatever isn't under files/ goes, and site adds nothing more.
    import site
    site.ENABLE_USER_SITE = False
    _files = os.path.normcase(os.path.join(_here, "files")) + os.sep
    sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p)).startswith(_files)]
    sys.argv = [sys.executable] + sys.orig_argv[1:]
    code = 1
    try:
        from nsm_installer import launch
        launch.start()
        code = 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        # what the run registered for its end, as Python's own exit would run it: os._exit below skips it (REmix #1904)
        try:
            import atexit
            atexit._run_exitfuncs()
        except BaseException:       # never stops the exit
            pass
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (AttributeError, OSError, ValueError):
                pass
        os._exit(code)      # never on into Python's own start: the exe is only ever the mod's installer
