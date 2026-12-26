"""Bytes of the nine MCP tool schemas: with the embedded files whole, reduced as in DESIGN.md, and as the product serves them now."""
import json

from cognia.contracts import cks
from cognia.mcp import stdio

ONE = {"additionalProperties", "propertyNames", "items", "contains", "not", "if", "then", "else", "unevaluatedItems", "unevaluatedProperties", "contentSchema"}
MANY = {"allOf", "anyOf", "oneOf", "prefixItems"}
NAMED = {"properties", "patternProperties", "dependentSchemas"}


def size(value):
    return len(json.dumps(value, separators=(",", ":")))


def refs(schema):
    if not isinstance(schema, dict):
        return
    if "$ref" in schema:
        yield schema["$ref"]
    for key, value in schema.items():
        for part in [value] if key in ONE else value if key in MANY else value.values() if key in NAMED else ():
            yield from refs(part)


def reduce(schema):
    files = {entry["$id"]: name for name, entry in schema["$defs"].items() if "$id" in entry}
    documents = {schema["$id"]: schema} | {uri: schema["$defs"][name] for uri, name in files.items()}
    own = {name: entry for name, entry in schema["$defs"].items() if name not in files.values()}
    todo = [(schema["$id"], ref) for part in (schema, *own.values()) for ref in refs(part)]
    reached = set()
    while todo:
        base, ref = todo.pop()
        uri, _, pointer = ref.partition("#")
        uri = uri or base
        if not pointer.startswith("/$defs/") or "/" in pointer[7:] or "~" in pointer:
            raise ValueError(ref)
        if "$id" in documents[uri]["$defs"][pointer[7:]]:
            raise ValueError(ref)
        if (uri, pointer[7:]) not in reached:
            reached.add((uri, pointer[7:]))
            todo += [(uri, item) for item in refs(documents[uri]["$defs"][pointer[7:]])]
    kept = {}
    for name, entry in schema["$defs"].items():
        if name in own:
            kept[name] = entry
        elif inside := {key: value for key, value in entry["$defs"].items() if (entry["$id"], key) in reached}:
            kept[name] = {key: entry[key] for key in ("$schema", "$id")} | {"$defs": inside}
    return schema | {"$defs": kept}


def whole(served, operation):
    names = ("common", "rev5_base") + (("patch.request", "correct.request") if operation == "kb_propose" else ())
    own = {name: entry for name, entry in served["$defs"].items() if "$id" not in entry}
    return served | {"$defs": own | {name.removesuffix(".request"): cks.schema(name) for name in names}}


total = [0, 0, 0]
for tool, (operation, _) in stdio._TOOLS.items():
    served = stdio._input_schema(operation)
    full = whole(served, operation)
    small = reduce(full)
    row = [size(full), size(small), size(served)]
    total = [a + b for a, b in zip(total, row)]
    print(tool, *row, {k: len(v["$defs"]) for k, v in small["$defs"].items() if "$id" in v})
print("total", *total)
