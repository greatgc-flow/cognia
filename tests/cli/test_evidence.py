"""D6 offline console acceptance tests for MFX19/33 and AT22/16."""
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest


WORKTREE = Path(__file__).resolve().parents[2]
IMPORT_ROOT = WORKTREE / "src"
PYTHON = "D:/Engram2/workspace/cognia/.venv/Scripts/python.exe"
VECTORS = WORKTREE / "contracts" / "cks" / "v1" / "vectors"

SEARCH = ("search", "0012", "--mode", "exact")
ROUTES = {
    "init": ("init",),
    "doctor": ("doctor",),
    "capture": (
        "ingest", "--root-id", "fixture", "--relative-path", "a.md",
        "--idempotency-key", "idem-1",
    ),
    "status": ("job", "status", "J1"),
    "search": SEARCH,
    "trace": ("trace", "SP1", "--kind", "span", "--revision", "1"),
}
SUCCESS_VECTORS = {
    "doctor": "valid_ok",
    "capture": "valid_accepted",
    "status": "valid_ok",
    "search": "valid_ok",
    "trace": "valid_ok",
}
ROUTE_PAYLOADS = {
    "doctor": {},
    "capture": {"root_id": "fixture", "relative_path": "a.md"},
    "status": {"job_id": "J1"},
    "search": {"query": "0012", "mode": "exact"},
    "trace": {"ref": {"namespace": "fixture", "kind": "span", "id": "SP1", "revision": 1}},
}
PENDING_WARNING = {"code": "PROJECTION_PENDING", "ref": "J1", "safe_message": "Compilation pending."}


def _check_import_root():
    import cognia

    if not Path(cognia.__file__).resolve().is_relative_to(IMPORT_ROOT.resolve()):
        pytest.skip(f"NOT_RUN: cognia imported from {cognia.__file__}")


def _result(operation, case):
    vectors = json.loads((VECTORS / f"{operation}.json").read_text(encoding="utf-8"))
    return next(
        vector["instance"] for vector in vectors["cases"]
        if vector["id"] == f"{operation}.result.{case}"
    )


class StubFacade:
    def __init__(self):
        self.calls = []
        self.denial_code = None
        self.incomplete_coverage = False
        self.legacy = []

    def legacy_paths(self, scope_ids, namespace=None):
        self.calls.append(("legacy_paths", tuple(scope_ids)))
        if self.legacy and isinstance(self.legacy[0], Exception):
            raise self.legacy.pop(0)
        return tuple(self.legacy.pop(0)) if self.legacy else ()

    def init(self, request_id):
        self.calls.append(("init", None))
        # Proposed stub-local receipt. A1 has no init operation.
        return {
            "version": "1.1", "request_id": request_id, "status": "OK",
            "snapshot": None, "data": {"initialized": True}, "warnings": [],
            "usage": {"wall_ms": 0, "tokens_measured": None}, "error": None,
        }

    def dispatch(self, operation, request):
        self.calls.append((operation, request))
        if self.denial_code:
            result = _result(operation, "valid_failed")
            if self.denial_code == "DENIED":
                result["error"].update(code="DENIED", safe_message="Access denied.")
        elif operation == "search" and self.incomplete_coverage:
            result = _result("search", "valid_partial")
            if request["payload"]["strict"]:
                result = _result("search", "valid_failed")
                result["error"] = {
                    "code": "INCOMPLETE_COVERAGE", "retryable": True,
                    "safe_message": "A required partition is unavailable.",
                }
        else:
            result = _result(operation, SUCCESS_VECTORS[operation])
            if operation == "doctor":
                data = result["data"]
                data["service_mode"] = "evidence_only"
                data["dependency_status"][0]["state"] = "OK"
                data["dependency_status"].append({
                    "name": "model", "required": False, "state": "MISSING", "detail_code": None,
                })
                data["checks"][0]["state"] = "PASS"
            elif operation == "status":
                result["warnings"] = [PENDING_WARNING.copy()]
            elif operation == "search":
                result["data"]["hits"][0]["channel"] = request["payload"]["mode"]
                result["warnings"] = [{"code": "LEXICAL_ONLY", "ref": None}]
        result["request_id"] = request["request_id"]
        return result


