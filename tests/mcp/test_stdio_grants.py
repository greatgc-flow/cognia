"""The read-only MCP tool list says what a request must hold."""

import json
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import anyio
import pytest
from mcp.client.session import ClientSession
from mcp.shared.exceptions import MCPError
from mcp.shared.memory import create_client_server_memory_streams
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from cognia.application import evidence
from cognia.application.dispatch import Dispatcher
from cognia.application.facade import Facade
from cognia.contracts import cks
from cognia.mcp import stdio
from cognia.mcp.stdio import READ_TOOLS
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import lab as lab, request

from .test_stdio import (  # noqa: F401  (run_guarded is a pytest fixture)
    IDENTITY,
    PROTOCOL_VERSION,
    FakeFacade,
    _advertised_validator,
    _request,
    run_guarded,
)
from .test_stdio_readonly import NOTE, _read_only


TODAY = {
    "kb_capabilities": "Discover Cognia capabilities.",
    "kb_search": "Search a scoped knowledge snapshot.",
    "kb_read": "Read by ref. For a search hit, pass its target as payload.ref. The anchor's source_version records provenance.",
    "kb_evidence": "Trace evidence and lineage for an item.",
    "kb_context": "Retrieve context within a token budget.",
    "kb_job_status": "Read the status of a job.",
    "kb_ingest": "Stage bounded UTF-8 source content.",
    "kb_propose": "Stage a patch or correction for review.",
    "kb_job_cancel": "Request precommit cancellation of a job.",
}


class CappedFacade(FakeFacade):
    deadline_ms = 5000
    fanout_cap = 8


@asynccontextmanager
async def _served(facade, identity, tools):
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: stdio.serve(facade, identity, *server_streams, tools=tools))
            try:
                with anyio.fail_after(30):
                    async with ClientSession(*client_streams) as session:
                        await session.discover()
                        assert session.protocol_version == PROTOCOL_VERSION
                        yield session
            finally:
                tasks.cancel_scope.cancel()


async def _listed(session):
    return {tool.name: tool for tool in (await session.list_tools()).tools}


def _without_deadline(operation):
    request = _request(operation)
    del request["deadline_at"]
    return request


def _todays_schema(operation):
    schema = cks.schema(f"{operation}.request")
    definitions = schema.setdefault("$defs", {})
    definitions.update({name: cks.schema(name) for name in ("common", "rev5_base")})
    if operation == "kb_propose":
        definitions.update({name: cks.schema(f"{name}.request") for name in ("patch", "correct")})
    if operation == "capture":
        payload = definitions["Payload"]
        payload.pop("oneOf")
        payload["required"] = ["content_utf8", "origin_key"]
        payload["properties"] = {name: payload["properties"][name] for name in payload["required"]}
    return schema


def _assert_unfiltered_schema(advertised, operation):
    original = _todays_schema(operation)
    root_id = original["$id"]
    registry = Registry().with_resource(root_id, DRAFT202012.create_resource(original)).crawl()

    def expand(node, resolver, keyword=None, conditional=False):
        if isinstance(node, bool):
            return node
        if "$ref" in node:
            target = resolver.lookup(node["$ref"])
            resolved = expand(target.contents, target.resolver, keyword, conditional)
            if "description" in node:
                return resolved | {"description": node["description"]}
            return resolved

        expected = {}
        for name, value in node.items():
            if name == "$defs":
                continue
            children = list(DRAFT202012.subresources_of({name: value}))
            if not children:
                expected[name] = value
                continue
            under_condition = conditional or name in {"if", "then", "else", "not", "dependentSchemas"}
            expanded = [expand(child, resolver, name, under_condition) for child in children]
            if children[0] is value:
                expected[name] = expanded[0]
            elif isinstance(value, list):
                expected[name] = expanded
            else:
                expected[name] = dict(zip(value, expanded, strict=True))

        if not conditional and keyword in {"properties", "patternProperties", "items", "prefixItems"}:
            values = node.get("enum", [node.get("const")])
            if values and all(isinstance(value, str) for value in values):
                expected.setdefault("type", "string")
            if "allOf" in node and node["allOf"][0].get("$ref", "").endswith("#/$defs/RefV1"):
                reference, overlay = expected.pop("allOf")
                fields = reference["properties"].copy()
                narrowing = overlay["properties"]
                kind_overlay = narrowing["kind"]
                kinds = kind_overlay["enum"] if "enum" in kind_overlay else [kind_overlay["const"]]
                fields["kind"] = fields["kind"] | {
                    "enum": [kind for kind in fields["kind"]["enum"] if kind in kinds],
                }
                if "id" in narrowing:
                    fields["id"] = fields["id"] | narrowing["id"]
                expected.update(reference, properties=fields)
            if "oneOf" in expected and all(
                isinstance(branch, dict) and branch.get("type") == "object" for branch in expected["oneOf"]
            ):
                expected.setdefault("type", "object")
        return expected

    assert advertised == expand(original, registry.resolver(root_id)), operation


