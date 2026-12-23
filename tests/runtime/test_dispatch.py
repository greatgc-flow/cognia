import errno
import os
import sqlite3
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from queue import Empty, Queue
from threading import Barrier, Event, Thread
from time import monotonic

import pytest

from cognia.contracts.lab import HostCapabilities, LabError, ResourceRequest
from cognia.contracts.ports import HandlerSpec, TaskSpec
from cognia.runtime.dispatch_identity import ExecutionIdentity
from cognia.runtime.leases import LeaseStore


SRC = "D:/Engram2/workspace/cognia/.worktrees/b6-dispatch/src"
PYTHON = "D:/Engram2/workspace/cognia/.venv/Scripts/python.exe"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEADLINE = START + timedelta(minutes=5)


class Clock:
    def __init__(self, start: datetime = START) -> None:
        self.start = start
        self.elapsed = 0.0

    def utc(self) -> datetime:
        return self.start + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed


class Probe:
    def __init__(self, workers: int) -> None:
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


def _dispatcher(
    tmp_path,
    run_batch: Callable[[str, bytes], bytes] | None,
    *,
    clock: Clock | None = None,
    workers: int = 2,
    argv: tuple[str, ...] = (),
    committed: Callable[[str], bool] = lambda _: False,
):
    from cognia.runtime.dispatch import Dispatcher

    clock = clock or Clock()
    receipts = tmp_path / "receipts"
    receipts.mkdir(exist_ok=True)
    leases = LeaseStore(
        tmp_path / "leases.sqlite", clock.utc, clock.monotonic, committed, lambda: 0.0
    )
    return Dispatcher(
        leases,
        Probe(workers),
        receipts,
        {"copy": (HandlerSpec("Batch", "Batch"), 1, argv)},
        run_batch=run_batch,
    )


def _enqueue(
    dispatcher,
    task_id: str,
    *,
    major: int = 1,
    batches: dict[int, bytes] | None = None,
    required: int = 1,
    foreground: bool = False,
    network: bool = False,
    deadline: datetime = DEADLINE,
) -> None:
    dispatcher.enqueue(
        TaskSpec(task_id, "copy", (), required),
        major,
        {1: task_id.encode()} if batches is None else batches,
        ResourceRequest(network=network),
        deadline,
        foreground=foreground,
    )


def _receipts(tmp_path) -> tuple[list[bytes], int]:
    directory = tmp_path / "receipts"
    batches = sorted(path.read_bytes() for path in directory.glob("*/*.batch"))
    return batches, len(list(directory.glob("*/complete")))


_RECEIPT_INPUTS = {9: b"end", 2: b"start"}
_RECEIPT_IDENTITY = ExecutionIdentity("project", "evidence", "source", 1)


def _e2af_task_id(revision: int) -> str:
    # Frozen E2a-F scheduler identity preimage.
    preimage = (
        f'{{"input_digest":"","namespace":"project","revision":{revision},'
        '"stage":"evidence","target":"source","v":1}'
    )
    return "exec:v1:evidence:" + sha256(preimage.encode()).hexdigest()


def _receipt_vector(task_id: str, *, task_bound: bool) -> dict[str, bytes]:
    # Spell out the E2a-F and legacy preimages independently of dispatcher helpers.
    registration = (HandlerSpec("Batch", "Batch"), 1, ())
    prefix = f"{task_id!r}, " if task_bound else ""
    start_digest = sha256(b"start").hexdigest()
    end_digest = sha256(b"end").hexdigest()
    start = sha256(f"({prefix}'copy', {registration!r}, 2, '{start_digest}')".encode()).hexdigest()
    end = sha256(f"({prefix}'copy', {registration!r}, 9, '{end_digest}')".encode()).hexdigest()
    marker = sha256(f"({prefix}2, [(2, '{start}'), (9, '{end}')])".encode()).hexdigest().encode()
    return {"complete": marker, f"{start}.batch": b"START", f"{end}.batch": b"END"}


def _receipt_group(tmp_path: Path, task_id: str) -> Path:
    return tmp_path / "receipts" / sha256(task_id.encode()).hexdigest()


@pytest.fixture
def e2af_receipt(tmp_path: Path) -> tuple[TaskSpec, Path]:
    task = TaskSpec(_e2af_task_id(1), "copy", (), 2)
    group = _receipt_group(tmp_path, task.id)
    group.mkdir(parents=True)
    for name, content in _receipt_vector(task.id, task_bound=True).items():
        (group / name).write_bytes(content)
    return task, group


