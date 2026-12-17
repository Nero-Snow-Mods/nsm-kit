---
number: 24
title: "A build can run chosen steps of a unit: those of them that are stale and the stale steps they wait for; a later step that uses what they rewrote is left not done, so the stamp never says a build is current when it isn't."
status: current
---
# DESIGN #24: A build of chosen steps

Issue #65 (REmix #2734, SpeakingJake 2026-12-17). REmix's merge check builds the packs a branch's changes feed, to
check the shape of the data files they make (REmix DESIGN #424). It could only build a whole pack's stale steps, so a
change to one shared module, or a branch behind main, rebuilt every stale step of several packs (20+ minutes) to check
the data files of two or three. A mod's tool knows which steps it needs; the runner should run only those.

- `steps.build(ctx, only=[step names])`, `engine.build(..., only={unit: [names]})`,
  `nsm-install build <unit> --step UNIT=NAME` (repeated). Names are `product.step_name`, unique in a unit (the
  validator's rule). An unknown name is a usage error; `--full` with `--step` too (a full build is every step).
- **What runs:** of the steps a normal build would run (`plan`'s stale steps, spread as always), the chosen ones and,
  to a fixed point, every stale earlier step one of them waits for (`waits`: by the last records, else the reference
  build's measured waits, else every earlier step). A chosen step that is current doesn't run. Side by side as always.
- **What is left:** the stale steps not chosen keep their records, so they are still stale next time. A step that wasn't
  chosen and reads, lists or writes what a step that ran wrote (`spread` from the steps that ran), or that a run step's
  changed set of files would rerun, is marked not done, with `left` saying why (the stamp's `left`, the report's). The
  next build runs it, and `install --no-build` refuses the unit until then, as after a failed build: the build folder
  really is part old, part new.
- A unit not built yet (or with another stamp format) builds the chosen steps and every step they wait for, by
  the reference build's measured waits (no record yet), its folders emptied as a full build's; every other step is
  left not done (`left`: not built yet). `full` builds every step whatever is chosen.
- **Inputs as built** (`as_built=True`, `--as-built`): the chosen steps run on what earlier steps built last; an
  earlier stale step is added only when its files aren't there (never finished, new, or a file missing). A check of
  what a branch's own change does to one step's output needs no rebuild of steps stale for other reasons (a branch
  behind main, another change). The stamp stays honest without a mark: the earlier step keeps its stale record, and
  `plan` spreads that to the chosen step again, so the next build reruns both.
- The meter's plan lists only the steps that will run.

## Rejected
- **Chosen steps exactly, no dependencies, as the only way:** a step run over an earlier stale step's old files makes
  a result no full build would make; as the default it would hide that. It is the opt-in inputs as built, where the
  earlier step's stale record keeps the chosen one stale too, and files that aren't there still get built.
- **Running the later steps too** (every step the chosen ones feed): that is the whole stale build again in the
  common case (a converter's output read by a final join step), which is what the caller wanted to avoid; a caller
  that wants them names them.
- **Leaving the later steps' records as they were:** once the chosen step is current, nothing would say they read its
  old output: the stamp would call the build current when it isn't.
- **Picking steps by part (`--parts`):** parts are what a player installs (DESIGN #22), and the pick reruns every
  shared step; a check needs single steps.

## Why
A tool that knows which steps it needs (REmix's merge check: the steps a change feeds that write the files it checks)
runs only those, in seconds or minutes instead of a whole pack's stale build, and the build folder stays honest about
what is current.