@pytest.fixture
def contracts():
    _check_import_root()
    from cognia.contracts.cks import Contracts

    return Contracts(VECTORS.parent)


@pytest.fixture
def cli():
    _check_import_root()
    from cognia.cli import main

    return main


def test_search_top_k(kb, capsys):
    invoke, facade, _ = kb
    invoke(SEARCH)
    assert facade.calls[-1][1]["payload"]["top_k"] == 20
    invoke(SEARCH + ("--top-k", "5"))
    assert facade.calls[-1][1]["payload"]["top_k"] == 5
    calls = len(facade.calls)
    for bad in ("0", "101", "x"):
        with pytest.raises(SystemExit):
            invoke(SEARCH + ("--top-k", bad))
        capsys.readouterr()
    assert len(facade.calls) == calls


def _kb_args(root, command):
    return ["--data-root", str(root), "kb", "--namespace", "fixture", *command]


@pytest.fixture
def kb(cli, monkeypatch, tmp_path, capsys):
    from cognia.cli import evidence

    facade = StubFacade()
    opened_roots = []

    def open_evidence(root):
        opened_roots.append(root)
        return facade

    monkeypatch.setattr(evidence, "open_evidence", open_evidence, raising=False)

    def invoke(command):
        code = cli.main(_kb_args(tmp_path, command))
        output = capsys.readouterr()
        return code, json.loads(output.out), output.err

    return invoke, facade, opened_roots


@pytest.mark.parametrize("operation", ROUTES)
def test_cli_routes(kb, tmp_path, contracts, operation):
    invoke, facade, opened_roots = kb
    code, result, stderr = invoke(ROUTES[operation])
    dispatched = []
    for name, request in facade.calls:
        if request is None:
            dispatched.append((name, [], None))
            continue
        errors = contracts.errors(f"{name}.request", request)
        expected_keys = ROUTE_PAYLOADS.get(name, {})
        forwarded = {
            "namespace": request.get("namespace"),
            "request_id": request.get("request_id"),
            "payload": {key: request.get("payload", {}).get(key) for key in expected_keys},
            "idempotency_key": request.get("idempotency_key"),
        }
        dispatched.append((name, errors, forwarded))
    expected = None
    if operation != "init":
        expected = {
            "namespace": "fixture", "request_id": result["request_id"],
            "payload": ROUTE_PAYLOADS[operation],
            "idempotency_key": "idem-1" if operation == "capture" else None,
        }
    assert (code, stderr, opened_roots, dispatched) == (0, "", [tmp_path], [(operation, [], expected)])


def test_cli_routes_lab(cli, monkeypatch, tmp_path, capsys):
    calls = []

    def report(job_id, output_format):
        calls.append((job_id, output_format))
        return '{"job_id":"lab-1"}\n'

    def open_lab_compare(root):
        calls.append(root)
        return SimpleNamespace(report=report)

    monkeypatch.setattr(cli, "open_lab_compare", open_lab_compare)
    code = cli.main(["--data-root", str(tmp_path), "lab", "report", "lab-1"])
    output = capsys.readouterr()
    assert (code, calls, output.out, output.err) == (
        0, [tmp_path, ("lab-1", "jsonl")], '{"job_id":"lab-1"}\n', "",
    )


def _run_cli_child(tmp_path, script, args, *, stdin=None):
    check_import_root = """
import sys
from pathlib import Path

import cognia

if not Path(cognia.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve()):
    sys.exit(f"NOT_RUN: cognia imported from {cognia.__file__}")
"""
    try:
        completed = subprocess.run(
            [PYTHON, "-c", check_import_root + script, str(IMPORT_ROOT), *args],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(IMPORT_ROOT)},
            input=stdin,
            text=True,
            capture_output=True,
            timeout=30,
        )
    except PermissionError as exc:
        pytest.skip(f"NOT_RUN: fresh interpreter denied ({exc})")
    if completed.stderr.startswith("NOT_RUN:"):
        pytest.skip(completed.stderr.strip())
    return completed


