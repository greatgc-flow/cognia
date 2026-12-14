"""D10s in-process SDK contract oracles."""

from copy import deepcopy
import json

import pytest

from cognia.application import sdk
from cognia.contracts import cks


class _FakeFacade:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def execute(self, operation, request, **kwargs):
        self.calls.append((operation, deepcopy(request), kwargs))
        return self.outcomes.pop(0)


def _vector(operation, case):
    vectors = cks.default().root / "vectors" / f"{operation}.json"
    cases = json.loads(vectors.read_text(encoding="utf-8"))["cases"]
    return next(row["instance"] for row in cases if row["id"] == f"{operation}.{case}")


def _request(operation="search"):
    return _vector(operation, "request.valid")


def test_mfx33_sdk_has_zero_divergent_logical_statuses():
    operation = "search"
    for logical_status, http_status, error in (
        ("ok", 200, None),
        ("failed", 400, {"code": "INVALID_REQUEST"}),
        ("failed", 403, {"code": "DENIED"}),
        ("failed", 404, {"code": "NOT_FOUND"}),
        ("failed", 409, {"code": "CONFLICT"}),
        ("failed", 429, {"code": "RATE_LIMITED"}),
        ("failed", 503, {"code": "TIMEOUT"}),
        ("cancelled", 499, {"code": "CANCELLED"}),
    ):
        result = {"version": cks.RESULT_VERSION, "request_id": "req-1",
                  "status": logical_status.upper(), "snapshot": None, "data": {},
                  "warnings": [], "usage": {"wall_ms": 0, "tokens_measured": None},
                  "error": None if error is None else error | {"retryable": False, "safe_message": "Safe."}}
        facade = _FakeFacade([(http_status, result)])
        client = sdk.Client(facade, identity=object())
        mapped = client.call(operation, _request(operation))
        assert mapped.status == logical_status


def test_sdk_unknown_forwards_zero_unsupported_operations():
    facade = _FakeFacade([])
    client = sdk.Client(facade, identity=object())
    with pytest.raises((ValueError, KeyError)):
        client.call("not-an-operation", {})
    assert facade.calls == []


def test_sdk_identity_allows_zero_user_actor_overrides():
    facade = _FakeFacade([])
    client = sdk.Client(facade, identity=object())
    request = _request()
    request["actor_ref"] = "user-selected-actor"
    with pytest.raises((ValueError, TypeError)):
        client.call("search", request)
    assert facade.calls == []


def test_sdk_retry_uses_one_original_key_per_retry_series():
    operation = "capture"
    assert cks.default().index["operations"][operation]["mutation"]
    request = _request(operation)
    key = request["idempotency_key"]
    failed = {"version": cks.RESULT_VERSION, "request_id": "req-1", "status": "FAILED",
              "snapshot": None, "data": None, "warnings": [],
              "usage": {"wall_ms": 0, "tokens_measured": None},
              "error": {"code": "TIMEOUT", "retryable": True, "safe_message": "Safe."}}
    accepted = _vector(operation, "result.valid_accepted")
    facade = _FakeFacade([(504, failed), (202, accepted)])
    client = sdk.Client(facade, identity=object())
    client.call(operation, request, retries=1)
    keys = [call[1]["idempotency_key"] for call in facade.calls]
    assert keys == [key, key]
