"""IMP-17 tests for separating scheduler execution identity from business proposal identity."""

import hashlib
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest

from cognia.contracts.lab import HostCapabilities, LabError, ResourceRequest
from cognia.contracts.ports import HandlerSpec, TaskSpec
from cognia.runtime.dispatch import Dispatcher
from cognia.runtime.dispatch_identity import ExecutionIdentity, bind_task, execution_task_id
from cognia.runtime.leases import LeaseStore


START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEADLINE = START + timedelta(minutes=5)


class _Clock:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def utc(self) -> datetime:
        return START + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed


class _Probe:
    def __init__(self, workers: int = 2) -> None:
        self.workers = workers

    def probe(self) -> HostCapabilities:
        return HostCapabilities(
            os="test",
            python="test",
            cpu_logical=self.workers + 1,
            ram_total_bytes=1024,
            ram_free_bytes=1024,
            disk_free_bytes=1024,
            online=True,
        )


def _dispatcher(tmp_path, run_batch, *, clock: _Clock | None = None, workers: int = 2):
    clock = clock or _Clock()
    receipts = tmp_path / "receipts"
    receipts.mkdir(exist_ok=True)
    leases = LeaseStore(
        tmp_path / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.0
    )
    dispatcher = Dispatcher(
        leases,
        _Probe(workers),
        receipts,
        {name: (HandlerSpec("Batch", "Batch"), 1, ()) for name in ("stage", "commit", "publish", "repair")},
        run_batch=run_batch,
    )
    return dispatcher, leases, receipts


@pytest.mark.parametrize("stage", ["commit", "publish", "repair"])
@pytest.mark.parametrize("case", ["raw", "omitted", "generic", "wrong-stage"])
def test_imp17_requires_stage_identity(tmp_path, stage, case):
    dispatcher, _, _ = _dispatcher(tmp_path, lambda _, payload: payload)
    identity = ExecutionIdentity("ns", stage, "proposal", revision=2)
    task = bind_task(identity, stage)
    options = {}
    if case == "raw":
        task = TaskSpec("proposal", stage, (), 1)
    elif case == "generic":
        task = bind_task(identity, "stage")
    elif case == "wrong-stage":
        options["identity"] = ExecutionIdentity("ns", "other", "proposal", revision=2)
        task = bind_task(options["identity"], stage)
    with pytest.raises(LabError, match="UNSUPPORTED"):
        dispatcher.enqueue(task, 1, {0: b"x"}, ResourceRequest(), DEADLINE, **options)


def test_imp17_legacy_receipt_replays_after_restart(tmp_path) -> None:
    task = TaskSpec("legacy", "stage", (), 1)
    handler = (HandlerSpec("Batch", "Batch"), 1, ())
    payload = b"legacy-input"
    receipt = tmp_path / "receipts" / hashlib.sha256(task.id.encode()).hexdigest()
    receipt.mkdir(parents=True)
    # Pre-IMP-17 persisted format, independent of the current dispatcher.
    batch = (task.handler, handler, 1, hashlib.sha256(payload).hexdigest())
    key = hashlib.sha256(repr(batch).encode()).hexdigest()
    fingerprint = hashlib.sha256(repr((1, [(1, key)])).encode()).hexdigest()
    (receipt / f"{key}.batch").write_bytes(b"done")
    (receipt / "complete").write_text(fingerprint)
    restarted, _, _ = _dispatcher(tmp_path, lambda *_: pytest.fail("re-executed"))
    restarted.enqueue(task, 1, {1: payload}, ResourceRequest(), DEADLINE)
    assert restarted.dispatch_next() is None


def test_imp17_deterministic_execution_identity_separates_stages_namespaces_and_revisions() -> None:
    commit = ExecutionIdentity("ns-a", "commit", "proposal-1", input_digest="digest-1")
    publish = ExecutionIdentity("ns-a", "publish", "proposal-1", revision=2, input_digest="digest-1")
    repair = ExecutionIdentity("ns-a", "repair", "proposal-1", revision=2, input_digest="digest-1")
    other_ns = ExecutionIdentity("ns-b", "publish", "proposal-1", revision=2, input_digest="digest-1")
    other_rev = ExecutionIdentity("ns-a", "publish", "proposal-1", revision=3, input_digest="digest-1")
    other_digest = ExecutionIdentity("ns-a", "publish", "proposal-1", revision=2, input_digest="digest-2")

    ids = [commit.task_id(), publish.task_id(), repair.task_id(), other_ns.task_id(), other_rev.task_id(), other_digest.task_id()]

    assert commit.task_id() == execution_task_id("ns-a", "commit", "proposal-1", input_digest="digest-1")
    assert len(set(ids)) == len(ids)
    assert "proposal-1" not in ids
    assert (commit.target, publish.target, repair.target) == ("proposal-1", "proposal-1", "proposal-1")

    with pytest.raises(ValueError):
        execution_task_id("", "commit", "proposal-1", input_digest="digest-1")
    with pytest.raises(ValueError):
        execution_task_id("ns-a", "", "proposal-1", input_digest="digest-1")
    with pytest.raises(ValueError):
        execution_task_id("ns-a", "commit", "", input_digest="digest-1")
    with pytest.raises(ValueError):
        execution_task_id("ns-a", "commit", "proposal-1")
    with pytest.raises(ValueError):
        execution_task_id("ns-a", "publish", "proposal-1", revision=-1, input_digest="digest-1")


