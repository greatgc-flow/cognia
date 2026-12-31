"""D5 acceptance tests for the mounted comparison API with offline inputs."""

import json
import socket
from hashlib import sha256
from html.parser import HTMLParser
from ipaddress import ip_address
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from cognia.application.compare_live import CompareLive, LocalPreviewCache
from cognia.application.lab_compare import LabCompare
from cognia.application.lab_service import LabService
from cognia.cli.main import main
from cognia.contracts.lab import CaseResult, ErrorInfo, JobKind, LabError, ResourceRequest, RunSpec
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.runtime.jobs import SQLiteJobStore
from cognia.web.app import create_app


_ORIGIN = "http://127.0.0.1:8765"
_API = "/api/compare"
_ARM_IDS = ("lexical", "e5-small", "e5-large", "llm-extract")
_HOSTILE = "<ScRiPt>void 0</sCrIpT>"
_REVISION = "a" * 40
_SECRET = "hf_" + "abcdefghijklmnopqrstuvwxyz012345"


def _preview_body():
    return {
        "repo": {"kind": "dataset", "repo_id": "synthetic/smoke", "revision": _REVISION},
        "config": "default",
        "split": "test",
    }


def _start_body(profiles):
    return {
        "mode": "basic",
        "spec": {
            "task": "retrieval",
            "profiles": list(profiles),
            "dataset": {
                "repo": {"kind": "dataset", "repo_id": "synthetic/smoke", "commit": _REVISION},
                "config": "default",
                "split": "test",
                "seed": 0,
                "row_ids": ["smoke-1"],
                "field_map": {"text": "text"},
            },
            "prompt_version": "smoke-v1",
            "seed": 0,
            "max_output_tokens": 32,
            "evaluator": "smoke-v1",
            "network_policy": "offline",
        },
    }


class _SyntheticCompare:
    def __init__(self, root):
        self.lab_root = root / "lab"
        self.lab_root.mkdir(parents=True)
        store = BlobStore(self.lab_root)
        self.jobs = SQLiteJobStore(self.lab_root / "jobs.sqlite3")
        self.lab = LabCompare(
            jobs=self.jobs, registry=SQLiteArtifactRegistry(store),
            runner=ExperimentRunner(self.jobs, self.lab_root / "evidence"), data_root=self.lab_root,
        )
        self.canonical = root / "canonical"
        self.canonical.mkdir()
        self.cases_path = self.canonical / "cases.json"
        self.cases_path.write_text(json.dumps([
            {"case_id": "smoke-1", "status": "PASS"},
            {"case_id": "smoke-2", "status": "FAIL", "reason": "No ranking match"},
        ]), encoding="utf-8")
        self.feedback_path = self.lab_root / "feedback.jsonl"
        self.receipt = {"job_id": "fake-run", "state": "SUCCEEDED", "arm_ids": list(_ARM_IDS)}
        self.calls = []
        self.failures = {}

    def start(self, spec):
        self.calls.append("start")
        if spec["profiles"] != ["synthetic-smoke"]:
            queued = self.jobs.submit(JobKind.EXPERIMENT, "synthetic-four-arms", spec, ResourceRequest())
            active = self.jobs.claim(queued.job_id)
            return {**active.model_dump(mode="json"), "arm_ids": list(_ARM_IDS)}
        smoke_spec = RunSpec.model_validate(_start_body(("synthetic-smoke",))["spec"])
        if RunSpec.model_validate(spec) != smoke_spec:
            raise ValueError("BAD_REQUEST")
        manifest = self.lab_root / "web-manifest.json"
        receipt = self.lab.smoke(
            task="retrieval", offline=True, fake=True, manifest=None, export_manifest=manifest,
        )
        return {**receipt.model_dump(mode="json"), **_manifest_ids(manifest)}

    def status(self, job_id):
        if job_id == self.receipt["job_id"]:
            return self.receipt
        return self.jobs.get(job_id).model_dump(mode="json")

    def cancel(self, job_id):
        return self.lab.cancel(job_id).model_dump(mode="json")

    def export(self, job_id, format):
        self.fail("export")
        return self.lab.report(job_id, format)

    def fail(self, operation):
        if operation in self.failures:
            raise self.failures[operation]

    def history(self, job_id):
        self.fail("history")
        if job_id is None:
            return {"runs": [self.receipt]}
        self.status(job_id)
        return {"cases": json.loads(self.cases_path.read_bytes()), "partial": True}

    def rankings(self, job_id):
        self.fail("rankings")
        self.status(job_id)
        return {"arms": [{"arm_id": arm, "rows": [ranking_row("smoke-1", arm)]} for arm in _ARM_IDS]}

    def evidence(self, job_id, case_id):
        self.fail("evidence")
        if not any(row["case_id"] == case_id for row in self.history(job_id)["cases"]):
            raise LookupError
        return evidence_body()


