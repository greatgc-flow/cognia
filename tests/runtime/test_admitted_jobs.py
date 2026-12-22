from __future__ import annotations

from pathlib import Path
from threading import Thread

import pytest

from cognia.application import wiring
from cognia.contracts.lab import HostCapabilities, JobKind, JobState, LabError, ResourceRequest

GiB = 1 << 30


def _caps(ram_total: int, ram_free: int) -> HostCapabilities:
    return HostCapabilities(
        os="x", python="3", cpu_logical=8, ram_total_bytes=ram_total * GiB,
        ram_free_bytes=ram_free * GiB, disk_free_bytes=100 * GiB, gpus=(),
    )


def test_claim_over_free_snapshot_fails_fast_instead_of_waiting(tmp_path: Path) -> None:
    jobs = wiring._Jobs(
        tmp_path / "jobs.sqlite3", _caps(32, 4), gpu_generation=False, disk_free_floor_bytes=0,
    )
    outcome: list[BaseException | None] = []
    try:
        receipt = jobs.submit(JobKind.LOAD, "k", {}, ResourceRequest(ram_bytes=8 * GiB))

        def work() -> None:
            try:
                jobs.claim(receipt.job_id)
                outcome.append(None)
            except BaseException as exc:  # noqa: BLE001 - recorded for the assertions below
                outcome.append(exc)

        worker = Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout=1)
        stuck = worker.is_alive()
        if stuck:
            jobs.request_cancel(receipt.job_id)  # wakes the waiter so the thread ends
            worker.join(timeout=5)
        assert not stuck, "claim waits forever for memory that can never be free"
        [error] = outcome
        assert isinstance(error, LabError)
        assert error.info.code == "INSUFFICIENT_MEMORY" and error.info.retryable is True
        assert error.info.action is not None and "try again" in error.info.action.lower()
        final = jobs.get(receipt.job_id)
        assert final.state == JobState.FAILED
        assert final.error is not None and final.error.code == "INSUFFICIENT_MEMORY"
    finally:
        jobs.close()


def test_fu10_retry_after_memory_frees_without_restart(tmp_path: Path) -> None:
    state = [_caps(32, 4)]
    jobs = wiring._Jobs(
        tmp_path / "jobs.sqlite3", state[0], gpu_generation=False, disk_free_floor_bytes=0,
        probe=lambda: state[0],
    )
    try:
        receipt = jobs.submit(JobKind.LOAD, "k", {}, ResourceRequest(ram_bytes=8 * GiB))
        with pytest.raises(LabError):
            jobs.claim(receipt.job_id)
        state[0] = _caps(32, 24)
        new = jobs.retry(receipt.job_id, "k2")
        assert jobs.claim(new.job_id).state == JobState.RUNNING
    finally:
        jobs.close()


def test_fu10_probe_runs_outside_gate(tmp_path: Path) -> None:
    calls: list[bool] = []
    holder: list[wiring._Jobs] = []

    def probe() -> HostCapabilities:
        jobs = holder[0]
        assert not jobs._gate._is_owned()
        got = jobs._admission._lock.acquire(blocking=False)
        assert got
        jobs._admission._lock.release()
        calls.append(True)
        return _caps(32, 24)

    jobs = wiring._Jobs(
        tmp_path / "jobs.sqlite3", _caps(32, 24), gpu_generation=False, disk_free_floor_bytes=0,
        probe=probe,
    )
    holder.append(jobs)
    try:
        receipt = jobs.submit(JobKind.LOAD, "k", {}, ResourceRequest(ram_bytes=8 * GiB))
        jobs.claim(receipt.job_id)
        assert calls
    finally:
        jobs.close()
