---
number: 23
title: "Packs shown and installed as one (groups): one row in the pack list, a page of its packs each with its parts; a group installs piecewise (packs whose source game is found, parts whose needs are met), uninstalls as its installed packs, and is one title in the index; a part's unmet needs are a notice saying what to add."
status: current
---
# DESIGN #23: Groups of packs

Issue #57 (REmix DESIGN #435, #436, SpeakingJake 2026-12-16). REmix's Costume Pack is one thing to a player but is made
from several games: costumes from RE4 (2005) and from RE1 HD, each read from its own game. A player may own one of
those games and not the other, and a costume is worn by a character a player may not have.

- **Each source game's piece stays a pack** (its own record, build, steps, `sourceGame`, `released`): a missing game
  costs only its own pack, and nothing about building or installing a pack changes. A pack names its group
  (`group`); the product's `groups` list each group's `id`, `title`, `order` and `description`. A group has no files,
  record or build of its own.
- **The window** shows a group as one row in the pack list (in the place of its first pack): its title, description,
  what its packs hold, their installed size, one tick and **Choose what to install**. That opens the group's page: its
  packs, each shown as a pack is on the main page (its game's picture, what it holds, size, its game found or where to get it), with its
  parts as ticks under it. A pack is greyed when its game isn't found or none of its parts may go in; a part is
  greyed with a notice naming what it needs (the part's `needs` not met by what is installed: `status`'s `unmet`, the
  engine's titles). Done checks the pick as a dry run (as a pack's page does, DESIGN #22) and Install sends the packs
  ticked there with their parts.
- **The engine installs a group piecewise:** `install <group>` (the window's tick without a page pick, or `all`) takes
  the group's packs this release offers, leaves out each whose source game isn't found, and picks only the parts whose
  `needs` are met by what is installed or being installed; a pack with no such part is left out. What is left out is
  in the report (`skipped`, and the log). Nothing of the group able to go in refuses the install (exit 3, missing). A
  part left out for its needs is remembered in the pack's record (`waiting`) and comes back at a later group install
  once they are met; a part the player unticked stays out. A group's pack named on its own installs as any pack
  (its game needed, its pick checked: exit 11).
- **Uninstall** of a group uninstalls its installed packs.
- **One title:** the index file names each of a group's packs by the group's title, so a mod's boot list shows the
  group once (REmix's loader shows a title once).
- **Hidden, not greyed:** a pack with `released: false` (and a dev-only part) is left out of a player's installer as
  ever, and a group with no pack left out with them (the packager drops it from the product file; status lists only
  groups with a pack shown).
- **A pack's parts page** groups its parts by kind as before; a kind the window's text names (`parts.kind.costumes`:
  "Costumes") is headed so, shown only when the pack has such parts.

## Rejected
- **A group as a unit with files of its own, made of several games:** one record and build for several source games
  means a missing game blocks the others' costumes, and every runner rule (stale steps, sources, picks) would need a
  second kind of unit.
- **The window deciding piecewise what goes in:** the engine already knows needs and games; the window only greys what
  `status` says can't go in now, and the install's own pick is the engine's (DESIGN #22's rule).
- **Counting a pack ticked on the main page as meeting a part's needs on the group's page:** the page would repeat
  the engine's check; the notice says to tick that pack with the group, and the engine's piecewise pick takes it in.
- **A part's unmet needs as a refusal at a group install:** a player with RE4's own characters and not RE3's would lose
  every costume for one they can't wear.

## Why
A player sees one Costume Pack and gets what their PC can use, without a second kind of unit in the runner.
