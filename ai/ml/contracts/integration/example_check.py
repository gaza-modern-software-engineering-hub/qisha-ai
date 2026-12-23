"""Minimal OpenAPI-subset validator (standard library): checks every request/response example in the contract against its schema."""
import re


def validate(v, s, root, path="$"):
    errs = []
    if "$ref" in s:
        return validate(v, root["components"]["schemas"][s["$ref"].split("/")[-1]], root, path)
    if v is None:
        return [] if s.get("nullable") else [path + ": null not allowed"]
    t = s.get("type")
    ok = {"string": isinstance(v, str), "integer": isinstance(v, int) and not isinstance(v, bool), "number": isinstance(v, (int, float)) and not isinstance(v, bool),
          "boolean": isinstance(v, bool), "array": isinstance(v, list), "object": isinstance(v, dict), None: True}[t]
    if not ok:
        return [path + ": expected " + str(t)]
    if "enum" in s and v not in s["enum"]:
        errs.append(path + ": not in enum")
    if "pattern" in s and not re.search(s["pattern"], v):
        errs.append(path + ": pattern")
    if t == "array":
        for i, x in enumerate(v):
            errs += validate(x, s.get("items", {}), root, "%s[%d]" % (path, i))
    if t == "object":
        props = s.get("properties")
        if props is not None:
            for r in s.get("required", []):
                if r not in v:
                    errs.append("%s: missing %s" % (path, r))
            for k, x in v.items():
                if k not in props:
                    if s.get("additionalProperties") is False:
                        errs.append("%s: unexpected %s" % (path, k))
                else:
                    errs += validate(x, props[k], root, path + "." + k)
    return errs


def examples(spec):
    for p, ops in spec["paths"].items():
        for m, o in ops.items():
            if "requestBody" in o:
                c = o["requestBody"]["content"]["application/json"]
                yield p, m, "request", c["example"], c["schema"]
            for code, r in o["responses"].items():
                for c in r.get("content", {}).values():
                    yield p, m, "response " + code, c["example"], c["schema"]
