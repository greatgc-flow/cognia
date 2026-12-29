"""D8 contract tests through the facade and the real CKS dispatcher."""

import base64
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from cognia.application import facade
from cognia.application.dispatch import Dispatcher
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, NotFound, RefV1
from cognia.storage.migrations import MIGRATIONS, migrate
from tests.storage.test_migrations import add_newer_step


START = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)
POSITION_ONE = "private-retrieval-position-one"
POSITION_TWO = "private-retrieval-position-two"
PROTECTED_ID = "protected-source-id"
_KB_RECOVERY = (
    "Install the newer version of Cognia. To recover from a compatible pre-upgrade backup, use cognia kb restore and "
    "follow the backup and restore guide (https://github.com/greatgc-flow/cognia#backup-and-restore)."
)
NEWER_UNCHANGED = (
    "This database uses a newer Cognia format. Cognia left your data unchanged. " + _KB_RECOVERY
)
NEWER_SAVED = (
    "This database uses a newer Cognia format. Cognia stopped this write to the newer database. "
    "Changes already saved by this command are still in place. " + _KB_RECOVERY
)
NEWER_LAB = (
    "This database uses a newer Cognia format. Cognia left your data unchanged. "
    "Install the newer version of Cognia to use this database."
)


def _vector(operation: str, case: str) -> dict:
    path = cks.default().root / "vectors" / f"{operation}.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return next(row["instance"] for row in cases if row["id"] == f"{operation}.{case}")


def _request(operation: str, *, snapshot: str = "M1", cursor: str | None = None) -> dict:
    request = _vector(operation, "request.valid")
    request["snapshot"] = snapshot
    if cursor is not None:
        request["payload"]["cursor"] = cursor
    return request


class _Policy:
    """Script current decisions at the D7 policy port."""

    def __init__(self) -> None:
        self.epoch = 1
        self.checked_ids: set[str] = set()
        self.revoked_actors: set[str] = set()
        self.denied_refs: set[str] = set()
        self.hidden_refs: set[str] = set()

    def current_epoch(self, namespace: str) -> int:
        return self.epoch

    def authorize(self, actor: str, action: str, ref: RefV1 | None, epoch: int) -> bool:
        if ref is not None:
            self.checked_ids.add(ref["id"])
        if epoch != self.epoch or actor in self.revoked_actors:
            return False
        if ref is not None and ref["id"] in self.hidden_refs:
            raise NotFound(f"Synthetic hidden item {ref['id']}")
        return ref is None or ref["id"] not in self.denied_refs


class _Service:
    def __init__(self) -> None:
        self.policy = _Policy()
        self.now = START
        self.latest = "M1"
        self.pins = {"M1": START + timedelta(hours=1), "M2": START + timedelta(hours=1)}
        self.pin_lookups: list[str] = []
        self.advance_epoch_on_final_pin = False
        self.calls: list[tuple[dict, dict]] = []
        self.result: dict | None = None
        self.after_retrieval: Callable[[], None] | None = None

    def resolve_pin(self, namespace: str, snapshot: str) -> str | None:
        self.pin_lookups.append(snapshot)
        manifest = self.latest if snapshot == "latest" else snapshot
        expires = self.pins.get(manifest)
        if expires is None or self.now >= expires:
            return None
        if self.advance_epoch_on_final_pin and len(self.pin_lookups) == 2:
            self.policy.epoch += 1
        return manifest

    def dispatch(self, context: dict, payload: dict) -> dict:
        self.calls.append((deepcopy(context), deepcopy(payload)))
        operation = context["operation"]
        if self.result is not None:
            result = deepcopy(self.result)
        elif operation in {"search", "trace"}:
            result = _vector(operation, "result.valid_ok")
            positions = {None: POSITION_ONE, POSITION_ONE: POSITION_TWO, POSITION_TWO: None}
            result["data"]["next_cursor"] = positions[payload.get("cursor")]
        else:
            raise AssertionError(f"Unexpected handler call for {operation}")
        result["request_id"] = context["request_id"]
        if result["snapshot"] is not None:
            result["snapshot"] = context["snapshot"]
        if self.after_retrieval is not None:
            self.after_retrieval()
        return result

    def new_facade(self):
        return facade.Facade(
            Dispatcher({name: self.dispatch for name in cks.operations()}),
            policy=self.policy,
            current_epoch=self.policy.current_epoch,
            resolve_pin=self.resolve_pin,
            clock=lambda: self.now,
        )

    def execute(self, gateway, operation: str, request: dict, *, actor="alice", client="sdk"):
        identity = AuthorityContext(
            actor_ref=actor,
            namespace=request["namespace"],
            effective_scope_ids=("engineering", "operations"),
            snapshot=request["snapshot"],
            role="owner",
            policy_epoch=self.policy.epoch,
        )
        return gateway.execute(
            operation, request, identity=identity, client=client,
            base_revision=1 if "idempotency_key" in request else None,
        )