def test_dispatch_reads_e2af_receipt_after_reopen(tmp_path: Path, e2af_receipt: tuple[TaskSpec, Path]) -> None:
    task, _ = e2af_receipt
    calls: list[bytes] = []

    def worker(_handler: str, payload: bytes) -> bytes:
        calls.append(payload)
        return payload.upper()

    reopened = _dispatcher(tmp_path, worker, clock=Clock())
    outputs = reopened.read_completed(task, 1, _RECEIPT_INPUTS, identity=_RECEIPT_IDENTITY)

    assert outputs == [b"START", b"END"]
    assert reopened.dispatch_next() is None
    assert calls == []


@pytest.mark.parametrize("missing", ["marker", "required-batch"])
def test_dispatch_reader_rejects_incomplete_receipt(
    tmp_path: Path, e2af_receipt: tuple[TaskSpec, Path], missing: str,
) -> None:
    task, group = e2af_receipt
    if missing == "marker":
        (group / "complete").unlink()
    else:
        last_batch = next(batch for batch in group.glob("*.batch") if batch.read_bytes() == b"END")
        last_batch.unlink()
    reopened = _dispatcher(tmp_path, lambda _handler, payload: payload.upper(), clock=Clock())

    with pytest.raises(BlockingIOError):
        reopened.read_completed(task, 1, _RECEIPT_INPUTS, identity=_RECEIPT_IDENTITY)


def test_dispatch_reader_rejects_mismatched_identity(tmp_path: Path, e2af_receipt: tuple[TaskSpec, Path]) -> None:
    task, group = e2af_receipt
    (group / "complete").write_bytes(_receipt_vector(_e2af_task_id(2), task_bound=True)["complete"])
    reopened = _dispatcher(tmp_path, lambda _handler, payload: payload.upper(), clock=Clock())

    with pytest.raises(ValueError, match="^INVALID_JOIN$"):
        reopened.read_completed(task, 1, _RECEIPT_INPUTS, identity=_RECEIPT_IDENTITY)


@pytest.mark.parametrize("task_bound", [False, True], ids=["legacy", "task-bound"])
def test_dispatch_writer_preserves_receipt_bytes(tmp_path: Path, task_bound: bool) -> None:
    task_id = _e2af_task_id(1) if task_bound else "legacy-copy"
    task = TaskSpec(task_id, "copy", (), 2)
    identity = _RECEIPT_IDENTITY if task_bound else None
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload.upper(), clock=Clock())

    dispatcher.enqueue(task, 1, _RECEIPT_INPUTS, ResourceRequest(), DEADLINE, identity=identity)
    assert dispatcher.dispatch_next() == task_id
    group = _receipt_group(tmp_path, task_id)
    assert {path.name: path.read_bytes() for path in group.iterdir()} == _receipt_vector(
        task_id, task_bound=task_bound,
    )


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("batch stalled"),
        RuntimeError("handler failed"),
        KeyError("handler lookup failed"),
        ValueError("COMMITTED"),
        ValueError("STALE_FENCE"),
        subprocess.TimeoutExpired("worker", 5),
    ],
    ids=["timeout", "runtime", "key", "value-committed", "value-stale", "reap-timeout"],
)
def test_mfx32_join(tmp_path, failure):
    calls: Counter[bytes] = Counter()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        calls[payload] += 1
        if payload == b"2" and calls[payload] == 1:
            raise failure
        return payload

    clock = Clock()
    dispatcher = _dispatcher(tmp_path, run_batch, clock=clock)
    _enqueue(dispatcher, "scatter", batches={1: b"1", 2: b"2", 3: b"3"}, required=3)
    dispatcher.dispatch_next()
    first_attempt = calls.copy()
    first_receipts = _receipts(tmp_path)
    clock.elapsed += 4.0
    dispatcher.dispatch_next()

    assert (first_attempt, calls - first_attempt, first_receipts, _receipts(tmp_path)) == (
        Counter({b"1": 1, b"2": 1, b"3": 1}),
        Counter({b"2": 1}),
        ([b"1", b"3"], 0),
        ([b"1", b"2", b"3"], 1),
    )


def test_mfx32_rejects_incomplete_join(tmp_path):
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)

    with pytest.raises(LabError) as error:
        _enqueue(dispatcher, "incomplete", required=2)

    assert (error.value.info.code, dispatcher.dispatch_next(), _receipts(tmp_path)) == (
        "UNSUPPORTED", None, ([], 0),
    )


