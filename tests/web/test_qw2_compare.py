"""Exercise the guarded QW2 routes with the actual CLI-injected comparison."""

import json
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from cognia.application import qw2_compare, wiring
from cognia.application.qw2_compare import OfflineComparison
from cognia.contracts.lab import JobState, SampleManifest
from cognia.web.app import create_app
from tests.application.test_qw2_compare import (
    ARMS, C1_REVISION, C1_SOURCE, completed_comparison, make_qw2, ordered_cases,
    qw2_lab, source_sample,
)


ORIGIN = "http://127.0.0.1:8765"
API = "/api/compare"


@contextmanager
def _client(lab, monkeypatch):
    service, compare = lab.web(monkeypatch)
    app = create_app(service, session_token="qw2-test-session", port=8765, compare=compare)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def _session(client):
    client.get("/compare").raise_for_status()
    session = client.get("/api/session").raise_for_status().json()
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": session["csrf"]})


def _preview(client):
    dataset = {
        "repo": {"kind": "dataset", "repo_id": "cognia/synthetic-cks", "revision": C1_REVISION},
        "config": "synthetic", "split": "test",
    }
    raw = client.post(f"{API}/preview", json=dataset).raise_for_status().json()
    assert "source_text" in raw["columns"] and raw["rows"]
    sample, pool = source_sample()
    assert all(row["source_text"] in pool.values() for row in raw["rows"])
    mapping = {**dataset, "seed": 7, "field_map": {"query": "source_text"}}
    pinned = client.post(f"{API}/preview", json=mapping).raise_for_status().json()["sample"]
    assert pinned["row_ids"] == list(sample.row_ids)
    return pinned


def _start_body(pinned):
    return {
        "mode": "basic",
        "spec": {
            "task": "retrieval", "profiles": list(ARMS), "dataset": pinned, "seed": 7,
            "prompt_version": "retrieval-v1", "evaluator": "recall", "max_output_tokens": 32,
            "network_policy": "offline",
        },
    }


def _finished(client, parent):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        state = client.get(f"{API}/status/{parent}").raise_for_status().json()
        if JobState(state["state"]).terminal:
            return state
        sleep(0.025)
    pytest.fail(f"Comparison {parent} did not finish within 15 seconds.")


def test_qw2_web_cli_parity(qw2_lab, monkeypatch, tmp_path, capsys):
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    original = (C1_SOURCE / "examples.jsonl").read_bytes()
    protected = canonical / "examples.jsonl"
    protected.write_bytes(original)

    with _client(qw2_lab, monkeypatch) as client:
        assert client.get(f"{API}/history").status_code == 401
        _session(client)
        pinned = _preview(client)
        body = _start_body(pinned)
        assert client.post(f"{API}/start", json=body, headers={"X-CSRF-Token": "invalid"}).status_code == 403
        for field, value in (
            ("split", "train"),
            ("seed", 8),
            ("field_map", {"query": "unknown"}),
            ("model_path", "../canonical/examples.jsonl"),
        ):
            invalid = deepcopy(body)
            invalid["spec"]["dataset"].pop("sample_digest", None)
            invalid["spec"]["dataset"][field] = value
            response = client.post(f"{API}/start", json=invalid)
            assert 400 <= response.status_code < 500, response.text
        invalid = deepcopy(body)
        invalid["spec"]["profiles"][-1] = "unapproved"
        assert 400 <= client.post(f"{API}/start", json=invalid).status_code < 500
        assert client.get(f"{API}/history").raise_for_status().json()["runs"] == []
        assert qw2_lab.lifecycle == []

        receipt = client.post(f"{API}/start", json=body).raise_for_status().json()
        parent = receipt["job_id"]
        assert receipt["arm_ids"] == list(ARMS)
        finished = _finished(client, parent)
        assert finished["state"] == "SUCCEEDED"
        links = [(arm["arm_id"], arm["job_id"]) for arm in finished["arms"]]
        assert [arm_id for arm_id, _ in links] == list(ARMS)
        assert len({job_id for _, job_id in links if job_id}) == 4

    with _client(qw2_lab, monkeypatch) as reopened:
        _session(reopened)
        [run] = reopened.get(f"{API}/history").raise_for_status().json()["runs"]
        assert run["job_id"] == parent
        status = reopened.get(f"{API}/status/{parent}").raise_for_status().json()
        assert [(arm["arm_id"], arm["job_id"]) for arm in status["arms"]] == links
        cases = reopened.get(f"{API}/history", params={"job_id": parent}).raise_for_status().json()["cases"]
        rankings = reopened.get(f"{API}/rankings/{parent}").raise_for_status().json()["arms"]
        assert [arm["arm_id"] for arm in rankings] == list(ARMS)
        assert all(len(arm["rows"]) == 20 for arm in rankings)
        _, pool = source_sample()
        case_id = next(iter(pool))
        evidence = reopened.get(
            f"{API}/evidence/{parent}", params={"case_id": case_id},
        ).raise_for_status().json()
        assert evidence["text"] == pool[case_id]
        vote = {"run_id": parent, "case_id": case_id, "vote": "accept"}
        assert reopened.post(f"{API}/feedback", json=vote).raise_for_status().json() == {"ok": True}
        exported = reopened.get(f"{API}/export/{parent}", params={"format": "jsonl"}).raise_for_status()
        assert ordered_cases([json.loads(line) for line in exported.text.splitlines()]) == ordered_cases(cases)

    assert len(cases) == 80
    assert [json.loads(line) for line in (qw2_lab.root / "feedback.jsonl").read_bytes().splitlines()] == [vote]
    assert list(canonical.iterdir()) == [protected] and protected.read_bytes() == original
    cli = completed_comparison(qw2_lab, capsys)
    assert cli["job_id"] != parent
    cli_order = ordered_cases(qw2_lab.report(capsys, cli["job_id"]))
    assert cli_order == ordered_cases(qw2_lab.report(capsys, parent)) == ordered_cases(cases)
    assert cli_order == dict.fromkeys(ARMS, list(pool))


