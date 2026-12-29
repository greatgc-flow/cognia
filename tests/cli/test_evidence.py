"""D6 offline console acceptance tests for MFX19/33 and AT22/16."""
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.application.test_facade import NEWER_SAVED, NEWER_UNCHANGED
from tests.kb_user.conftest import (  # noqa: F401
    _publication_run as _publication_run,
    home as home,
    publication_root as publication_root,
)
from tests.storage.test_migrations import add_newer_step, committed, crash_after_newer_step, ledger_files
from tests.storage.test_publish import legacy_capture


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


_DATABASES = {"publication.sqlite", "capture.sqlite", "lease.sqlite3"}


def durable_state(home):
    """Committed rows and file bytes of a home, without SQLite sidecars and lock files."""
    state = {}
    for path in home.base.rglob("*"):
        name = path.relative_to(home.base).as_posix()
        if path.is_dir():
            state[name] = None
        elif not name.endswith(("-wal", "-shm", "-journal", ".lock")):
            state[name] = committed(path) if path.name in _DATABASES else path.read_bytes()
    return state


def newer_home(home, capsys, *names):
    """A working home with one captured file per name."""
    (home.documents / ".cognia-root").write_bytes(b"synthetic import root\n")
    for name in names:
        add_file(home, capsys, name)


def add_file(home, capsys, name):
    (home.documents / name).write_text(f"Shelf note about {name.partition('.')[0]}.\n", encoding="utf-8")
    code, result = home.kb(_ingest_command(name), capsys)
    assert (code, result["status"]) == (0, "ACCEPTED"), result
    return result["data"]["source_ref"]["id"]


def _ingest_command(name):
    return ["ingest", "--root-id", "documents", "--relative-path", name, "--idempotency-key", f"add-{name}"]


def refused(home, capsys, command, message):
    """Run a command that must refuse a newer ledger once in JSON and once on redirected stderr."""
    code, out, err = home.run(["kb", *command], capsys)
    result = json.loads(out)
    assert (code, result["status"], result["data"], result["error"]) == (
        1, "FAILED", None, {"code": "PERMANENT_FAILURE", "retryable": False, "safe_message": message},
    )
    assert err == message + "\n"


@pytest.mark.parametrize("ledger", ["service", "documents"], ids=["authority", "import-root"])
def test_ingest_newer_ledger_preserves_state(home, capsys, ledger):
    newer_home(home, capsys, "lantern.txt")
    (home.documents / "orchid.txt").write_text("Shelf note about orchid.\n", encoding="utf-8")
    add_newer_step(getattr(home, ledger) / "publication.sqlite")
    before = durable_state(home)

    refused(home, capsys, _ingest_command("orchid.txt"), NEWER_UNCHANGED)

    assert durable_state(home) == before


def test_ingest_newer_import_ledger_claims_no_binding(home, capsys):
    """A first write of this account to a newer import root leaves no binding behind."""
    newer_home(home, capsys, "lantern.txt")
    registry = home.base / "registry"
    for path in (*registry.glob("*.binding"), home.service / ".namespace.binding"):
        path.unlink()
    add_newer_step(home.documents / "publication.sqlite")
    before = durable_state(home)

    refused(home, capsys, _ingest_command("lantern.txt"), NEWER_UNCHANGED)

    assert durable_state(home) == before


def test_ingest_late_newer_refusal_reports_saved_changes(home, capsys, monkeypatch):
    from cognia.storage.publish import Publisher

    newer_home(home, capsys, "lantern.txt")
    (home.documents / "orchid.txt").write_text("Shelf note about orchid.\n", encoding="utf-8")
    capture = home.documents / "capture.sqlite"
    before = committed(capture)
    publish = Publisher.publish_capture

    def newer_first(self, *args, **kwargs):
        add_newer_step(home.documents / "publication.sqlite")
        return publish(self, *args, **kwargs)

    monkeypatch.setattr(Publisher, "publish_capture", newer_first)
    refused(home, capsys, _ingest_command("orchid.txt"), NEWER_SAVED)
    assert committed(capture) != before


def test_echo_prints_newer_refusal_once_on_a_terminal(monkeypatch, capsys):
    import sys

    from cognia.cli import evidence

    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    evidence.echo(evidence._failure("r", "PERMANENT_FAILURE", NEWER_UNCHANGED))
    assert capsys.readouterr().err == NEWER_UNCHANGED + "\n"


