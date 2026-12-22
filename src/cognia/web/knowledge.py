"""Read-only CKS views bound to the host's authority."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext


class Knowledge(Protocol):
    def execute(self, operation: str, request: dict, *, identity: AuthorityContext,
                client: str) -> tuple[int, dict]: ...


def _scopes(identity: AuthorityContext) -> list[str]:
    """The scope set `kb ingest` uses by default. Each scope set is its own store, so all grants together find nothing."""
    granted = identity.effective_scope_ids
    return ["local"] if "local" in granted else list(granted)


def _envelope(identity: AuthorityContext, payload: dict, cap: int | None = None) -> dict:
    millis = 5000 if cap is None else min(5000, cap)
    deadline = datetime.now(timezone.utc) + timedelta(milliseconds=millis)
    return {
        "version": "1.0", "request_id": uuid4().hex, "trace_id": uuid4().hex,
        "namespace": identity.namespace, "scope_ids": _scopes(identity),
        "snapshot": identity.snapshot,
        "deadline_at": deadline.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "budget": {"max_items": 100, "max_bytes": 1048576, "max_tokens": 2000, "max_fanout": 8},
        "payload": payload,
    }


def _ref_payload(identity: AuthorityContext, operation: str, kind: str, item: str, revision: int) -> dict:
    ref = {"namespace": identity.namespace, "kind": kind, "id": item, "revision": revision}
    payload: dict = {"ref": ref}
    if operation == "trace":
        payload.update(
            direction="ancestors",
            max_depth=4,
            max_nodes=200,
            edge_types=["parsed_from", "extracted_from", "represents", "renders"],
        )
    return payload


def mount_knowledge(app: FastAPI, knowledge: Knowledge, identity: AuthorityContext,
                    page: Callable[[str], Response]) -> None:
    @app.get("/knowledge")
    def knowledge_page():
        return page("knowledge.html")

    cap = getattr(knowledge, "deadline_ms", None)

    def run(operation: str, payload: dict) -> JSONResponse:
        envelope = _envelope(identity, payload, cap)
        try:
            cks.default().validate_request(operation, envelope)
        except cks.ContractViolation:
            raise HTTPException(400) from None
        status, result = knowledge.execute(operation, envelope, identity=identity, client="web")
        return JSONResponse(result, status_code=status)

    def keys_of(request: Request) -> list[str]:
        return sorted(key for key, _ in request.query_params.multi_items())

    def register(view: str, operation: str, kind: str) -> None:
        @app.get(f"/api/knowledge/{view}", name=view)
        def fetch(request: Request, id: str = Query(min_length=1), revision: int = Query(gt=0)):
            if keys_of(request) != ["id", "revision"]:
                raise HTTPException(400)
            return run(operation, _ref_payload(identity, operation, kind, id, revision))

    register("wiki", "read", "wiki")
    register("evidence", "read", "source_version")
    register("lineage", "trace", "wiki")
    register("passage", "read", "span")

    @app.get("/api/knowledge/search", name="search")
    def search(request: Request, q: str = Query(min_length=1)):
        if keys_of(request) != ["q"]:
            raise HTTPException(400)
        return run("search", {"query": q, "mode": "lexical", "strict": False,
                              "views": ["evidence"], "top_k": 10})

    @app.get("/api/knowledge/context", name="context")
    def context(request: Request, q: str = Query(min_length=1),
                max_tokens: int = Query(gt=0, le=100000)):
        if keys_of(request) != ["max_tokens", "q"]:
            raise HTTPException(400)
        return run("context", {"query": q, "max_tokens": max_tokens,
                               "views": ["evidence"], "strict": False})

    @app.get("/api/knowledge/capabilities", name="capabilities")
    def capabilities(request: Request):
        if keys_of(request):
            raise HTTPException(400)
        return run("capabilities", {})
