"""D5 acceptance tests for the mounted comparison API with offline inputs."""

import json
import socket
from hashlib import sha256
from html.parser import HTMLParser
from ipaddress import ip_address
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from cognia.application.compare_live import CompareLive
from cognia.application.lab_compare import open_lab_compare
from cognia.application.lab_service import LabService
from cognia.cli.main import main
from cognia.contracts.lab import RunSpec
from cognia.web.app import create_app


_ORIGIN = "http://127.0.0.1:8765"
_API = "/api/compare"
_ARM_IDS = ("lexical", "e5-small", "bge-m3", "llm-extract")
_HOSTILE = "<ScRiPt>void 0</sCrIpT>"
_REVISION = "a" * 40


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
    def __init__(self, lab_root):
        self.lab_root = lab_root
        self.lab_root.mkdir()
        self.lab = open_lab_compare(lab_root)
        self.feedback_path = lab_root / "feedback.jsonl"
        self.receipt = {"job_id": "fake-run", "state": "SUCCEEDED", "arm_ids": list(_ARM_IDS)}

    def preview(self, request):
        return {"columns": ["text"], "rows": [{"text": _HOSTILE}]}

    def start(self, spec):
        if spec["profiles"] != ["synthetic-smoke"]:
            return self.receipt
        smoke_spec = RunSpec.model_validate(_start_body(("synthetic-smoke",))["spec"])
        if RunSpec.model_validate(spec) != smoke_spec:
            raise ValueError("BAD_REQUEST")
        manifest = self.lab_root / "web-manifest.json"
        receipt = self.lab.smoke(
            task="retrieval", offline=True, fake=True, manifest=None, export_manifest=manifest,
        )
        return {**receipt.model_dump(mode="json"), **_manifest_ids(manifest)}

    def status(self, job_id):
        if job_id != self.receipt["job_id"]:
            raise ValueError("NOT_FOUND")
        return self.receipt

    def append_vote(self, run_id, case_id, vote):
        if (run_id, case_id) != (self.receipt["job_id"], "smoke-1"):
            raise LookupError
        with self.feedback_path.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"run_id": run_id, "case_id": case_id, "vote": vote}) + "\n")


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
    callbacks = CompareLive(
        lab=compare.lab, preview=compare.preview, start=compare.start, status=compare.status,
        history=Mock(), rankings=Mock(), evidence=Mock(), append_vote=compare.append_vote,
    )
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
    run = client.post(f"{_API}/start", json=_start_body(("synthetic-smoke",)))

    assert (preview.is_success, run.is_success, run.json().get("state"), outbound) == (
        True, True, "SUCCEEDED", [],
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


def test_ui14_feedback(client, compare, lab_service, tmp_path):
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    (canonical / "evidence.jsonl").write_bytes(b'{"case_id":"smoke-1","status":"PASS"}\n')
    before = _snapshot(canonical)
    votes = [
        {"run_id": "fake-run", "case_id": "smoke-1", "vote": vote} for vote in ("accept", "uncertain")
    ]

    statuses = [client.post(f"{_API}/feedback", json=vote).is_success for vote in votes]
    feedback = compare.feedback_path
    recorded = [json.loads(line) for line in feedback.read_text(encoding="utf-8").splitlines()] if feedback.exists() else []

    assert (statuses, recorded, _snapshot(canonical), lab_service.mock_calls) == (
        [True, True], votes, before, [],
    )
