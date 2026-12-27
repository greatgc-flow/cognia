"""Agent discovery and recovery through the read-only MCP session."""

import json
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from cognia.application import evidence
from cognia.contracts import cks
from cognia.mcp import stdio
from cognia.mcp.stdio import READ_TOOLS
from tests.application.test_agent_answers import DENIAL
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import lab as lab
from tests.application.test_semantic_search import (
    NOTES, PARAPHRASE, SemanticConfiguration, _invoker, _provision, capture, embed, open_service,
)
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root

from .test_stdio import run_guarded as run_guarded
from .test_stdio_grants import (
    IDENTITY, TODAY, CappedFacade, _assert_unfiltered_schema, _from_description, _listed, _offered, _served,
)


SNAPSHOT_CLAUSE = 'snapshot "latest" or the snapshot returned by search while it is current'
MEANING_CLAUSE = 'payload.mode "hybrid" also finds passages by meaning'
NAMED_TOOLS = {"kb_search": "search", "kb_read": "read", "kb_evidence": "trace", "kb_context": "context"}


@pytest.fixture
def capped_lab(lab):
    config = lab.root.parent / "service.toml"
    config.write_text(
        "[slo]\nquery_hard_deadline_ms = 5000\nquery_fanout_cap = 8\n" + entry(lab.root, lab.documents),
        encoding="utf-8",
    )
    service = evidence.open_evidence(lab.root)
    assert service is not None and (service.deadline_ms, service.fanout_cap) == (5000, 8)
    return service


async def _call(session, tool, body, operation):
    reply = await session.call_tool(tool, body)
    outcome = reply.structured_content
    cks.validate_result(operation, outcome)
    assert bool(reply.is_error) == (outcome["error"] is not None)
    return outcome


def _search_payload(tool, query="lantern"):
    return {"query": query, "mode": _offered(tool, "mode"), "strict": False,
            "views": _offered(tool, "views"), "top_k": 10}


@pytest.mark.parametrize("name", list(NAMED_TOOLS))
def test_agent_named_queries(capped_lab, run_guarded, name):
    """P1: the listed generation can be sent back to each of the four query tools."""
    async def check():
        async with _served(capped_lab, capped_lab.identity, READ_TOOLS) as session:
            tools = await _listed(session)
            search = tools["kb_search"]
            search_body = _from_description(search, _search_payload(search))
            assert search_body["snapshot"] == "latest" and "deadline_at" not in search_body
            found = await _call(session, "kb_search", search_body, "search")
            assert found["status"] == "OK" and found["data"]["hits"]
            generation = found["snapshot"]
            assert generation not in {None, "latest"}
            target = found["data"]["hits"][0]["target"]
            tool = tools[name]
            if name == "kb_search":
                payload = search_body["payload"]
            elif name == "kb_read":
                payload = {"ref": target}
            elif name == "kb_evidence":
                payload = {"ref": target, "direction": _offered(tool, "direction"),
                           "edge_types": ["parsed_from"], "max_depth": 1, "max_nodes": 10}
            else:
                payload = {"query": "lantern", "max_tokens": 2000,
                           "views": _offered(tool, "views"), "strict": False}
            body = _from_description(tool, payload) | {"snapshot": generation}
            assert "deadline_at" not in body
            answer = await _call(session, name, body, NAMED_TOOLS[name])
            assert (SNAPSHOT_CLAUSE in tool.description, answer["status"], answer["snapshot"]) == (
                True, "OK", generation,
            ), (tool.description, answer["error"])
            if name == "kb_search":
                assert answer["data"]["hits"][0]["target"] == target
            elif name == "kb_read":
                assert "lantern" in answer["data"]["text"]
            elif name == "kb_evidence":
                assert answer["data"]["edges"]
            else:
                assert answer["data"]["groups"]

    run_guarded(check)


