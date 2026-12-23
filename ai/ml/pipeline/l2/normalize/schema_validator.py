"""Strict validator for the JSON Schema subset used by contracts/research-input.schema.json.
Standard library only. Strict types (bool is never an integer or number). Errors carry the field path and a code,
never the offending value."""
import re

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _ref(root, ref):
    if not (isinstance(ref, str) and ref.startswith("#/definitions/")):
        raise ValueError("unsupported_ref")
    node = root["definitions"].get(ref[len("#/definitions/"):])
    if node is None:
        raise ValueError("unknown_ref")
    return node


def validate(value, schema, root=None, path="$"):
    """Return a list of (path, code). Empty list means valid."""
    root = root if root is not None else schema
    if "$ref" in schema:
        return validate(value, _ref(root, schema["$ref"]), root, path)
    if "oneOf" in schema:
        results = [validate(value, s, root, path) for s in schema["oneOf"]]
        ok = [r for r in results if not r]
        if len(ok) == 1:
            return []
        return [(path, "oneOf_none" if not ok else "oneOf_multiple")]
    errs = []
    t = schema.get("type")
    if t is not None:
        names = t if isinstance(t, list) else [t]
        if not any(_TYPES[n](value) for n in names):
            return [(path, "type")]
    if "const" in schema and (value != schema["const"] or type(value) is not type(schema["const"])):
        errs.append((path, "const"))
    if "enum" in schema and not any(value == e and type(value) is type(e) for e in schema["enum"]):
        errs.append((path, "enum"))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errs.append((path, "minLength"))
        if "pattern" in schema and not re.fullmatch(schema["pattern"].removeprefix("^").removesuffix("$"), value):
            errs.append((path, "pattern"))
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in schema and value < schema["minimum"]:
        errs.append((path, "minimum"))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append((path + "." + k, "required"))
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], root, path + "." + k)
            elif schema.get("additionalProperties") is False:
                errs.append((path + ".<unknown>", "additional"))
            elif isinstance(schema.get("additionalProperties"), dict):
                errs += validate(v, schema["additionalProperties"], root, path + "." + k)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errs.append((path, "minItems"))
        if "items" in schema:
            for i, v in enumerate(value):
                errs += validate(v, schema["items"], root, f"{path}[{i}]")
    return errs
