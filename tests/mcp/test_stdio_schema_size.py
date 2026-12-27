"""R1–R3 and R5 for the schemas exposed by MCP tools/list."""

import json
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator, validators
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from cognia.application.served import SERVED
from cognia.contracts import cks
from cognia.mcp import stdio

from .test_stdio import (  # noqa: F401  (run_guarded is a pytest fixture)
    IDENTITY,
    TOOL_CASES,
    FakeFacade,
    _advertised_validator,
    _vector,
    run_guarded,
)
from .test_stdio_grants import _listed, _served, _todays_schema


OPERATIONS = {name: operation for name, (operation, _) in TOOL_CASES.items()}
OPERATIONS["kb_propose"] = "kb_propose"
READ_OPERATIONS = {"capabilities", "search", "read", "trace", "context"}
SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
LISTING_MODES = pytest.mark.parametrize("listed", [False, True], ids=["unfiltered", "allow-list"])


def _schemas(run_guarded, listed):
    schemas = {}

    async def check():
        async with _served(FakeFacade(), IDENTITY, tuple(OPERATIONS) if listed else None) as session:
            tools = await _listed(session)
            assert tools.keys() == OPERATIONS.keys()
            schemas.update((name, tool.input_schema) for name, tool in tools.items())

    run_guarded(check)
    return schemas


def _full_schema(operation, listed):
    # The existing whole-schema oracle reads the contracts and adapts capture.
    schema = _todays_schema(operation)
    if listed:
        for field, values in SERVED.get(operation, {}).items():
            payload = schema["$defs"]["Payload"]["properties"]
            if field == "views":
                payload[field]["items"]["enum"] = list(values)
                payload[field]["maxItems"] = len(values)
            else:
                payload[field]["enum"] = list(values)
        if operation in READ_OPERATIONS:
            schema["required"].remove("deadline_at")
            schema["properties"]["deadline_at"]["description"] = "Optional here; the server sets it when left out."
    return schema


def _embedded(schema):
    return {key: value for key, value in schema["$defs"].items() if isinstance(value, dict) and "$id" in value}


def _refs(schema):
    if isinstance(schema, dict):
        if "$ref" in schema:
            yield schema["$ref"]
        for child in DRAFT202012.subresources_of(schema):
            yield from _refs(child)


def _reachable(schema):
    embedded = _embedded(schema)
    documents = {document["$id"]: document for document in embedded.values()} | {schema["$id"]: schema}
    root = {key: value for key, value in schema.items() if key != "$defs"}
    root["$defs"] = {name: value for name, value in schema["$defs"].items() if name not in embedded}
    pending = [(schema["$id"], ref) for ref in _refs(root)]
    reached = set()
    while pending:
        base, ref = pending.pop()
        uri, fragment = ref.split("#", 1)
        document_id = uri or base
        prefix = "/$defs/"
        assert fragment.startswith(prefix), ref
        name = fragment.removeprefix(prefix)
        target = (document_id, name)
        if target not in reached:
            reached.add(target)
            pending.extend((document_id, child) for child in _refs(documents[document_id]["$defs"][name]))
    return reached


def _subschemas(schema):
    if isinstance(schema, dict):
        for child in DRAFT202012.subresources_of(schema):
            if isinstance(child, dict):
                yield child
                yield from _subschemas(child)


@LISTING_MODES
def test_r1_advertises_no_references_definitions_or_embedded_documents(run_guarded, listed):
    for tool, schema in _schemas(run_guarded, listed).items():
        assert "$ref" not in schema and "$defs" not in schema, tool
        for child in _subschemas(schema):
            assert not child.keys() & {"$ref", "$defs", "$id", "$schema"}, (tool, child)


