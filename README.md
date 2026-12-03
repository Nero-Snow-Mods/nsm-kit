# nsm-kit

Shared parts for [Nero Snow Mods](https://github.com/Nero-Snow-Mods)' game mods: one repo of Python packages that each
mod pins and uses, so a fix made once reaches every mod.

| Package | What | State |
|---|---|---|
| [`nsm-installer`](packages/nsm-installer/) | The player installer: finds the game, checks REFramework, builds packs from the player's own games, installs, repairs and uninstalls, in one branded window; and `nsm-package`, which makes each mod's portable zip | Engine, product file, finding games, build steps, window and packager done |

Every mod ships its **own** installer, branded and configured by a data-only product file (`nsm-product.json`), with
the same window, rules and behaviour for players across all our releases. First users: Resident Evil REmix (RE4),
then JungleJim911's DMC5 character mods.

## Using a package in a mod
Pin a release tag in the mod's `requirements.txt`:

```
nsm-installer @ git+https://github.com/Nero-Snow-Mods/nsm-kit@nsm-installer-v0.1.0#subdirectory=packages/nsm-installer
```

Each package has its own version and tags (`<package>-v<major>.<minor>.<patch>`): a patch is fixes only, a minor adds
things, a major needs changes in the mod. Run `nsm-pins` in the mod to see newer releases and their notes; how releases
are made and the line each mod's `CLAUDE.md` adds: [docs/releases.md](docs/releases.md). While developing against a local checkout: `pip install -e <path>/packages/nsm-installer`.

## Working on nsm-kit
A [uv](https://docs.astral.sh/uv/) workspace: `uv sync --all-packages`, then `uv run pytest`. Decisions and why are in
[`docs/design/`](docs/design/INDEX.md); work items are GitHub Issues. Claude sessions read [`CLAUDE.md`](CLAUDE.md).

## License
MIT ([LICENSE](LICENSE)). The mods that use these packages keep their own licenses.
