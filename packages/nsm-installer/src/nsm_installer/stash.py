"""A rerun build step's old files, kept for it to take back (issue #23, from REmix's stash and memo.reuse, REmix #437,
#710, DESIGN #156). When a stale step reruns, the runner moves the files it wrote last time into its own
<data folder>/stash/<unit>/<step n>/ (NSM_STASH) instead of deleting them. The step may move any of them back into the
build (take) when it knows the file would come out the same (its own ledger: the inputs' hashes, its code's); a file moved
back counts as written by the step, like one it made. Whatever is still in the stash when the step ends is deleted.

A step in another language does the same with a rename: from %NSM_STASH%\\<path> to %NSM_BUILD%\\<path>."""
import os
from pathlib import Path

from nsm_installer import files as F


def path(rel):
    """Where the last build's copy of a build file (relative to the build, posix) waits, or None: not in the stash, or
    not run by the runner (no NSM_STASH)."""
    stash = os.environ.get("NSM_STASH")
    if not stash:
        return None
    p = F.long(Path(stash) / rel)
    return p if p.is_file() else None


def take(rel):
    """Move the last build's copy of rel back into the build, unchanged (same bytes, same time); True when it did."""
    src, build = path(rel), os.environ.get("NSM_BUILD")
    if src is None or not build:
        return False
    dest = F.long(Path(build) / rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dest)
    return True