def test_dispatch_rejects_naive_deadline(tmp_path):
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)

    with pytest.raises(LabError) as error:
        _enqueue(dispatcher, "naive", deadline=DEADLINE.replace(tzinfo=None))

    assert error.value.info.code == "UNSUPPORTED"


def test_dispatch_signals_deadline(tmp_path):
    clock = Clock()
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload, clock=clock)
    _enqueue(dispatcher, "expired", deadline=clock.utc())
    _enqueue(dispatcher, "next-job")

    with pytest.raises(LabError) as error:
        dispatcher.dispatch_next()

    assert (error.value.info.code, dispatcher.dispatch_next(), _receipts(tmp_path)) == (
        "STALE_FENCE", "next-job", ([b"next-job"], 1),
    )


@pytest.mark.parametrize("phase", ("inside", "past"))
def test_fu1_dispatcher_claims_adopted_task(tmp_path, phase):
    clock = Clock()
    store1 = LeaseStore(
        tmp_path / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.0
    )
    store1.claim("late", START + timedelta(seconds=30))
    clock.elapsed = 10 if phase == "inside" else 31
    dispatcher = _dispatcher(tmp_path, lambda _h, p: p, clock=clock)

    assert dispatcher._leases.recover() == (("late",) if phase == "inside" else ())

    _enqueue(dispatcher, "late", deadline=clock.utc() + timedelta(seconds=30))
    if phase == "inside":
        clock.elapsed = 35

    assert dispatcher.dispatch_next() == "late"
    assert _receipts(tmp_path) == ([b"late"], 1)


def test_dispatch_signals_retry_exhausted(tmp_path):
    def run_batch(_handler: str, _payload: bytes) -> bytes:
        raise TypeError("private argument")

    clock = Clock()
    dispatcher = _dispatcher(tmp_path, run_batch, clock=clock)
    _enqueue(dispatcher, "exhausted")
    dispatcher.dispatch_next()
    clock.elapsed += 1
    dispatcher.dispatch_next()
    clock.elapsed += 2

    with pytest.raises(LabError) as error:
        dispatcher.dispatch_next()

    assert (
        error.value.info.code, error.value.info.message, dispatcher.dispatch_next(), _receipts(tmp_path)
    ) == (
        "STALE_FENCE", "The task has exhausted its dispatch attempts. Last batch failure: TypeError.",
        None, ([], 0),
    )


def test_dispatch_identifies_commit_during_attempt(tmp_path):
    committed = Event()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        committed.set()
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch, committed=lambda _: committed.is_set())
    _enqueue(dispatcher, "committed")

    with pytest.raises(LabError) as error:
        dispatcher.dispatch_next()

    assert (error.value.info.code, error.value.info.message, _receipts(tmp_path)) == (
        "STALE_FENCE", "The task was already committed.", ([], 0),
    )


@pytest.mark.parametrize(("failed_calls", "advance"), [
    (("heartbeat",), 1),
    (("guard",), 1),
    (("heartbeat", "retry"), 61),
])
def test_dispatch_recovers_after_lease_store_error(tmp_path, monkeypatch, failed_calls, advance):
    def fail_once(method):
        pending = True

        def call(*args, **kwargs):
            nonlocal pending
            if pending:
                pending = False
                raise sqlite3.OperationalError("database is locked")
            return method(*args, **kwargs)

        return call

    for name in failed_calls:
        monkeypatch.setattr(LeaseStore, name, fail_once(getattr(LeaseStore, name)))
    clock = Clock()
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload, clock=clock)
    _enqueue(dispatcher, "recover")
    dispatcher.dispatch_next()
    before_retry = _receipts(tmp_path)
    clock.elapsed += advance
    resumed = dispatcher.dispatch_next()

    assert (before_retry, resumed, _receipts(tmp_path)) == (([], 0), "recover", ([b"recover"], 1))


