---
number: 5
title: "The repo is nsm-kit; packages are nsm-<thing>."
status: current
---
# DESIGN #5: The repo is `nsm-kit`; packages are `nsm-<thing>`.

nsm = Nero Snow Mods. The first package is `nsm-installer` (import name `nsm_installer`); later ones follow the same
pattern (`nsm-workflow`, an RE Engine package if one is made). Decided 2026-12-03 (SpeakingJake).

## Rejected
`nsm-tools` (reads as CLI utilities, clashes with each mod's `tools/` folder), `nsm-packages` (names how it's built,
and clashes with "packs"), `nsm-components` (reads as UI widgets), `nsm-core` (clashes with a mod's core).

## Why
A kit of parts mods choose from is what it is.