def test_qw2_web_rejects_reordered_frozen_sample(qw2_lab, monkeypatch):
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        pinned = SampleManifest.model_validate(_preview(client))
        reordered = pinned.model_copy(update={"row_ids": pinned.row_ids[::-1]})
        assert reordered.sample_digest != pinned.sample_digest
        response = client.post(f"{API}/start", json=_start_body(reordered.model_dump(mode="json")))
        assert response.status_code == 400, response.text
        assert "differs from the frozen comparison sample" in response.text
    with qw2_lab.jobs() as jobs:
        assert jobs.list() == []


@pytest.mark.parametrize("cancel_first", [False, True], ids=["double-start", "cancel-during-prep"])
def test_qw2_web_preparation_is_serial_and_cancellable(qw2_lab, monkeypatch, cancel_first):
    entered = Event()
    release = Event()
    workers = []
    reader = qw2_lab.read_arm_pins

    def block_first_read(root, arm):
        pin = reader(root, arm)
        if arm == "e5-small" and qw2_lab.pin_reads == ["e5-small"]:
            entered.set()
            assert release.wait(15)
        return pin

    def track_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(wiring, "read_arm_pins", block_first_read)
    monkeypatch.setattr(qw2_compare, "Thread", track_worker)
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        body = _start_body(_preview(client))
        try:
            first = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
            assert entered.wait(10)
            if cancel_first:
                cancel = client.post(f"{API}/cancel", json={"job_id": first}).raise_for_status().json()
                assert cancel["state"] == "CANCELLED"
            else:
                second = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
                finished = _finished(client, second)
                assert qw2_lab.pin_reads == ["e5-small"]
                assert finished["state"] == "FAILED" and finished["error"]["code"] == "BUSY"
        finally:
            release.set()
            for worker in workers:
                worker.join(15)
                assert not worker.is_alive()
        assert _finished(client, first)["state"] == ("CANCELLED" if cancel_first else "SUCCEEDED")
    if cancel_first:
        assert qw2_lab.pin_reads == ["e5-small"]
        assert not qw2_lab.q4_calls