def test_tool_list_states_the_grant(run_guarded):
    async def check():
        async with _read_only(CappedFacade()) as session:
            tools = await _listed(session)
            assert list(tools) == list(READ_TOOLS)
            for name, tool in tools.items():
                text = tool.description
                assert text.startswith(TODAY[name]) and text.endswith(NOTE), text
                for part in (f'version "{cks.REQUEST_VERSION}"', 'namespace "fixture"',
                             'scope_ids ["engineering"]', 'snapshot "latest"', "deadline_at",
                             "at most 5000 ms", "budget.max_fanout at most 8"):
                    assert part in text, (name, part, text)

    run_guarded(check)


def test_several_scopes_offer_no_default(run_guarded):
    async def check():
        identity = replace(IDENTITY, effective_scope_ids=("a", "b"))
        async with _served(FakeFacade(), identity, READ_TOOLS) as session:
            for tool in (await _listed(session)).values():
                text = tool.description
                for part in ('"a"', '"b"', "its own store"):
                    assert part in text, (tool.name, part, text)
                assert 'scope_ids ["a", "b"]' not in text

    run_guarded(check)


def test_pinned_identity_names_its_snapshot(run_guarded):
    async def check():
        identity = replace(IDENTITY, snapshot="G7")
        async with _served(FakeFacade(), identity, READ_TOOLS) as session:
            for tool in (await _listed(session)).values():
                assert 'snapshot "G7"' in tool.description, tool.description
                assert '"latest"' not in tool.description

    run_guarded(check)


def test_capabilities_says_latest_only(run_guarded):
    async def check():
        async with _read_only(FakeFacade()) as session:
            tools = await _listed(session)
            assert 'snapshot "latest" only' in tools["kb_capabilities"].description

    run_guarded(check)


def test_tool_outside_the_read_set_needs_its_own_deadline(run_guarded):
    async def check():
        facade = FakeFacade()
        async with _served(facade, IDENTITY, ("kb_job_status",)) as session:
            tool = (await _listed(session))["kb_job_status"]
            with pytest.raises(MCPError):
                await session.call_tool("kb_job_status", _without_deadline("status"))
            assert "deadline_at" not in facade.calls[-1][1]
            assert "deadline_at" in tool.input_schema["required"]
            assert "deadline_at a future UTC time" in tool.description, tool.description

    run_guarded(check)


def _from_description(tool, payload):
    """A request whose envelope holds only what the tool's description says."""
    def granted(pattern):
        found = re.search(pattern, tool.description)
        assert found is not None, (pattern, tool.description)
        return found.group(1)

    return {
        "version": granted(r'version "([^"]+)"'),
        "request_id": "req1", "trace_id": "trace1",
        "namespace": granted(r'namespace "([^"]+)"'),
        "scope_ids": json.loads(granted(r"scope_ids (\[[^\]]*\])")),
        "snapshot": granted(r'snapshot "([^"]+)"'),
        "budget": {"max_items": 10, "max_bytes": 65536, "max_tokens": 2000,
                   "max_fanout": int(granted(r"max_fanout at most (\d+)"))},
        "payload": payload,
    }


def _offered(tool, name):
    """The first value the tool's schema offers for a payload field."""
    field = tool.input_schema["properties"]["payload"]["properties"][name]
    return field["items"]["enum"][:1] if name == "views" else field["enum"][-1]


