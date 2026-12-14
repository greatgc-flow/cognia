"""Route CKS operations through admission and validate handler results."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import datetime

from cognia.application import guard
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, Lease


Handler = Callable[[dict, dict], dict]


class Dispatcher:
    """A complete registry of handlers for the packaged CKS operation manifest."""

    def __init__(self, handlers: Mapping[str, Handler]) -> None:
        operations = cks.default().index["operations"]
        self._handlers = dict(handlers)
        if self._handlers.keys() != operations.keys():
            raise ValueError("Handler registry must match the CKS operation manifest")
        if not all(callable(handler) for handler in self._handlers.values()):
            raise ValueError("Each registered handler must be callable")
        self._mutations = frozenset(name for name, spec in operations.items() if spec["mutation"])

    def dispatch(
        self, operation: str, request: dict, *, identity: AuthorityContext,
        policy: guard.Policy, now: datetime, base_revision: int | None = None,
        audit: guard.Audit | None = None, lease: Lease | None = None,
        provider: dict | None = None,
    ) -> dict:
        """Admit a request, invoke its handler, and validate the correlated result."""
        def send(name: str, payload: dict, snapshot: str | None) -> tuple[str, str | None, dict]:
            idempotency = None
            if name in self._mutations:
                # The replay digest describes the operation arguments across retries.
                encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
                idempotency = {
                    "key": request["idempotency_key"],
                    "request_digest": hashlib.sha256(encoded).hexdigest(),
                }
            context = {
                "operation": name,
                "actor_ref": identity.actor_ref,
                "namespace": identity.namespace,
                "effective_scope_ids": list(request["scope_ids"]),
                "policy_epoch": identity.policy_epoch,
                "request_id": request["request_id"],
                "trace_id": request["trace_id"],
                "deadline_at": request["deadline_at"],
                "budget": dict(request["budget"]),
                "snapshot": snapshot,
                "base_revision": base_revision,
                "idempotency": idempotency,
            }
            cks.validate("trusted_context", context)
            return context["request_id"], snapshot, self._handlers[name](context, payload)

        request_id, authorized_snapshot, result = guard.forward(
            operation, request, identity=identity, policy=policy, now=now,
            send=send, audit=audit, lease=lease, provider=provider,
        )
        guard.validate_result(operation, result)
        if result["request_id"] != request_id:
            raise ValueError("Result request ID does not match the authorized request")
        result_snapshot = result["snapshot"]
        if result_snapshot is not None and result_snapshot != authorized_snapshot:
            raise ValueError("Result snapshot does not match the authorized snapshot")
        return result