def test_cli_routes_lab_loads_offline_dispatch_lazily(tmp_path):
    script = """
from cognia.cli import main as cli

if "open_lab_compare" in vars(cli):
    sys.exit("Lab dispatch was already bound at import time.")
code = cli.main(sys.argv[2:])
if "open_lab_compare" not in vars(cli):
    sys.exit("Lab dispatch was not bound by main.")
sys.exit(code)
"""
    completed = _run_cli_child(tmp_path, script, [
        "--data-root", str(tmp_path), "lab", "compare", "--offline", "--fake", "--json",
    ])
    receipt = json.loads(completed.stdout) if completed.returncode == 0 else {}
    assert (completed.returncode, completed.stderr, receipt.get("state")) == (0, "", "SUCCEEDED")


@pytest.mark.parametrize(("cli_mode", "request_mode"), [("exact", "exact"), ("fts", "lexical")])
def test_mfx19_cli(kb, cli_mode, request_mode):
    invoke, facade, _ = kb
    _, doctor, _ = invoke(ROUTES["doctor"])
    capture_code, capture, _ = invoke(ROUTES["capture"])
    _, job, _ = invoke(ROUTES["status"])
    code, search, _ = invoke(("search", "0012", "--mode", cli_mode))
    dependencies = {item["name"]: item["state"] for item in doctor["data"]["dependency_status"]}
    assert (
        doctor["data"]["service_mode"], dependencies["model"], dependencies["sqlite-fts5"],
        capture_code, capture["status"], capture["data"]["job_id"], job["data"]["job_id"],
        job["data"]["counts"]["pending"], job["warnings"], code, search["status"],
        facade.calls[-1][1]["payload"]["mode"],
        [(hit["unit_id"], hit["channel"]) for hit in search["data"]["hits"]],
    ) == (
        "evidence_only", "MISSING", "OK", 0, "ACCEPTED", "J1", "J1", 2, [PENDING_WARNING],
        0, "OK", request_mode, [("U1", request_mode)],
    )


def _result_errors(contracts, operation, result):
    errors = contracts.errors("envelope.result", result)
    if operation != "init":
        schema = contracts.index["operations"][operation]["result_schema"]
        errors += contracts.errors(schema, result)
    return errors


@pytest.mark.parametrize("existing", [False, True], ids=["missing", "populated"])
def test_mfx33_unconfigured_init_cannot_claim_success(cli, contracts, tmp_path, capsys, existing):
    root = tmp_path / "workspace"
    marker = root / "fixture.txt"
    if existing:
        root.mkdir()
        marker.write_bytes(b"original")

    code = cli.main(_kb_args(root, ROUTES["init"]))
    result = json.loads(capsys.readouterr().out)
    contents = {
        path: path.read_bytes() if path.is_file() else None
        for path in tmp_path.rglob("*")
    }
    assert (
        code != 0, result["status"], result["data"], (result["error"] or {}).get("code"),
        _result_errors(contracts, "init", result), contents,
    ) == (
        True, "FAILED", None, "UNAVAILABLE", [], {root: None, marker: b"original"} if existing else {},
    )


def test_cli_init_preserves_request_id(cli, monkeypatch, tmp_path, capsys):
    from cognia.cli import evidence

    request_id = "a" * 32
    ids = iter((request_id, "b" * 32))
    monkeypatch.setattr(evidence, "uuid4", lambda: SimpleNamespace(hex=next(ids)))
    code = cli.main(_kb_args(tmp_path, ROUTES["init"]))
    output = capsys.readouterr()
    # Owner D6 2026-12-14: unconfigured init fails (nonzero) but keeps the request id.
    assert (code != 0, json.loads(output.out)["request_id"]) == (True, request_id)


def test_cli_unconfigured_facade_is_unavailable(cli, contracts, tmp_path, capsys, monkeypatch):
    config = tmp_path / "missing" / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    code = cli.main(_kb_args(tmp_path, ROUTES["doctor"]))
    output = capsys.readouterr()
    result = json.loads(output.out)
    error = result["error"]
    assert (code, result["status"], error["code"], error["retryable"]) == (1, "FAILED", "UNAVAILABLE", True)
    assert _result_errors(contracts, "doctor", result) == []
    lines = error["safe_message"].splitlines()
    assert lines[0].startswith(f"Knowledge base not set up for data root {tmp_path}.")
    assert r'cognia kb setup "%USERPROFILE%\CogniaKB"' in lines
    assert lines[-1] == f"Config file: {config}"