def _reject(operation: str, response: tuple[int, dict], http: int, code: str) -> dict:
    status, result = response
    assert status == http
    assert result["status"] == ("CANCELLED" if code == "CANCELLED" else "FAILED")
    assert result["data"] is None
    assert result["error"]["code"] == code
    assert result["error"]["retryable"] is False
    assert "retry_after_ms" not in result["error"]
    cks.validate_result(operation, result)
    return result


def _first_cursor(service: _Service, gateway, operation: str) -> str:
    status, result = service.execute(gateway, operation, _request(operation, snapshot="latest"))
    assert (status, result["status"], result["snapshot"]) == (200, "OK", "M1")
    cks.validate_result(operation, result)
    token = result["data"]["next_cursor"]
    assert token and service.calls[-1][0]["snapshot"] == "M1"
    return token


def _final_pin_request(operation, continuing):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation) if continuing else None
    assert len(service.calls) == int(continuing)
    service.pin_lookups.clear()
    service.policy.checked_ids.clear()
    request = _request(operation, cursor=token)
    request["request_id"] = "req-final-pin"
    result = _vector(operation, "result.valid_ok")
    result["data"]["next_cursor"] = POSITION_TWO if continuing else POSITION_ONE
    result["warnings"] = [{"code": "RESULT_TRUNCATED", "ref": PROTECTED_ID}]
    service.result = result
    return service, gateway, request


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize("continuing", [False, True], ids=["first", "continuation"])
def test_d8_epoch_during_final_pin(operation, continuing):
    service, gateway, request = _final_pin_request(operation, continuing)
    service.advance_epoch_on_final_pin = True
    response = service.execute(gateway, operation, request)
    assert service.pin_lookups == ["M1", "M1"]
    assert service.policy.epoch == 2
    assert len(service.calls) == 1 + int(continuing)
    http, code = (410, "CURSOR_EXPIRED") if continuing else (403, "DENIED")
    rejected = _reject(operation, response, http, code)
    assert rejected["request_id"] == request["request_id"]
    assert rejected["snapshot"] is None
    assert rejected["warnings"] == []
    body = json.dumps(rejected)
    for value in service.policy.checked_ids | {PROTECTED_ID, POSITION_ONE, POSITION_TWO, "next_cursor"}:
        assert json.dumps(value) not in body


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize("continuing", [False, True], ids=["first", "continuation"])
def test_d8_stable_final_pin(operation, continuing):
    service, gateway, request = _final_pin_request(operation, continuing)
    status, page = service.execute(gateway, operation, request)
    assert service.pin_lookups == ["M1", "M1"]
    assert service.policy.epoch == 1
    assert len(service.calls) == 1 + int(continuing)
    assert service.calls[-1][1].get("cursor") == (POSITION_ONE if continuing else None)
    assert (status, page["status"], page["snapshot"]) == (200, "OK", "M1")
    assert page["request_id"] == request["request_id"]
    assert page["warnings"][0]["ref"] == PROTECTED_ID
    assert any(json.dumps(ref) in json.dumps(page["data"]) for ref in service.policy.checked_ids)
    assert page["data"]["next_cursor"]
    cks.validate_result(operation, page)

    service.after_retrieval = service.pins.clear
    request["request_id"] = "req-lost-pin"
    _reject(operation, service.execute(gateway, operation, request), 410, "CURSOR_EXPIRED")
    assert len(service.calls) == 2 + int(continuing)


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize(
    ("change", "http", "code"),
    [
        ("principal", 400, "CURSOR_INVALID"),
        ("query", 400, "CURSOR_INVALID"),
        ("manifest", 400, "CURSOR_INVALID"),
        ("epoch", 410, "CURSOR_EXPIRED"),
    ],
)
def test_dto01_replay(operation, change, http, code):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation)
    request = _request(operation, cursor=token)
    actor = "alice"
    if change == "principal":
        actor = "bob"
    elif change == "query":
        if operation == "search":
            request["payload"]["query"] = "another query"
        else:
            request["payload"]["direction"] = "descendants"
    elif change == "manifest":
        request["snapshot"] = "M2"
    else:
        service.policy.epoch += 1

    service.pin_lookups.clear()
    _reject(operation, service.execute(gateway, operation, request, actor=actor), http, code)
    assert service.pin_lookups == []
    assert len(service.calls) == 1


