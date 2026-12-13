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

    def init(self):
        self.calls.append(("init", None))
        # Proposed stub-local receipt. A1 has no init operation.
        return {
            "version": "1.1", "request_id": "init-1", "status": "OK",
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
import sys
from pathlib import Path
from types import SimpleNamespace

import cognia

root = Path(sys.argv[1]).resolve()
if not Path(cognia.__file__).resolve().is_relative_to(root):
    sys.exit(f"NOT_RUN: cognia imported from {cognia.__file__}")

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
    try:
        completed = subprocess.run(
            [PYTHON, "-c", script, str(IMPORT_ROOT), *_kb_args(tmp_path, ROUTES["doctor"])],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(IMPORT_ROOT)},
            input=json.dumps(_result("doctor", "valid_ok")),
            text=True,
            capture_output=True,
            timeout=30,
        )
    except PermissionError as exc:
        pytest.skip(f"NOT_RUN: fresh interpreter denied ({exc})")
    if completed.stderr.startswith("NOT_RUN:"):
        pytest.skip(completed.stderr.strip())
    assert (completed.returncode, completed.stderr) == (0, "")
