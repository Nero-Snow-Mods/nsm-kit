"""The @@nsm progress protocol (DESIGN #2, #15): the lines a build step prints on stdout for the installer, which reads
them off the step's output instead of logging them. Moved from REmix's src/converter/pipeline/progress.py (REmix main
8dc7f3cf, its @@remix markers, REmix DESIGN #100), with "read" and "listed" added. docs/build-steps.md is the protocol
for a step in any language (a .NET converter prints these lines with Console.WriteLine).

A line is "@@nsm " and one JSON object, alone on its line, flushed:

    @@nsm {"items": 2300, "what": "textures"}      # 2,300 more textures to do in this step (totals add up)
    @@nsm {"tick": 1, "what": "textures"}          # one more done
    @@nsm {"read": ["C:/.../ui2121.gui.12"]}       # files the step read (absolute, or relative to its folder)
    @@nsm {"listed": ["C:/.../natives/x64/ui"]}    # folders it listed (a step that globs one depends on its files)
    @@nsm {"wrote": ["C:/.../app/cache/a.json"]}   # files it wrote in the product's own folder (#72)

A Python step uses this module (items, tick, read); outside a build (NSM_PROGRESS unset) items and tick print nothing,
so a hand run's output stays as it was. Unknown keys are ignored, so a newer step runs under an older installer."""
import json
import os
import sys

MARK = "@@nsm "


def say(fields, always=False):
    """Print one @@nsm line (only in a build, NSM_PROGRESS set, unless always)."""
    if always or os.environ.get("NSM_PROGRESS"):
        out = sys.__stdout__ or sys.stdout
        out.write(MARK + json.dumps(fields) + "\n")
        out.flush()


def items(n, what):
    """n more items of this kind to do in this step."""
    if n:
        say({"items": n, "what": what})


def tick(what, n=1):
    """n more items of this kind done."""
    if n:
        say({"tick": n, "what": what})


def read(paths):
    """Files this step read, beyond the ones its product file entry declares (DESIGN #15)."""
    if paths:
        say({"read": [os.path.abspath(os.fspath(p)) for p in paths]})


def parse(line):
    """The line's fields, or None for an ordinary output line (or a marker that isn't one JSON object)."""
    if not line.startswith(MARK):
        return None
    try:
        fields = json.loads(line[len(MARK):])
    except ValueError:
        return None
    return fields if isinstance(fields, dict) else None
