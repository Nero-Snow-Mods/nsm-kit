---
number: 8
title: "A mod customises its installer only through a data-only nsm-product.json."
status: current
---
# DESIGN #8: A mod customises its installer only through a data-only `nsm-product.json`.

The product file is checked against a schema. **Fixed by nsm-kit:** the window's layout and flows (install, repair,
uninstall, status, cancel, undo on failure), the safety rules (manifests, never overwriting a changed file, the
game-running lock), Nero Snow Mods' name in the window (a link to the org's GitHub later), offline only. **Per mod:**
identity (name, version, logo, accent colours defaulting to REmix's look, links); target game (exe, Steam app id,
other stores such as Epic, manual pick); REFramework (release zip name such as `RE4.zip` / `DMC5.zip`, minimum
build); units: the core (with whether it installs alone: yes for the DMC5 chassis, no for REmix) and each pack's
files, source game and build steps (DESIGN #2); a string table for every label; third-party credits shown in the
window and written into the zip. Decided 2026-12-03 (SpeakingJake).

## Rejected
Code hooks (a mod's Python run inside the installer): could break the safety rules, ties the installer to each mod's
code, and makes a bump-only update (DESIGN #7) risky. A need the file can't express becomes a new option here.

## Why
One engine whose behaviour every mod can rely on; mods differ only in data (the same principle as REmix DESIGN #150).