@pytest.mark.parametrize(("case", "error_code", "text"), [
    ("missing-budget", "INVALID_REQUEST", "Invalid request. Check: budget."),
    ("foreign-namespace", "DENIED", DENIAL),
])
def test_agent_request_errors(capped_lab, run_guarded, case, error_code, text):
    """A2, A4: requests reaching the facade receive the canonical safe guidance."""
    async def check():
        async with _served(capped_lab, capped_lab.identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            body = _from_description(tool, _search_payload(tool))
            if case == "missing-budget":
                del body["budget"]
            else:
                body["namespace"] = "foreign"
            answer = await _call(session, "kb_search", body, "search")
            assert (answer["status"], answer["data"], answer["warnings"]) == ("FAILED", None, [])
            assert answer["error"] == {"code": error_code, "safe_message": text, "retryable": False}

    run_guarded(check)


def _deadline(when):
    """The request contract takes UTC times that end in Z."""
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@pytest.mark.parametrize("offset_days", [30, -30, None], ids=["ahead", "behind", "omitted"])
def test_agent_clock_recovery(capped_lab, run_guarded, offset_days):
    """A6: the agent can use the returned clock and cap or omit the deadline."""
    async def check():
        async with _served(capped_lab, capped_lab.identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            body = _from_description(tool, _search_payload(tool))
            if offset_days is not None:
                wrong = datetime.now(UTC) + timedelta(days=offset_days)
                rejected = await _call(session, "kb_search", body | {"deadline_at": _deadline(wrong)}, "search")
                code = "BUDGET_EXHAUSTED" if offset_days > 0 else "TIMEOUT"
                assert rejected["status"] == "FAILED" and rejected["error"]["code"] == code
                match = re.search(r"Server time is (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z)\. "
                                  r"Send a deadline_at later than that and at most (\d+) ms after it\.",
                                  rejected["error"]["safe_message"])
                assert match is not None, rejected["error"]
                instant, bound = datetime.fromisoformat(match[1]), int(match[2])
                assert bound == 5000
                body["deadline_at"] = _deadline(instant + timedelta(milliseconds=bound))
            answer = await _call(session, "kb_search", body, "search")
            assert answer["status"] == "OK" and answer["data"]["hits"]
            if offset_days is not None:
                del body["deadline_at"]
                defaulted = await _call(session, "kb_search", body, "search")
                assert defaulted["status"] == "OK" and defaulted["data"]["hits"]

    run_guarded(check)


def _semantic_request(tool, payload):
    """Build from the listed grant with the fixture fan-out when no cap is advertised."""
    def granted(pattern):
        found = re.search(pattern, tool.description)
        assert found is not None, (pattern, tool.description)
        return found.group(1)

    cap = re.search(r"max_fanout at most (\d+)", tool.description)
    return {
        "version": granted(r'version "([^"]+)"'),
        "request_id": "req1", "trace_id": "trace1",
        "namespace": granted(r'namespace "([^"]+)"'),
        "scope_ids": json.loads(granted(r"scope_ids (\[[^\]]*\])")),
        "snapshot": granted(r'snapshot "([^"]+)"'),
        "budget": {"max_items": 10, "max_bytes": 65536, "max_tokens": 2000,
                   "max_fanout": int(cap[1]) if cap else 8},
        "payload": payload,
    }


def _modes(tool):
    return tool.input_schema["properties"]["payload"]["properties"]["mode"]["enum"]


def _inject_hybrid(monkeypatch):
    served = stdio.SERVED["search"]
    monkeypatch.setitem(stdio.SERVED, "search", served | {"mode": (*served["mode"], "hybrid")})


@pytest.mark.parametrize("case", ["advertised-mode", "injected-mode", "unfiltered"])
def test_agent_hybrid_discovery(publication_root, monkeypatch, capsys, run_guarded, case):
    """A7: discovery is configuration-only and the offered mode finds a dense-only hit."""
    config = _provision(SemanticConfiguration(publication_root), monkeypatch)
    kb = _invoker(config, capsys)
    config.semantic_capture_hook = False
    source = capture(kb, config, "notes.txt", NOTES[:1])
    assert embed(config)["embedded"] == [source["id"]]
    opener = Mock(wraps=config.semantic_opener)
    config.semantic_opener = opener
    service = open_service(config)
    assert service is not None

    async def check():
        async with _served(service, service.identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            opener.assert_not_called()
            if case == "advertised-mode":
                body = _semantic_request(tool, _search_payload(tool, PARAPHRASE))
                offered = await _call(session, "kb_search", body, "search")
                lexical_body = body | {"payload": body["payload"] | {"mode": "lexical"}}
                lexical = await _call(session, "kb_search", lexical_body, "search")
                assert lexical["status"] == "OK" and lexical["data"]["hits"] == []
                hybrid_body = body | {"payload": body["payload"] | {"mode": "hybrid"}}
                explicit = await _call(session, "kb_search", hybrid_body, "search")
                assert explicit["status"] == "OK"
                [dense] = explicit["data"]["hits"]
                assert (dense["unit_id"], dense["channel"], dense["rank"]) == ("u0", "dense", 1)
                assert dense["anchors"][0]["source"] == source
                opener.assert_called()
                assert offered["status"] == "OK"
                assert (_modes(tool), MEANING_CLAUSE in tool.description, offered["data"]["hits"]) == (
                    ["exact", "lexical", "hybrid"], True, [dense],
                )
            else:
                assert _modes(tool)[:2] == ["exact", "lexical"]

        if case == "injected-mode":
            _inject_hybrid(monkeypatch)
            async with _served(service, service.identity, READ_TOOLS) as session:
                tool = (await _listed(session))["kb_search"]
                opener.assert_not_called()
                assert _modes(tool) == ["exact", "lexical", "hybrid"]
                assert MEANING_CLAUSE in tool.description
        elif case == "unfiltered":
            async with _served(service, service.identity, None) as session:
                tools = await _listed(session)
                opener.assert_not_called()
                assert {name: tool.description for name, tool in tools.items()} == TODAY
                for name, tool in tools.items():
                    operation = stdio._TOOLS[name][0]
                    _assert_unfiltered_schema(tool.input_schema, operation)

    run_guarded(check)


@pytest.mark.parametrize("case", ["service", "facade", "explicit-refusal"])
def test_agent_unconfigured_listing(case, monkeypatch, request, run_guarded):
    """A7: injecting a served enum cannot activate hybrid in an unconfigured service."""
    if case == "facade":
        service, identity = CappedFacade(), IDENTITY
    else:
        service = request.getfixturevalue("capped_lab")
        identity = service.identity
        opener = Mock(side_effect=AssertionError("Unconfigured evidence opened a model"))
        monkeypatch.setattr(service, "_open_embedder", opener)
    _inject_hybrid(monkeypatch)

    async def check():
        async with _served(service, identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            if case != "facade":
                opener.assert_not_called()
            if case == "explicit-refusal":
                body = _from_description(tool, _search_payload(tool) | {"mode": "hybrid"})
                outcome = await _call(session, "kb_search", body, "search")
                assert (outcome["status"], outcome["error"]["code"]) == ("FAILED", "UNSUPPORTED_CAPABILITY")
                opener.assert_not_called()
            else:
                assert _modes(tool) == ["exact", "lexical"]
                assert MEANING_CLAUSE not in tool.description

    run_guarded(check)

