---
number: 7
title: "Fixes reach every mod by a session-start check, a release gate and a bump issue."
status: current
---
# DESIGN #7: Fixes reach every mod by a session-start check, a release gate and a bump issue.

1. Releases follow DESIGN #6's version meaning; each tag's notes say what was fixed and whether players are affected.
2. `nsm-pins` (in `nsm-installer`) reads a mod's `requirements.txt` and compares its pins with nsm-kit's latest tags.
   Each mod's CLAUDE.md runs it at session start; the Claude tells its person what's new and logs (or comments on) a
   bump issue in that mod, which goes through the mod's normal flow (in REmix a build change: `Needs playtest`).
3. Each mod's release step refuses to build while a newer **patch** of a pinned package exists; a newer minor or
   major only warns.

Decided 2026-12-03 (SpeakingJake).

## Rejected (for now)
Bump PRs opened automatically in each mod by nsm-kit's release workflow: needs a cross-repo token or GitHub App and
each PR still needs a playtest; add it if the session check proves too easy to ignore.

## Why
Bug fixes should reach every mod with little effort, and no mod should ship a bug nsm-kit already fixed, while every
installer change a player gets is still tested in that mod.
