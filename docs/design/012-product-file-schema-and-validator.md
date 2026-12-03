---
number: 12
title: "nsm-product.json is defined by a JSON Schema in the package and checked by a standard-library validator (nsm-product validate), then by rules a schema can't say."
status: current
---
# DESIGN #12: `nsm-product.json` is defined by a JSON Schema in the package and checked by a standard-library validator (`nsm-product validate`), then by rules a schema can't say.

The schema is `packages/nsm-installer/src/nsm_installer/schema/nsm-product.schema.json` (`$schema` in a product file
points there, so editors check it as it is typed). `nsm_installer.schema_check` implements only the keywords that
schema uses and refuses a schema that adds another; then `product.rule_errors` checks what a schema can't: the target
and every pack's source game are games of the file, unit ids are unique and not `all`, no file goes into the records'
folder, `{unit}` is the only placeholder. Objects are closed (`additionalProperties: false`), so a misspelt key is an
error, not ignored. `nsm-product validate <file>...` (exit 2 on a problem, `--json`) and `nsm-install validate` run
it; every `nsm-install` command loads the file through it, so a broken file never drives an install. The window's
`theme`, `text`, `links` and `credits` are in the schema now; issue #3 gives them meaning. Examples:
`examples/remix/` (from REmix main) and `examples/dmc5-chassis/` (rough, issue #7), both checked by the tests.
Decided 2026-12-03 (SpeakingJake: "defined by a JSON schema plus a validator command").

## Rejected
- **The `jsonschema` package:** a player's installer runs on Python's embeddable package with no dependencies
  (DESIGN #4); the DMC5 chassis's registration validator already showed a small checker is enough.
- **Open objects:** a typo such as `"alnoe": true` would silently do nothing.
- **Python dataclasses as the definition:** editors and other languages (the DMC5 converters are C#) read a JSON
  Schema; a dataclass helps only Python.

## Why
The product file is a mod's only way to change its installer (DESIGN #8), so a mistake in it has to be caught before
release, with every problem named at once.
