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

from .test_stdio import IDENTITY, TOOL_CASES, FakeFacade, _advertised_validator, run_guarded  # noqa: F401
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


@LISTING_MODES
def test_r1_keeps_exactly_the_reachable_embedded_definitions(run_guarded, listed):
    for tool, schema in _schemas(run_guarded, listed).items():
        full = _full_schema(OPERATIONS[tool], listed)
        reached = _reachable(full)
        expected = {}
        for key, document in _embedded(full).items():
            names = [name for name in document["$defs"] if (document["$id"], name) in reached]
            if names:
                expected[key] = names
        actual = {key: list(document["$defs"]) for key, document in _embedded(schema).items()}
        assert actual == expected, tool


@LISTING_MODES
def test_r2_all_advertised_references_resolve_in_isolation(run_guarded, listed):
    for schema in _schemas(run_guarded, listed).values():
        _advertised_validator(schema)


def _requests(operation, listed):
    path = cks.default_root() / "vectors" / f"{operation}.json"
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        if case["schema"] != f"{operation}.request":
            continue
        label, body = case["id"], case["instance"]
        yield label, body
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


def test_r5_unfiltered_schemas_total_less_than_35000_bytes(run_guarded):
    total = sum(
        len(json.dumps(schema, separators=(",", ":")).encode("utf-8"))
        for schema in _schemas(run_guarded, listed=False).values()
    )
    assert total < 35_000


def _document(name, **definitions):
    return {"$schema": SCHEMA_DIALECT, "$id": f"urn:fixture:{name}", "$defs": definitions}


def test_helper_keeps_transitive_cycles_and_drops_unreached_definitions_and_documents():
    first = _document("first", Start={"$ref": "urn:fixture:second#/$defs/Next"},
                      Back={"$ref": "urn:fixture:first#/$defs/Start"},
                      Left={"$ref": "#/$defs/Right"}, Right={"$ref": "#/$defs/Left"})
    second = _document("second", Next={"$ref": "urn:fixture:first#/$defs/Back"})
    schema = _document("root", Payload={"$ref": "urn:fixture:first#/$defs/Start"},
                       first=first | {"title": "Extra metadata", "type": "string"}, second=second,
                       unused=_document("unused", Standalone={"type": "string"}))
    schema["$ref"] = "#/$defs/Payload"
    expected = deepcopy(schema)
    expected["$defs"] = {
        "Payload": schema["$defs"]["Payload"],
        "first": _document("first", Start=first["$defs"]["Start"], Back=first["$defs"]["Back"]),
        "second": second,
    }

    stdio._prune_embedded_definitions(schema)

    assert schema == expected
    assert list(schema["$defs"]["first"]["$defs"]) == ["Start", "Back"]


@pytest.mark.parametrize("ref", [
    pytest.param("#/$defs/Kept/properties/name", id="unsupported-reference-form"),
    pytest.param("urn:fixture:unknown#/$defs/Kept", id="unknown-document"),
    pytest.param("#/$defs/embedded", id="whole-embedded-document"),
    pytest.param("urn:fixture:embedded#/$defs/Missing", id="missing-definition"),
])
def test_helper_rejects_unsupported_or_unresolvable_references(ref):
    schema = _document("root", embedded=_document("embedded", Kept={"type": "string"}))
    schema["$ref"] = ref

    with pytest.raises(ValueError):
        stdio._prune_embedded_definitions(schema)


def test_helper_treats_a_property_named_ref_as_a_property_schema():
    embedded = _document("embedded", Kept={"type": "string"}, Unused={"type": "number"})
    schema = _document("root", embedded=embedded)
    schema["properties"] = {"$ref": {"$ref": "urn:fixture:embedded#/$defs/Kept"}}

    stdio._prune_embedded_definitions(schema)

    assert schema["$defs"]["embedded"] == _document("embedded", Kept={"type": "string"})


@pytest.mark.parametrize("keyword", ["enum", "const", "default", "examples"])
def test_helper_ignores_ref_in_instance_data(keyword):
    schema = _document("root", embedded=_document("embedded", Unused={"type": "string"}))
    data = {"$ref": "urn:fixture:embedded#/$defs/Unused"}
    schema[keyword] = [data] if keyword in {"enum", "examples"} else data
    expected = deepcopy(schema)
    expected["$defs"] = {}

    stdio._prune_embedded_definitions(schema)

    assert schema == expected
