"""Offline D10 product CLI oracles at the public entry point."""

import json
import sys
from copy import deepcopy
from io import BytesIO, StringIO, TextIOWrapper

import pytest

from cognia.cli import evidence, product

from .test_evidence import VECTORS, _kb_args, _result, cli, contracts


KEY = "caller-key-71"
DIGEST = "f16d05ec6b29248d2c61adb1e9263f78e4f7bace1b955014a2d17872cfe4064d"
EXPIRY = "2099-12-13T00:00:00Z"
ROUTES = {
    "compile": ("compile", "S1", "--profile-id", "fake"),
    "proposal_read": ("proposal", "read", "P1"),
    "approve": ("approve", "P1", "--digest", DIGEST, "--expiry", EXPIRY),
    "read": ("wiki", "open", "W1"),
    "correct": ("correct", "S1", "--from", "-"),
    "audit": ("audit", "--scope", "software"),
}
MUTATIONS = ("compile", "approve", "correct", "audit")
ASYNC_OPERATIONS = {"compile", "correct"}


def _vector_payload(operation):
    vectors = json.loads((VECTORS / f"{operation}.json").read_text(encoding="utf-8"))
    return next(
        case["instance"]["payload"] for case in vectors["cases"]
        if case["id"] == f"{operation}.request.valid"
    )


def _expected_payload(operation):
    payload = _vector_payload(operation)
    if operation == "approve":
        payload["expiry"] = EXPIRY
    elif operation == "read":
        payload["ref"].update(kind="wiki", id="W1")
    return payload


class FakeStatusPort:
    def __init__(self):
        self.requests = []

    def read(self, request):
        self.requests.append(request["payload"])
        committed_revision = 12
        searchable_revision = 9
        result = _result("status", "valid_ok")
        result["data"].update(
            committed_revision=committed_revision,
            searchable_snapshot="manifest-kestrel",
            view_lag={"evidence": committed_revision - searchable_revision, "wiki": 0},
            resource_stats={"wall_ms": 42},
        )
        return result


class FakeFacade:
    def __init__(self):
        self.calls = []
        self.results = []
        self.status = FakeStatusPort()
        self.outcome = "success"

    def dispatch(self, operation, request):
        self.calls.append((operation, request))
        if self.outcome == "exception":
            raise RuntimeError("private diagnostic from the fake port")
        if self.outcome == "failure":
            result = evidence._failure(request["request_id"], "NOT_FOUND", "Not found.")
        elif operation == "status":
            result = self.status.read(request)
        else:
            case = "valid_accepted" if operation in ASYNC_OPERATIONS else "valid_ok"
            result = _result(operation, case)
        result["request_id"] = request["request_id"]
        self.results.append(deepcopy(result))
        return result


@pytest.fixture
def product_cli(cli, monkeypatch, tmp_path, capsys):
    facade = FakeFacade()

    def open_facade(root):
        assert root == tmp_path
        return facade

    monkeypatch.setattr(evidence, "open_evidence", open_facade)
    monkeypatch.setattr(product, "open_product", open_facade, raising=False)

    def invoke(command, *, stdin=None):
        if stdin is None:
            patch = _vector_payload("correct")
            del patch["target_ref"]
            stdin = StringIO(json.dumps(patch))
        monkeypatch.setattr(sys, "stdin", stdin)
        try:
            code = cli.main(_kb_args(tmp_path, command))
        except SystemExit as error:
            code = error.code
        return code, capsys.readouterr()

    return invoke, facade


@pytest.mark.parametrize("operation", ROUTES)
def test_mfx33_verbs(product_cli, contracts, operation):
    invoke, facade = product_cli
    spec = contracts.index["operations"][operation]
    key_args = ("--idempotency-key", KEY) if spec["mutation"] else ()
    code, _ = invoke((*ROUTES[operation], *key_args))

    forwarded = [
        (name, request["namespace"], request["scope_ids"], request["payload"],
         contracts.errors(spec["request_schema"], request))
        for name, request in facade.calls
    ]
    scopes = ["software"] if operation == "audit" else ["local"]
    assert (code, forwarded) == (0, [(operation, "fixture", scopes, _expected_payload(operation), [])])


@pytest.mark.parametrize("operation", MUTATIONS)
def test_dto05_key(product_cli, operation):
    invoke, facade = product_cli
    missing_code, _ = invoke(ROUTES[operation])
    missing_calls = facade.calls.copy()
    valid_code, _ = invoke((*ROUTES[operation], "--idempotency-key", KEY))

    forwarded = [(name, request.get("idempotency_key")) for name, request in facade.calls]
    assert (missing_code != 0, missing_calls, valid_code, forwarded) == (
        True, [], 0, [(operation, KEY)],
    )


