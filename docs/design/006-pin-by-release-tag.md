---
number: 6
title: "Mods pin each package by release tag in requirements.txt; the repo is a uv workspace for development."
status: current
---
# DESIGN #6: Mods pin each package by release tag in `requirements.txt`; the repo is a uv workspace for development.

A mod's `requirements.txt` names `nsm-installer @ git+https://github.com/Nero-Snow-Mods/nsm-kit@nsm-installer-v<x.y.z>#subdirectory=packages/nsm-installer`;
its packager puts that exact version in the player's zip. Each package has its own version and tags
(`<package>-v<major>.<minor>.<patch>`: patch = fixes only, minor = additions, major = the mod must change). Developing
against a local checkout: `pip install -e`. Inside the repo, a uv workspace (`packages/*`) runs tests. Decided
2026-12-03 (SpeakingJake).

## Rejected
Git submodules (empty folders after clone, pins that drift: the DMC5 packs' chassis pins already differ); PyPI (a
public listing to maintain for a library only our mods use); Lerna/npm (for JavaScript; everything here is Python).

## Why
Works with the `pip install -r requirements.txt` both projects already use, and an update is a deliberate one-line
change in the mod.
