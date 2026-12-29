"""CKS dispatch, cursor binding, and final authorization."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import cast

from cognia.application import guard, request_fields, schema_refusal
from cognia.application.dispatch import Dispatcher
from cognia.application.evidence_config import _LocalEvidencePolicy
from cognia.application.policy_config import SloConfig
from cognia.application.redact import redact, redact_json_counted
from cognia.application.refusal import REASONS, Refused, explain
from cognia.application.warnings import bound_message, make_room
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, IdempotencyConflict, Lease, NotFound, RefV1
from cognia.runtime.dispatch import IncompleteReceipt
from cognia.storage.faults import QualifiedCaptureIOError, storage_fault
from cognia.storage.migrations import SchemaNewer
from cognia.storage.namespace import NamespaceBusy, NamespaceMoved


BUSY_TEXT = "The knowledge base is busy (another cognia command is writing). Retry when it has finished."
MOVED_TEXT = ("This folder is not the current knowledge base of this account. "
              "To use this folder, run: cognia kb rebind")
STORAGE_FULL_TEXT = (
    "A drive used by the knowledge base is full or over its quota. Free space, then retry the same request."
)
STORAGE_TEXT = (
    "Reading or writing storage failed. Check the knowledge base and import drives, then retry the same request."
)
STORAGE_LOCKED_TEXT = (
    "A knowledge base or import file is locked. Close the program using it, then retry the same request."
)
STORAGE_DAMAGED_TEXT = (
    "A knowledge base database could not be read. Ask the operator to check or restore it, "
    "then retry the same request."
)
UNFINISHED_TEXT = (
    "Processing did not finish. Retry the same request. If it repeats, check free space on the drive "
    "that holds the knowledge base."
)
_STORAGE_MESSAGES = {
    "full": STORAGE_FULL_TEXT,
    "io": STORAGE_TEXT,
    "locked": STORAGE_LOCKED_TEXT,
    "damaged": STORAGE_DAMAGED_TEXT,
}
_DENIED_TEXT = "Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server."
_CAPABILITIES_SELECTOR = 'Invalid request. Check: snapshot (capabilities takes "latest" only).'
_HANDLER_BUDGET_TEXT = {
    "read": "The read exceeded a budget limit. If the passage exceeds budget.max_bytes, "
            "increase it within the allowed range and retry.",
    "context": "The context does not fit. Increase the limiting value among payload.max_tokens, "
               "budget.max_tokens and budget.max_bytes within its allowed range, or narrow the query. "
               "If the service supports partial context, set payload.strict to false.",
}
_DEFAULT_BUDGET_TEXT = "Over a limit. Check budget.max_bytes, budget.max_tokens and budget.max_fanout."
_PAGINATED = frozenset({"search", "trace"})
_CURSOR_TTL = timedelta(seconds=300)
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MICROSECOND = timedelta(microseconds=1)
_TAG_SIZE = hashlib.sha256().digest_size
_TOKEN_HEADER = struct.Struct(f"!16sQ{_TAG_SIZE}s")
_TOKEN_BYTES = _TOKEN_HEADER.size + _TAG_SIZE
_TOKEN_LENGTH = (4 * _TOKEN_BYTES + 2) // 3
_REF_FIELDS = frozenset(RefV1.__required_keys__)


def classified_storage_text(exc: BaseException) -> str | None:
    kind = storage_fault(exc)
    return _STORAGE_MESSAGES[kind] if kind is not None else None


class _Rejection(Exception):
    """An expected rejection with a CKS error code."""

    def __init__(self, code: str, text: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.text = text


@dataclass(frozen=True)
class _Cursor:
    actor: str
    digest: bytes
    manifest: str
    epoch: int
    expires_at: datetime
    position: str


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _query_digest(operation: str, request: dict) -> bytes:
    query = {
        "version": 1,
        "operation": operation,
        "namespace": request["namespace"],
        "scopes": sorted(set(request["scope_ids"])),
        "payload": request["payload"],
    }
    return hashlib.sha256(json.dumps(query, sort_keys=True, separators=(",", ":")).encode()).digest()


def _refs(value: object) -> Iterator[RefV1]:
    if isinstance(value, dict):
        if value.keys() == _REF_FIELDS:
            yield cast(RefV1, value)
            return
        for item in value.values():
            yield from _refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _refs(item)


def _request_id(request: dict) -> str:
    request_id = request.get("request_id")
    if isinstance(request_id, str) and cks.is_valid("common#OpaqueId", request_id):
        if redact(request_id) == request_id:
            return request_id
    return secrets.token_hex(16)


def _failure(request: dict, code: str, text: str | None = None) -> tuple[int, dict]:
    if code == "DENIED":
        text = _DENIED_TEXT
    http, retryable = guard.error_mapping(code)
    return http, {
        "version": cks.RESULT_VERSION,
        "request_id": _request_id(request),
        "status": "CANCELLED" if code == "CANCELLED" else "FAILED",
        "snapshot": None,
        "data": None,
        "warnings": [],
        "usage": {"wall_ms": 0, "tokens_measured": None},
        "error": {
            "code": code,
            "retryable": retryable,
            "safe_message": text if text is not None else code.replace("_", " ").capitalize() + ".",
        },
    }


def _snapshot_expired(identity: AuthorityContext) -> str:
    if identity.snapshot == "latest":
        return 'This snapshot is unavailable. Send snapshot "latest" and search again.'
    return "The server's pinned snapshot is unavailable. Ask the operator to restore or update the pin."


def _public_result(result: dict, request: dict, error_text: str | None) -> dict:
    public = result | {"request_id": _request_id(request)}
    if error_text is not None:
        public["error"] = result["error"] | {"safe_message": error_text}
    safe, count = redact_json_counted(public)
    if count:
        warnings = [warning for warning in safe["warnings"] if warning["code"] != "REDACTED"]
        for warning in warnings:
            if "safe_message" in warning:
                warning["safe_message"] = bound_message(warning["safe_message"], 512)
        safe["warnings"] = [{
            "code": "REDACTED", "ref": None,
            "safe_message": f"Secret-like values replaced with [REDACTED]: {count}.",
        }, *make_room(warnings, 99)]
    if safe["error"] is not None:
        safe["error"]["safe_message"] = bound_message(safe["error"]["safe_message"], 2048)
    return safe


class Facade:
    """Expose a single CKS outcome to every client.

    The service supplies the current authority policy and an authorized pin
    resolver. The resolver returns a concrete live manifest or None.
    """

    def __init__(
        self, dispatcher: Dispatcher, *, policy: guard.Policy,
        current_epoch: Callable[[str], int], resolve_pin: Callable[[str, str], str | None],
        clock: Callable[[], datetime], slo: SloConfig | None = None,
    ) -> None:
        if slo is None:
            slo = policy.slo if isinstance(policy, _LocalEvidencePolicy) else SloConfig()
        self._slo = slo
        self._dispatcher = dispatcher
        self._policy = policy
        self._current_epoch = current_epoch
        self._resolve_pin = resolve_pin
        self._clock = clock
        self._secret = secrets.token_bytes(32)
        self._cursors: dict[bytes, _Cursor] = {}
        self._cursor_lock = Lock()
        index = cks.default().index
        self._operations = frozenset(index["operations"])
        self._codes = frozenset(index["error_codes"])
        self._http = index["http_status"]

    def execute(
        self, operation: str, request: dict, *, identity: AuthorityContext, client: str,
        base_revision: int | None = None, audit: guard.Audit | None = None,
        lease: Lease | None = None, provider: dict | None = None,
    ) -> tuple[int, dict]:
        """Admit, dispatch, and authorize the result at the serialization boundary."""
        if operation not in self._operations:
            return _failure(request, "INVALID_REQUEST")
        try:
            result = self._execute(
                operation, request, identity, base_revision=base_revision, audit=audit,
                lease=lease, provider=provider,
            )
        except Refused as exc:
            return _failure(request, *explain(exc))
        except NamespaceBusy:  # before NotFound, its base class
            return _failure(request, "UNAVAILABLE", BUSY_TEXT)
        except NamespaceMoved:
            if client == "cli" and operation == "capture":
                return _failure(request, "CONFLICT", MOVED_TEXT)
            return _failure(request, "NOT_FOUND")
        except NotFound:
            return _failure(request, "NOT_FOUND")
        except IncompleteReceipt:
            return _failure(request, "UNAVAILABLE", UNFINISHED_TEXT)
        except IdempotencyConflict:
            reused = REASONS["KEY_REUSED"][1] if operation == "capture" else None
            return _failure(request, "CONFLICT", reused)
        except TimeoutError as exc:
            code = str(exc)
            if code not in self._codes:
                code = "TIMEOUT"
            return _failure(request, code, self._recovery_text(code, operation, identity, lease))
        except (OSError, sqlite3.Error) as exc:
            message = classified_storage_text(exc)
            if message is not None:
                return _failure(request, "UNAVAILABLE", message)
            if isinstance(exc, QualifiedCaptureIOError):
                return _failure(request, "UNAVAILABLE", STORAGE_TEXT)
            if isinstance(exc, PermissionError):
                return _failure(request, "DENIED")
            raise
        except SchemaNewer as exc:  # before ValueError, its base class
            return _failure(request, "PERMANENT_FAILURE", schema_refusal.message(saved=exc.saved))
        except ValueError as exc:
            code = str(exc)
            if code not in self._codes:
                code = "PERMANENT_FAILURE"
            return _failure(request, code, self._recovery_text(code, operation, identity, lease))
        except _Rejection as exc:
            return _failure(request, exc.code, exc.text)

        error = result["error"]
        if error is not None:
            code = error["code"]
            if code in {"NOT_FOUND", "DENIED"}:
                return _failure(request, code)
            http, retryable = guard.error_mapping(code)
            error["retryable"] = retryable
            if not retryable:
                error.pop("retry_after_ms", None)
            return http, result
        return self._http[result["status"]], result

    def _deadline_advice(self, operation: str, now: datetime) -> str:
        stamp = now.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        text = f"Server time is {stamp}. Send a deadline_at later than that"
        cap = self._slo.query_hard_deadline_ms
        if operation in guard.CAPPED_OPERATIONS and cap is not None:
            text += f" and at most {cap} ms after it"
        return text + "."

    def _recovery_text(
        self, code: str, operation: str, identity: AuthorityContext, lease: Lease | None,
        *, admitted_at: datetime | None = None,
    ) -> str | None:
        if code == "TIMEOUT":
            now = self._clock() if admitted_at is None else admitted_at
            text = f"The request ran out of time. {self._deadline_advice(operation, now)}"
            if lease is not None and lease.deadline_utc <= now:
                text += " Ask the operator for a fresh lease."
            return text
        if code == "SNAPSHOT_EXPIRED":
            if admitted_at is not None and lease is not None and lease.expires_utc <= admitted_at:
                return "The service lease expired. Ask the operator for a fresh lease."
            return _snapshot_expired(identity)
        if code == "BUDGET_EXHAUSTED":
            return _HANDLER_BUDGET_TEXT.get(operation, _DEFAULT_BUDGET_TEXT)
        return None

    def _admission_budget_text(self, operation: str, request: dict, now: datetime) -> str:
        if operation in guard.CAPPED_OPERATIONS:
            text = f"Over a service limit. {self._deadline_advice(operation, now)}"
            fanout = self._slo.query_fanout_cap
            if fanout is not None:
                text += f" Set budget.max_fanout to at most {fanout}."
            return text
        size = len(request["payload"]["content_utf8"].encode("utf-8"))
        ceiling = guard._CAPTURE_BYTES
        limit = min(ceiling, request["budget"]["max_bytes"])
        route = " Otherwise use the capture route this service offers, or ask the operator to enable content capture."
        if size > ceiling:
            return (
                f"content_utf8 uses {size} UTF-8 bytes and exceeds the {ceiling}-byte capture limit. "
                f"If this service accepts content capture, use at most {limit} bytes in each request." + route
            )
        return (
            f"content_utf8 uses {size} UTF-8 bytes. If this service accepts content capture, "
            f"shorten it to at most {limit} bytes or set budget.max_bytes to at least {size}." + route
        )

    def _execute(
        self, operation: str, request: dict, identity: AuthorityContext, *,
        base_revision: int | None, audit: guard.Audit | None, lease: Lease | None,
        provider: dict | None,
    ) -> dict:
        snapshot = identity.snapshot
        selector = request.get("snapshot")
        if snapshot == "latest" and operation in guard.CAPPED_OPERATIONS and isinstance(selector, str):
            snapshot = selector
        now = self._clock()
        epoch = self._current_epoch(identity.namespace)
        current = replace(identity, snapshot=snapshot, policy_epoch=epoch)
        payload = request.get("payload")
        continuing = operation in _PAGINATED and isinstance(payload, dict) and "cursor" in payload
        admission = request
        if continuing:
            admission = request | {"payload": {key: value for key, value in payload.items() if key != "cursor"}}
        capabilities_error = None
        named_capabilities = (
            operation == "capabilities" and snapshot == "latest"
            and isinstance(selector, str) and selector != "latest"
        )
        if named_capabilities:
            capabilities_error = request_fields.describe(operation, request)
            if capabilities_error is None:
                admission = request | {"snapshot": snapshot}
        # Authorize before inspecting a cursor or resolving a pin. The public
        # cursor is replaced with the service's continuation for dispatch.
        try:
            guard.forward(
                operation, admission, identity=current, policy=self._policy, now=now,
                send=lambda *_: None, lease=lease, provider=provider,
                max_fanout=self._slo.query_fanout_cap,
                max_query_deadline_ms=self._slo.query_hard_deadline_ms,
            )
        except cks.ContractViolation:
            text = capabilities_error or request_fields.describe(operation, admission)
            raise _Rejection("INVALID_REQUEST", text) from None
        except TimeoutError as exc:
            code = str(exc)
            if code not in self._codes:
                code = "TIMEOUT"
            text = self._recovery_text(code, operation, identity, lease, admitted_at=now)
            raise _Rejection(code, text) from None
        except ValueError as exc:
            if str(exc) != "BUDGET_EXHAUSTED":
                raise
            raise _Rejection("BUDGET_EXHAUSTED", self._admission_budget_text(operation, admission, now)) from None

        digest = _query_digest(operation, admission) if operation in _PAGINATED else b""
        cursor = None
        if continuing:
            cursor = self._resume(payload["cursor"], current, digest, now)
        stale_epoch_code = "CURSOR_EXPIRED" if continuing else "DENIED"
        if identity.policy_epoch != epoch:
            raise _Rejection(stale_epoch_code)
        if named_capabilities:
            raise _Rejection("INVALID_REQUEST", _CAPABILITIES_SELECTOR)

        if snapshot is not None:
            manifest = self._resolve_pin(identity.namespace, snapshot)
            if manifest in {None, "latest"} or (snapshot != "latest" and manifest != snapshot):
                if continuing:
                    raise _Rejection("CURSOR_EXPIRED")
                raise _Rejection("SNAPSHOT_EXPIRED", _snapshot_expired(identity))
            snapshot = manifest
        current = replace(current, snapshot=snapshot)
        forwarded = admission | {"snapshot": snapshot}
        if cursor is not None:
            forwarded["payload"] = admission["payload"] | {"cursor": cursor.position}
        result = self._dispatcher.dispatch(
            operation, forwarded, identity=current, policy=self._policy, now=now,
            base_revision=base_revision, audit=audit, lease=lease, provider=provider,
        )

        error = result["error"]
        text = self._recovery_text(error["code"], operation, identity, lease) if error is not None else None
        safe = _public_result(result, request, text)
        page = safe["data"] if operation in _PAGINATED else None
        position = None
        if page is not None:
            if snapshot is None or result["snapshot"] != snapshot:
                raise _Rejection("PERMANENT_FAILURE")
            position = result["data"]["next_cursor"]
            page["next_cursor"] = None
        guard.validate_result(operation, safe)

        self._authorize_result(operation, forwarded, result, current, now=now, provider=provider)
        if page is not None and snapshot is not None:
            if self._resolve_pin(current.namespace, snapshot) != snapshot:
                raise _Rejection("CURSOR_EXPIRED")
            final_now = self._clock()
            if cursor is not None and final_now >= cursor.expires_at:
                raise _Rejection("CURSOR_EXPIRED")
            if position is not None:
                expires_at = cursor.expires_at if cursor is not None else final_now + _CURSOR_TTL
                page["next_cursor"] = self._issue(
                    _Cursor(current.actor_ref, digest, snapshot, epoch, expires_at, position), final_now,
                )
            # Pin resolution and cursor issuance can outlast the authorization above.
            if self._current_epoch(current.namespace) != epoch:
                raise _Rejection(stale_epoch_code)
        return safe

    def _authorize_result(
        self, operation: str, request: dict, result: dict, identity: AuthorityContext, *,
        now: datetime, provider: dict | None,
    ) -> None:
        final_epoch = self._current_epoch(identity.namespace)
        guard.forward(
            operation, request, identity=replace(identity, policy_epoch=final_epoch),
            policy=self._policy, now=now, send=lambda *_: None, provider=provider,
            max_fanout=self._slo.query_fanout_cap,
            max_query_deadline_ms=self._slo.query_hard_deadline_ms,
        )
        for ref in _refs(result):
            if (ref["namespace"] != identity.namespace
                    or self._policy.authorize(identity.actor_ref, operation, ref, final_epoch) is not True):
                raise PermissionError
        # A response assembled under an old epoch can carry metadata from that
        # view even when its remaining typed references are still visible.
        if final_epoch != identity.policy_epoch or self._current_epoch(identity.namespace) != final_epoch:
            continuing = operation in _PAGINATED and "cursor" in request["payload"]
            raise _Rejection("CURSOR_EXPIRED" if continuing else "DENIED")

    def _resume(self, token: object, identity: AuthorityContext, digest: bytes, now: datetime) -> _Cursor:
        if not isinstance(token, str) or len(token) != _TOKEN_LENGTH:
            raise _Rejection("CURSOR_INVALID")
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        except ValueError:
            raise _Rejection("CURSOR_INVALID") from None
        if len(raw) != _TOKEN_BYTES or _encode(raw) != token:
            raise _Rejection("CURSOR_INVALID")
        header, tag = raw[:_TOKEN_HEADER.size], raw[_TOKEN_HEADER.size:]
        if not hmac.compare_digest(self._tag(header), tag):
            raise _Rejection("CURSOR_INVALID")
        handle, expiry, binding = _TOKEN_HEADER.unpack(header)
        manifest = identity.snapshot
        if manifest is None or manifest == "latest":
            raise _Rejection("CURSOR_INVALID")
        expected = self._binding(handle, identity.actor_ref, digest, manifest)
        if not hmac.compare_digest(expected, binding):
            raise _Rejection("CURSOR_INVALID")
        if (now - _UNIX_EPOCH) // _MICROSECOND >= expiry:
            raise _Rejection("CURSOR_EXPIRED")
        with self._cursor_lock:
            cursor = self._cursors.get(handle)
        if cursor is None:
            raise _Rejection("CURSOR_INVALID")
        if cursor.epoch != identity.policy_epoch:
            raise _Rejection("CURSOR_EXPIRED")
        return cursor

    def _issue(self, cursor: _Cursor, now: datetime) -> str:
        handle = secrets.token_bytes(16)
        with self._cursor_lock:
            self._cursors = {
                key: record for key, record in self._cursors.items() if now < record.expires_at
            }
            self._cursors[handle] = cursor
        expiry = (cursor.expires_at - _UNIX_EPOCH) // _MICROSECOND
        binding = self._binding(handle, cursor.actor, cursor.digest, cursor.manifest)
        header = _TOKEN_HEADER.pack(handle, expiry, binding)
        return _encode(header + self._tag(header))

    def _binding(self, handle: bytes, actor: str, digest: bytes, manifest: str) -> bytes:
        # Authenticate the binding independently of the continuation cache.
        fields = json.dumps([actor, digest.hex(), manifest], separators=(",", ":")).encode()
        return self._tag(b"binding:" + handle + fields)

    def _tag(self, header: bytes) -> bytes:
        return hmac.digest(self._secret, header, "sha256")
