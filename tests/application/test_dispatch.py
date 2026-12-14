"""D8a dispatch oracles using the frozen CKS vectors and fake handlers."""

import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from cognia.application import dispatch
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext


MUTATIONS = (
    "capture", "compile", "approve", "patch", "correct", "revoke",
    "purge", "cancel", "audit", "backup", "restore", "relocate",
)
READS = ("proposal_read", "search", "read", "trace", "context", "status", "capabilities", "doctor")
ACCEPTED = tuple(operation for operation in MUTATIONS if operation != "cancel")
REVIEW = ("patch", "correct")
NOW = datetime(2026, 12, 12, 11, 59, tzinfo=timezone.utc)
IDENTITY = AuthorityContext("service-user", "fixture", ("engineering",), "pin1", "admin", 7)
BASE_REVISION = 4


def vector(operation, case):
    path = cks.default_root() / "vectors" / f"{operation}.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return next(item["instance"] for item in cases if item["id"] == f"{operation}.{case}")


def envelope(operation):
    return vector(operation, "request.valid") | {"snapshot": IDENTITY.snapshot}


def result_envelope(operation, request, status="failed"):
    return vector(operation, f"result.valid_{status}") | {
        "request_id": request["request_id"],
        "snapshot": IDENTITY.snapshot,
    }


def send(dispatcher, operation, request, policy):
    return dispatcher.dispatch(
        operation, request, identity=IDENTITY, policy=policy, now=NOW,
        base_revision=BASE_REVISION if operation in MUTATIONS else None,
    )


@pytest.fixture
def handlers():
    return {operation: Mock(name=operation) for operation in MUTATIONS + READS}


@pytest.fixture
def policy():
    policy = Mock()
    policy.authorize.return_value = True
    return policy


@pytest.mark.parametrize("operation", MUTATIONS)
def test_dto05_mutations(operation, handlers, policy):
    request = envelope(operation)
    cks.validate_request(operation, request)
    del request["idempotency_key"]
    dispatcher = dispatch.Dispatcher(handlers)

    with pytest.raises(ValueError):
        send(dispatcher, operation, request, policy)

    handlers[operation].assert_not_called()


@pytest.mark.parametrize("operation", READS)
def test_dto05_reads(operation, handlers, policy):
    request = envelope(operation)
    cks.validate_request(operation, request)
    dispatcher = dispatch.Dispatcher(handlers)

    with pytest.raises(ValueError):
        send(dispatcher, operation, request | {"idempotency_key": "unexpected-key"}, policy)

    handlers[operation].assert_not_called()


@pytest.mark.parametrize("operation", MUTATIONS)
def test_dto05_actor(operation, handlers, policy):
    request = envelope(operation)
    dispatcher = dispatch.Dispatcher(handlers)
    for field, forged in {"actor_ref": "forged-admin", "policy_epoch": 99, "base_revision": 99}.items():
        for tampered in (
            request | {field: forged},
            request | {"payload": request["payload"] | {field: forged}},
        ):
            with pytest.raises(ValueError):
                send(dispatcher, operation, tampered, policy)
            handlers[operation].assert_not_called()

    handler = handlers[operation]
    handler.return_value = result_envelope(operation, request)
    policy.authorize.return_value = False
    with pytest.raises(PermissionError):
        send(dispatcher, operation, request, policy)
    handler.assert_not_called()

    policy.authorize.return_value = True
    send(dispatcher, operation, request, policy)
    handler.assert_called_once()
    context, payload = handler.call_args.args
    assert (context["actor_ref"], context["policy_epoch"], context["base_revision"]) == (
        IDENTITY.actor_ref, IDENTITY.policy_epoch, BASE_REVISION,
    )
    assert payload == request["payload"]


def test_mfx33_dispatch(handlers, policy):
    manifest = cks.default().index["operations"]
    assert {op for op, spec in manifest.items() if spec["mutation"]} == set(MUTATIONS)
    assert {op for op, spec in manifest.items() if not spec["mutation"]} == set(READS)
    assert len(manifest) == 20
    assert {op for op, spec in manifest.items() if "ACCEPTED" in spec["statuses"]} == set(ACCEPTED)
    assert {op for op, spec in manifest.items() if "PENDING_REVIEW" in spec["statuses"]} == set(REVIEW)

    for operation, handler in handlers.items():
        request = envelope(operation) | {"request_id": f"req-{operation}"}
        status = "accepted" if operation in ACCEPTED else "ok"
        handler.return_value = result_envelope(operation, request, status)

    dispatcher = dispatch.Dispatcher(handlers)
    for operation, handler in handlers.items():
        request = envelope(operation) | {"request_id": f"req-{operation}"}
        assert send(dispatcher, operation, request, policy) == handler.return_value, operation
        handler.assert_called_once()
        context, payload = handler.call_args.args
        cks.validate("trusted_context", context)
        assert context["operation"] == operation
        assert context["request_id"] == request["request_id"]
        assert context["snapshot"] == IDENTITY.snapshot
        assert payload == request["payload"]
        if operation in MUTATIONS:
            assert context["idempotency"]["key"] == request["idempotency_key"]
        else:
            assert context["idempotency"] is None
            assert context["base_revision"] is None
        handler.reset_mock()
        assert all(candidate.call_count == 0 for candidate in handlers.values())


@pytest.mark.parametrize("operation", ACCEPTED)
def test_dto07_job(operation, handlers, policy):
    request = envelope(operation)
    valid = result_envelope(operation, request, "accepted")
    cks.validate_result(operation, valid)
    data = valid["data"].copy()
    del data["job_id"]
    handler = handlers[operation]
    handler.return_value = valid | {"data": data}
    dispatcher = dispatch.Dispatcher(handlers)

    with pytest.raises(ValueError):
        send(dispatcher, operation, request, policy)

    handler.assert_called_once()
    handler.return_value = valid
    assert send(dispatcher, operation, request, policy) == valid


@pytest.mark.parametrize("operation", REVIEW)
def test_dto07_review(operation, handlers, policy):
    request = envelope(operation)
    valid = result_envelope(operation, request, "pending_review")
    cks.validate_result(operation, valid)
    handler = handlers[operation]
    dispatcher = dispatch.Dispatcher(handlers)
    for field in ("proposal_ref", "proposal_digest"):
        data = valid["data"].copy()
        del data[field]
        handler.return_value = valid | {"data": data}

        with pytest.raises(ValueError):
            send(dispatcher, operation, request, policy)

        handler.assert_called_once()
        handler.reset_mock()
    handler.return_value = valid
    assert send(dispatcher, operation, request, policy) == valid