@pytest.mark.parametrize(("site", "advance"), [("heartbeat", 1), ("guard", 1), ("retry", 61), ("both", 61)])
def test_dispatch_surfaces_first_sqlite_lock_and_releases_admission(tmp_path, monkeypatch, site, advance):
    clock = Clock()
    attempt_fault = sqlite3.OperationalError("synthetic lease operation failure")
    attempt_fault.sqlite_errorcode = sqlite3.SQLITE_BUSY
    retry_fault = sqlite3.OperationalError("synthetic retry write failure")
    retry_fault.sqlite_errorcode = sqlite3.SQLITE_LOCKED
    worker_fails = site == "retry"

    def worker(_handler, payload):
        if worker_fails:
            raise RuntimeError("synthetic worker failure")
        return payload

    def fail_attempt(self, lease):
        raise attempt_fault

    retry_calls = []

    def fail_retry(self, lease):
        retry_calls.append(lease)
        raise retry_fault

    dispatcher = _dispatcher(tmp_path, worker, clock=clock, workers=1)
    _enqueue(dispatcher, "recover")
    with monkeypatch.context() as patch:
        if site != "retry":
            patch.setattr(LeaseStore, "guard" if site == "guard" else "heartbeat", fail_attempt)
        if site in {"retry", "both"}:
            patch.setattr(LeaseStore, "retry", fail_retry)
        with pytest.raises(sqlite3.OperationalError) as caught:
            dispatcher.dispatch_next()
        assert caught.value is (retry_fault if site == "retry" else attempt_fault)

    assert len(retry_calls) == int(site in {"retry", "both"})
    assert dispatcher._queued["recover"].waiting
    assert dispatcher._active == {}
    assert dispatcher._admission.active_leases() == {}
    assert _receipts(tmp_path) == ([], 0)
    worker_fails = False
    clock.elapsed += advance
    assert dispatcher.dispatch_next() == "recover"
    assert _receipts(tmp_path) == ([b"recover"], 1)


@pytest.mark.parametrize(("site", "advance"), [
    ("batch", 1), ("complete", 1), ("retry-write", 61), ("retry-deadline", None),
])
def test_dispatch_reports_storage_fault_and_can_retry(tmp_path, monkeypatch, site, advance):
    """T4/S2/S3: preserve the original fault and release the slot for durable retry."""
    from cognia.runtime import dispatch

    clock = Clock()
    store_fault = OSError(errno.ENOSPC, "synthetic receipt storage failure")
    retry_fault = sqlite3.OperationalError("synthetic retry storage failure")
    retry_fault.sqlite_errorcode = sqlite3.SQLITE_FULL
    worker_failed = site == "retry-write"
    attempts = []

    def worker(_handler, payload):
        if worker_failed:
            raise RuntimeError("synthetic worker failure")
        return payload

    dispatcher = _dispatcher(tmp_path, worker, clock=clock, workers=1)
    deadline = clock.utc() + timedelta(seconds=1) if site == "retry-deadline" else DEADLINE
    _enqueue(dispatcher, "recover", deadline=deadline)
    persist = dispatch._persist
    retry = LeaseStore.retry

    def persist_fault(path, data):
        if (path.name == "complete") == (site == "complete"):
            attempts.append("persist")
            raise store_fault
        return persist(path, data)

    def retry_failure(self, lease):
        if site == "retry-deadline":
            try:
                return retry(self, lease)
            except ValueError as error:
                assert str(error) == "DEADLINE"
                attempts.append("deadline")
                raise
        attempts.append("retry")
        raise retry_fault

    with monkeypatch.context() as patch:
        if site != "retry-write":
            patch.setattr(dispatch, "_persist", persist_fault)
        if site.startswith("retry-"):
            patch.setattr(LeaseStore, "retry", retry_failure)
        expected = retry_fault if site == "retry-write" else store_fault
        with pytest.raises(type(expected)) as caught:
            dispatcher.dispatch_next()
        assert caught.value is expected
    assert attempts == {
        "batch": ["persist"], "complete": ["persist"], "retry-write": ["retry"],
        "retry-deadline": ["persist", "deadline"],
    }[site]
    assert dispatcher._active == {}
    assert dispatcher._admission.active_leases() == {}
    assert _receipts(tmp_path) == ([b"recover"] if site == "complete" else [], 0)
    if advance is None:
        return
    assert dispatcher._queued["recover"].waiting
    worker_failed = False
    clock.elapsed += advance
    assert dispatcher.dispatch_next() == "recover"
    assert _receipts(tmp_path) == ([b"recover"], 1)


def test_dispatch_signals_deadline_during_retry_backoff(tmp_path):
    def run_batch(_handler: str, _payload: bytes) -> bytes:
        raise TimeoutError("batch failed")

    clock = Clock()
    dispatcher = _dispatcher(tmp_path, run_batch, clock=clock)
    _enqueue(dispatcher, "expired-retry", deadline=clock.utc() + timedelta(seconds=2))
    dispatcher.dispatch_next()
    clock.elapsed += 3

    with pytest.raises(LabError) as error:
        dispatcher.dispatch_next()

    assert (error.value.info.code, dispatcher.dispatch_next(), _receipts(tmp_path)) == (
        "STALE_FENCE", None, ([], 0),
    )


