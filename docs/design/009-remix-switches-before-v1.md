---
number: 9
title: "REmix switches to nsm-installer before its v1 release; the installer starts as a move of REmix's code."
status: current
---
# DESIGN #9: REmix switches to nsm-installer before its v1 release; the installer starts as a move of REmix's code.

REmix had no public release (v1 open, only a draft test build), so no player has its old install records
(`reframework/data/remix/installed/*.json`) and nsm-installer needs no code to convert them; its records' format and
place are designed fresh. To keep v1's risk small, `nsm-installer` starts as a copy of REmix's installer
(`src/installer/remix_install/`, the runner in `src/installer/`, `tools/release/`), with REmix's specifics turned into
product-file data, not a rewrite; REmix's installer checks (`tools/check/install_check.py` and its cases) move with it
and pass here before REmix switches. A note in the code names the REmix commit it came from; REmix's git history is
not carried. Dev installs on SpeakingJake's and JungleJim911's PCs are uninstalled the old way, then reinstalled.
Decided 2026-12-03 (SpeakingJake).

## Rejected
Switching after v1: zero risk to v1, but a converter from REmix's records to nsm's on every player's PC, kept forever.
A fresh rewrite: slower and loses REmix's tested behaviour.

## Why
The cheapest moment to switch is before anyone has installed it.
