"""Resource admission: ADMIT / QUEUE (temporary contention) / REJECT (impossible)."""
from __future__ import annotations

import enum
import threading
from collections.abc import Callable
from dataclasses import dataclass

from cognia.contracts.lab import ErrorInfo, HostCapabilities, JobReceipt, JobState, ResourceRequest


class Verdict(str, enum.Enum):
    ADMIT = "ADMIT"
    QUEUE = "QUEUE"
    REJECT = "REJECT"


@dataclass(frozen=True)
class AdmissionDecision:
    verdict: Verdict
    error: ErrorInfo | None = None


_RELEASE_STATES = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED})


_TRY_AGAIN = "Free memory, then try again; or choose a smaller model."
_TRY_AGAIN_GPU = "Free GPU memory, then try again; or lower context, choose a smaller model, or run on CPU."


def _info(code: str, what: str, retryable: bool, action: str | None) -> ErrorInfo:
    return ErrorInfo(code=code, stage="admission", retryable=retryable, message=what, action=action)


class ResourceAdmission:
    def __init__(self, caps: HostCapabilities, *, disk_free_floor_bytes: int = 0,
                 probe: Callable[[], HostCapabilities] | None = None):
        if type(disk_free_floor_bytes) is not int or disk_free_floor_bytes < 0:
            raise ValueError("INVALID_DISK_FLOOR")
        self._caps = caps
        self._probe = probe
        self._disk_free_floor_bytes = disk_free_floor_bytes
        self._leases: dict[str, ResourceRequest] = {}
        self._lock = threading.Lock()

    def refresh(self) -> None:
        """Measure free resources again when no job holds any; otherwise keep the snapshot.

        Totals and the GPU list stay as first measured: a slow nvidia-smi reports no GPU, and that
        must not turn a GPU job into an impossible one. A failed probe keeps the last snapshot.
        """
        if self._probe is None:
            return
        with self._lock:
            if self._leases:
                return
        try:
            now = self._probe()  # outside the lock: runs nvidia-smi
        except OSError:
            return
        free = {gpu.index: gpu.vram_free_bytes for gpu in now.gpus}
        with self._lock:
            if not self._leases:
                self._caps = self._caps.model_copy(update={
                    "ram_free_bytes": now.ram_free_bytes,
                    "disk_free_bytes": now.disk_free_bytes,
                    "gpus": tuple(gpu.model_copy(update={"vram_free_bytes": free.get(gpu.index, gpu.vram_free_bytes)})
                                  for gpu in self._caps.gpus),
                })

    def leased(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._leases

    def active_leases(self) -> dict[str, ResourceRequest]:
        with self._lock:
            return dict(self._leases)

    def release(self, job_id: str) -> None:
        with self._lock:
            self._leases.pop(job_id, None)

    def on_state(self, receipt: JobReceipt) -> None:
        """Release the lease when the job reaches a terminal (or interrupted) state."""
        if receipt.state in _RELEASE_STATES:
            self.release(receipt.job_id)

    def admit(self, job_id: str, req: ResourceRequest) -> AdmissionDecision:
        with self._lock:
            if job_id in self._leases:
                return AdmissionDecision(Verdict.ADMIT)
            bad = self._impossible(req)
            if bad:
                return AdmissionDecision(Verdict.REJECT, bad)
            unfit = self._unfit(req)
            if unfit:
                return AdmissionDecision(Verdict.REJECT, unfit)
            wait = self._contended(req)
            if wait:
                return AdmissionDecision(Verdict.QUEUE, wait)
            self._leases[job_id] = req
            return AdmissionDecision(Verdict.ADMIT)

    # -- internals -----------------------------------------------------------------------
    def _gpu_total(self) -> int:
        return max((g.vram_total_bytes for g in self._caps.gpus), default=0)

    def _gpu_free(self) -> int:
        return max((g.vram_free_bytes if g.vram_free_bytes is not None else g.vram_total_bytes
                    for g in self._caps.gpus), default=0)

    def _impossible(self, r: ResourceRequest) -> ErrorInfo | None:
        c = self._caps
        if r.ram_bytes > c.ram_total_bytes:
            return _info("INSUFFICIENT_MEMORY", "Requested RAM exceeds total system memory.", False,
                         "Choose a smaller model or quantization.")
        if r.vram_bytes > self._gpu_total() or (r.gpu_exclusive and not c.gpus):
            return _info("INSUFFICIENT_VRAM", "Requested VRAM exceeds the largest available GPU.", False,
                         "Choose a smaller model, lower context, or run on CPU.")
        if r.disk_bytes > max(0, c.disk_free_bytes - self._disk_free_floor_bytes):
            return _info("INSUFFICIENT_DISK", "Requested disk space exceeds free space at the data root.", True,
                         "Free disk space, then try again; or pick a smaller artifact.")
        return None

    def _unfit(self, r: ResourceRequest) -> ErrorInfo | None:
        # The snapshot is re-measured by refresh() when idle, so a retry can succeed; never queue.
        if r.ram_bytes > self._caps.ram_free_bytes:
            return _info("INSUFFICIENT_MEMORY",
                         "Requested RAM exceeds memory that was free when last measured.", True, _TRY_AGAIN)
        if r.vram_bytes > self._gpu_free():
            return _info("INSUFFICIENT_VRAM",
                         "Requested VRAM exceeds VRAM that was free when last measured.", True, _TRY_AGAIN_GPU)
        return None

    def _contended(self, r: ResourceRequest) -> ErrorInfo | None:
        c, held = self._caps, list(self._leases.values())
        if r.ram_bytes > c.ram_free_bytes - sum(h.ram_bytes for h in held):
            return _info("INSUFFICIENT_MEMORY", "Memory is currently held by other jobs; queued.", True, None)
        disk_available = c.disk_free_bytes - self._disk_free_floor_bytes - sum(h.disk_bytes for h in held)
        if r.disk_bytes > max(0, disk_available):
            return _info("INSUFFICIENT_DISK", "Disk space is currently reserved by other jobs; queued.", True, None)
        uses_gpu = r.vram_bytes > 0 or r.gpu_exclusive
        if uses_gpu:
            if any(h.gpu_exclusive for h in held) or (r.gpu_exclusive and any(h.vram_bytes > 0 for h in held)):
                return _info("INSUFFICIENT_VRAM", "The GPU is held exclusively or needed exclusively; queued.", True, None)
            if r.vram_bytes > self._gpu_free() - sum(h.vram_bytes for h in held):
                return _info("INSUFFICIENT_VRAM", "VRAM is currently held by other jobs; queued.", True, None)
        return None