def test_at11_cancel_fences_late_receipt(tmp_path):
    started = Event()
    release = Event()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        started.set()
        if not release.wait(timeout=5):
            pytest.fail("test never released the worker")
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch)
    _enqueue(dispatcher, "late")
    with ThreadPoolExecutor(max_workers=1) as executor:
        active = executor.submit(dispatcher.dispatch_next)
        try:
            if not started.wait(timeout=5):
                active.result(timeout=0)
                pytest.fail("the batch worker never started")
            dispatcher.cancel("late")
        finally:
            release.set()
        with pytest.raises(LabError) as error:
            active.result(timeout=5)

    assert (error.value.info.code, dispatcher.dispatch_next(), _receipts(tmp_path)) == (
        "STALE_FENCE", None, ([], 0),
    )


def test_mfx35_cancelled_replay_releases_queue_capacity(tmp_path):
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)
    _enqueue(dispatcher, "cancelled")
    dispatcher.cancel("cancelled")
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)

    _enqueue(dispatcher, "cancelled")
    with pytest.raises(LabError) as error:
        dispatcher.dispatch_next()
    for index in range(256):
        _enqueue(dispatcher, f"replacement-{index}")

    assert (error.value.info.code, _receipts(tmp_path)) == ("STALE_FENCE", ([], 0))


def _rejection(tmp_path, *, major: int = 1, network: bool = False) -> tuple[str | None, int]:
    calls = []

    def run_batch(_handler: str, payload: bytes) -> bytes:
        calls.append(payload)
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch)
    code = None
    try:
        _enqueue(dispatcher, "rejected", major=major, network=network)
    except LabError as error:
        code = error.info.code
    try:
        dispatcher.dispatch_next()
    except LabError as error:
        code = code or error.info.code
    return code, len(calls)


def test_mfx34_major(tmp_path):
    assert _rejection(tmp_path, major=2) == ("UNSUPPORTED", 0)


def test_mfx34_egress(tmp_path):
    assert _rejection(tmp_path, network=True) == ("OFFLINE", 0)


def test_mfx35_pressure(tmp_path):
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)
    for index in range(256):
        _enqueue(dispatcher, f"bulk-{index}")

    with pytest.raises(LabError) as error:
        _enqueue(dispatcher, "bulk-256")

    assert error.value.info.code == "QUOTA_EXCEEDED"


def test_at42_foreground(tmp_path):
    bulk_started = Event()
    release_bulk = Event()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        if payload == b"bulk-active":
            bulk_started.set()
            if not release_bulk.wait(timeout=5):
                raise TimeoutError("test did not release the bulk worker")
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch, workers=2)
    _enqueue(dispatcher, "bulk-active")
    _enqueue(dispatcher, "bulk-waiting")
    with ThreadPoolExecutor(max_workers=1) as executor:
        active = executor.submit(dispatcher.dispatch_next)
        try:
            if not bulk_started.wait(timeout=5):
                active.result(timeout=0)
                pytest.fail("first bulk job never entered its worker")
            while_bulk_held = dispatcher.dispatch_next()
            _enqueue(dispatcher, "foreground", foreground=True)
            foreground = dispatcher.dispatch_next()
        finally:
            release_bulk.set()
        active.result(timeout=5)

    assert (while_bulk_held, foreground) == (None, "foreground")


def test_at42_aging(tmp_path):
    started = Event()
    release = Event()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        if payload == b"bulk-active":
            started.set()
            if not release.wait(timeout=10):
                pytest.fail("test never released the bulk slot")
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch)
    _enqueue(dispatcher, "bulk-active")
    with ThreadPoolExecutor(max_workers=1) as executor:
        active = executor.submit(dispatcher.dispatch_next)
        try:
            if not started.wait(timeout=5):
                active.result(timeout=0)
                pytest.fail("the bulk worker never started")
            _enqueue(dispatcher, "oldest-bulk")
            for index in range(7):
                _enqueue(dispatcher, f"foreground-{index}", foreground=True)
                dispatcher.dispatch_next()
        finally:
            release.set()
        active.result(timeout=5)

    # Foreground has the weight on this turn. The overdue bulk job must win
    # now that the bulk slot is available again.
    _enqueue(dispatcher, "foreground-7", foreground=True)
    assert dispatcher.dispatch_next() == "oldest-bulk"


