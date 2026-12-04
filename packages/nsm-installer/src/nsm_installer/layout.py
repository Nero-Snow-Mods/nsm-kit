"""Where a packaged mod's parts are (DESIGN #20): the player sees the exe, the notices, the few files Windows has to
load beside the exe, and one folder for everything else.

    <Mod>/
      <Mod>.exe                 Python's signed pythonw.exe, renamed
      THIRD-PARTY-NOTICES.txt
      python3XX.dll, vcruntime140.dll, vcruntime140_1.dll, python3XX._pth
      files/app/                the product file and the mod's files
      files/lib/                nsm-installer, the wheels, sitecustomize.py
      files/python/             the standard library's zip, the .pyd files and the DLLs they load

packaged/sitecustomize.py spells the same files/app/ path itself: it runs before anything is imported.
"""
from pathlib import Path

FILES = "files"
APP = f"{FILES}/app"
LIB = f"{FILES}/lib"
PYTHON = f"{FILES}/python"


def top_files(short):
    """What stays beside the exe from Python's embeddable package: Windows loads the exe's DLLs from its own folder,
    and Python finds its ._pth beside its DLL. short is e.g. python314."""
    return [f"{short}.dll", "vcruntime140.dll", "vcruntime140_1.dll"]


def pth(short):
    """The ._pth beside the exe: Python's paths, relative to it (no "." : nothing of ours is at the top)."""
    win = lambda p: p.replace("/", "\\")
    return f"{win(PYTHON)}\\{short}.zip\n{win(PYTHON)}\n{win(LIB)}\nimport site\n"


def app(top):
    return Path(top) / APP


def lib(top):
    return Path(top) / LIB


def python(top):
    return Path(top) / PYTHON
