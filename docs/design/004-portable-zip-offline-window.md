---
number: 4
title: "Every mod ships as a portable zip with embedded Python and an offline web-page window."
status: current
---
# DESIGN #4: Every mod ships as a portable zip with embedded Python and an offline web-page window.

REmix's way becomes the standard (REmix DESIGN #62, #124, #284): Python's embeddable package in the zip with
`pythonw.exe` renamed to the mod's name, the window a local page served on 127.0.0.1 and shown in an Edge `--app`
window (default browser without Edge), the command line on the same engine. A mod's build-step programs (DESIGN #2)
ship in the zip. The installer never goes online: REFramework is found in the player's Downloads or picked, links open
the browser (Nexus forbids exes that go online). Decided 2026-12-03 (SpeakingJake).

## Rejected
A single exe (PyInstaller or similar): one tidy file, but such exes often trip antivirus and mod-site flags, part of
why REmix moved away from that route.

## Why
Proven in REmix, safe for Nexus and ModDB, nothing to install in Windows, and a web page is easy to brand per mod.
