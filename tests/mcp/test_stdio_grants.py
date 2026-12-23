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

from cognia.application import evidence
from cognia.contracts import cks
from cognia.mcp import stdio
from cognia.mcp.stdio import READ_TOOLS
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import lab as lab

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
    "kb_read": "Read a versioned knowledge or Wiki item.",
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


def test_first_call_from_the_tool_list(lab, run_guarded):
    config = lab.root.parent / "service.toml"
    config.write_text("[slo]\nquery_hard_deadline_ms = 5000\n" + entry(lab.root, lab.documents),
                      encoding="utf-8")
    service = evidence.open_evidence(lab.root)
    assert service is not None and service.deadline_ms == 5000

    async def check():
        async with _served(service, service.identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            text, schema = tool.description, tool.input_schema

            def granted(pattern, guess):
                found = re.search(pattern, text)
                return guess if found is None else found.group(1)

            payload = schema["$defs"]["Payload"]["properties"]
            assert "lexical" in payload["mode"]["enum"]
            request = {
                "version": granted(r'version "([^"]+)"', cks.REQUEST_VERSION),
                "request_id": "req1", "trace_id": "trace1",
                "namespace": granted(r'namespace "([^"]+)"', "default"),
                "scope_ids": json.loads(granted(r"scope_ids (\[[^\]]*\])", '["default"]')),
                "snapshot": granted(r'snapshot "([^"]+)"', "latest"),
                "budget": {"max_items": 10, "max_bytes": 65536, "max_tokens": 2000,
                           "max_fanout": int(granted(r"max_fanout at most (\d+)", "8"))},
                "payload": {"query": "lantern", "mode": "lexical", "strict": False,
                            "views": payload["views"]["items"]["enum"][:1], "top_k": 10},
            }
            outcome = (await session.call_tool("kb_search", request)).structured_content
            assert outcome["status"] == "OK", (outcome["error"], text)
            assert outcome["data"]["hits"]
            _advertised_validator(schema).validate(request)

    run_guarded(check)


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
        properties = {name: tool.input_schema["$defs"]["Payload"].get("properties", {})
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
                assert tool.input_schema == _todays_schema(stdio._TOOLS[name][0]), name
            with pytest.raises(MCPError):
                await session.call_tool("kb_read", _without_deadline("read"))
            assert "deadline_at" not in facade.calls[-1][1]

    run_guarded(check)