def ranking_row(case_id, arm):
    """A row shaped like the real server: CaseResult plus the stored output."""
    result = CaseResult(
        case_id=case_id, profile_id=arm, status="PASS", output_ref=f"{arm}/{case_id}.json",
        metrics={"recall": 1.0}, elapsed_ms=1.0,
    )
    return {**result.model_dump(mode="json"), "output": {"extraction": "ACME", "finish_reason": "stop"}}


def evidence_body():
    """Evidence shaped like the real server (Qw2Comparison.evidence): text plus outputs per arm."""
    return {
        "text": f"Source {_SECRET}",
        "outputs": {arm: {"extraction": f"answer {_SECRET}"} for arm in _ARM_IDS},
    }


def _manifest_ids(path):
    data = path.read_bytes()
    manifest = json.loads(data)
    return {
        "case_ids": manifest["cases"],
        "profile_ids": [profile["profile_id"] for profile in manifest["profiles"]],
        "manifest_digest": sha256(data).hexdigest(),
    }


@pytest.fixture
def compare(tmp_path):
    return _SyntheticCompare(tmp_path / "web-lab")


@pytest.fixture
def lab_service():
    return Mock(spec=LabService)


@pytest.fixture
def client(outbound, compare, lab_service):
    preview = {"columns": ["text"], "rows": [{"text": _HOSTILE}]}
    sample = _start_body(("synthetic-smoke",))["spec"]["dataset"]
    pinned = {**_preview_body(), "seed": sample["seed"], "field_map": sample["field_map"]}
    cache = LocalPreviewCache(((_preview_body(), preview), (pinned, {**preview, "sample": sample})))
    callbacks = CompareLive(runner=compare, previews=cache, lab_root=compare.lab_root)
    app = create_app(lab_service, session_token="d5-test-session", port=8765, compare=callbacks)
    with TestClient(app, base_url=_ORIGIN) as client:
        client.get("/").raise_for_status()
        session = client.get("/api/session").raise_for_status()
        client.headers.update({"Origin": _ORIGIN, "X-CSRF-Token": session.json()["csrf"]})
        yield client


def test_ui10_arms(client):
    response = client.post(f"{_API}/start", json=_start_body(_ARM_IDS))

    assert (response.is_success, response.json().get("arm_ids")) == (True, list(_ARM_IDS))


def test_ui11_parity(client, tmp_path, capsys):
    cli_root = tmp_path / "cli-lab"
    cli_root.mkdir()
    manifest = cli_root / "cli-manifest.json"
    exit_code = main([
        "--data-root", str(cli_root), "lab", "compare", "--offline", "--fake", "--json",
        "--export-manifest", str(manifest),
    ])
    cli_output = capsys.readouterr()
    if exit_code != 0:
        pytest.fail(f"D4 fake CLI comparison exited {exit_code}: {cli_output.err}")
    expected_ids = _manifest_ids(manifest)

    response = client.post(f"{_API}/start", json=_start_body(("synthetic-smoke",)))
    actual_ids = {key: response.json().get(key) for key in expected_ids}

    assert (response.is_success, actual_ids) == (True, expected_ids)