def test_cli_reindex_uses_capture_dispatch_only(kb, contracts):
    invoke, facade, _ = kb
    facade.legacy = [[("src-a", "root-1", "a.txt"), ("src-b", "root-2", None)], []]
    code, result, err = invoke(("reindex",))
    assert [call[0] for call in facade.calls] == ["legacy_paths", "capture", "legacy_paths"]
    assert facade.calls[0] == ("legacy_paths", ("local",))
    assert facade.calls[2] == ("legacy_paths", ("local",))
    request = facade.calls[1][1]
    contracts.validate_request("capture", request)
    assert request["payload"] == {"root_id": "root-1", "relative_path": "a.txt"}
    assert request["idempotency_key"] == f"reindex:{request['request_id']}"
    assert (code, err, result["status"], result["error"]) == (0, "", "OK", None)
    assert result["data"] == {"reindexed": ["src-a"], "failed": [], "skipped": ["src-b"], "remaining": 0}


@pytest.mark.parametrize("legacy", [
    [TimeoutError("UNAVAILABLE")],
    [[("src-a", "root-1", "a.txt")], TimeoutError("UNAVAILABLE")],
], ids=["first-call", "second-call"])
def test_cli_reindex_timeout_is_retryable_unavailable(kb, legacy):
    invoke, facade, _ = kb
    facade.legacy = list(legacy)
    code, result, _ = invoke(("reindex",))
    assert (code, result["status"], result["error"]["code"], result["error"]["retryable"]) == (
        1, "FAILED", "UNAVAILABLE", True,
    )
    assert "again" in result["error"]["safe_message"]


def test_cli_reindex_none_after_capture_is_unavailable(kb):
    invoke, facade, _ = kb
    facade.legacy = [[("src-a", "root-1", "a.txt")]]
    facade.legacy_paths = lambda scope_ids, namespace=None: (
        facade.calls.append(("legacy_paths", tuple(scope_ids))) or
        (tuple(facade.legacy.pop(0)) if facade.legacy else None)
    )
    code, result, _ = invoke(("reindex",))
    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")


def test_cli_reindex_bad_item_does_not_end_the_run(kb):
    invoke, facade, _ = kb
    facade.legacy = [[("bad", "root-1", "../outside.txt"), ("good", "root-1", "a.txt")], []]
    code, result, _ = invoke(("reindex",))
    assert (code, result["status"], result["data"]) == (1, "OK", {
        "reindexed": ["good"], "failed": [{"id": "bad", "code": "INVALID_REQUEST"}],
        "skipped": [], "remaining": 0,
    })
    assert [call[0] for call in facade.calls] == ["legacy_paths", "capture", "legacy_paths"]


def test_cli_reindex_failed_result_without_error_does_not_end_the_run(kb):
    invoke, facade, _ = kb
    facade.legacy = [[("one", "root-1", "a.txt"), ("two", "root-1", "b.txt")], []]
    real = facade.dispatch

    def dispatch(operation, request):
        out = real(operation, request)
        if request["payload"]["relative_path"] == "a.txt":
            out = {**out, "status": "FAILED", "error": None}
        return out

    facade.dispatch = dispatch
    code, result, _ = invoke(("reindex",))
    assert (code, result["status"], result["data"]) == (1, "OK", {
        "reindexed": ["two"], "failed": [{"id": "one", "code": "FAILED"}], "skipped": [], "remaining": 0,
    })


def test_cli_reindex_unconfigured_is_unavailable(cli, tmp_path, capsys):
    code = cli.main(_kb_args(tmp_path, ("reindex",)))
    result = json.loads(capsys.readouterr().out)
    assert (code, result["status"], result["error"]["code"], result["error"]["retryable"]) == (
        1, "FAILED", "UNAVAILABLE", True,
    )