def _property_and_item_schemas(schema, path=()):
    if not isinstance(schema, dict):
        return
    for keyword, value in schema.items():
        if keyword in {"$defs", "if", "then", "else", "not", "dependentSchemas"}:
            continue
        children = list(DRAFT202012.subresources_of({keyword: value}))
        if not children:
            continue
        if children[0] is value:
            locations = [(path + (keyword,), value)]
        else:
            keys = range(len(children)) if isinstance(value, list) else value.keys()
            locations = [(path + (keyword, key), child) for key, child in zip(keys, children, strict=True)]
        for location, child in locations:
            if keyword in {"properties", "patternProperties", "items", "prefixItems"}:
                yield location, child
            yield from _property_and_item_schemas(child, location)


@LISTING_MODES
def test_r2_advertises_string_types_for_property_and_item_values(run_guarded, listed):
    for tool, schema in _schemas(run_guarded, listed).items():
        version = schema["properties"]["version"]
        assert version.get("type") == "string", (tool, version)
        for _, child in _property_and_item_schemas(schema):
            if isinstance(child, dict):
                values = child.get("enum", [])
                if isinstance(child.get("const"), str) or (
                    values and all(isinstance(value, str) for value in values)
                ):
                    assert child.get("type") == "string", (tool, child)


@LISTING_MODES
def test_t1_every_property_and_item_outside_conditions_has_a_type(run_guarded, listed):
    untyped = [
        (tool, path)
        for tool, schema in _schemas(run_guarded, listed).items()
        for path, child in _property_and_item_schemas(schema)
        if not isinstance(child, dict) or "type" not in child
    ]
    assert not untyped, f"Missing types at {len(untyped)} places: {untyped!r}"


@pytest.mark.parametrize(("tool", "path", "kinds"), [
    pytest.param(
        "kb_read", ("properties", "ref"),
        {"knowledge", "wiki", "atom", "span", "chunk", "source_version", "report"}, id="read-ref",
    ),
    pytest.param(
        "kb_evidence", ("properties", "ref"),
        {"source_version", "span", "chunk", "atom", "knowledge", "wiki", "index_unit"}, id="trace-ref",
    ),
    pytest.param(
        "kb_propose", ("oneOf", 0, "properties", "arguments", "properties", "base_ref"),
        {"wiki"}, id="patch-base-ref",
    ),
    pytest.param(
        "kb_propose", ("oneOf", 0, "properties", "arguments", "properties", "changes", "items",
                       "oneOf", 2, "properties", "item_refs", "items"),
        {"knowledge"}, id="patch-item-ref",
    ),
    pytest.param(
        "kb_propose", ("oneOf", 1, "properties", "arguments", "properties", "target_ref"),
        {"atom", "knowledge", "wiki"}, id="correct-target-ref",
    ),
    pytest.param(
        "kb_propose", ("oneOf", 1, "properties", "arguments", "properties", "supporting_anchors",
                       "items", "properties", "source"),
        {"source_version"}, id="correct-supporting-source",
    ),
    pytest.param(
        "kb_propose", ("oneOf", 1, "properties", "arguments", "properties", "refuting_anchors",
                       "items", "properties", "source"),
        {"source_version"}, id="correct-refuting-source",
    ),
])
def test_t2_reference_is_a_closed_object_with_narrowed_kinds(run_guarded, tool, path, kinds):
    reference = _schemas(run_guarded, listed=False)[tool]["properties"]["payload"]
    for key in path:
        reference = reference[key]

    assert "allOf" not in reference
    assert reference["type"] == "object"
    assert reference["additionalProperties"] is False
    fields = {"namespace", "kind", "id", "revision"}
    assert sorted(reference["required"]) == sorted(fields)
    assert reference["properties"].keys() == fields
    kind = reference["properties"]["kind"]
    assert kind["type"] == "string"
    assert len(kind["enum"]) == len(kinds) and set(kind["enum"]) == kinds
    if path[-1] == "source":
        assert reference["properties"]["id"] == {
            "type": "string",
            "pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$",
            "not": {"pattern": r"^[A-Za-z]:|[/\\]|\.\."},
        }


