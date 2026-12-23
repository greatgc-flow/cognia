"""Fenced dispatch of registered batch handlers.

TODO: Distinguish replay during backoff from cancellation once B5 exposes lease status.
TODO: Skip waiting-job claims once B5 reports retry readiness and terminal deadlines.
"""

import errno
import hashlib
import os
import sqlite3
import stat
import subprocess
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread
from time import monotonic

from cognia.contracts.lab import ErrorInfo, HostProbe, LabError, ResourceRequest
from cognia.contracts.ports import HandlerSpec, Lease, TaskSpec
from cognia.runtime.admission import ResourceAdmission, Verdict
from cognia.runtime.dispatch_identity import ExecutionIdentity, bind_task, execution_task_id, validate_task_identity
from cognia.runtime.leases import LeaseStore
from cognia.storage.faults import storage_fault


_IPC_LIMIT = 8 * 1024 * 1024
_WORKER_TIMEOUT = 120.0
_REAP_TIMEOUT = 5.0
_HEARTBEAT_SECONDS = 15.0
_BULK_CAP = 256
_AGING_DISPATCHES = 7
_WEIGHT_CYCLE = 4
_LEASE_REASONS = frozenset({
    "COMMITTED", "DEADLINE", "RETRY_EXHAUSTED", "STALE_FENCE", "NAIVE_CLOCK", "REENTRANT",
})
_BATCH_ERROR_TYPES = (TypeError, ValueError, KeyError, TimeoutError, OSError, RuntimeError)


def _error(code: str, message: str, *, retryable: bool = False) -> LabError:
    return LabError(ErrorInfo(code=code, stage="dispatch", retryable=retryable, message=message))


def _stale() -> LabError:
    return _error("STALE_FENCE", "The task no longer has a valid dispatch lease.")


def _lease_error(reason: str, batch_failure: str | None = None) -> LabError:
    if reason == "COMMITTED":
        return _error("STALE_FENCE", "The task was already committed.")
    if reason == "DEADLINE":
        return _error("STALE_FENCE", "The dispatch deadline has expired.")
    if reason == "RETRY_EXHAUSTED":
        message = "The task has exhausted its dispatch attempts."
        if batch_failure is not None:
            message += f" Last batch failure: {batch_failure}."
        return _error("STALE_FENCE", message)
    return _stale()


