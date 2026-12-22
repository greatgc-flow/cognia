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


def _envelope(identity: AuthorityContext, operation: str, kind: str, item: str, revision: int) -> dict:
    ref = {"namespace": identity.namespace, "kind": kind, "id": item, "revision": revision}
    payload: dict = {"ref": ref}
    if operation == "trace":
        payload.update(
            direction="ancestors",
            max_depth=4,
            max_nodes=200,
            edge_types=["parsed_from", "extracted_from", "represents", "renders"],
        )
    deadline = datetime.now(timezone.utc) + timedelta(seconds=5)
    return {
        "version": "1.0", "request_id": uuid4().hex, "trace_id": uuid4().hex,
        "namespace": identity.namespace, "scope_ids": list(identity.effective_scope_ids),
        "snapshot": identity.snapshot, "deadline_at": deadline.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "budget": {"max_items": 100, "max_bytes": 1048576, "max_tokens": 2000, "max_fanout": 8},
        "payload": payload,
    }


def mount_knowledge(app: FastAPI, knowledge: Knowledge, identity: AuthorityContext,
                    page: Callable[[str], Response]) -> None:
    @app.get("/knowledge")
    def knowledge_page():
        return page("knowledge.html")

    def register(view: str, operation: str, kind: str) -> None:
        @app.get(f"/api/knowledge/{view}", name=view)
        def fetch(request: Request, id: str = Query(min_length=1), revision: int = Query(gt=0)):
            keys = sorted(key for key, _ in request.query_params.multi_items())
            if keys != ["id", "revision"]:
                raise HTTPException(400)
            envelope = _envelope(identity, operation, kind, id, revision)
            try:
                cks.default().validate_request(operation, envelope)
            except cks.ContractViolation:
                raise HTTPException(400) from None
            status, result = knowledge.execute(operation, envelope, identity=identity, client="web")
            return JSONResponse(result, status_code=status)

    register("wiki", "read", "wiki")
    register("evidence", "read", "source_version")
    register("lineage", "trace", "wiki")