def test_r2_allow_list_search_exposes_fields_and_string_values(run_guarded):
    properties = _schemas(run_guarded, listed=True)["kb_search"]["properties"]
    payload, budget, version = (properties[name] for name in ("payload", "budget", "version"))
    assert payload.get("type") == budget.get("type") == "object", (payload, budget)
    assert payload["properties"].keys() == {"query", "views", "mode", "strict", "top_k", "cursor"}
    assert budget["properties"].keys() == {"max_items", "max_bytes", "max_tokens", "max_fanout"}
    mode = payload["properties"]["mode"]
    assert (mode.get("type"), mode["enum"]) == ("string", ["exact", "lexical"])
    assert (version.get("type"), version["enum"]) == ("string", [cks.REQUEST_VERSION])


def test_r2_leaves_string_constants_inside_conditions_as_written(run_guarded):
    for schema in _schemas(run_guarded, listed=True)["kb_search"]["allOf"]:
        if "if" in schema:
            assert schema["then"]["properties"]["snapshot"]["not"] == {"const": "latest"}
            break
    else:
        pytest.fail("Search's cursor condition is missing")


def _requests(operation, listed):
    path = cks.default_root() / "vectors" / f"{operation}.json"
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        if case["schema"] != f"{operation}.request":
            continue
        label, body = case["id"], case["instance"]
        yield label, body
        if label == "read.request.valid":
            ref = body["payload"]["ref"]
            yield "read.ref-as-string", body | {"payload": {"ref": ref["id"]}}
            yield "read.ref-kind-allowed-only-by-wide-branch", body | {"payload": {"ref": ref | {"kind": "raw"}}}
        if listed and case["expect"] != "SCHEMA_REJECT" and operation in SERVED:
            payload = body["payload"] | {
                field: list(values) if field == "views" else values[0]
                for field, values in SERVED[operation].items()
            }
            yield f"{label}: served values", body | {"payload": payload}


def _additional_seed(operation, body):
    payload = deepcopy(body["payload"])
    if operation == "capabilities":
        payload["profile_id"] = "fixture-profile"
    if operation in {"search", "trace"}:
        body = body | {"snapshot": "M1"}
        payload["cursor"] = "cGFnZS0y"
    if operation == "kb_propose" and payload["operation"] == "correct":
        arguments = payload["arguments"]
        anchor = arguments["supporting_anchors"][0]
        anchor["origin"] = {"root_id": "fixture", "relative_path": "note.md", "line_start": 1, "line_end": 2}
        arguments["refuting_anchors"] = [deepcopy(anchor)]
    if operation == "kb_propose" and payload["operation"] == "patch":
        arguments = payload["arguments"]
        arguments["changes"] += [
            {"op": "set_text", "value": "Fixture text"},
            {"op": "reorder_items", "item_refs": [arguments["base_ref"] | {"kind": "knowledge"}]},
        ]
    return body | {"payload": payload}


def _mutations(value, path=()):
    """Replace any value, remove any member and add one field to each object."""
    yield ("wrong type", path), [] if isinstance(value, dict) else {}
    if isinstance(value, dict):
        yield ("unknown field", path), value | {"unexpected_fixture_field": True}
        for key, child in value.items():
            yield ("remove", path + (key,)), {name: item for name, item in value.items() if name != key}
            for label, changed in _mutations(child, path + (key,)):
                yield label, value | {key: changed}
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield ("remove", path + (index,)), value[:index] + value[index + 1:]
            for label, changed in _mutations(child, path + (index,)):
                yield label, value[:index] + [changed] + value[index + 1:]


