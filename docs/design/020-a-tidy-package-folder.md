---
number: 20
title: "A packaged mod's top folder holds the exe, the notices, the files Windows loads beside the exe, and files/: Python's runtime, lib/ and app/ go under files/."
status: current
---
# DESIGN #20: A tidy package folder: the exe, the notices, and files/ for the rest.

REmix's zip had 38 items at its top (Python's .pyd files and DLLs, its zip, sitecustomize.py, `__pycache__`, app/,
lib/): a player had to hunt for the exe among them. Now the top holds `<Mod>.exe`, `THIRD-PARTY-NOTICES.txt`, the
four files that have to be there (`python3XY.dll` and the two `vcruntime140` DLLs, which Windows loads from the exe's
own folder, and `python3XY._pth`, which Python finds beside its DLL), and one folder:

- `files/python/`: the rest of Python's embeddable package. A .pyd's DLLs (OpenSSL, libffi, SQLite) are found beside
  it, so they move with it; tested with ssl, sqlite3, ctypes, lzma and asyncio.
- `files/lib/`: nsm-installer, the wheels and sitecustomize.py (Python imports it from any path in the ._pth).
- `files/app/`: the product file and the mod's files, as before under app/.

The ._pth names `files\python\python3XY.zip`, `files\python` and `files\lib`; the top itself is no longer on the path.
`nsm_installer.layout` holds the layout for the packager, the launcher and the tracer; packaged/sitecustomize.py spells
`files/app` itself, as it runs before anything is imported. Decided 2026-12-04 (SpeakingJake: "make it a little
cleaner for players to see and find the right exe", issue #37).

## Rejected
- **A launcher exe of our own, so the top is one exe and one folder**: an exe we build is what antivirus and mod sites
  flag (DESIGN #4), and the exe must stay the PSF's signed pythonw.exe.
- **Python's DLLs under files/ too, found through a manifest or PATH**: the exe's own imports are resolved before any
  of our code runs, and editing the exe's manifest breaks its signature.
- **app/ and lib/ at the top, only Python's files moved**: still three folders a player has to read past; one folder
  says "not this".

## Why
The exe should be the obvious thing to run when a player opens the zip, for every mod, and the layout is the
packager's alone: a mod's code reads its files from the product root, wherever that is.