@pytest.mark.parametrize("name", ["kb_search", "kb_read", "kb_evidence", "kb_context", "kb_capabilities"])
def test_first_call_from_the_tool_list(lab, run_guarded, name):
    config = lab.root.parent / "service.toml"
    config.write_text("[slo]\nquery_hard_deadline_ms = 5000\nquery_fanout_cap = 8\n"
                      + entry(lab.root, lab.documents), encoding="utf-8")
    service = evidence.open_evidence(lab.root)
    assert service is not None and (service.deadline_ms, service.fanout_cap) == (5000, 8)

    async def check():
        async with _served(service, service.identity, READ_TOOLS) as session:
            tools = await _listed(session)

            async def first_call(called, payload):
                request = _from_description(tools[called], payload)
                outcome = (await session.call_tool(called, request)).structured_content
                assert outcome["status"] == "OK", (called, outcome["error"], tools[called].description)
                _advertised_validator(tools[called].input_schema).validate(request)
                return outcome["data"]

            async def target():
                search = tools["kb_search"]
                found = await first_call("kb_search", {
                    "query": "lantern", "mode": _offered(search, "mode"), "strict": False,
                    "views": _offered(search, "views"), "top_k": 10})
                assert found["hits"]
                return found["hits"][0]["target"]

            if name == "kb_search":
                await target()
            elif name == "kb_read":
                assert "lantern" in (await first_call(name, {"ref": await target()}))["text"]
            elif name == "kb_evidence":
                ref = await target()
                traced = await first_call(name, {
                    "ref": ref, "direction": _offered(tools[name], "direction"),
                    "edge_types": ["parsed_from"], "max_depth": 1, "max_nodes": 10})
                assert traced["edges"]
            elif name == "kb_context":
                packed = await first_call(name, {
                    "query": "lantern", "max_tokens": 2000, "views": _offered(tools[name], "views"),
                    "strict": False})
                assert packed["groups"]
            else:
                assert (await first_call(name, {}))["service_mode"] == "evidence_only"

    run_guarded(check)


def test_pinned_identity_is_refused_capabilities_by_the_facade(lab):
    service = lab.service
    identity = replace(service.identity, snapshot="G7")
    handlers = dict.fromkeys(cks.operations(), lambda _context, _payload: {})
    facade = Facade(Dispatcher(handlers), policy=service._config.policy,
                    current_epoch=service._config.current_epoch,
                    resolve_pin=lambda _namespace, selector: selector, clock=lambda: datetime.now(UTC))
    _, outcome = facade.execute("capabilities", request({}), identity=identity, client="mcp")
    assert outcome["error"]["code"] == "DENIED", outcome
    # The local service serves no identity but its own.
    for selector in ("latest", "G7"):
        body = request({}) | {"snapshot": selector}
        _, outcome = service.execute("capabilities", body, identity=identity, client="mcp")
        assert outcome["error"] is not None, (selector, outcome)


def test_pinned_capabilities_is_said_to_be_refused(run_guarded):
    async def check():
        identity = replace(IDENTITY, snapshot="G7")
        async with _served(FakeFacade(), identity, READ_TOOLS) as session:
            text = (await _listed(session))["kb_capabilities"].description
            assert 'kb_capabilities is refused under the pinned snapshot "G7"' in text, text

    run_guarded(check)


def test_no_granted_scope_is_said(run_guarded):
    async def check():
        identity = replace(IDENTITY, effective_scope_ids=())
        async with _served(FakeFacade(), identity, READ_TOOLS) as session:
            for tool in (await _listed(session)).values():
                text = tool.description
                assert "no scope is granted" in text, text
                assert "  " not in text and "[]" not in text and "from your grants" not in text, text

    run_guarded(check)


def _named_fields(text):
    clauses = text.partition("Request fields: ")[2]
    return set(re.findall(r"\b(version|namespace|scope_ids|snapshot|deadline_at|budget)\b", clauses))


def test_grant_names_only_fields_of_the_tool(run_guarded):
    async def check():
        async with _served(CappedFacade(), IDENTITY, tuple(stdio._TOOLS)) as session:
            tools = await _listed(session)
        assert list(tools) == list(stdio._TOOLS)
        budget = cks.schema("rev5_base")["$defs"]["Budget"]["properties"]
        for name, tool in tools.items():
            named = _named_fields(tool.description)
            assert named and named <= set(tool.input_schema["properties"]), (name, tool.description)
            if "budget.max_fanout" in tool.description:
                assert "max_fanout" in budget

    run_guarded(check)


def test_clause_for_a_field_the_tool_lacks_is_left_out(run_guarded, monkeypatch):
    advertised = stdio._input_schema

    def narrowed(operation, **options):
        schema = advertised(operation, **options)
        for field in ("snapshot", "budget"):
            del schema["properties"][field]
        return schema

    monkeypatch.setattr(stdio, "_input_schema", narrowed)

    async def check():
        async with _served(CappedFacade(), IDENTITY, ("kb_job_status",)) as session:
            text = (await _listed(session))["kb_job_status"].description
            assert _named_fields(text) == {"version", "namespace", "scope_ids", "deadline_at"}, text
            assert "max_fanout" not in text

    run_guarded(check)


