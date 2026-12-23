"""An agent on `cognia kb mcp`: the real server, the real read-only tool set, real evidence."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import anyio


def _envelope(payload, **changes):
    """A correct request. An agent has to build all of this itself."""
    deadline = datetime.now(UTC) + timedelta(seconds=20)
    request = {
        "version": "1.0", "request_id": "agent-1", "trace_id": "agent-trace-1",
        "namespace": "local", "scope_ids": ["local"], "snapshot": "latest",
        "deadline_at": deadline.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "budget": {"max_items": 20, "max_bytes": 1048576, "max_tokens": 2000, "max_fanout": 8},
        "payload": payload,
    }
    request.update(changes)
    return {key: value for key, value in request.items() if value is not None}


QUERY = {"query": "marmalade", "views": ["evidence"], "mode": "lexical", "strict": False, "top_k": 5}


def _session(kb, script):
    # The venv's pywin32 does not load on a newer system Python. MCP uses it only to
    # spawn child processes; this session runs over memory streams. Test harness only.
    for name in ("pywintypes", "win32api", "win32con", "win32job"):
        try:
            __import__(name)
        except ImportError:
            kb.monkeypatch.setitem(sys.modules, name, MagicMock())
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from cognia.application.evidence import open_evidence
    from cognia.mcp import stdio
    from cognia.storage import publish

    service = kb.base / "service"
    service.mkdir(mode=0o700)
    publish._qualify_tree(service)
    kb.configure(service)
    assert kb.ingest("note.txt", "The marmalade jar is on the top shelf.\n")["status"] == "ACCEPTED"
    evidence = open_evidence(Path(kb.service))

    async def run():
        async with create_client_server_memory_streams() as (client, server):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(lambda: stdio.serve(evidence, evidence.identity, *server, tools=stdio.READ_TOOLS))
                with anyio.fail_after(60):
                    async with ClientSession(*client) as session:
                        await session.discover()
                        await script(session)
                tasks.cancel_scope.cancel()

    anyio.run(run)


async def _call(session, tool, request):
    outcome = (await session.call_tool(tool, request)).structured_content
    print(tool, "->", outcome["status"], outcome["error"], "snapshot", outcome["snapshot"])
    return outcome


def test_control_correct_envelope_finds_the_note(kb):
    async def script(session):
        found = await _call(session, "kb_search", _envelope(QUERY))
        assert len(found["data"]["hits"]) == 1
        ref = found["data"]["hits"][0]["target"]
        read = await _call(session, "kb_read", _envelope({"ref": ref}))
        assert read["status"] == "OK", read["error"]

    _session(kb, script)


def test_snapshot_returned_by_search_is_accepted_by_read(kb):
    async def script(session):
        found = await _call(session, "kb_search", _envelope(QUERY))
        ref = found["data"]["hits"][0]["target"]
        read = await _call(session, "kb_read", _envelope({"ref": ref}, snapshot=found["snapshot"]))
        assert read["status"] == "OK", read["error"]

    _session(kb, script)


def test_agent_can_learn_the_namespace(kb):
    async def script(session):
        tools = (await session.list_tools()).tools
        described = json.dumps([[tool.description, tool.input_schema] for tool in tools])
        print("schema mentions const local:", '"const": "local"' in described, '["local"]' in described)
        wrong = await _call(session, "kb_search", _envelope(QUERY, namespace="default", scope_ids=["default"]))
        assert "namespace" in wrong["error"]["safe_message"].lower(), wrong["error"]

    _session(kb, script)


def test_missing_field_is_named(kb):
    async def script(session):
        wrong = await _call(session, "kb_search", _envelope(QUERY, deadline_at=None))
        assert "deadline_at" in wrong["error"]["safe_message"], wrong["error"]

    _session(kb, script)
