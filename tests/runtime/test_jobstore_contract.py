"""Contract shared by the fake and the real job store (T-C1, T-C2)."""
from pathlib import Path

import pytest

from cognia.contracts.lab import ErrorInfo, JobKind, JobState, LabError, ResourceRequest
from cognia.runtime.jobs import SQLiteJobStore
from cognia.testing.fakes import InMemoryJobStore


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path):
    if request.param == "memory":
        return InMemoryJobStore()
    return SQLiteJobStore(tmp_path / "jobs.sqlite3")


def _submit(store, key, resources=None):
    return store.submit(JobKind.DOWNLOAD, key, {"key": key}, resources or ResourceRequest(network=True))


def _reach(store, state, key):
    job = _submit(store, key)
    if state is JobState.CANCELLED:
        return store.request_cancel(job.job_id)
    running = store.claim(job.job_id)
    if state is JobState.SUCCEEDED:
        store.transition(job.job_id, running.fence, JobState.SUCCEEDED)
    elif state is JobState.FAILED:
        store.transition(job.job_id, running.fence, JobState.FAILED,
                         error=ErrorInfo(code="BOOM", stage="run", retryable=False, message="boom"))
    elif state is JobState.INTERRUPTED:
        store.reconcile_startup()
    return store.get(job.job_id)


# T-C1 / R-M2-1: newest first, and limit keeps the newest.
def test_list_is_newest_first_and_limit_keeps_newest(store):
    ids = [_submit(store, f"k{i}").job_id for i in range(3)]
    assert store.list()[0].job_id == ids[2]
    assert [r.job_id for r in store.list(limit=2)] == [ids[2], ids[1]]


# R-L5-7 (a)
@pytest.mark.parametrize("state", [JobState.SUCCEEDED, JobState.FAILED, JobState.INTERRUPTED])
def test_cancel_terminal_or_interrupted_is_invalid_transition(store, state):
    job = _reach(store, state, f"cancel-{state.value}")
    with pytest.raises(LabError) as raised:
        store.request_cancel(job.job_id)
    assert raised.value.info.code == "INVALID_TRANSITION"


def test_cancel_cancelled_returns_receipt_unchanged(store):
    job = _reach(store, JobState.CANCELLED, "cancel-twice")
    assert store.request_cancel(job.job_id) == job
    assert store.get(job.job_id) == job


# R-L5-7 (b): transition without error or result_ref keeps the existing ones.
def test_transition_without_error_keeps_existing_error(store):
    job = _submit(store, "keep-error")
    running = store.claim(job.job_id)
    store.reconcile_startup()
    interrupted = store.get(job.job_id)
    assert interrupted.error is not None and interrupted.error.code == "INTERRUPTED"
    done = store.transition(job.job_id, interrupted.fence, JobState.FAILED)
    assert done.state is JobState.FAILED
    assert done.error == interrupted.error
    assert done.result_ref == running.result_ref


# R-L5-7 (c): startup reconcile marks RUNNING jobs INTERRUPTED with fence+1 and the same ErrorInfo.
def test_reconcile_startup_interrupts_running_with_error(store):
    job = _submit(store, "reconcile")
    running = store.claim(job.job_id)
    store.reconcile_startup()
    after = store.get(job.job_id)
    assert after.state is JobState.INTERRUPTED
    assert after.fence == running.fence + 1
    assert after.error == ErrorInfo(code="INTERRUPTED", stage="startup", retryable=True,
                                    message=after.error.message)


# R-L5-7 (d): same key and request, different resources, is CONFLICT.
def test_submit_same_key_different_resources_conflicts(store):
    _submit(store, "resource-key", ResourceRequest(ram_bytes=1))
    with pytest.raises(LabError) as raised:
        _submit(store, "resource-key", ResourceRequest(ram_bytes=2))
    assert raised.value.info.code == "CONFLICT"


# T-C2 / R-M2-2: the models panel shows the 8 newest download jobs, newest first.
def test_download_panel_takes_eight_newest_first():
    source = (Path(__file__).resolve().parents[2] / "src" / "cognia" / "web" / "static" / "app.js").read_text(
        encoding="utf-8")
    assert '.filter((j) => j.kind === "download").slice(0, 8)' in source
    assert ".slice(-8).reverse()" not in source
