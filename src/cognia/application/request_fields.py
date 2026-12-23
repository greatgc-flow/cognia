"""Describe CKS validation failures using only schema-defined names."""

from cognia.contracts import cks


def describe(operation: str, request: dict) -> str | None:
    """Return safe field guidance, or None for a valid request."""
    contracts = cks.default()
    validator = contracts._validator(contracts._stem(operation, "request"))
    errors = list(validator.iter_errors(request))
    if not errors:
        return None
    paths = {path for error in errors for path in _paths(error, validator.schema, validator._resolver)}
    if not paths:
        return "Invalid request."
    return f"Invalid request. Check: {', '.join(sorted(paths)[:5])}."


def _resolve(schema, resolver):
    while isinstance(schema, dict) and "$ref" in schema:
        target = resolver.lookup(schema["$ref"])
        schema, resolver = target.contents, target.resolver
    return schema, resolver


def _location(error, schema, resolver):
    """Follow the schema path and use the instance path only for array positions."""
    steps = iter(list(error.absolute_schema_path)[:-1])
    instance_path = iter(error.absolute_path)
    fields = []
    for step in steps:
        schema, resolver = _resolve(schema, resolver)
        if step == "properties":
            name = next(steps)
            fields.append(name)
            schema = schema[step][name]
            next(instance_path)
        elif step == "patternProperties":
            schema = schema[step][next(steps)]
            fields.append("*")
            next(instance_path)
        else:
            schema = schema[step]
            if step in {"items", "prefixItems", "contains"}:
                fields.append(next(instance_path))
            elif step == "additionalProperties":
                fields.append("*")
                next(instance_path)
    return fields, _resolve(schema, resolver)[1]


def _render(fields) -> str:
    path = ""
    for part in fields:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += ("." if path else "") + part
    return path or "request"


def _paths(error, schema, resolver):
    fields, scope = _location(error, schema, resolver)
    path = _render(fields)
    if error.validator in {"anyOf", "oneOf"}:
        branch = _branch(error.validator_value, error.instance, scope)
        children = [child for child in error.context if child.schema_path[0] == branch]
        if children:
            for child in children:
                yield from _paths(child, schema, resolver)
            return
    if error.validator == "required":
        for name in error.validator_value:
            if name not in error.instance:
                yield _render([*fields, name])
    elif error.validator == "additionalProperties":
        yield f"{path} (unknown field)"
    else:
        yield path


def _branch(alternatives, instance, resolver) -> int | None:
    if not isinstance(instance, dict):
        return None
    branches = [_resolve(alternative, resolver)[0] for alternative in alternatives]
    properties = [branch.get("properties", {}) if isinstance(branch, dict) else {} for branch in branches]
    missing = object()
    constants = [{key: value["const"] for key, value in props.items()
                  if isinstance(value, dict) and "const" in value} for props in properties]
    discriminated = []
    for index, own in enumerate(constants):
        siblings = constants[:index] + constants[index + 1:]
        if any(instance.get(key, missing) == value and all(
            key in sibling and sibling[key] != value for sibling in siblings
        ) for key, value in own.items()):
            discriminated.append(index)
    if len(discriminated) == 1:
        return discriminated[0]
    declared = [
        set(props) | set(branch.get("required", ())) if isinstance(branch, dict) else set()
        for branch, props in zip(branches, properties, strict=True)
    ]
    identified = []
    for index, own in enumerate(declared):
        siblings = declared[:index] + declared[index + 1:]
        if (own & instance.keys()).difference(*siblings):
            identified.append(index)
    return identified[0] if len(identified) == 1 else None