@pytest.mark.parametrize("verification_pass", [1, 2], ids=["preparation", "q4-preflight"])
def test_qw2_web_cancel_stops_model_hash_and_allows_restart(make_qw2, monkeypatch, verification_pass):
    lab = make_qw2(models=False)
    lab.register_models(e5_weight_repetitions=100_000)
    weights = Path(lab.artifacts["e5-small"].local_dir) / "model.safetensors"
    file_size = weights.stat().st_size
    first_chunk = Event()
    resume = Event()
    reads = []
    weight_opens = 0
    workers = []
    path_open = Path.open

    def observe_read(read, count):
        def observed(*args):
            result = read(*args)
            reads.append(count(result))
            if len(reads) == 1:
                first_chunk.set()
                assert resume.wait(15)
            return result

        return observed

    @contextmanager
    def observe_file(handle):
        with handle:
            observed = Mock(wraps=handle)
            observed.read.side_effect = observe_read(handle.read, len)
            observed.readinto.side_effect = observe_read(handle.readinto, int)
            yield observed

    def open_file(path, *args, **kwargs):
        nonlocal weight_opens
        handle = path_open(path, *args, **kwargs)
        if path == weights:
            weight_opens += 1
            if weight_opens == verification_pass:
                return observe_file(handle)
        return handle

    def track_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(qw2_compare, "Thread", track_worker)
    with _client(lab, monkeypatch) as client:
        _session(client)
        body = _start_body(_preview(client))
        first = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
        try:
            assert first_chunk.wait(10)
            assert 0 < reads[0] < file_size
            cancel = client.post(f"{API}/cancel", json={"job_id": first}).raise_for_status().json()
            assert cancel["state"] == ("CANCELLED" if verification_pass == 1 else "CANCEL_REQUESTED")
        finally:
            resume.set()
            workers[0].join(15)
        assert not workers[0].is_alive()
        assert len(reads) == 1, f"Read {sum(reads)} of {file_size} bytes after cancelling at the first chunk."
        assert _finished(client, first)["state"] == "CANCELLED"
        with lab.jobs() as jobs:
            submitted = {
                job.idempotency_key for job in jobs.list() if job.idempotency_key.startswith(f"qw2:{first}:")
            }
        # The lexical child has already finished when Q4 starts verifying E5 weights.
        completed_arms = [] if verification_pass == 1 else [("lexical",)]
        assert submitted == {f"qw2:{first}:{arm}" for (arm,) in completed_arms}
        assert [call[0].profiles for call in lab.q4_calls] == completed_arms

        retry = client.post(f"{API}/start", json=body).raise_for_status().json()
        try:
            assert retry["job_id"] != first
            assert _finished(client, retry["job_id"])["state"] == "SUCCEEDED"
        finally:
            for worker in workers[1:]:
                worker.join(15)
                assert not worker.is_alive()


def test_qw2_web_cancel_immediately_before_q4_submit_skips_child(qw2_lab, monkeypatch):
    pre_submit = Event()
    resume = Event()
    workers = []
    manifest_digest = qw2_compare.smoke.manifest_digest

    def pause_after_digest(manifest):
        digest = manifest_digest(manifest)
        pre_submit.set()
        assert resume.wait(15)
        return digest

    def track_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(qw2_compare.smoke, "manifest_digest", pause_after_digest)
    monkeypatch.setattr(qw2_compare, "Thread", track_worker)
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        body = _start_body(_preview(client))
        parent = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
        try:
            assert pre_submit.wait(10)
            cancel = client.post(f"{API}/cancel", json={"job_id": parent}).raise_for_status().json()
            assert cancel["state"] == "CANCEL_REQUESTED"
        finally:
            resume.set()
            workers[0].join(15)
        assert not workers[0].is_alive()
        assert _finished(client, parent)["state"] == "CANCELLED"
        with qw2_lab.jobs() as jobs:
            assert [job.job_id for job in jobs.list()] == [parent]


def test_qw2_web_dispatch_failure_terminalizes_receipt(qw2_lab, monkeypatch):
    class FailingThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("Injected thread start failure.")

    monkeypatch.setattr(qw2_compare, "Thread", FailingThread)
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        response = client.post(f"{API}/start", json=_start_body(_preview(client)))
        with qw2_lab.jobs() as jobs:
            [job] = jobs.list()
        assert job.state == JobState.FAILED
        assert job.error.code == "INTERNAL" and "dispatch" in job.error.message
        assert response.raise_for_status().json()["state"] == "FAILED"
    assert not qw2_lab.pin_reads and not qw2_lab.q4_calls


