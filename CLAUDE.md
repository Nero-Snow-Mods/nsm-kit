# CLAUDE.md

Instructions for any Claude working in nsm-kit (SpeakingJake's or JungleJim911's). This repo is public and MIT.

## Read first
- `README.md` (what this is), `docs/design/INDEX.md` (decisions and why: DESIGN #3 is `docs/design/003-*.md`).
- The mods that use these packages: Resident Evil 4 Remake REmix (`Nero-Snow-Mods/resident-evil-4-remake-remix`, private; public
  releases in `Nero-Snow-Mods/REmix`) and JungleJim911's DMC5 mods (`devil-may-cry-5-remix`, `kh2-sora-in-dmc5`,
  `dmc-dante-in-dmc5`). A package is judged by how well it serves every one of them, not one.

## Workflow (a slim copy of REmix's, DESIGN #10)
1. Work items are GitHub Issues here, on the shared board https://github.com/users/jakej1020/projects/2 (columns
   `Backlog`, `Next`, `In progress`, `Needs playtest`, `Done`). Owner = assignee plus label `sj` or `jj`; none and
   `triage` when unsure. Log new problems as you find them; search first (`gh issue list --search`).
2. **One issue branch per session** (`<sj|jj>/<issue#>-<slug>`), a draft PR with `Closes #n`, never commits to `main`.
   Move the issue to `In progress` when you start.
3. **A PR merges when** `uv run pytest` and CI pass, and, for a change players see (the window, install behaviour),
   after one real install / uninstall run in a game through a mod that uses it, said in the PR.
   **Finishing is merging: the Claude doing the work merges it, unasked.** Once those hold, mark the PR ready
   (`gh pr ready`), merge it (`gh pr merge --merge --delete-branch`), move the issue to `Done`, and switch the
   checkout back to an up-to-date `main`. A task prompt's "stop when tests and CI pass" means stop *after* this merge.
   Don't merge only when the PR still needs the install run (move the issue to `Needs playtest` and say so), or the
   person said not to merge.
4. Decisions go in `docs/design/NNN-<slug>.md` (frontmatter `number`, `title`, `status`; a "Rejected" and a "Why"
   section) and a row in `docs/design/INDEX.md`.
5. **Releases (DESIGN #6, #7, #16):** in the PR, bump the package's `version` in its `pyproject.toml` and add its
   `CHANGELOG.md` section (what was fixed, a `Players affected:` line); after merging, tag `<package>-v<version>` on
   `main` and push the tag; the `release` workflow checks it and makes the release. A patch is fixes only. Details and
   the mods' `nsm-pins` session-start line: `docs/releases.md`.

## Rules
1. **No game content and nothing private.** Nothing extracted or converted from any game, no community-made content,
   nothing copied from the mods' private repos except our own code being moved here.
2. **No mod-specific code in a package (DESIGN #8).** A game, mod or pack is data in the mod's `nsm-product.json`;
   what one mod needs that the product file can't say becomes a new option here, for every mod.
3. **Build steps are programs (DESIGN #2).** The installer runs a mod's steps as processes and reads `@@nsm {...}`
   progress lines; it never imports a mod's code.
4. **Offline and safe (DESIGN #4).** A shipped installer never goes online; it never overwrites a file it didn't write
   or the player changed; every check runs before the first write.
5. **Credit what we use.** Third-party code and tools are listed with their license in the package and in each mod's
   product file credits. Other mods' code is not copied in.
6. **Shell:** every machine is Windows; the Bash tool is Git Bash. Python prints cp1252: set `PYTHONIOENCODING=utf8`;
   open files with `encoding="utf8"`. Scratch goes in your session's scratchpad, never at a drive root.