def test_cli_legacy_backup_flags_cannot_publish(product_cli, tmp_path):
    invoke, facade = product_cli
    destination = tmp_path / "registered-local-destination"
    code, output = invoke(("backup", "--destination-id", destination.name, "--idempotency-key", KEY))

    assert (code, json.loads(output.out)["error"]["code"], facade.calls) == (1, "INVALID_REQUEST", [])
    assert not destination.exists()


@pytest.mark.parametrize("stdin_kind", ["strict", "surrogateescape", "bytes", "text"])
def test_cli_json_rejects_undecodable_correction_stdin(product_cli, contracts, stdin_kind):
    invoke, facade = product_cli
    command = (*ROUTES["correct"], "--idempotency-key", KEY)
    patch = _vector_payload("correct")
    del patch["target_ref"]
    invalid_bytes = b"\xed\xb2\x80" if stdin_kind == "bytes" else b"\xff"
    raw = json.dumps(patch).encode("utf-8").replace(b'"clarification"', b'"clarification' + invalid_bytes + b'"')
    if stdin_kind == "bytes":
        stdin = BytesIO(raw)
    elif stdin_kind == "text":
        stdin = StringIO(raw.decode("utf-8", errors="surrogateescape"))
    else:
        stdin = TextIOWrapper(BytesIO(raw), encoding="utf-8", errors=stdin_kind)
    with stdin:
        code, output = invoke(command, stdin=stdin)
    result = json.loads(output.out)

    assert (code, result["status"], facade.calls, output.err) == (1, "FAILED", [], "")
    assert result["error"]["code"] == "INVALID_REQUEST"
    assert contracts.errors("correct.result", result) == []


def test_cli_correct_rejects_target_ref_in_stdin(product_cli, contracts):
    invoke, facade = product_cli
    command = (*ROUTES["correct"], "--idempotency-key", KEY)
    patch = _vector_payload("correct")
    patch["target_ref"] = {"kind": "source", "id": "S2"}
    code, output = invoke(command, stdin=StringIO(json.dumps(patch)))

    assert (code, output.err, len(facade.calls)) == (1, "", 0)
    assert output.out.count("\n") == 1
    result = json.loads(output.out)
    assert (result["status"], result["error"]["code"]) == ("FAILED", "INVALID_REQUEST")
    assert contracts.errors("correct.result", result) == []


def test_cli_lag(product_cli, contracts):
    invoke, facade = product_cli
    code, output = invoke(("job", "status", "J1"))
    result = json.loads(output.out)
    data = result["data"]

    assert (
        code, facade.status.requests, data["committed_revision"], data["searchable_snapshot"],
        data.get("view_lag"), facade.results, contracts.errors("status.result", result),
    ) == (
        0, [{"job_id": "J1"}], 12, "manifest-kestrel", {"evidence": 3, "wiki": 0}, [result], [],
    )


@pytest.mark.parametrize("outcome", ["success", "failure", "exception", "missing-key", "missing-value"])
def test_cli_json(product_cli, contracts, outcome):
    invoke, facade = product_cli
    facade.outcome = outcome
    command = ROUTES["audit"]
    if outcome == "missing-value":
        command = (*command, "--idempotency-key")
    elif outcome != "missing-key":
        command = (*command, "--idempotency-key", KEY)
    code, output = invoke(command)
    result = json.loads(output.out)
    expected_error = {
        "success": None,
        "failure": "NOT_FOUND",
        "exception": "PERMANENT_FAILURE",
        "missing-key": "INVALID_REQUEST",
        "missing-value": "INVALID_REQUEST",
    }[outcome]

    assert (
        code == 0, result["status"], (result["error"] or {}).get("code"),
        contracts.errors("audit.result", result), len(facade.calls),
        facade.results == [result] if outcome in {"success", "failure"} else facade.results == [],
        "private diagnostic" in output.err,
    ) == (
        outcome == "success", "OK" if outcome == "success" else "FAILED", expected_error,
        [], 0 if outcome in {"missing-key", "missing-value"} else 1, True, False,
    )
    if outcome == "failure":
        assert result["error"] == {
            "code": "NOT_FOUND", "safe_message": "Not found.", "retryable": False,
        }
