"""CKS request admission, result checks and safe usage events."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Protocol, TypeVar

from cognia.application.policy_config import validate_setting
from cognia.application.redact import redact
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, Lease, RefV1

T = TypeVar("T")
_CAPTURE_BYTES = 1_048_576
CAPPED_OPERATIONS = frozenset({"read", "search", "trace", "context"})


class Policy(Protocol):
    def authorize(self, actor: str, action: str, ref: RefV1 | None, epoch: int) -> bool: ...


class Audit(Protocol):
    def record(self, event: dict) -> None: ...


def error_mapping(code: str) -> tuple[int, bool]:
    spec = cks.default().index["error_codes"][code]
    return spec["http"], spec["retryable"]


def status_allowed(operation: str, status: str) -> bool:
    return status in cks.default().index["operations"][operation]["statuses"]


def validate_ref(ref: RefV1) -> None:
    cks.validate("common#RefV1", ref)


def validate_result(operation: str, result: dict, *, legacy: bool = False) -> None:
    if legacy:
        if operation != "search":
            raise ValueError("Legacy results require search")
        cks.validate("rev5_base#SearchResponse", result)
    else:
        cks.validate_result(operation, result)
    data = result["data"]
    if data is None:
        return
    if "coverage" in data:
        coverage = data["coverage"]
        if set(coverage["completed"]).intersection(coverage["missing"]):
            raise ValueError("Completed and missing targets overlap")
    if data.get("valid_from") and data.get("valid_to"):
        if datetime.fromisoformat(data["valid_from"]) >= datetime.fromisoformat(data["valid_to"]):
            raise ValueError("Invalid validity interval")


def record_usage(audit: Audit, *, trace_id: str, wall_ms: int, count: dict,
                 detail: str = "") -> dict:
    """Retain the count provenance in telemetry without changing the wire DTO."""
    cks.validate("common#OpaqueId", trace_id)
    cks.validate("common#TokenCount", count)
    measured = count["value"] if count["kind"] == "measured" else None
    usage = {"wall_ms": wall_ms, "tokens_measured": measured}
    cks.validate("common#Usage", usage)
    audit.record({"trace_id": redact(trace_id), "usage": usage, "token_count": count,
                  "detail": redact(detail)})
    return usage


def forward(operation: str, request: dict, *, identity: AuthorityContext, policy: Policy,
            now: datetime, send: Callable[[str, dict, str | None], T], audit: Audit | None = None,
            lease: Lease | None = None, provider: dict | None = None,
            max_fanout: int | None = None, max_query_deadline_ms: int | None = None) -> T:
    """Dispatch the operation and payload with the authorized service snapshot."""
    if operation not in cks.operations():
        raise ValueError("Unknown operation")
    cks.validate_request(operation, request)
    for key, limit in (
        ("query_fanout_cap", max_fanout),
        ("query_hard_deadline_ms", max_query_deadline_ms),
    ):
        if limit is not None:
            validate_setting("slo", key, limit)
    deadline = datetime.fromisoformat(request["deadline_at"])
    if operation in CAPPED_OPERATIONS:
        if max_fanout is not None and request["budget"]["max_fanout"] > max_fanout:
            raise ValueError("BUDGET_EXHAUSTED")
        if (max_query_deadline_ms is not None
                and deadline - now > timedelta(milliseconds=max_query_deadline_ms)):
            raise ValueError("BUDGET_EXHAUSTED")
    payload = request["payload"]
    if "content_utf8" in payload:
        byte_limit = min(_CAPTURE_BYTES, request["budget"]["max_bytes"])
        if len(payload["content_utf8"].encode("utf-8")) > byte_limit:
            raise ValueError("BUDGET_EXHAUSTED")
    event = {"trace_id": redact(request["trace_id"]), "operation": operation}
    expired = _expiry_code(now, deadline, lease)
    if expired:
        if audit is not None:
            audit.record(event | {"code": expired})
        raise TimeoutError(expired)
    _authorize(operation, request, identity, policy, provider)
    if audit is not None:
        audit.record(event)
    return send(operation, payload, identity.snapshot)


def _expiry_code(now: datetime, deadline: datetime, lease: Lease | None) -> str | None:
    if lease is not None:
        if now >= lease.expires_utc:
            return "SNAPSHOT_EXPIRED"
        deadline = min(deadline, lease.deadline_utc)
    return "TIMEOUT" if now >= deadline else None


def _authorize(operation: str, request: dict, identity: AuthorityContext, policy: Policy,
               provider: dict | None) -> None:
    if request["snapshot"] != identity.snapshot:
        raise PermissionError("DENIED")
    if (request["namespace"] != identity.namespace
            or not set(request["scope_ids"]).issubset(identity.effective_scope_ids)):
        raise PermissionError("Outside service scope")
    actions = [operation]
    if provider is not None:
        if provider.get("contract_major") != 1 or provider.get("egress") != "none":
            raise PermissionError("Unsupported provider")
        cks.validate("common#OpaqueId", provider.get("adapter_id"))
        actions.append("provider:" + provider["adapter_id"])
    payload = request["payload"]
    targets = [payload[key] for key in ("ref", "target_ref", "base_ref", "backup_ref") if key in payload]
    targets.extend(payload.get("source_version_refs", []))
    for target in targets or [None]:
        if target is not None and target["namespace"] != identity.namespace:
            raise PermissionError("Outside service namespace")
        for action in actions:
            if policy.authorize(identity.actor_ref, action, target, identity.policy_epoch) is not True:
                raise PermissionError("Policy denied dispatch")