def test_imp17_three_independent_stages_zero_cross_stage_receipt_reuse(tmp_path) -> None:
    calls: Counter[bytes] = Counter()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        calls[payload] += 1
        return payload

    dispatcher, _, receipts = _dispatcher(tmp_path, run_batch)
    stages = [
        ExecutionIdentity("ns-a", "commit", "proposal-1", input_digest="req-1"),
        ExecutionIdentity("ns-a", "publish", "proposal-1", revision=2, input_digest="prop-1"),
        ExecutionIdentity("ns-a", "repair", "proposal-1", revision=2, input_digest="prop-1"),
    ]
    for identity in stages:
        task = bind_task(identity, "stage")
        dispatcher.enqueue(task, 1, {1: b"same-payload"}, ResourceRequest(), DEADLINE, identity=identity)

    completed = [dispatcher.dispatch_next() for _ in stages]
    # MFX14: replaying an already-completed stage is idempotent and does not re-execute.
    replay_task = bind_task(stages[0], "stage")
    dispatcher.enqueue(replay_task, 1, {1: b"same-payload"}, ResourceRequest(), DEADLINE, identity=stages[0])
    extra = dispatcher.dispatch_next()
    receipt_dirs = sorted(path.name for path in receipts.iterdir() if path.is_dir())

    assert completed == [identity.task_id() for identity in stages]
    assert (extra, calls[b"same-payload"], len(receipt_dirs), len(list(receipts.glob("*/complete")))) == (
        None, 3, 3, 3,
    )


def test_imp17_dispatcher_rejects_mismatched_identity_and_cross_stage_receipt_copy(tmp_path) -> None:
    dispatcher, _, receipts = _dispatcher(tmp_path, lambda _handler, payload: payload)
    commit_id = ExecutionIdentity("ns-a", "commit", "proposal-1", input_digest="req-1")
    publish_id = ExecutionIdentity("ns-a", "publish", "proposal-1", revision=2, input_digest="prop-1")

    with pytest.raises(LabError) as raw_err:
        dispatcher.enqueue(
            TaskSpec("proposal-1", "stage", (), 1), 1, {1: b"payload"}, ResourceRequest(), DEADLINE, identity=publish_id,
        )
    with pytest.raises(LabError) as foreign_err:
        dispatcher.enqueue(
            bind_task(commit_id, "stage"), 1, {1: b"payload"}, ResourceRequest(), DEADLINE, identity=publish_id,
        )

    dispatcher.enqueue(bind_task(commit_id, "stage"), 1, {1: b"payload"}, ResourceRequest(), DEADLINE, identity=commit_id)
    assert dispatcher.dispatch_next() == commit_id.task_id()

    commit_dir = next(path for path in receipts.iterdir() if path.is_dir())
    publish_dir = dispatcher._receipt_dir(publish_id.task_id())
    shutil.copytree(commit_dir, publish_dir)

    with pytest.raises(LabError) as copied_err:
        dispatcher.enqueue(
            bind_task(publish_id, "stage"), 1, {1: b"payload"}, ResourceRequest(), DEADLINE, identity=publish_id,
        )

    assert (raw_err.value.info.code, foreign_err.value.info.code, copied_err.value.info.code) == (
        "UNSUPPORTED", "UNSUPPORTED", "STALE_FENCE",
    )


def test_imp17_mfx13_late_completion_rejected_per_stage(tmp_path) -> None:
    started = Event()
    release = Event()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        if payload == b"commit":
            started.set()
            if not release.wait(timeout=5):
                pytest.fail("commit worker was not released")
        return payload

    dispatcher, _, receipts = _dispatcher(tmp_path, run_batch, workers=2)
    commit_id = ExecutionIdentity("ns-a", "commit", "proposal-1", input_digest="req-1")
    publish_id = ExecutionIdentity("ns-a", "publish", "proposal-1", revision=2, input_digest="prop-1")

    dispatcher.enqueue(bind_task(commit_id, "stage"), 1, {1: b"commit"}, ResourceRequest(), DEADLINE, identity=commit_id)
    dispatcher.enqueue(bind_task(publish_id, "stage"), 1, {1: b"publish"}, ResourceRequest(), DEADLINE, identity=publish_id)

    with ThreadPoolExecutor(max_workers=1) as executor:
        active = executor.submit(dispatcher.dispatch_next)
        try:
            if not started.wait(timeout=5):
                active.result(timeout=0)
                pytest.fail("commit worker never started")
            dispatcher.cancel(commit_id.task_id())
        finally:
            release.set()
        with pytest.raises(LabError) as late_err:
            active.result(timeout=5)

    published = dispatcher.dispatch_next()
    completed_payloads = [path.read_bytes() for path in receipts.glob("*/*.batch")]
    assert (late_err.value.info.code, published, completed_payloads) == (
        "STALE_FENCE", publish_id.task_id(), [b"publish"],
    )
