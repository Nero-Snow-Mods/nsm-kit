---
number: 25
title: "A file of the mod's own whose name another mod may use: left alone with a plain notice of what the player goes without, known as ours by a text in it, its log removed with the mod."
status: current
---
# DESIGN #25: A file of the mod's own whose name another mod may use.

Issue #68 (first user: Resident Evil REmix, a proxy DLL in the game's top folder; its #3012, SpeakingJake's yes
2026-12-21). A game loads some DLLs by name from its own folder, so two mods can want the same file there. `ifAbsent`
(#28) already installs such a file only where nothing is, lets the rest of the mod in, and hands it over once another
mod changes it. Added for every mod:

- **`"to": "."`** is the game's own folder; its files are recorded by their plain name.
- **`without`** (on an `ifAbsent` item): one plain sentence, what the player goes without while another mod's copy is
  there. The window, `status` and the install (a dry run too) say it as a **notice** (`notices` in the JSON), before
  the first install as well. It is never a problem: nothing is broken and nothing needs doing.
- **`ours`** (on an `ifAbsent` item): a text inside the file that no other mod's copy has, such as an export's name. A
  copy holding it is this mod's own with or without a record: replaced on install, removed on uninstall, no notice.
- **`needed`** (on an `ifAbsent` item, #70): the mod can't run beside another mod's copy. An install refuses before
  anything is built or written, `--force` or not, and says so with `without` as what to do; `status` lists it as a
  problem; an uninstall works as ever. One value, so a mod turns it on with the release that starts to need the file.
- **`logs`** (product): what the mod writes that nobody keeps. Deleted when the whole mod is uninstalled, purge or not,
  also inside `playerData`; never a changed file the player keeps. A pattern with a wildcard must be inside
  `ownFolders` or `playerData`, so it can't reach another mod's files.

`--force` never replaces another mod's copy of an `ifAbsent` file, as before.

## Rejected
- **Refusing the install, or `--force` with a safety copy (DESIGN #13's rule for other files):** the first loses the
  whole mod over one optional piece, the second breaks the other mod.
- **Chaining to the other mod's DLL (ours loads theirs under another name):** renames another mod's file, and an
  uninstall in the other order breaks one of them.
- **Telling ours from another's by its hash alone:** only the versions this release knows would count; a copy from an
  older or newer release with its record lost would be another mod's for good.
- **The version resource (company, product name) as the mark:** a proxy often copies the original's; a text the mod
  picks is as easy and can't be shared by accident.
- **The log as `playerData`:** it stays after an uninstall, which is right for scores and wrong for a log.
- **The notice as one of status's `problems`:** those ask the player to fix something (as `needed` does).
- **`needed` as a warning with the install going on:** the player would build for an hour and get a mod that stays off.

## Why
The player keeps both mods, knows in one sentence what is missing, and an uninstall leaves the game as it was.