@pytest.fixture
def outbound(monkeypatch):
    attempts = []

    def check(host):
        try:
            allowed = ip_address(host).is_loopback
        except ValueError:
            allowed = host in (None, "localhost")
        if not allowed:
            attempts.append(host)
            raise OSError("Outbound networking is disabled for this test")

    def guard_socket(method):
        def guarded(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                check(address[0])
            return method(sock, address)

        return guarded

    def guard_lookup(method):
        def guarded(host, *args, **kwargs):
            check(host)
            return method(host, *args, **kwargs)

        return guarded

    monkeypatch.setattr(socket.socket, "connect", guard_socket(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard_socket(socket.socket.connect_ex))
    monkeypatch.setattr(socket, "getaddrinfo", guard_lookup(socket.getaddrinfo))
    monkeypatch.setattr(socket, "gethostbyname", guard_lookup(socket.gethostbyname))
    monkeypatch.setattr(socket, "gethostbyname_ex", guard_lookup(socket.gethostbyname_ex))
    return attempts


def test_ui13_offline(client, outbound):
    preview = client.post(f"{_API}/preview", json=_preview_body())
    body = _start_body(("synthetic-smoke",))
    sample = body["spec"]["dataset"]
    pinned = client.post(f"{_API}/preview", json={**_preview_body(), "seed": sample["seed"], "field_map": sample["field_map"]})
    body["spec"]["dataset"] = pinned.json().get("sample")
    run = client.post(f"{_API}/start", json=body)

    assert (preview.is_success, pinned.is_success, run.is_success, run.json().get("state"), outbound) == (
        True, True, True, "SUCCEEDED", [],
    )


class _PreviewHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = 0
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts += 1

    def handle_data(self, data):
        self.text.append(data)


def test_ui13_inert(client):
    response = client.post(f"{_API}/preview.html", json=_preview_body())
    document = _PreviewHTML()
    document.feed(response.text)
    document.close()

    assert (
        response.is_success, response.headers["content-type"].split(";")[0],
        _HOSTILE in "".join(document.text), document.scripts,
    ) == (True, "text/html", True, 0)


def _snapshot(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_ui14_feedback(client, compare, lab_service):
    canonical = _snapshot(compare.canonical)
    lab = _snapshot(compare.lab_root)
    votes = [
        {"run_id": "fake-run", "case_id": "smoke-2", "vote": vote} for vote in ("accept", "uncertain")
    ]

    statuses = [client.post(f"{_API}/feedback", json=vote).is_success for vote in votes]
    feedback = compare.feedback_path
    recorded = [json.loads(line) for line in feedback.read_text(encoding="utf-8").splitlines()] if feedback.exists() else []

    lab_after = _snapshot(compare.lab_root)
    lab_after.pop(compare.feedback_path.relative_to(compare.lab_root), None)
    assert (statuses, recorded, _snapshot(compare.canonical), lab_after, lab_service.mock_calls) == (
        [True, True], votes, canonical, lab, [],
    )


def _error_fields(response):
    error = response.json().get("error", {}) if response.headers.get("content-type", "").startswith("application/json") else {}
    return response.status_code, error.get("code"), error.get("retryable")


def test_ui14_unknown_target_leaves_both_stores_untouched(client, compare):
    client.post(f"{_API}/feedback", json={"run_id": "fake-run", "case_id": "smoke-1", "vote": "accept"}).raise_for_status()
    before = _snapshot(compare.lab_root), _snapshot(compare.canonical)
    response = client.post(f"{_API}/feedback", json={"run_id": "fake-run", "case_id": "unknown", "vote": "accept"})

    assert (_error_fields(response), (_snapshot(compare.lab_root), _snapshot(compare.canonical))) == (
        (404, "NOT_FOUND", False), before,
    )


def test_ui10_one_job_id_for_start_status_export_and_cancel(client):
    start = client.post(f"{_API}/start", json=_start_body(("synthetic-smoke",))).raise_for_status().json()
    job_id = start["job_id"]
    status = client.get(f"{_API}/status/{job_id}")
    export = client.get(f"{_API}/export/{job_id}")
    cancel = client.post(f"{_API}/cancel", json={"job_id": job_id})
    after_cancel = client.get(f"{_API}/status/{job_id}")

    assert (
        status.status_code, status.json().get("job_id"), status.json().get("state"),
        export.status_code, export.headers.get("content-disposition"), json.loads(export.text).get("case_id"),
        cancel.status_code, after_cancel.status_code, after_cancel.json(),
    ) == (200, job_id, "SUCCEEDED", 200, 'attachment; filename="comparison.jsonl"', "smoke-1", 409, 200, status.json())


def test_ui10_cancel_receipt_and_status_keep_same_active_job_id(client):
    start = client.post(f"{_API}/start", json=_start_body(_ARM_IDS)).raise_for_status().json()
    job_id = start["job_id"]
    cancel = client.post(f"{_API}/cancel", json={"job_id": job_id})
    status = client.get(f"{_API}/status/{job_id}")

    assert (
        start["state"], cancel.status_code, cancel.json().get("job_id"), cancel.json().get("state"),
        status.status_code, status.json(),
    ) == (
        "RUNNING", 200, job_id, "CANCEL_REQUESTED", 200, cancel.json(),
    )


def test_ui10_history_preserves_failed_cases_and_partial_run(client):
    runs = client.get(f"{_API}/history").raise_for_status().json()["runs"]
    history = client.get(f"{_API}/history", params={"job_id": runs[0]["job_id"]}).raise_for_status().json()

    assert (history["partial"], [(row["case_id"], row["status"]) for row in history["cases"]]) == (
        True, [("smoke-1", "PASS"), ("smoke-2", "FAIL")],
    )


def test_ui10_rankings_preserve_arm_order(client):
    ranks = client.get(f"{_API}/rankings/fake-run").raise_for_status().json()["arms"]

    assert [(arm["arm_id"], arm["rows"][0]["case_id"]) for arm in ranks] == [
        (arm, "smoke-1") for arm in _ARM_IDS
    ]


def test_ui13_evidence_redaction_clears_byte_bounds(client):
    response = client.get(f"{_API}/evidence/fake-run", params={"case_id": "smoke-1"}).raise_for_status()
    evidence = response.json()

    leaked = [arm for arm, output in evidence["outputs"].items() if _SECRET in json.dumps(output)]
    # The route clears the byte bounds when redaction changed the text.
    bounds = (evidence.get("byte_start"), evidence.get("byte_end"))
    assert (_SECRET in evidence["text"], leaked, sorted(evidence), sorted(evidence["outputs"]), bounds) == (
        False, [], ["byte_end", "byte_start", "outputs", "text"], sorted(_ARM_IDS), (None, None),
    )


@pytest.mark.parametrize("path", ["/preview", "/preview.html"])
def test_ui13_preview_cache_miss_is_offline(client, outbound, path):
    body = _preview_body()
    body["repo"]["repo_id"] = "synthetic/missing"
    response = client.post(_API + path, json=body)

    assert (_error_fields(response), outbound) == ((503, "OFFLINE", False), [])


def test_ui13_online_start_rejected_before_dispatch(client, compare):
    body = _start_body(("synthetic-smoke",))
    body["spec"]["network_policy"] = "allow_hub"
    response = client.post(f"{_API}/start", json=body)

    assert (_error_fields(response), compare.calls) == ((503, "OFFLINE", False), [])


@pytest.mark.parametrize(("method", "path", "json_body", "expected"), [
    ("POST", "/preview.html", {**_preview_body(), "seed": 5}, (400, "BAD_REQUEST", False)),
    ("POST", "/feedback", {"run_id": "fake-run", "case_id": "smoke-1", "vote": "invalid"}, (400, "BAD_REQUEST", False)),
    ("GET", "/export/fake-run?format=xml", None, (400, "BAD_REQUEST", False)),
])
def test_ui13_comparison_rejects_invalid_payload(client, method, path, json_body, expected):
    response = client.request(method, _API + path, json=json_body)

    assert _error_fields(response) == expected


def test_ui13_feedback_requires_csrf(client, compare):
    del client.headers["X-CSRF-Token"]
    response = client.post(f"{_API}/feedback", json={"run_id": "fake-run", "case_id": "smoke-1", "vote": "accept"})

    assert (_error_fields(response), compare.feedback_path.exists()) == ((403, "CSRF", False), False)


@pytest.mark.parametrize(("operation", "path", "failure", "expected"), [
    ("history", "/history", LookupError("private details"), (404, "NOT_FOUND", False)),
    ("rankings", "/rankings/fake-run", ValueError("UNPINNED"), (422, "UNPINNED", False)),
    ("evidence", "/evidence/fake-run?case_id=smoke-1", ValueError("private details"), (400, "BAD_REQUEST", False)),
    ("export", "/export/fake-run", LookupError("private details"), (404, "NOT_FOUND", False)),
    ("feedback", "/feedback", ValueError("CONFLICT"), (409, "CONFLICT", False)),
])
def test_ui13_callback_errors_use_lab_envelopes(client, compare, operation, path, failure, expected):
    compare.failures["history" if operation == "feedback" else operation] = failure
    if operation == "feedback":
        response = client.post(_API + path, json={"run_id": "fake-run", "case_id": "smoke-1", "vote": "accept"})
    else:
        response = client.get(_API + path)

    assert (_error_fields(response), "private details" in response.text) == (expected, False)


def test_ui13_cancelled_error_is_http_409_and_not_retryable(client, compare):
    compare.failures["history"] = LabError(ErrorInfo(
        code="CANCELLED", stage="history", retryable=True, message="The comparison was cancelled.",
    ))
    response = client.get(f"{_API}/history")

    assert _error_fields(response) == (409, "CANCELLED", False)


def test_ui09_compare_page_serves_assets_and_bootstraps_session(client):
    client.cookies.clear()
    page = client.get("/compare")
    session = client.get("/api/session")
    assets = [client.get(f"/static/compare.{extension}").status_code for extension in ("css", "js")]

    assert (page.status_code, "compare-form" in page.text, session.status_code, assets) == (200, True, 200, [200, 200])