def _assert_coverage(full, accepted):
    """Record definitions successfully evaluated by the validator on accepted requests."""
    documents = [full, *_embedded(full).values()]
    reached = _reachable(full)
    targets = {
        id(definition): (document["$id"], name)
        for document in documents
        for name, definition in document["$defs"].items()
        if (document["$id"], name) in reached
    }
    seen = set()
    validate_ref = Draft202012Validator.VALIDATORS["$ref"]

    def record_ref(validator, ref, instance, schema):
        errors = list(validate_ref(validator, ref, instance, schema))
        if not errors:
            target = targets.get(id(validator._resolver.lookup(ref).contents))
            if target is not None:
                seen.add(target)
        yield from errors

    registry = Registry().with_resource(full["$id"], DRAFT202012.create_resource(full)).crawl()
    tracking_validator = validators.extend(Draft202012Validator, {"$ref": record_ref})(full, registry=registry)
    for body in accepted:
        tracking_validator.validate(body)

    # R1 checks that the reached embedded definitions are exactly the ones kept.
    assert not reached - seen, sorted(reached - seen)


@LISTING_MODES
def test_r3_full_and_advertised_schemas_give_equal_request_verdicts(run_guarded, listed):
    for tool, schema in _schemas(run_guarded, listed).items():
        operation = OPERATIONS[tool]
        full = _full_schema(operation, listed)
        baseline = _advertised_validator(full)
        advertised = _advertised_validator(schema)
        accepted = {}
        for label, body in _requests(operation, listed):
            expected = baseline.is_valid(body)
            assert advertised.is_valid(body) == expected, (tool, label)
            if expected:
                accepted[label] = body
        assert accepted, tool
        if operation == "kb_propose":
            assert {body["payload"]["operation"] for body in accepted.values()} == {"patch", "correct"}

        # The vectors already populate payload.ref, budget fields and scope items.
        seeds = accepted.copy()
        for label, body in accepted.items():
            supplemented = _additional_seed(operation, body)
            if supplemented != body:
                seeds[f"{label}: supplemented"] = supplemented
        if listed and operation in READ_OPERATIONS:
            seeds.update({
                f"{label}: no deadline": {key: value for key, value in body.items() if key != "deadline_at"}
                for label, body in seeds.items()
            })
        for label, body in seeds.items():
            assert baseline.is_valid(body) and advertised.is_valid(body), (tool, label)
            for mutation, changed in _mutations(body):
                assert advertised.is_valid(changed) == baseline.is_valid(changed), (tool, label, mutation)
        _assert_coverage(full, seeds.values())


@LISTING_MODES
@pytest.mark.parametrize("operation", ["search", "kb_propose"], ids=["cursor-snapshot", "anchor-source-id"])
def test_r3_conditions_reject_single_value_changes(run_guarded, listed, operation):
    if operation == "search":
        tool = "kb_search"
        valid = _vector(operation, "request.dto01_cursor_on_pinned_manifest")
        valid["payload"].update(mode="lexical", views=["evidence"])
        refused = valid | {"snapshot": "latest"}
    else:
        tool = "kb_propose"
        valid = _vector(operation, "request.correct")
        refused = deepcopy(valid)
        refused["payload"]["arguments"]["supporting_anchors"][0]["source"]["id"] = "C:fixture"

    full = _full_schema(operation, listed)
    advertised = _schemas(run_guarded, listed)[tool]
    for label, schema in (("baseline", full), ("advertised", advertised)):
        validator = _advertised_validator(schema)
        assert validator.is_valid(valid), (operation, label, list(validator.iter_errors(valid)))
        assert not validator.is_valid(refused), (operation, label)


def test_r5_unfiltered_schemas_total_less_than_35000_bytes(run_guarded):
    total = sum(
        len(json.dumps(schema, separators=(",", ":")).encode("utf-8"))
        for schema in _schemas(run_guarded, listed=False).values()
    )
    assert total < 35_000


def _document(name, **definitions):
    return {"$schema": SCHEMA_DIALECT, "$id": f"urn:fixture:{name}", "$defs": definitions}


@pytest.mark.parametrize("cross_document", [False, True], ids=["one-document", "two-documents"])
def test_r5_rejects_recursive_references(cross_document):
    if cross_document:
        second = _document("second", Next={"$ref": "urn:fixture:root#/$defs/Start"})
        schema = _document("root", Start={"$ref": "urn:fixture:second#/$defs/Next"}, second=second)
    else:
        schema = _document("root", Start={"$ref": "#/$defs/Next"}, Next={"$ref": "#/$defs/Start"})
    schema["properties"] = {"value": {"$ref": "#/$defs/Start"}}

    with pytest.raises(ValueError):
        stdio._resolve_schema(schema)


