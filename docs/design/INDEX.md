# Decisions

One note per decision, with the options rejected and why. Cite as DESIGN #n.

| # | Decision |
|---|---|
| [1](001-one-branded-installer-per-mod.md) | Each mod ships its own branded installer, built from one shared library. |
| [2](002-build-steps-are-programs.md) | A mod's build steps are programs that print `@@nsm` progress lines; the installer never imports a mod's code. |
| [3](003-mit-and-public.md) | nsm-kit is MIT-licensed and public. |
| [4](004-portable-zip-offline-window.md) | Every mod ships as a portable zip with embedded Python and an offline web-page window. |
| [5](005-repo-and-package-names.md) | The repo is `nsm-kit`; packages are `nsm-<thing>`. |
| [6](006-pin-by-release-tag.md) | Mods pin each package by release tag in `requirements.txt`; the repo is a uv workspace for development. |
| [7](007-keeping-mods-current.md) | Fixes reach every mod by a session-start check, a release gate and a bump issue. |
| [8](008-data-only-product-file.md) | A mod customises its installer only through a data-only `nsm-product.json`. |
| [9](009-remix-switches-before-v1.md) | REmix switches to nsm-installer before its v1 release; the installer starts as a move of REmix's code. |
| [10](010-slim-remix-workflow.md) | nsm-kit uses a slim copy of REmix's workflow, on the same board. |
| [11](011-engine-moved-from-remix.md) | The install engine is REmix's, moved: a core and packs from the product file, a fresh per-unit record, `nsm-install` with REmix's exit codes, status that works without the game. |
| [12](012-product-file-schema-and-validator.md) | `nsm-product.json` has a JSON Schema and a standard-library validator (`nsm-product validate`). |
| [13](013-safety-copies-newer-wins-shared-files.md) | Not-ours files refused (`--force` keeps a safety copy), changed files refuse an uninstall, no older over newer, shared and never-loose files as data, records in `reframework/data/nsm/<product>/`. |
| [14](014-finding-games.md) | A game is found by a folder given, the remembered pick, Steam, Epic, then the product's folders. |
| [15](015-build-step-runner.md) | The build-step runner is REmix's pack_build as data: a step's reads declared and reported (`@@nsm read`, REmix's tracer), its writes what changed in the build, only stale steps rerun, one at a time, into a build folder on the game's drive. |
| [16](016-changelog-is-the-release-notes.md) | A package's `CHANGELOG.md` section is its release notes; a tag workflow checks and publishes it; `nsm-pins` reads tags by `git ls-remote` and notes from GitHub at the tag. |
| [17](017-the-window.md) | The window is REmix's, moved: one page and server for every mod, branded by the product file (`text`, `theme`, `links`, `credits`); with no target game it opens with Locate... only and refuses every write. |
| [18](018-packaging-is-product-data.md) | The packager is REmix's, moved (`nsm-package`, `nsm-export`): the zip's contents are the product's `package` section, lib/ is credited, the release gate is `nsm-pins`, the packaged window installs with `--link`, every check runs before the zip. |
| [19](019-build-data-commands.md) | Build data commands moved from REmix (`delete-build`, `move-data`); Remove everything is one command (`remove-everything`) that leaves nothing; a build lock keeps them from a running build; the steps' cache has no row of its own. |
| [20](020-a-tidy-package-folder.md) | A packaged mod's top folder is the exe, the notices, the files Windows loads beside the exe, and `files/` (Python's runtime, lib/, app/). |
| [21](021-packs-left-behind.md) | A release names each pack's oldest working version (`worksWithFrom`); an install that leaves an older one out lists it first (exit 10, the window's Continue / Go back) and uninstalls it only after the build succeeded, the player's changed files and data kept; a pack never goes in over an older core. |
| [22](022-parts-of-a-pack.md) | A pack's parts a player picks: steps name their parts, shared steps get the pick (`NSM_PARTS`) and rerun when it changes, the pick is remembered and checked against each part's `needs` (exit 11), the window's Choose what to install page; a step that read or listed another unit's build reruns when it changes. |
| [23](023-groups-of-packs.md) | Groups of packs: one row and a page of its packs with their parts; a group installs piecewise (packs whose game is found, parts whose needs are met; left-out parts wait for their needs), uninstalls as its installed packs, is one title in the index; a part's unmet needs are a notice. |
| [24](024-a-build-of-chosen-steps.md) | A build can run chosen steps of a unit (`--step UNIT=NAME`): those of them that are stale and the stale steps they wait for; a later step using what they rewrote is left not done (the stamp's `left`), so the build is never called current when it isn't. |
| [25](025-a-file-of-ours-that-may-be-another-mods.md) | A file of the mod's own whose name another mod may use (`ifAbsent`): `to` `"."` for the game's top folder, `without` tells the player what he goes without (a notice, not a problem), `ours` marks any copy as the mod's own, record or not; `logs` go with the whole mod. |
| [26](026-units-built-side-by-side.md) | Units can be built side by side (`build.together`): one scheduler over every unit's steps, waits between units by records or the measured `across`, longest chain first. |
| [27](027-programs-at-full-speed.md) | Every program the installer or a step starts is taken out of Windows' efficiency mode by who starts it, and gets no console when the installer has none; one count of steps for the whole run, made by the engine, not the window. |
