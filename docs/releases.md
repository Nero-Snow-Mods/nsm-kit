# Releases and keeping mods current

How a package release is made and how it reaches every mod (DESIGN #6, #7, #16).

## Making a release (nsm-kit)
1. On an issue branch: fix or add, then bump `version` in `packages/<package>/pyproject.toml` (patch = fixes only,
   minor = additions, major = the mod must change) and add its section to `packages/<package>/CHANGELOG.md`:

   ```
   ## 0.1.1
   Players affected: yes (an uninstall could leave a safety copy behind).
   - Uninstall removes the safety copy it restored from (#21).
   ```

   The `Players affected:` line is required. Merge the PR as usual.
2. Tag `main` and push the tag: `git tag nsm-installer-v0.1.1 origin/main`, then `git push origin nsm-installer-v0.1.1`.
3. The `release` workflow ([`.github/workflows/release.yml`](../.github/workflows/release.yml)) checks that the tag is
   on `main`, that the version matches `pyproject.toml` and that the changelog has the section
   (`tools/release_check.py`). It runs the tests, then makes the GitHub release with that section as its notes. If it
   fails, delete the tag (`git push origin :refs/tags/<tag>`), fix the problem on `main` and tag again.

## `nsm-pins` (in every mod)
`nsm-pins [requirements.txt]` (installed with `nsm-installer`) finds each nsm-kit pin in the mod's requirements,
reads that package's tags with `git ls-remote --tags` (no token) and prints each pin's state. For each newer
version it also prints that version's changelog section, read from GitHub at the tag. `--no-notes` skips the notes.

| Exit | Meaning |
|---|---|
| 0 | Every pin is current, or only a newer minor / major exists (printed, a warning) |
| 1 | A newer **patch** of a pinned version exists: the mod's release step refuses to build |
| 2 | A pin isn't a release tag (`<package>-v<x.y.z>`), or the tags couldn't be read |

A mod's release step runs `nsm-pins` first and stops on a non-zero exit (DESIGN #7.3). Exit 2 stops it too, because
the check didn't happen.

## The session-start line for a mod's CLAUDE.md
Add this to each mod's `CLAUDE.md`, in its session-start steps:

```markdown
- **nsm-kit pins (DESIGN #7 in nsm-kit):** run `nsm-pins` (from the repo root, in the mod's venv). If it prints a
  newer version, tell your person what's new (the notes it prints, and whether players are affected). Then search
  this repo's issues for `nsm-kit bump <package>` (`gh issue list --search "nsm-kit bump in:title"`): comment the new
  version on the open one, or open `nsm-kit bump <package> to <x.y.z>` with the notes, linking the release.
  The bump goes through this mod's normal flow: change the pin in requirements.txt, then one real install /
  uninstall run (in REmix: `Needs playtest`). A newer patch blocks this mod's release until the bump lands.
  Exit 2 means the check didn't run (offline, or a pin that isn't a release tag): say so, don't skip it silently.
```

The mod's own workflow decides the labels, owner and board column; the line only says to log the bump and how to find
an existing one.
