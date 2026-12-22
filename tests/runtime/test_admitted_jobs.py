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
        assert error.info.code == "INSUFFICIENT_MEMORY" and error.info.retryable is False
        assert error.info.action is not None and "restart" in error.info.action.lower()
        final = jobs.get(receipt.job_id)
        assert final.state == JobState.FAILED
        assert final.error is not None and final.error.code == "INSUFFICIENT_MEMORY"
    finally:
        jobs.close()