@pytest.mark.parametrize("change", ["scope", "namespace", "operation"])
def test_dto01_replay_rejects_other_query_digest_changes(change):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, "search")
    operation = "trace" if change == "operation" else "search"
    request = _request(operation, cursor=token)
    if change == "scope":
        request["scope_ids"] = ["operations"]
    elif change == "namespace":
        request["namespace"] = "other"

    service.pin_lookups.clear()
    _reject(operation, service.execute(gateway, operation, request), 400, "CURSOR_INVALID")
    assert service.pin_lookups == []
    assert len(service.calls) == 1


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize("expiry", ["ttl", "retirement", "pin-lease"])
def test_dto01_expiry(operation, expiry):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation)
    service.latest = "M2"
    service.now = START + timedelta(seconds=299 if expiry == "ttl" else 59)

    request = _request(operation, cursor=token)
    request["request_id"] = "req-resume"
    request["trace_id"] = "trace-resume"
    status, page = service.execute(gateway, operation, request)
    assert (status, page["status"], page["snapshot"]) == (200, "OK", "M1")
    assert page["request_id"] == "req-resume"
    assert service.calls[-1][1]["cursor"] == POSITION_ONE
    next_token = page["data"]["next_cursor"]
    assert next_token

    service.now += timedelta(seconds=1)
    if expiry == "retirement":
        del service.pins["M1"]
    elif expiry == "pin-lease":
        service.pins["M1"] = service.now
    _reject(
        operation,
        service.execute(gateway, operation, _request(operation, cursor=next_token)),
        410, "CURSOR_EXPIRED",
    )
    assert len(service.calls) == 2


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize("terminal", [False, True], ids=["more-pages", "last-page"])
@pytest.mark.parametrize("expiry", ["ttl", "pin-lease"])
def test_dto01_expiry_during_dispatch_rejects_page(operation, terminal, expiry):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation)
    if terminal:
        status, page = service.execute(gateway, operation, _request(operation, cursor=token))
        assert status == 200
        token = page["data"]["next_cursor"]
        assert token

    deadline = START + timedelta(seconds=300 if expiry == "ttl" else 60)
    if expiry == "pin-lease":
        service.pins["M1"] = deadline
    service.now = deadline - timedelta(seconds=1)

    def expire():
        service.now = deadline

    service.after_retrieval = expire
    response = service.execute(gateway, operation, _request(operation, cursor=token))
    assert service.calls[-1][1]["cursor"] == (POSITION_TWO if terminal else POSITION_ONE)
    _reject(operation, response, 410, "CURSOR_EXPIRED")


def test_dto01_replay_rejects_wrong_principal_before_and_after_purge():
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, "search")
    request = _request("search", cursor=token)
    service.now = START + timedelta(seconds=300)

    cached = service.execute(gateway, "search", request, actor="bob")
    _reject("search", service.execute(gateway, "search", request), 410, "CURSOR_EXPIRED")
    _first_cursor(service, gateway, "trace")
    purged = service.execute(gateway, "search", request, actor="bob")
    _reject("search", service.execute(gateway, "search", request), 410, "CURSOR_EXPIRED")

    for response in (cached, purged):
        _reject("search", response, 400, "CURSOR_INVALID")
    assert len(service.calls) == 2


@pytest.mark.parametrize("operation", ["search", "trace"])
def test_dto01_latest(operation):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation)
    service.pin_lookups.clear()
    request = _request(operation, snapshot="latest", cursor=token)
    _reject(operation, service.execute(gateway, operation, request), 400, "CURSOR_INVALID")
    assert service.pin_lookups == []
    assert len(service.calls) == 1


@pytest.mark.parametrize("operation", ["search", "trace"])
@pytest.mark.parametrize("damage", ["tampered", "undecodable", "restart"])
def test_dto01_rejects_tampered_or_undecodable_cursor(operation, damage):
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, operation)
    assert "=" not in token
    decoded = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
    assert POSITION_ONE.encode() not in decoded
    if damage == "tampered":
        modified = decoded[:-1] + bytes([decoded[-1] ^ 1])
        token = base64.urlsafe_b64encode(modified).decode().rstrip("=")
    elif damage == "undecodable":
        token = "a"  # Fits the DTO pattern but is not decodable base64url.
    else:
        gateway = service.new_facade()

    service.pin_lookups.clear()
    _reject(operation, service.execute(gateway, operation, _request(operation, cursor=token)),
            400, "CURSOR_INVALID")
    assert service.pin_lookups == []
    assert len(service.calls) == 1


def test_dto01_current_denial_takes_precedence_over_cursor_errors():
    service = _Service()
    gateway = service.new_facade()
    token = _first_cursor(service, gateway, "search")
    service.policy.revoked_actors.add("alice")
    service.policy.epoch += 1
    service.pin_lookups.clear()

    for request in (_request("search", cursor=token), _request("search", cursor="a")):
        _reject("search", service.execute(gateway, "search", request), 403, "DENIED")
    assert service.pin_lookups == []
    assert len(service.calls) == 1