def test_cli_invalid_request_is_rejected_before_opening_facade(kb, contracts):
    invoke, _, opened_roots = kb
    code, result, _ = invoke((
        "ingest", "--root-id", "fixture", "--relative-path", "../outside.md",
        "--idempotency-key", "idem-1",
    ))
    assert (
        code, result["status"], result["error"], opened_roots,
        _result_errors(contracts, "capture", result),
    ) == (
        1, "FAILED",
        {"code": "INVALID_REQUEST", "retryable": False,
         "safe_message": "This path is refused ('.' or '..' part). "
                         "Use plain folder and file names under the import root."},
        [], [],
    )


def test_cli_dispatch_exception_is_reported_as_permanent_failure(cli, contracts, monkeypatch, tmp_path, capsys):
    from cognia.cli import evidence

    def fail_to_open(root):
        raise RuntimeError("private fixture failure")

    monkeypatch.setattr(evidence, "open_evidence", fail_to_open)
    code = cli.main(_kb_args(tmp_path, ROUTES["doctor"]))
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert (
        code, result["status"], result["error"], output.err, _result_errors(contracts, "doctor", result),
    ) == (
        1, "FAILED",
        {"code": "PERMANENT_FAILURE", "retryable": False, "safe_message": "Evidence dispatch failed."},
        "error PERMANENT_FAILURE: Evidence dispatch failed.\n", [],
    )


@pytest.mark.parametrize("operation", ROUTES)
def test_mfx33_json(kb, contracts, operation):
    invoke, _, _ = kb
    code, result, stderr = invoke(ROUTES[operation])
    expected_status = "ACCEPTED" if operation == "capture" else "OK"
    receipt = result["data"] if operation == "init" else None
    assert (
        code, stderr, result["status"], _result_errors(contracts, operation, result), receipt,
    ) == (
        0, "", expected_status, [], {"initialized": True} if operation == "init" else None,
    )


@pytest.mark.parametrize("operation", SUCCESS_VECTORS)
@pytest.mark.parametrize("denial_code", ["DENIED", "NOT_FOUND"])
def test_mfx33_denial(kb, contracts, operation, denial_code):
    invoke, facade, _ = kb
    facade.denial_code = denial_code
    code, result, _ = invoke(ROUTES[operation])
    expected_error = _result(operation, "valid_failed")["error"]
    if denial_code == "DENIED":
        expected_error.update(code="DENIED", safe_message="Access denied.")
    assert (code != 0, result["status"], result["error"], _result_errors(contracts, operation, result)) == (
        True, "FAILED", expected_error, [],
    )


def test_cli_strict(kb, contracts):
    invoke, facade, _ = kb
    facade.incomplete_coverage = True
    partial_code, partial, _ = invoke(SEARCH)
    code, result, _ = invoke((*SEARCH, "--strict"))
    assert (
        partial_code, partial["status"], partial["data"]["coverage"]["missing"],
        code != 0, result["status"], result["error"]["code"],
        _result_errors(contracts, "search", result),
    ) == (0, "PARTIAL", ["P2"], True, "FAILED", "INCOMPLETE_COVERAGE", [])


def test_cli_imports(tmp_path):
    script = """
import json
from types import SimpleNamespace

from cognia.cli import evidence
from cognia.cli.main import main

response = json.load(sys.stdin)
evidence.open_evidence = lambda root: SimpleNamespace(
    dispatch=lambda operation, request: {**response, "request_id": request["request_id"]},
)
prefixes = (
    "cognia.adapters", "cognia.application.wiring", "cognia.compiler", "cognia.lab",
    "cognia.retrieval", "cognia.runtime", "cognia.storage", "cognia.system",
    "cognia.testing", "cognia.web", "fastapi", "huggingface_hub", "llama_cpp", "uvicorn",
)
try:
    code = main(sys.argv[2:])
finally:
    imported = sorted(
        name for name in sys.modules
        if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)
    )
    if imported:
        print(f"Unexpected adapter imports: {', '.join(imported)}", file=sys.stderr)
sys.exit(code)
"""
    completed = _run_cli_child(
        tmp_path, script, _kb_args(tmp_path, ROUTES["doctor"]),
        stdin=json.dumps(_result("doctor", "valid_ok")),
    )
    assert (completed.returncode, completed.stderr) == (0, "")
