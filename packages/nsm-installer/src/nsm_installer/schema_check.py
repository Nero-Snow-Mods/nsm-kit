"""A JSON Schema checker for the keywords nsm-installer's own schemas use, standard library only (a player's installer
carries no jsonschema package). A schema that uses a keyword this doesn't implement is refused, so a schema change
can't be silently ignored (the same rule as the DMC5 chassis's registration validator)."""
import re

IGNORED = {"$schema", "$id", "$comment", "title", "description", "default", "examples", "$defs"}
KNOWN = IGNORED | {"type", "properties", "required", "additionalProperties", "propertyNames", "minProperties", "items",
                   "minItems", "uniqueItems", "enum", "const", "pattern", "minLength", "minimum", "$ref", "oneOf",
                   "anyOf", "allOf"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, TYPES[name])


def unknown_keywords(schema, where="#"):
    """Keywords in a schema this checker doesn't implement: [(where, keyword)]."""
    out = []
    if isinstance(schema, dict):
        for k, v in schema.items():
            if k not in KNOWN:
                out.append((where, k))
            if k in ("properties", "$defs"):
                for name, sub in v.items():
                    out += unknown_keywords(sub, f"{where}/{k}/{name}")
            elif k in ("items", "additionalProperties", "propertyNames") and isinstance(v, dict):
                out += unknown_keywords(v, f"{where}/{k}")
            elif k in ("oneOf", "anyOf", "allOf"):
                for i, sub in enumerate(v):
                    out += unknown_keywords(sub, f"{where}/{k}/{i}")
    return out


def errors(value, schema, root=None, path="$"):
    """Every way value breaks schema: ["<path>: <what>"]; empty when it fits."""
    root = schema if root is None else root
    if (bad := unknown_keywords(root)) and schema is root:
        return [f"schema {w}: keyword {k!r} is not implemented by nsm_installer.schema_check" for w, k in bad]
    out = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return [f"{path}: only local $refs are supported ({ref})"]
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        out += errors(value, target, root, path)
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is(value, n) for n in names):
            return out + [f"{path}: should be {' or '.join(names)}, is {type(value).__name__}"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{path}: should be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: should be one of {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{path}: is empty" if not value else f"{path}: too short")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            out.append(f"{path}: {value!r} doesn't match {schema['pattern']}")
    if _is(value, "number") and "minimum" in schema and value < schema["minimum"]:
        out.append(f"{path}: below {schema['minimum']}")
    if isinstance(value, dict):
        for name in schema.get("required", ()):
            if name not in value:
                out.append(f"{path}: {name!r} is missing")
        if len(value) < schema.get("minProperties", 0):
            out.append(f"{path}: needs at least {schema['minProperties']} entries")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for name, v in value.items():
            if "propertyNames" in schema:
                out += [e.replace(f"{path}.{name}:", f"{path}: key {name!r}:", 1)
                        for e in errors(name, schema["propertyNames"], root, f"{path}.{name}")]
            if name in props:
                out += errors(v, props[name], root, f"{path}.{name}")
            elif extra is False:
                out.append(f"{path}: unknown key {name!r}")
            elif isinstance(extra, dict):
                out += errors(v, extra, root, f"{path}.{name}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{path}: needs at least {schema['minItems']} items")
        if schema.get("uniqueItems") and len({repr(v) for v in value}) != len(value):
            out.append(f"{path}: has duplicates")
        if "items" in schema:
            for i, v in enumerate(value):
                out += errors(v, schema["items"], root, f"{path}[{i}]")
    for sub in schema.get("allOf", ()):
        out += errors(value, sub, root, path)
    if "anyOf" in schema and not any(not errors(value, s, root, path) for s in schema["anyOf"]):
        out.append(f"{path}: fits none of its allowed forms")
    if "oneOf" in schema:
        fits = [s for s in schema["oneOf"] if not errors(value, s, root, path)]
        if len(fits) != 1:
            if not fits:        # say why for the closest form: the one with the fewest complaints
                best = min((errors(value, s, root, path) for s in schema["oneOf"]), key=len)
                out += best if len(best) <= 3 else [f"{path}: fits none of its allowed forms"]
            else:
                out.append(f"{path}: fits more than one of its allowed forms")
    return out
