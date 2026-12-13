"""Fenced dispatch of registered batch handlers."""

import hashlib
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread
from time import monotonic

from cognia.contracts.lab import ErrorInfo, HostProbe, LabError, ResourceRequest
from cognia.contracts.ports import HandlerSpec, Lease, TaskSpec
from cognia.runtime.admission import ResourceAdmission, Verdict
from cognia.runtime.leases import LeaseStore


_IPC_LIMIT = 8 * 1024 * 1024
_WORKER_TIMEOUT = 120.0
_REAP_TIMEOUT = 5.0
_HEARTBEAT_SECONDS = 15.0
_BULK_CAP = 256
_AGING_DISPATCHES = 7
_LEASE_END = frozenset({"COMMITTED", "DEADLINE", "RETRY_EXHAUSTED"})
_LEASE_REASONS = _LEASE_END | {"STALE_FENCE", "NAIVE_CLOCK", "REENTRANT"}


def _error(code: str, message: str, *, retryable: bool = False) -> LabError:
    return LabError(ErrorInfo(code=code, stage="dispatch", retryable=retryable, message=message))


def _stale() -> LabError:
    return _error("STALE_FENCE", "The task no longer has a valid dispatch lease.")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _persist(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = NamedTemporaryFile(dir=path.parent, delete=False)
    staged = Path(staging.name)
    try:
        with staging:
            staging.write(data)
            staging.flush()
            os.fsync(staging.fileno())
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


@dataclass
class _Job:
    task: TaskSpec
    batches: dict[int, bytes]
    resources: ResourceRequest
    deadline: datetime
    foreground: bool
    queued_at: int
    receipt_dir: Path
    batch_paths: dict[int, Path]
    fingerprint: bytes
    waiting: bool = False
    cancelled: Event = field(default_factory=Event)

    @property
    def completion(self) -> Path:
        return self.receipt_dir / "complete"

    def complete(self) -> bool:
        return (
            len(self.batches) >= self.task.required_batches
            and self.completion.is_file()
            and self.completion.read_bytes() == self.fingerprint
            and all(path.is_file() for path in self.batch_paths.values())
        )


class Dispatcher:
    def __init__(
        self,
        leases: LeaseStore,
        probe: HostProbe,
        receipts: Path,
        handlers: Mapping[str, tuple[HandlerSpec, int, tuple[str, ...]]],
        *,
        run_batch: Callable[[str, bytes], bytes] | None = None,
    ) -> None:
        caps = probe.probe()
        self._leases = leases
        self._receipts = receipts.resolve()
        self._handlers = dict(handlers)
        self._run_batch = run_batch
        self._admission = ResourceAdmission(caps)
        self._slots = min(8, max(1, caps.cpu_logical - 1))
        self._bulk_slots = max(1, self._slots - 1)
        self._queued: dict[str, _Job] = {}
        self._active: dict[str, _Job] = {}
        self._turn = 0
        self._lock = RLock()

    def enqueue(
        self,
        task: TaskSpec,
        contract_major: int,
        batches: Mapping[int, bytes],
        resources: ResourceRequest,
        deadline: datetime,
        *,
        foreground: bool = False,
    ) -> None:
        handler = self._handlers.get(task.handler)
        if handler is None or contract_major != handler[1]:
            raise _error("UNSUPPORTED", "No registered handler supports this contract major.")
        if resources.network:
            raise _error("OFFLINE", "Worker dispatch does not allow network egress.")
        if self._run_batch is None:
            executable = Path(handler[2][0]) if handler[2] else Path()
            if not executable.is_absolute() or (os.name == "nt" and executable.suffix.lower() != ".exe"):
                raise _error("UNSUPPORTED", "The registered worker requires an absolute executable path.")
        if deadline.utcoffset() is None:
            raise _stale()
        request = dict(batches)
        if task.required_batches < 0 or any(
            type(index) is not int or not isinstance(payload, bytes) or len(payload) > _IPC_LIMIT
            for index, payload in request.items()
        ):
            raise _error("UNSUPPORTED", "The batch request exceeds the supported input bounds.")

        receipt_dir = self._receipt_dir(task.id)
        keys = {
            index: _digest(repr((task.handler, handler, index, _digest(payload))).encode())
            for index, payload in request.items()
        }
        fingerprint = _digest(repr((task.required_batches, sorted(keys.items()))).encode()).encode()
        paths = {index: receipt_dir / f"{key}.batch" for index, key in keys.items()}
        with self._lock:
            existing = self._queued.get(task.id) or self._active.get(task.id)
            if existing is not None:
                prior = (
                    existing.task, existing.fingerprint, existing.resources,
                    existing.deadline, existing.foreground,
                )
                if prior != (task, fingerprint, resources, deadline, foreground):
                    raise _stale()
                return
            job = _Job(
                task, request, resources, deadline, foreground, self._turn,
                receipt_dir, paths, fingerprint,
            )
            if job.completion.is_file():
                if job.completion.read_bytes() != fingerprint:
                    raise _stale()
                if job.complete():
                    return
            if not foreground:
                pending = sum(not item.foreground for item in self._queued.values())
                active = sum(not item.foreground for item in self._active.values())
                if pending + active >= _BULK_CAP:
                    raise _error("QUOTA_EXCEEDED", "The bulk dispatch queue is full.", retryable=True)
            self._queued[task.id] = job

    def dispatch_next(self) -> str | None:
        claimed = self._claim_next()
        if claimed is None:
            return None
        job, lease = claimed
        task_id = job.task.id
        requeue = False
        try:
            if not self._run_batches(job, lease):
                self._leases.retry(lease)
                requeue = True
            return task_id
        except ValueError as error:
            if str(error) in _LEASE_END:
                return task_id
            if str(error) in _LEASE_REASONS:
                raise _stale() from None
            raise
        finally:
            with self._lock:
                self._active.pop(task_id)
                self._admission.release(task_id)
                if requeue and not job.cancelled.is_set():
                    job.waiting = True
                    self._queued[task_id] = job

    def _run_batches(self, job: _Job, lease: Lease) -> bool:
        for index in sorted(job.batches):
            path = job.batch_paths[index]
            if path.is_file():
                continue
            lease = self._leases.heartbeat(lease)
            payload = job.batches[index]
            try:
                if self._run_batch is None:
                    output = self._launch(job, lease, payload)
                else:
                    output = self._run_batch(job.task.handler, payload)
                if not isinstance(output, bytes) or len(output) > _IPC_LIMIT:
                    continue
                with self._leases.guard(lease):
                    _persist(path, output)
            except (OSError, _WorkerFailure):
                continue
        try:
            # Hold the dispatcher lock through the guarded join so cancel and
            # completion have a single ordering.
            with self._lock, self._leases.guard(lease):
                if not all(path.is_file() for path in job.batch_paths.values()):
                    return False
                _persist(job.completion, job.fingerprint)
        except OSError:
            return False
        return True

    def cancel(self, task_id: str) -> None:
        with self._lock:
            if (self._receipt_dir(task_id) / "complete").is_file():
                raise _stale()
            try:
                self._leases.cancel(task_id)
            except ValueError as error:
                if str(error) in _LEASE_REASONS:
                    raise _stale() from None
                raise
            self._queued.pop(task_id, None)
            active = self._active.get(task_id)
            if active is not None:
                active.cancelled.set()

    def _receipt_dir(self, task_id: str) -> Path:
        return self._receipts / _digest(task_id.encode())

    def _priority(self, job: _Job) -> tuple[bool, bool, int]:
        aged = self._turn - job.queued_at >= _AGING_DISPATCHES
        prefer_foreground = self._turn % 4 != 3
        return not aged, not (aged or job.foreground == prefer_foreground), job.queued_at

    def _claim_next(self) -> tuple[_Job, Lease] | None:
        with self._lock:
            if len(self._active) >= self._slots:
                return None
            for task_id, job in tuple(self._queued.items()):
                if job.complete():
                    self._queued.pop(task_id)
            try:
                ready = set(self._leases.recover())
            except ValueError as error:
                if str(error) in _LEASE_REASONS:
                    raise _stale() from None
                raise
            for task_id in ready.intersection(self._queued):
                self._queued[task_id].waiting = False
            active_bulk = sum(not item.foreground for item in self._active.values())
            for job in sorted(self._queued.values(), key=self._priority):
                if job.waiting or len(job.batches) < job.task.required_batches:
                    continue
                if not job.foreground and active_bulk >= self._bulk_slots:
                    continue
                task_id = job.task.id
                decision = self._admission.admit(task_id, job.resources)
                if decision.verdict is Verdict.QUEUE:
                    continue
                if decision.verdict is Verdict.REJECT:
                    self._queued.pop(task_id)
                    if decision.error is not None:
                        raise LabError(decision.error)
                    raise _error("UNSUPPORTED", "The worker cannot meet the resource request.")
                try:
                    lease = self._leases.claim(task_id, job.deadline)
                except BaseException as error:
                    self._admission.release(task_id)
                    if isinstance(error, ValueError):
                        reason = str(error)
                        if reason in _LEASE_END:
                            self._queued.pop(task_id)
                            continue
                        if reason == "STALE_FENCE":
                            # A replay can arrive while a previous attempt is in durable backoff.
                            job.waiting = True
                            continue
                        if reason in _LEASE_REASONS:
                            raise _stale() from None
                    raise
                self._turn += 1
                self._queued.pop(task_id)
                self._active[task_id] = job
                return job, lease
        return None

    def _launch(self, job: _Job, lease: Lease, payload: bytes) -> bytes:
        argv = self._handlers[job.task.handler][2]
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
        env["PYTHONPATH"] = Path(__file__).resolve().parents[2].as_posix()
        timeout = min(_WORKER_TIMEOUT, (lease.deadline_utc - datetime.now(timezone.utc)).total_seconds())
        if timeout <= 0:
            raise _WorkerFailure()
        with self._lock:
            if job.cancelled.is_set():
                raise _stale()
            worker = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=Path(argv[0]).parent, env=env, bufsize=0, close_fds=True, shell=False,
            )
        try:
            return self._exchange(worker, job, lease, payload, timeout)
        finally:
            try:
                if worker.poll() is None:
                    worker.kill()
                worker.wait(timeout=_REAP_TIMEOUT)
            finally:
                for stream in (worker.stdin, worker.stdout, worker.stderr):
                    if stream is not None:
                        stream.close()

    def _exchange(
        self, worker: subprocess.Popen[bytes], job: _Job, lease: Lease, payload: bytes, timeout: float
    ) -> bytes:
        stdin, stdout = worker.stdin, worker.stdout
        if stdin is None or stdout is None:
            raise _WorkerFailure()
        if job.cancelled.is_set():
            raise _stale()
        failed, read_done, write_done = Event(), Event(), Event()
        output = bytearray()

        def send() -> None:
            try:
                with stdin:
                    remaining = memoryview(payload)
                    while remaining:
                        written = stdin.write(remaining)
                        if not written:
                            raise _WorkerFailure()
                        remaining = remaining[written:]
            except (OSError, ValueError, _WorkerFailure):
                failed.set()
            finally:
                write_done.set()

        def receive() -> None:
            try:
                while chunk := stdout.read(min(64 * 1024, _IPC_LIMIT + 1 - len(output))):
                    output.extend(chunk)
                    if len(output) > _IPC_LIMIT:
                        failed.set()
                        break
            except (OSError, ValueError):
                failed.set()
            finally:
                read_done.set()

        Thread(target=send, daemon=True).start()
        Thread(target=receive, daemon=True).start()
        expires = monotonic() + timeout
        heartbeat_at = monotonic() + _HEARTBEAT_SECONDS
        while True:
            if job.cancelled.is_set():
                raise _stale()
            now = monotonic()
            if failed.is_set() or now >= expires:
                raise _WorkerFailure()
            status = worker.poll()
            if status is not None and read_done.is_set() and write_done.is_set():
                if status != 0 or failed.is_set():
                    raise _WorkerFailure()
                return bytes(output)
            if now >= heartbeat_at:
                lease = self._leases.heartbeat(lease)
                heartbeat_at = now + _HEARTBEAT_SECONDS
            job.cancelled.wait(min(0.05, expires - now))


class _WorkerFailure(Exception):
    pass