@pytest.mark.parametrize("scope", ["arm", "parent"])
def test_qw2_cancel_scope(qw2_lab, monkeypatch, scope):
    qw2_lab.block_e5 = True
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        body = _start_body(_preview(client))
        try:
            started = client.post(f"{API}/start", json=body).raise_for_status().json()
            assert not JobState(started["state"]).terminal
            parent = started["job_id"]
            assert qw2_lab.e5_entered.wait(10), "The second arm never began its first evaluation."
            status = client.get(f"{API}/status/{parent}").raise_for_status().json()
            assert [slot["arm_id"] for slot in status["arms"]] == list(ARMS)
            lexical_id, e5_id = (slot["job_id"] for slot in status["arms"][:2])
            assert lexical_id and e5_id and len({parent, lexical_id, e5_id}) == 3
            with qw2_lab.jobs() as jobs:
                assert jobs.get(lexical_id).state == JobState.SUCCEEDED
                assert jobs.get(e5_id).state == JobState.RUNNING
            target = e5_id if scope == "arm" else parent
            cancel = client.post(f"{API}/cancel", json={"job_id": target}).raise_for_status().json()
            assert cancel["job_id"] == target and cancel["state"] in ("CANCEL_REQUESTED", "CANCELLED")
        finally:
            qw2_lab.release_e5.set()

        finished = _finished(client, parent)
        assert finished["partial"] is True
        sample, _ = source_sample()
        history = client.get(f"{API}/history", params={"job_id": parent}).raise_for_status().json()
        cases = history["cases"]
        assert len(cases) == 80 and ordered_cases(cases) == dict.fromkeys(ARMS, list(sample.row_ids))
        complete = {arm for arm in ARMS if all(
            row["output_ref"] for row in cases if row["profile_id"] == arm
        )}
        with qw2_lab.jobs() as jobs:
            assert jobs.get(lexical_id).state == JobState.SUCCEEDED
            assert jobs.get(e5_id).state == JobState.CANCELLED
        if scope == "parent":
            assert finished["state"] == "CANCELLED"
            assert complete == {"lexical"}
            assert all(slot["job_id"] is None for slot in finished["arms"][2:])
            assert [arm for action, arm in qw2_lab.lifecycle if action == "load"] == ["e5-small"]
        else:
            assert complete == {"lexical", "e5-large", "llm-extract"}
            assert [arm for action, arm in qw2_lab.lifecycle if action == "load"] == list(ARMS[1:])


def test_qw2_cancel_before_dispatch_persists_all_arm_dispositions(qw2_lab, monkeypatch):
    qw2_lab.block_e5 = True
    waiting = Event()
    dispatch = Event()
    returned = Event()
    background = OfflineComparison._background

    def observe_dispatch(self, parent):
        if not qw2_lab.e5_entered.is_set():
            return background(self, parent)
        waiting.set()
        try:
            assert dispatch.wait(15)
            return background(self, parent)
        finally:
            returned.set()

    monkeypatch.setattr(OfflineComparison, "_background", observe_dispatch)
    with _client(qw2_lab, monkeypatch) as client:
        _session(client)
        body = _start_body(_preview(client))
        try:
            try:
                first = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
                assert qw2_lab.e5_entered.wait(10)
                queued = client.post(f"{API}/start", json=body).raise_for_status().json()["job_id"]
                assert waiting.wait(10)
                cancel = client.post(f"{API}/cancel", json={"job_id": queued}).raise_for_status().json()
                assert cancel["state"] == "CANCELLED"
            finally:
                qw2_lab.release_e5.set()
            assert _finished(client, first)["state"] == "SUCCEEDED"
        finally:
            dispatch.set()

        assert returned.wait(10)
        status = client.get(f"{API}/status/{queued}").raise_for_status().json()
        history = client.get(f"{API}/history", params={"job_id": queued}).raise_for_status().json()

    with qw2_lab.jobs() as jobs:
        assert not any(job.idempotency_key.startswith(f"qw2:{queued}:") for job in jobs.list())
    assert status["state"] == "CANCELLED"
    assert status["coverage"] == {"completed": 0, "total": 80, "unavailable": 80, "completed_arms": 0}
    ledger = json.loads((qw2_lab.root / "evidence" / "qw2" / f"{queued}.json").read_bytes())
    assert [slot["arm_id"] for slot in status["arms"]] == list(ARMS)
    for slot, saved in zip(status["arms"], ledger["arms"], strict=True):
        assert slot["job_id"] is None and saved["job_id"] is None
        assert saved["error"] is not None and saved["error"]["code"] == "CANCELLED"
        assert slot["error"] == saved["error"]
    sample, _ = source_sample()
    assert ordered_cases(history["cases"]) == dict.fromkeys(ARMS, list(sample.row_ids))
    assert history["partial"] and all(
        row["status"] == "NOT_RUN" and row["reason"].startswith("CANCELLED:") and row["output_ref"] is None
        for row in history["cases"]
    )