@pytest.mark.parametrize("ref", [
    pytest.param("urn:fixture:embedded#/$defs/Kept/properties/name", id="unsupported-reference-form"),
    pytest.param("urn:fixture:unknown#/$defs/Kept", id="unknown-document"),
    pytest.param("urn:fixture:embedded", id="whole-embedded-document-urn"),
    pytest.param("#/$defs/embedded", id="whole-embedded-document-local-path"),
    pytest.param("urn:fixture:embedded#/$defs/Missing", id="missing-definition"),
])
def test_r5_rejects_unsupported_or_unresolvable_references(ref):
    target = {"type": "object", "properties": {"name": {"type": "string"}}}
    schema = _document("root", embedded=_document("embedded", Kept=target))
    schema["properties"] = {"value": {"$ref": ref}}

    with pytest.raises(ValueError):
        stdio._resolve_schema(schema)


def test_r5_rejects_dynamic_ref_in_an_item_schema():
    schema = _document("root", Value={"$dynamicAnchor": "value", "type": "string"})
    schema["properties"] = {"values": {"type": "array", "items": {"$dynamicRef": "#value"}}}

    with pytest.raises(ValueError):
        stdio._resolve_schema(schema)


@pytest.mark.parametrize(("sibling", "target"), [
    pytest.param(
        {"additionalProperties": False}, {"properties": {"name": {"type": "string"}}},
        id="non-description-sibling",
    ),
    pytest.param({"description": "Reference"}, {"description": "Target"}, id="two-descriptions"),
])
def test_r5_rejects_reference_siblings_that_cannot_be_preserved(sibling, target):
    schema = _document("root", Value=target)
    schema["properties"] = {"value": {"$ref": "#/$defs/Value", **sibling}}

    with pytest.raises(ValueError):
        stdio._resolve_schema(schema)


def test_r5_resolves_a_document_own_urn():
    schema = _document("root", Value={"type": "string"})
    schema["properties"] = {"value": {"$ref": "urn:fixture:root#/$defs/Value"}}

    assert stdio._resolve_schema(schema)["properties"] == {"value": {"type": "string"}}


def test_r5_treats_a_property_named_ref_as_a_property_schema():
    schema = _document("root", embedded=_document("embedded", Value={"type": "string"}))
    schema["properties"] = {"$ref": {"$ref": "urn:fixture:embedded#/$defs/Value"}}

    assert stdio._resolve_schema(schema)["properties"] == {"$ref": {"type": "string"}}


@pytest.mark.parametrize("keyword", ["enum", "const", "default", "examples"])
def test_r5_preserves_ref_in_instance_data(keyword):
    data = {"$ref": "urn:fixture:unknown#/$defs/Value"}
    value = [data] if keyword in {"enum", "examples"} else data
    schema = _document("root", Value={keyword: value})
    schema["properties"] = {"value": {"$ref": "#/$defs/Value"}}

    assert stdio._resolve_schema(schema)["properties"] == {"value": {keyword: value}}


def test_r5_resolution_leaves_the_input_schema_unchanged():
    embedded = _document("embedded", Value={"enum": ["a", "b"]})
    schema = _document("root", embedded=embedded)
    schema["title"] = "Fixture schema"
    schema["properties"] = {
        "value": {"$ref": "urn:fixture:embedded#/$defs/Value", "description": "Fixture annotation"},
    }
    original = deepcopy(schema)

    resolved = stdio._resolve_schema(schema)

    assert schema == original
    assert resolved == {
        "$id": schema["$id"],
        "$schema": SCHEMA_DIALECT,
        "title": schema["title"],
        "properties": {
            "value": {"type": "string", "enum": ["a", "b"], "description": "Fixture annotation"},
        },
    }