def test_at42_foreground_amid_aged_backlog(tmp_path):
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload)
    for index in range(16):
        _enqueue(dispatcher, f"bulk-{index}")
    for _ in range(8):
        dispatcher.dispatch_next()

    _enqueue(dispatcher, "fresh-foreground", foreground=True)
    assert "fresh-foreground" in [dispatcher.dispatch_next() for _ in range(2)]


@pytest.mark.parametrize("workers", [1, 2, 4, 8])
def test_at11_workers(tmp_path, workers):
    calls: Queue[bytes] = Queue()
    admitted = Barrier(workers, timeout=120)

    def run_batch(_handler: str, payload: bytes) -> bytes:
        admitted.wait()
        calls.put(payload)
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch, workers=workers)
    partitions = [f"partition-{index}".encode() for index in range(workers)]
    for index, payload in enumerate(partitions):
        _enqueue(dispatcher, f"scatter-{index}", batches={1: payload}, foreground=True)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        dispatches = [executor.submit(dispatcher.dispatch_next) for _ in partitions]
        for dispatch in dispatches:
            dispatch.result(timeout=120)

    observed = Counter(calls.get_nowait() for _ in range(calls.qsize()))
    assert (observed, _receipts(tmp_path)) == (Counter(partitions), (sorted(partitions), workers))


_WINDOWS_WORKER = f"""
import cognia
from pathlib import Path

assert Path(cognia.__file__).resolve().is_relative_to(Path({SRC!r}).resolve())

import sys
sys.stderr.buffer.write(b"import-ok\\n")
sys.stderr.buffer.flush()
sys.stdout.buffer.write(sys.stdin.buffer.read())
sys.stdout.buffer.flush()
"""


@pytest.mark.live
@pytest.mark.skipif(sys.platform != "win32", reason="Exercises the Windows process launcher")
def test_dispatch_windows_worker(tmp_path, monkeypatch):
    popen = subprocess.Popen
    launched = []
    acknowledged = Event()
    finished: Future[str | None] = Future()
    expires = monotonic() + 30

    class AckPopen(popen):
        def __init__(self, args, *positional, **kwargs):
            if launched or os.path.normcase(os.fspath(args[0])) != os.path.normcase(PYTHON):
                pytest.fail("expected one worker using the designated interpreter")
            if (kwargs.get("env") or {}).get("PYTHONPATH") != SRC:
                pytest.skip("NOT_RUN: worker PYTHONPATH is outside the B6 worktree")
            kwargs["stderr"] = subprocess.PIPE
            try:
                super().__init__(args, *positional, **kwargs)
            except (FileNotFoundError, PermissionError):
                pytest.skip("NOT_RUN: designated worker interpreter is unavailable")
            launched.append(self)
            lines = Queue()
            Thread(target=lambda: lines.put(self.stderr.readline()), daemon=True).start()
            try:
                line = lines.get(timeout=10)
            except Empty:
                pytest.fail("timed out before the worker import ACK")
            if line.strip() not in (b"import-ok", "import-ok"):
                pytest.skip("NOT_RUN: child did not confirm the B6 worktree import")
            acknowledged.set()

    monkeypatch.setenv("PYTHONPATH", SRC)
    monkeypatch.setattr(subprocess, "Popen", AckPopen)
    clock = Clock(datetime.now(timezone.utc))
    dispatcher = _dispatcher(tmp_path, None, clock=clock, argv=(PYTHON, "-c", _WINDOWS_WORKER))
    _enqueue(
        dispatcher, "live-worker", foreground=True, deadline=clock.utc() + timedelta(seconds=20)
    )

    def dispatch() -> None:
        try:
            finished.set_result(dispatcher.dispatch_next())
        except BaseException as error:
            finished.set_exception(error)

    Thread(target=dispatch, daemon=True).start()
    try:
        result = finished.result(timeout=max(0.0, expires - monotonic() - 5))
    finally:
        for worker in launched:
            if acknowledged.is_set() and worker.poll() is None:
                worker.kill()
            worker.wait(timeout=max(0.0, expires - monotonic()))
            for stream in (worker.stdin, worker.stdout, worker.stderr):
                if stream is not None:
                    stream.close()

    assert (result, [worker.returncode for worker in launched]) == ("live-worker", [0])
