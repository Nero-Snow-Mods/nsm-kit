---
number: 1
title: "Each mod ships its own branded installer, built from one shared library."
status: current
---
# DESIGN #1: Each mod ships its own branded installer, built from one shared library.

`nsm-installer` is a library and toolkit; every mod release (REmix, the DMC5 mod) carries its own installer built from
it, with the mod's name, look and units, and Nero Snow Mods' name in the window. Players get the same window, steps
and rules in every release. A game's shared core with packs (DMC5's chassis with Sora and DmC Dante) is one product
with one installer, the shape REmix already has (base plus packs), replacing "each pack ships its own copy of the core
and the newest wins". Decided 2026-12-03 (SpeakingJake, planning session with Claude).

## Rejected
One Nero Snow Mods app that lists and installs every mod: a catalogue, cross-mod updates and one release holding every
mod back, for no player gain now.

## Why
REmix and the DMC5 chassis had each written nearly the same install engine (manifests with hashes, removing only
unchanged files, locks, core plus packs); one library ends the duplication and gives players one experience, while
each mod keeps its own versions, release pages and pace.
