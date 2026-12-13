import os
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic

import pytest

from cognia.contracts.lab import HostCapabilities, LabError, ResourceRequest
from cognia.contracts.ports import HandlerSpec, TaskSpec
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
):
    from cognia.runtime.dispatch import Dispatcher

    clock = clock or Clock()
    receipts = tmp_path / "receipts"
    receipts.mkdir(exist_ok=True)
    leases = LeaseStore(
        tmp_path / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.0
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


def test_mfx32_join(tmp_path):
    calls: Counter[bytes] = Counter()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        calls[payload] += 1
        if payload == b"2" and calls[payload] == 1:
            raise TimeoutError("transient batch failure")
        return payload

    clock = Clock()
    dispatcher = _dispatcher(tmp_path, run_batch, clock=clock)
    _enqueue(dispatcher, "scatter", batches={1: b"1", 2: b"2", 3: b"3"}, required=3)
    dispatcher.dispatch_next()
    first_attempt = calls.copy()
    clock.elapsed += 4.0
    dispatcher.dispatch_next()

    assert (first_attempt, calls - first_attempt) == (
        Counter({b"1": 1, b"2": 1, b"3": 1}),
        Counter({b"2": 1}),
    )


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
    clock = Clock()
    dispatcher = _dispatcher(tmp_path, lambda _handler, payload: payload, clock=clock)
    _enqueue(dispatcher, "oldest-bulk")
    clock.elapsed += 1.0
    for index in range(8):
        _enqueue(dispatcher, f"foreground-{index}", foreground=True)
        _enqueue(dispatcher, f"bulk-{index}")

    dispatched = [dispatcher.dispatch_next() for _ in range(8)]

    assert "oldest-bulk" in dispatched


@pytest.mark.parametrize("workers", [1, 2, 4, 8])
def test_at11_workers(tmp_path, workers):
    calls: Queue[bytes] = Queue()

    def run_batch(_handler: str, payload: bytes) -> bytes:
        calls.put(payload)
        return payload

    dispatcher = _dispatcher(tmp_path, run_batch, workers=workers)
    partitions = {index: f"partition-{index}".encode() for index in range(1, 2 * workers + 1)}
    _enqueue(dispatcher, "scatter", batches=partitions, required=len(partitions), foreground=True)
    dispatcher.dispatch_next()

    observed = Counter(calls.get_nowait() for _ in range(calls.qsize()))
    assert observed == Counter(partitions.values())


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