def test_null_deadline_is_set_by_the_server(run_guarded):
    async def check():
        facade = CappedFacade()
        async with _read_only(facade) as session:
            before = datetime.now(UTC)
            await session.call_tool("kb_search", _request("search") | {"deadline_at": None})
            after = datetime.now(UTC)
            sent = datetime.fromisoformat(facade.calls[-1][1]["deadline_at"])
            limit = timedelta(milliseconds=5000)
            assert before + limit - timedelta(milliseconds=1) <= sent <= after + limit

    run_guarded(check)


def test_read_tool_schemas_have_a_required_deadline():
    for name in READ_TOOLS:
        schema = cks.schema(f"{stdio._TOOLS[name][0]}.request")
        assert "deadline_at" in schema["properties"] and "deadline_at" in schema["required"], name


@pytest.mark.parametrize(("facade_type", "limit"), [(CappedFacade, 5000), (FakeFacade, 30_000)])
def test_left_out_deadline_is_set_by_the_server(run_guarded, facade_type, limit):
    async def check():
        facade = facade_type()
        async with _read_only(facade) as session:
            before = datetime.now(UTC)
            result = await session.call_tool("kb_search", _without_deadline("search"))
            after = datetime.now(UTC)
            assert result.structured_content["status"] == "PARTIAL"
            sent = facade.calls[-1][1]["deadline_at"]
            assert sent.endswith("Z")
            # The server's text keeps milliseconds only.
            earliest = before + timedelta(milliseconds=limit - 1)
            assert earliest <= datetime.fromisoformat(sent) <= after + timedelta(milliseconds=limit)

    run_guarded(check)


def test_sent_deadline_is_not_changed(run_guarded):
    async def check():
        facade = CappedFacade()
        request = _request("search") | {"deadline_at": "2001-02-03T04:05:06.007Z"}
        async with _read_only(facade) as session:
            await session.call_tool("kb_search", request)
            assert facade.calls[-1][1] == request

    run_guarded(check)


def test_facade_without_caps_gives_no_cap_clause(run_guarded):
    async def check():
        async with _read_only(FakeFacade()) as session:
            for tool in (await _listed(session)).values():
                assert "at most" not in tool.description, tool.description
                assert "max_fanout" not in tool.description

    run_guarded(check)


def test_read_only_schemas_offer_only_served_values(run_guarded):
    async def check():
        async with _read_only(FakeFacade()) as session:
            tools = await _listed(session)
        properties = {name: tool.input_schema["properties"]["payload"].get("properties", {})
                      for name, tool in tools.items()}
        assert properties["kb_search"]["mode"]["enum"] == ["exact", "lexical"]
        assert properties["kb_evidence"]["direction"]["enum"] == ["ancestors"]
        for name in ("kb_search", "kb_context"):
            views = properties[name]["views"]
            assert (views["items"]["enum"], views["maxItems"]) == (["evidence"], 1)
        for name, tool in tools.items():
            assert "deadline_at" not in tool.input_schema["required"], name
            assert tool.input_schema["properties"]["deadline_at"]["description"] == (
                "Optional here; the server sets it when left out.")
        for name, operation in (("kb_search", "search"), ("kb_evidence", "trace"), ("kb_read", "read")):
            request = _without_deadline(operation)
            if name == "kb_search":
                request["payload"] |= {"mode": "lexical", "views": ["evidence"]}
            if name == "kb_evidence":
                request["payload"] |= {"direction": "ancestors"}
            _advertised_validator(tools[name].input_schema).validate(request)

    run_guarded(check)


def test_full_tool_list_is_unchanged(run_guarded):
    async def check():
        facade = CappedFacade()
        async with _served(facade, IDENTITY, None) as session:
            tools = await _listed(session)
            assert {name: tool.description for name, tool in tools.items()} == TODAY
            for name, tool in tools.items():
                _assert_unfiltered_schema(tool.input_schema, stdio._TOOLS[name][0])
            with pytest.raises(MCPError):
                await session.call_tool("kb_read", _without_deadline("read"))
            assert "deadline_at" not in facade.calls[-1][1]

    run_guarded(check)
