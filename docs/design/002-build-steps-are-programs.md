---
number: 2
title: "A mod's build steps are programs that print @@nsm progress lines; the installer never imports a mod's code."
status: current
---
# DESIGN #2: A mod's build steps are programs that print `@@nsm` progress lines; the installer never imports a mod's code.

A pack built on the player's PC from their own games is a list of steps in the product file: each a command line plus
the files it reads and writes. The installer runs each as its own process, reads `@@nsm {...}` JSON progress lines
from its output (REmix's `@@remix` markers, renamed; REmix DESIGN #100), weights the bar by measured step times, reruns
only steps whose inputs changed (REmix DESIGN #70), cancels, and takes back a failed run's writes. A step may be any
language: REmix's Python steps, the DMC5 mods' .NET converters (`KHSoraForge`, `DmCDanteForge`). Decided 2026-12-03
(SpeakingJake).

## Rejected
Steps as Python plugins the installer imports: simpler for REmix, but the .NET converters would need Python wrappers,
a crashing step could take the installer down, and it keeps the installer tied to each mod's code (REmix's
`pack_build.py` imports its converter pipeline today).

## Why
The mods' converters are in different languages; a process boundary with a small text protocol serves all of them,
and the progress protocol already exists and is tested in REmix.
