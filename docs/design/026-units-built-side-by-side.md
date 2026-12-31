---
number: 26
title: "Units built side by side: one scheduler over every unit's steps, waits between units by records or measured, longest chain first."
status: current
---
# DESIGN #26: Units built side by side.

Issue #82 (and #78). One unit's steps already run side by side (#13), but a unit's last steps wait for each other, so
most processors stand idle at the end of every unit. A product turns this on with `build.together`; `jobs` is then the
number of steps at once over all units. What it does: `docs/build-steps.md`, "Side by side". The code: `building.py`,
moved out of `steps.py` (`UnitBuild` runs one unit's steps, `_Schedule` decides which starts when).

- **Order stays the rule.** Units keep the order they would be built in, and a step waits for a step of an earlier unit
  exactly when a single unit's step would wait for an earlier one: either reads, lists or writes what the other writes.
  Nothing known means it waits for that whole unit, so a mod that never recorded `across` builds as before.
- **Wrong records cost time, never a wrong file.** After the build, a step that used another unit's file before it was
  made or changed runs again on its own.
- **Longest chain first.** A long unit late in the order would otherwise start last and end alone.
- **Off by default**, for it needs `writes` on every step and the reference build's `across` to gain anything.

## Rejected
- **A process per unit:** the build lock, the look at what changed in the whole build and the meter are one build's;
  two processes can't tell whose step wrote a file.
- **A second number for units at once:** the number of steps is what loads the PC; which units they are of isn't.