@contextmanager
def _lease_errors(batch_failure: str | None = None) -> Iterator[None]:
    try:
        yield
    except ValueError as error:
        if str(error) in _LEASE_REASONS:
            raise _lease_error(str(error), batch_failure) from None
        raise


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _persist(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = NamedTemporaryFile(dir=path.parent, delete=False, buffering=0)
    staged = Path(staging.name)
    try:
        with staging:
            if staging.write(data) != len(data):
                raise OSError(errno.EIO, "Incomplete dispatch receipt write")
            staging.flush()
            os.fsync(staging.fileno())
        staged.replace(path)
    except BaseException as exc:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            if not storage_fault(exc):
                raise
        raise


def _receipt_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


class IncompleteReceipt(BlockingIOError):
    """The completion marker or a batch is missing."""


@dataclass(frozen=True)
class _Receipt:
    completion: Path
    batch_paths: dict[int, Path]
    fingerprint: bytes

    def has_all_batches(self) -> bool:
        return all(_receipt_file(path) for path in self.batch_paths.values())

    def complete(self) -> bool:
        return (
            _receipt_file(self.completion)
            and self.completion.read_bytes() == self.fingerprint
            and self.has_all_batches()
        )


@dataclass
class _Job:
    task: TaskSpec
    batches: dict[int, bytes]
    resources: ResourceRequest
    deadline: datetime
    foreground: bool
    queued_at: int
    receipt: _Receipt
    waiting: bool = False
    batch_failure: str | None = None
    cancelled: Event = field(default_factory=Event)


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
        # Constrained hosts share the sole slot and schedule foreground through weighting.
        self._bulk_slots = max(1, self._slots - 1)
        self._queued: dict[str, _Job] = {}
        self._active: dict[str, _Job] = {}
        self._turn = 0
        self._last_promotion = -_WEIGHT_CYCLE
        self._lock = RLock()

    def registration(self, kind: str) -> tuple[HandlerSpec, int, tuple[str, ...]]:
        return self._handlers[kind]

    def has_completion_marker(self, task_id: str) -> bool:
        """Report marker presence for callers deciding whether to dispatch."""
        return self._completion_path(task_id).is_file()

    def has_complete_receipt(
        self,
        task: TaskSpec,
        contract_major: int,
        batches: Mapping[int, bytes],
        *,
        identity: ExecutionIdentity | None = None,
    ) -> bool:
        """Check the matching marker and all expected batch files."""
        handler = self._task_registration(task, contract_major, identity)
        return self._receipt(task, dict(batches), handler, identity).complete()

    def read_completed(
        self,
        task: TaskSpec,
        contract_major: int,
        batches: Mapping[int, bytes],
        *,
        identity: ExecutionIdentity | None = None,
    ) -> list[bytes]:
        """Read a complete receipt in batch-index order without dispatching work.

        Raise IncompleteReceipt for a missing marker or batch and ValueError for
        a marker with a different fingerprint.
        """
        handler = self._task_registration(task, contract_major, identity)
        receipt = self._receipt(task, dict(batches), handler, identity)
        try:
            if receipt.completion.read_bytes() != receipt.fingerprint:
                raise ValueError("INVALID_JOIN")
            return [receipt.batch_paths[index].read_bytes() for index in sorted(receipt.batch_paths)]
        except (FileNotFoundError, NotADirectoryError):
            raise IncompleteReceipt("Evidence batches incomplete") from None

    def enqueue(
        self,
        task: TaskSpec,
        contract_major: int,
        batches: Mapping[int, bytes],
        resources: ResourceRequest,
        deadline: datetime,
        *,
        foreground: bool = False,
        identity: ExecutionIdentity | None = None,
    ) -> None:
        handler = self._task_registration(task, contract_major, identity)
        if resources.network:
            raise _error("OFFLINE", "Worker dispatch does not allow network egress.")
        if self._run_batch is None:
            executable = Path(handler[2][0]) if handler[2] else Path()
            if not executable.is_absolute() or (os.name == "nt" and executable.suffix.lower() != ".exe"):
                raise _error("UNSUPPORTED", "The registered worker requires an absolute executable path.")
        if deadline.utcoffset() is None:
            raise _error("UNSUPPORTED", "The dispatch deadline requires a time zone.")
        request = dict(batches)
        receipt = self._receipt(task, request, handler, identity)
        with self._lock:
            existing = self._queued.get(task.id) or self._active.get(task.id)
            if existing is not None:
                prior = (
                    existing.task, existing.receipt.fingerprint, existing.resources,
                    existing.deadline, existing.foreground,
                )
                if prior != (task, receipt.fingerprint, resources, deadline, foreground):
                    raise _stale()
                return
            job = _Job(task, request, resources, deadline, foreground, self._turn, receipt)
            if _receipt_file(receipt.completion):
                if receipt.completion.read_bytes() != receipt.fingerprint:
                    raise _stale()
                if receipt.has_all_batches():
                    return
            if not foreground:
                pending = sum(not item.foreground for item in self._queued.values())
                active = sum(not item.foreground for item in self._active.values())
                if pending + active >= _BULK_CAP:
                    raise _error("QUOTA_EXCEEDED", "The bulk dispatch queue is full.", retryable=True)
            self._queued[task.id] = job

    def dispatch_next(self) -> str | None:
        """Run one attempt and return its task ID, or None if no task is eligible.

        A poller can catch a task-level STALE_FENCE and call again to process
        later queued tasks after a terminal attempt.
        """
        claimed = self._claim_next()
        if claimed is None:
            return None
        job, lease = claimed
        retry = False
        preserve_fault = False
        try:
            retry = not self._run_batches(job, lease)
        except (OSError, sqlite3.Error) as exc:
            kind = storage_fault(exc)
            sqlite_lock = kind == "locked" and isinstance(exc, sqlite3.Error)
            preserve_fault = kind is not None and not sqlite_lock
            retry = preserve_fault or sqlite_lock or isinstance(exc, sqlite3.OperationalError)
            if preserve_fault or not retry:
                raise
        finally:
            try:
                self._finish_attempt(job, lease, retry)
            except Exception:
                if not preserve_fault:
                    raise
        return job.task.id

    def _finish_attempt(self, job: _Job, lease: Lease, retry: bool) -> None:
        task_id = job.task.id
        # Keep retry and queue insertion together so recover cannot consume
        # the ready notification while the retry is still being inserted.
        with self._lock:
            try:
                if retry:
                    retry_fault = None
                    try:
                        with _lease_errors(job.batch_failure):
                            self._leases.retry(lease)
                    except (OSError, sqlite3.Error) as exc:
                        kind = storage_fault(exc)
                        surface = kind is not None and not (kind == "locked" and isinstance(exc, sqlite3.Error))
                        if not (surface or kind == "locked" or isinstance(exc, sqlite3.OperationalError)):
                            raise
                        if surface:
                            retry_fault = exc
                    # Keep the job pending so B5 can recover if the retry write failed.
                    job.waiting = True
                    self._queued[task_id] = job
                    if retry_fault is not None:
                        raise retry_fault
            finally:
                self._active.pop(task_id)
                self._admission.release(task_id)

    @contextmanager
    def _guard(self, lease: Lease) -> Iterator[None]:
        with ExitStack() as stack:
            with _lease_errors():
                stack.enter_context(self._leases.guard(lease))
            yield

    def _run_batches(self, job: _Job, lease: Lease) -> bool:
        receipt = job.receipt
        for index in sorted(job.batches):
            path = receipt.batch_paths[index]
            if _receipt_file(path):
                continue
            with _lease_errors():
                lease = self._leases.heartbeat(lease)
            payload = job.batches[index]
            try:
                if self._run_batch is None:
                    output = self._launch(job, lease, payload)
                else:
                    output = self._run_batch(job.task.handler, payload)
            except LabError:
                raise
            except Exception as error:
                # Exception text and tracebacks can include handler inputs.
                job.batch_failure = next(
                    (kind.__name__ for kind in _BATCH_ERROR_TYPES if isinstance(error, kind)),
                    "worker error",
                )
                continue
            if not isinstance(output, bytes) or len(output) > _IPC_LIMIT:
                continue
            try:
                with self._guard(lease):
                    _persist(path, output)
            except OSError as exc:
                if storage_fault(exc):
                    raise
                continue
        try:
            # Hold the dispatcher lock through the guarded join so cancel and
            # completion have a single ordering.
            with self._lock, self._guard(lease):
                if not receipt.has_all_batches():
                    return False
                _persist(receipt.completion, receipt.fingerprint)
        except OSError as exc:
            if storage_fault(exc):
                raise
            return False
        return True

    def cancel(self, task_id: str) -> None:
        with self._lock:
            if self.has_completion_marker(task_id):
                raise _stale()
            with _lease_errors():
                self._leases.cancel(task_id)
            self._queued.pop(task_id, None)
            active = self._active.get(task_id)
            if active is not None:
                active.cancelled.set()

    def _receipt_dir(self, task_id: str) -> Path:
        return self._completion_path(task_id).parent

    def _completion_path(self, task_id: str) -> Path:
        return self._receipts / _digest(task_id.encode()) / "complete"

    def _task_registration(
        self, task: TaskSpec, contract_major: int, identity: ExecutionIdentity | None,
    ) -> tuple[HandlerSpec, int, tuple[str, ...]]:
        if not isinstance(task.id, str) or not task.id:
            raise _error("UNSUPPORTED", "Dispatch requires a non-empty task ID.")
        try:
            validate_task_identity(task, identity)
        except ValueError:
            raise _error("UNSUPPORTED", "Missing or mismatched execution identity.") from None
        handler = self._handlers.get(task.handler)
        if handler is None or contract_major != handler[1]:
            raise _error("UNSUPPORTED", "No registered handler supports this contract major.")
        return handler

    def _receipt(
        self,
        task: TaskSpec,
        batches: dict[int, bytes],
        handler: tuple[HandlerSpec, int, tuple[str, ...]],
        identity: ExecutionIdentity | None,
    ) -> _Receipt:
        if task.required_batches < 0 or any(
            type(index) is not int or not isinstance(payload, bytes) or len(payload) > _IPC_LIMIT
            for index, payload in batches.items()
        ):
            raise _error("UNSUPPORTED", "The batch request exceeds the supported input bounds.")
        if len(batches) < task.required_batches:
            raise _error("UNSUPPORTED", "Dispatch requires the full batch set at enqueue.")

        completion = self._completion_path(task.id)
        # Preserve the persisted pre-IMP-17 tuple format for legacy tasks.
        prefix = (task.id,) if identity is not None else ()
        keys = {
            index: _digest(repr((*prefix, task.handler, handler, index, _digest(payload))).encode())
            for index, payload in batches.items()
        }
        fingerprint = _digest(repr((*prefix, task.required_batches, sorted(keys.items()))).encode()).encode()
        paths = {index: completion.parent / f"{key}.batch" for index, key in keys.items()}
        return _Receipt(completion, paths, fingerprint)

    def _can_promote(self, job: _Job) -> bool:
        return (
            self._turn - self._last_promotion >= _WEIGHT_CYCLE
            and self._turn - job.queued_at >= _AGING_DISPATCHES
        )

    def _priority(self, job: _Job) -> tuple[bool, bool, int]:
        promote = self._can_promote(job)
        prefer_foreground = self._turn % _WEIGHT_CYCLE != _WEIGHT_CYCLE - 1
        return not promote, not (promote or job.foreground == prefer_foreground), job.queued_at

    def _claim_next(self) -> tuple[_Job, Lease] | None:
        with self._lock:
            if len(self._active) >= self._slots:
                return None
            for task_id, job in tuple(self._queued.items()):
                if job.receipt.complete():
                    self._queued.pop(task_id)
            with _lease_errors():
                ready = set(self._leases.recover())
            for task_id in ready.intersection(self._queued):
                self._queued[task_id].waiting = False
            active_bulk = sum(not item.foreground for item in self._active.values())
            for job in sorted(self._queued.values(), key=self._priority):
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
                lease = None
                try:
                    lease = self._leases.claim(task_id, job.deadline)
                except ValueError as error:
                    reason = str(error)
                    if reason == "STALE_FENCE" and job.waiting:
                        # Only a retry scheduled by this dispatcher can wait here.
                        # Claim still reports terminal outcomes after recovery.
                        continue
                    if reason == "COMMITTED":
                        self._queued.pop(task_id)
                        continue
                    if reason in _LEASE_REASONS:
                        self._queued.pop(task_id)
                        raise _lease_error(reason, job.batch_failure) from None
                    raise
                finally:
                    if lease is None:
                        self._admission.release(task_id)
                if self._can_promote(job):
                    self._last_promotion = self._turn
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
                with _lease_errors():
                    lease = self._leases.heartbeat(lease)
                heartbeat_at = now + _HEARTBEAT_SECONDS
            job.cancelled.wait(min(0.05, expires - now))


class _WorkerFailure(Exception):
    pass