@pytest.mark.parametrize("change_epoch", [True, False], ids=["epoch-changed", "same-epoch"])
def test_mfx24_last(change_epoch):
    service = _Service()
    gateway = service.new_facade()
    result = _vector("trace", "result.valid_ok")
    request = _request("trace")
    root = result["data"]["root"]
    request["payload"]["ref"] = root
    source = result["data"]["nodes"][1] | {"id": PROTECTED_ID}
    result["data"] = {
        "root": root,
        "nodes": [root, source],
        "edges": [result["data"]["edges"][0] | {"edge_id": "protected-edge-id", "to": source}],
        "next_cursor": POSITION_ONE,
    }
    result["warnings"] = [{"code": "RESULT_TRUNCATED", "ref": PROTECTED_ID}]
    service.result = result

    status, visible = service.execute(gateway, "trace", request)
    assert status == 200
    assert visible["data"]["nodes"][1]["id"] == PROTECTED_ID

    def revoke():
        service.policy.denied_refs.add(PROTECTED_ID)
        if change_epoch:
            service.policy.epoch += 1

    service.after_retrieval = revoke
    denied = _reject("trace", service.execute(gateway, "trace", request), 403, "DENIED")
    assert len(service.calls) == 2
    body = json.dumps(denied)
    for identifier in (PROTECTED_ID, "protected-edge-id", POSITION_ONE):
        assert identifier not in body


def test_mfx16_hidden():
    service = _Service()
    gateway = service.new_facade()
    service.policy.hidden_refs.add(PROTECTED_ID)
    service.result = _vector("read", "result.valid_failed")

    hidden = _request("read")
    hidden["payload"]["ref"]["id"] = PROTECTED_ID
    hidden["request_id"] = "req-hidden"
    absent = _request("read")
    absent["payload"]["ref"]["id"] = "absent-source-id"
    absent["request_id"] = "req-absent"

    hidden_result = _reject("read", service.execute(gateway, "read", hidden), 404, "NOT_FOUND")
    absent_result = _reject("read", service.execute(gateway, "read", absent), 404, "NOT_FOUND")
    assert hidden_result["request_id"] == "req-hidden"
    assert absent_result["request_id"] == "req-absent"
    assert json.dumps(hidden_result | {"request_id": "masked"}) == json.dumps(
        absent_result | {"request_id": "masked"}
    )
    assert PROTECTED_ID not in json.dumps(hidden_result)
    assert [payload["ref"]["id"] for _, payload in service.calls] == ["absent-source-id"]


@pytest.mark.parametrize(
    ("operation", "logical_status", "http"),
    [
        ("search", "OK", 200),
        ("search", "PARTIAL", 200),
        ("compile", "ACCEPTED", 202),
        ("patch", "PENDING_REVIEW", 202),
        ("read", "FAILED", 404),
        ("cancel", "CANCELLED", 409),
    ],
)
def test_mfx33_envelope(operation, logical_status, http):
    service = _Service()
    gateway = service.new_facade()
    service.result = _vector(operation, f"result.valid_{logical_status.lower()}")
    if operation == "search":
        service.result["data"]["next_cursor"] = None
    replies = []
    for client in ("sdk", "cli", "mcp", "web"):
        status, body = service.execute(gateway, operation, _request(operation), client=client)
        assert (status, body["status"]) == (http, logical_status)
        cks.validate_result(operation, body)
        replies.append(body)
    assert all(body == replies[0] for body in replies[1:])


@pytest.mark.parametrize("case", ["ok", "cancelled"])
def test_dto07_cancel(case):
    service = _Service()
    gateway = service.new_facade()
    service.result = _vector("cancel", f"result.valid_{case}")
    response = service.execute(gateway, "cancel", _request("cancel"))
    if case == "cancelled":
        _reject("cancel", response, 409, "CANCELLED")
    else:
        status, result = response
        assert (status, result["status"], result["data"]["state"]) == (200, "OK", "CANCELLED")
        assert result["data"]["job_id"] == service.calls[0][1]["job_id"]
        assert result["error"] is None
        cks.validate_result("cancel", result)


def test_facade_explains_newer_ledger(tmp_path):
    """The typed storage refusal keeps the public code and gives the plain diagnosis."""
    path = tmp_path / "publication.sqlite"
    with closing(sqlite3.connect(path)) as db:
        migrate(db, MIGRATIONS)
    service = _Service()
    service.result = _vector("capture", "result.valid_accepted")

    def write():
        with closing(sqlite3.connect(path)) as db:
            migrate(db, MIGRATIONS)

    service.after_retrieval = write
    gateway = service.new_facade()
    request = _request("capture")
    assert service.execute(gateway, "capture", request)[0] == 202
    add_newer_step(path)

    response = service.execute(gateway, "capture", request)

    result = _reject("capture", response, 500, "PERMANENT_FAILURE")
    assert result["error"]["safe_message"] == NEWER_UNCHANGED