@pytest.mark.parametrize(("moment", "recount"), [
    ("between-items", None),
    ("before-publication", None),
    ("between-items", TimeoutError("UNAVAILABLE")),
    ("between-items", sqlite3.OperationalError("disk I/O error")),
], ids=["between-items", "before-publication", "recount-timeout", "recount-storage-error"])
def test_reindex_keeps_prefix_on_late_newer_refusal(home, capsys, monkeypatch, moment, recount):
    from cognia.application.evidence import LocalEvidence
    from cognia.storage.publish import Publisher

    newer_home(home, capsys)
    with legacy_capture(monkeypatch):
        control = add_file(home, capsys, "control.txt")
    code, result = home.kb(["reindex"], capsys)
    assert (code, result["data"]["reindexed"]) == (0, [control])
    with legacy_capture(monkeypatch):
        added = {add_file(home, capsys, name) for name in ("lantern.txt", "orchid.txt")}

    import_ledger = home.documents / "publication.sqlite"
    states, reads = [], []
    dispatch, publish = LocalEvidence.dispatch, Publisher.publish_capture
    legacy_paths = LocalEvidence.legacy_paths

    def first_item_then_upgrade(self, *args, **kwargs):
        result = dispatch(self, *args, **kwargs)
        if not states:
            if moment == "between-items":
                add_newer_step(import_ledger)
            states.append(durable_state(home))
        return result

    def upgrade_then_publish(self, *args, **kwargs):
        if not states and moment == "before-publication":
            add_newer_step(import_ledger)
        return publish(self, *args, **kwargs)

    def read_paths(self, *args, **kwargs):
        reads.append(args)
        if len(reads) == 2 and recount is not None:
            raise recount
        return legacy_paths(self, *args, **kwargs)

    def receipts():
        return "".join(committed(home.documents / "capture.sqlite")).count('INSERT INTO "capture_receipt"')

    saved = receipts()
    monkeypatch.setattr(LocalEvidence, "dispatch", first_item_then_upgrade)
    monkeypatch.setattr(Publisher, "publish_capture", upgrade_then_publish)
    monkeypatch.setattr(LocalEvidence, "legacy_paths", read_paths)
    code, out, err = home.run(["kb", "reindex"], capsys)

    result = json.loads(out)
    data = result["data"]
    assert (code, result["status"], result["error"]) == (1, "OK", None)
    assert len(reads) == 2
    assert durable_state(home) == states[0]
    assert receipts() == saved + 1
    ids = data["reindexed"] + [row["id"] for row in data["failed"]]
    assert set(ids) == added and len(data["reindexed"]) == int(moment == "between-items")
    assert data["failed"] == [
        {"id": source, "code": "PERMANENT_FAILURE", "safe_message": NEWER_SAVED}
        for source in ids[len(data["reindexed"]):]
    ]
    assert data["remaining"] == (len(data["failed"]) if recount is None else None)
    assert err == "".join(f"{row['id']}: {NEWER_SAVED}\n" for row in data["failed"])


_LEDGER_COMMANDS = {
    "doctor": lambda home, job, ref: ["doctor"],
    "trace": lambda home, job, ref: ["trace", ref["id"], "--kind", ref["kind"]],
    "job": lambda home, job, ref: ["job", "status", job],
    "search": lambda home, job, ref: ["search", "lantern"],
    "context": lambda home, job, ref: ["context", "lantern"],
    "ingest": lambda home, job, ref: _ingest_command("orchid.txt"),
    "ingest-folder": lambda home, job, ref: ["ingest", "--root-id", "documents"],
    "reindex": lambda home, job, ref: ["reindex"],
    "remove": lambda home, job, ref: ["remove", "--root-id", "documents", "--relative-path", "lantern.txt"],
    "backup": lambda home, job, ref: ["backup", str(home.base / "backup")],
    "rebind": lambda home, job, ref: ["rebind"],
}


@pytest.mark.parametrize("ledger", ["service", "documents"])
@pytest.mark.parametrize("command", _LEDGER_COMMANDS)
def test_no_command_merges_the_wal_of_a_newer_ledger(home, capsys, command, ledger):
    """Whether a command reads or refuses, the ledger and its unmerged WAL keep every byte."""
    newer_home(home, capsys)
    (home.documents / "lantern.txt").write_text("Shelf note about lantern.\n", encoding="utf-8")
    _, added = home.kb(_ingest_command("lantern.txt"), capsys)
    (home.documents / "orchid.txt").write_text("Shelf note about orchid.\n", encoding="utf-8")
    path = getattr(home, ledger) / "publication.sqlite"
    crash_after_newer_step(path, shm=True)
    side_file = path.with_name(path.name + "-shm")
    before = ledger_files(path)

    for shm in (True, False):
        if not shm:
            side_file.unlink()
        home.run(["kb", *_LEDGER_COMMANDS[command](home, added["data"]["job_id"], added["data"]["source_ref"])], capsys)
        assert ledger_files(path) | {side_file.name: None} == before


def test_newer_ledgers_allow_cli_reads(home, capsys):
    newer_home(home, capsys, "lantern.txt")
    for folder in (home.service, home.documents):
        add_newer_step(folder / "publication.sqlite")
    before = durable_state(home)

    code, found = home.kb(["search", "lantern", "--mode", "fts"], capsys)
    assert (code, found["status"], len(found["data"]["hits"])) == (0, "OK", 1)
    code, checked = home.kb(["doctor"], capsys)
    assert (code, checked["status"]) == (0, "OK")
    assert durable_state(home) == before
