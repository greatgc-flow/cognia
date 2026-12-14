"""Typed in-process client for the Cognia application facade."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext


Status = Literal["ok", "partial", "accepted", "pending_review", "failed", "cancelled"]


class _Facade(Protocol):
    def execute(
        self, operation: str, request: dict[str, Any], *,
        identity: AuthorityContext, client: str, base_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]: ...


@dataclass(frozen=True)
class Result:
    """The facade's logical outcome in SDK form."""

    version: str
    request_id: str
    status: Status
    snapshot: str | None
    data: dict[str, Any] | None
    warnings: list[dict[str, Any]]
    usage: dict[str, Any]
    error: dict[str, Any] | None


class Client:
    """Call CKS operations with a service-issued identity."""

    def __init__(self, facade: _Facade, *, identity: AuthorityContext) -> None:
        self._facade = facade
        self._identity = identity
        operations = cks.default().index["operations"]
        self._operations = frozenset(operations)
        self._mutations = frozenset(name for name, spec in operations.items() if spec["mutation"])

    def call(
        self, operation: str, request: dict[str, Any], *,
        retries: int = 0, base_revision: int | None = None,
    ) -> Result:
        """Return the facade outcome, with up to `retries` additional attempts."""
        if operation not in self._operations:
            raise ValueError("Unknown operation")
        if "actor_ref" in request:
            raise ValueError("Actor identity is supplied by the service")
        if not isinstance(retries, int) or retries < 0:
            raise ValueError("Retries must be a nonnegative integer")

        original = deepcopy(request)
        key = original.get("idempotency_key")
        if operation in self._mutations and not (isinstance(key, str) and key):
            retries = 0
        # Each dispatch gets a fresh copy of the original arguments and key.
        while True:
            _, outcome = self._facade.execute(
                operation, deepcopy(original), identity=self._identity, client="sdk",
                base_revision=base_revision,
            )
            error = outcome["error"]
            if retries == 0 or outcome["status"] != "FAILED" or not error or not error["retryable"]:
                break
            retries -= 1

        return Result(
            version=outcome["version"],
            request_id=outcome["request_id"],
            status=cast(Status, outcome["status"].lower()),
            snapshot=outcome["snapshot"],
            data=outcome["data"],
            warnings=outcome["warnings"],
            usage=outcome["usage"],
            error=error,
        )
