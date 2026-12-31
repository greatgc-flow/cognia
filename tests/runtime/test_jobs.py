import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from cognia.contracts.lab import (
    ErrorInfo, JobKind, JobState, JobStore, LabError, ResourceRequest, StaleFenceError,
)
from cognia.runtime.jobs import SQLiteJobStore

RES = ResourceRequest()
REQ = {"repo": "a/b", "n": 1}


@pytest.fixture
def db(tmp_path):
    return tmp_path / "jobs.db"


@pytest.fixture
def store(db):
    s = SQLiteJobStore(db)
    yield s
    s.close()


def code(exc_info):
    return exc_info.value.info.code


def err(c="FAILED_X"):
    return ErrorInfo(code=c, stage="run", retryable=False, message="boom")


def test_store_satisfies_port(store):
    assert isinstance(store, JobStore)


def test_pragmas_and_schema_version(store, db):
    c = sqlite3.connect(db)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA application_id").fetchone()[0] != 0
    assert c.execute("PRAGMA user_version").fetchone()[0] == 1
    c.close()
    conn = store._conn()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA trusted_schema").fetchone()[0] == 0


def test_foreign_application_id_rejected(tmp_path):
    p = tmp_path / "x.db"
    c = sqlite3.connect(p)
    c.execute("PRAGMA application_id=12345")
    c.execute("CREATE TABLE t(a)")
    c.commit()
    c.close()
    with pytest.raises(LabError) as e:
        SQLiteJobStore(p)
    assert code(e) == "INTERNAL"


def test_ui20_submit_idempotent_same_request(store):
    a = store.submit(JobKind.DOWNLOAD, "k1", REQ, RES)
    b = store.submit(JobKind.DOWNLOAD, "k1", dict(REQ), RES)
    assert a == b and a.state == JobState.QUEUED and a.attempt == 1 and a.fence == 0
    assert store.request(a.job_id) == REQ


def test_ui20_submit_different_request_conflicts(store):
    store.submit(JobKind.DOWNLOAD, "k1", REQ, RES)
    with pytest.raises(LabError) as e:
        store.submit(JobKind.DOWNLOAD, "k1", {"repo": "other"}, RES)
    assert code(e) == "CONFLICT"
    with pytest.raises(LabError) as e:
        store.submit(JobKind.LOAD, "k1", REQ, RES)
    assert code(e) == "CONFLICT"


def test_ui20_concurrent_submit_same_key_yields_one_job(store):
    out, errors = [], []
    barrier = threading.Barrier(8)

    def run():
        try:
            barrier.wait()
            out.append(store.submit(JobKind.GENERATE, "same", REQ, RES))
        except Exception as ex:  # pragma: no cover
            errors.append(ex)

    ts = [threading.Thread(target=run) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert len({r.job_id for r in out}) == 1
    assert len(store.list()) == 1


def test_submit_download_replays_same_key_after_reopen(store, db):
    assert store.find_by_key("download") is None
    job = store.submit_download("download", REQ, disk_bytes=8, disk_budget=10)
    running = store.claim(job.job_id)
    done = store.transition(job.job_id, running.fence, JobState.SUCCEEDED)
    store.close()

    reopened = SQLiteJobStore(db)
    try:
        assert reopened.find_by_key("download") == done
        assert reopened.submit_download("download", dict(REQ), disk_bytes=9, disk_budget=0) == done
        assert reopened.resources(job.job_id) == ResourceRequest(disk_bytes=8, network=True)
        assert reopened.list() == [done]
    finally:
        reopened.close()


def test_submit_download_conflicts_on_different_request_or_kind(store):
    store.submit_download("download", REQ, disk_bytes=8, disk_budget=10)
    store.submit(JobKind.LOAD, "load", REQ, RES)

    with pytest.raises(LabError) as e:
        store.submit_download("download", {"repo": "other"}, disk_bytes=8, disk_budget=0)
    assert code(e) == "CONFLICT"
    with pytest.raises(LabError) as e:
        store.submit_download("load", REQ, disk_bytes=8, disk_budget=0)
    assert code(e) == "CONFLICT"


def test_submit_download_rejects_insufficient_disk_without_consuming_key(store):
    store.submit(JobKind.DATASET, "dataset", REQ, ResourceRequest(disk_bytes=7))
    with pytest.raises(LabError) as e:
        store.submit_download("download", REQ, disk_bytes=4, disk_budget=10)
    assert code(e) == "INSUFFICIENT_DISK"
    assert e.value.info.stage == "install" and not e.value.info.retryable
    assert store.find_by_key("download") is None
    accepted = store.submit_download("download", REQ, disk_bytes=3, disk_budget=10)
    assert store.find_by_key("download") == accepted


@pytest.mark.parametrize("state", [JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED])
def test_submit_download_releases_reservation_after_completion_or_interruption(store, state):
    first = store.submit_download("first", REQ, disk_bytes=10, disk_budget=10)
    running = store.claim(first.job_id)
    if state is JobState.CANCELLED:
        store.request_cancel(first.job_id)
    with pytest.raises(LabError) as e:
        store.submit_download("second", REQ, disk_bytes=1, disk_budget=10)
    assert code(e) == "INSUFFICIENT_DISK"
    if state is JobState.INTERRUPTED:
        store.reconcile_startup()
    else:
        store.transition(first.job_id, running.fence, state)
    assert store.get(first.job_id).state is state
    assert store.submit_download("second", REQ, disk_bytes=10, disk_budget=10).job_id != first.job_id


@pytest.mark.parametrize("same_key", [False, True])
def test_submit_download_reserve_or_replay_is_atomic_across_connections(store, db, same_key):
    other = SQLiteJobStore(db)
    barrier = threading.Barrier(2)

    def submit(worker_store, key):
        worker_store._conn()
        barrier.wait(timeout=10)
        try:
            return worker_store.submit_download(key, REQ, disk_bytes=7, disk_budget=10)
        except LabError as exc:
            return exc.info.code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(submit, store, "first")
            second = pool.submit(submit, other, "first" if same_key else "second")
            outcomes = [first.result(), second.result()]
        [job] = store.list()
        if same_key:
            assert outcomes == [job, job]
        else:
            assert outcomes.count(job) == outcomes.count("INSUFFICIENT_DISK") == 1
    finally:
        other.close()


def test_submit_download_retry_preserves_lineage_and_disk_reservation(store):
    source = store.submit_download("source", REQ, disk_bytes=10, disk_budget=10)
    running = store.claim(source.job_id)
    store.transition(source.job_id, running.fence, JobState.FAILED, error=err())
    with pytest.raises(LabError) as e:
        store.retry(source.job_id, "source")
    assert code(e) == "CONFLICT"

    retry = store.retry(source.job_id, "retry")
    assert retry.job_id != source.job_id and retry.retry_of == source.job_id and retry.attempt == 2
    assert store.find_by_key("retry") == retry
    assert store.request(retry.job_id) == REQ
    assert store.resources(retry.job_id) == store.resources(source.job_id)
    assert store.submit_download("retry", REQ, disk_bytes=10, disk_budget=0) == retry
    with pytest.raises(LabError) as e:
        store.submit_download("blocked", REQ, disk_bytes=1, disk_budget=10)
    assert code(e) == "INSUFFICIENT_DISK"

    running = store.claim(retry.job_id)
    done = store.transition(retry.job_id, running.fence, JobState.SUCCEEDED)
    assert store.retry(source.job_id, "retry") == done
    assert store.get(source.job_id).state is JobState.FAILED


def test_get_unknown_is_not_found(store):
    with pytest.raises(LabError) as e:
        store.get("nope")
    assert code(e) == "NOT_FOUND"


def test_claim_bumps_fence_and_seq(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    c = store.claim(j.job_id)
    assert c.state == JobState.RUNNING and c.fence == j.fence + 1 and c.seq > j.seq
    with pytest.raises(LabError) as e:
        store.claim(j.job_id)
    assert code(e) == "INVALID_TRANSITION"


def test_update_fenced_and_seq_monotonic(store):
    j = store.claim(store.submit(JobKind.DOWNLOAD, "k", REQ, RES).job_id)
    u = store.update(j.job_id, j.fence, stage="download", progress_bytes=5, total_bytes=None)
    assert u.stage == "download" and u.progress_bytes == 5 and u.total_bytes is None and u.seq > j.seq
    with pytest.raises(StaleFenceError) as e:
        store.update(j.job_id, j.fence + 7, stage="x")
    assert code(e) == "STALE_FENCE"
    assert store.get(j.job_id).seq == u.seq


def test_transition_success_and_terminal_immutable(store):
    j = store.claim(store.submit(JobKind.DOWNLOAD, "k", REQ, RES).job_id)
    s = store.transition(j.job_id, j.fence, JobState.SUCCEEDED, result_ref="art1")
    assert s.state == JobState.SUCCEEDED and s.result_ref == "art1"
    for dst in (JobState.FAILED, JobState.RUNNING, JobState.SUCCEEDED):
        with pytest.raises(LabError) as e:
            store.transition(j.job_id, j.fence, dst)
        assert code(e) == "INVALID_TRANSITION"
    with pytest.raises(LabError):
        store.update(j.job_id, j.fence, stage="late")
    assert store.get(j.job_id) == s


def test_transition_failed_records_error(store):
    j = store.claim(store.submit(JobKind.DOWNLOAD, "k", REQ, RES).job_id)
    f = store.transition(j.job_id, j.fence, JobState.FAILED, error=err())
    assert f.error.code == "FAILED_X"


def test_invalid_transition_rejected(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    with pytest.raises(LabError) as e:
        store.transition(j.job_id, j.fence, JobState.SUCCEEDED)
    assert code(e) == "INVALID_TRANSITION"


def test_ui06_cancel_queued_goes_straight_to_cancelled(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    c = store.request_cancel(j.job_id)
    assert c.state == JobState.CANCELLED
    assert store.request_cancel(j.job_id).state == JobState.CANCELLED  # idempotent


def test_ui06_cancel_running_then_late_success_rejected(store):
    j = store.claim(store.submit(JobKind.DOWNLOAD, "k", REQ, RES).job_id)
    c = store.request_cancel(j.job_id)
    assert c.state == JobState.CANCEL_REQUESTED and c.fence == j.fence
    with pytest.raises(LabError) as e:
        store.transition(j.job_id, j.fence, JobState.SUCCEEDED)
    assert code(e) == "INVALID_TRANSITION"
    done = store.transition(j.job_id, j.fence, JobState.CANCELLED)
    assert done.state == JobState.CANCELLED
    with pytest.raises(LabError):
        store.transition(j.job_id, j.fence, JobState.SUCCEEDED)
    assert store.get(j.job_id).state == JobState.CANCELLED


def test_ui20_crash_reopen_reconcile_marks_interrupted_never_succeeded(db):
    s1 = SQLiteJobStore(db)
    a = s1.claim(s1.submit(JobKind.DOWNLOAD, "a", REQ, RES).job_id)
    b = s1.claim(s1.submit(JobKind.DOWNLOAD, "b", REQ, RES).job_id)
    s1.request_cancel(b.job_id)
    q = s1.submit(JobKind.DOWNLOAD, "q", REQ, RES)
    d = s1.claim(s1.submit(JobKind.DOWNLOAD, "d", REQ, RES).job_id)
    s1.transition(d.job_id, d.fence, JobState.SUCCEEDED)
    s1.close()  # simulated crash: no clean worker shutdown
    s2 = SQLiteJobStore(db)
    changed = s2.reconcile_startup()
    assert {r.job_id for r in changed} == {a.job_id, b.job_id}
    assert all(r.state == JobState.INTERRUPTED for r in changed)
    assert s2.get(q.job_id).state == JobState.QUEUED
    assert s2.get(d.job_id).state == JobState.SUCCEEDED
    # late completion from the dead worker's fence is rejected
    with pytest.raises(StaleFenceError):
        s2.transition(a.job_id, a.fence, JobState.SUCCEEDED)
    assert s2.get(a.job_id).state == JobState.INTERRUPTED
    assert s2.reconcile_startup() == []
    s2.close()


def test_ui20_late_completion_after_interrupt_and_retry(store):
    j = store.claim(store.submit(JobKind.DOWNLOAD, "k", REQ, RES).job_id)
    [i] = store.reconcile_startup()
    with pytest.raises(StaleFenceError):
        store.transition(j.job_id, j.fence, JobState.SUCCEEDED)
    r = store.retry(i.job_id, "retry-1")
    assert r.job_id != j.job_id and r.retry_of == j.job_id and r.attempt == 2
    assert r.state == JobState.QUEUED
    assert store.request(r.job_id) == REQ
    assert store.retry(i.job_id, "retry-1") == r  # idempotent
    # fences are per attempt; a wrong fence on the new attempt is stale
    c = store.claim(r.job_id)
    with pytest.raises(StaleFenceError):
        store.transition(r.job_id, c.fence + 1, JobState.SUCCEEDED)
    assert store.transition(r.job_id, c.fence, JobState.SUCCEEDED).state == JobState.SUCCEEDED


def test_retry_only_from_interrupted_or_failed(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    with pytest.raises(LabError) as e:
        store.retry(j.job_id, "r")
    assert code(e) == "INVALID_TRANSITION"
    c = store.claim(j.job_id)
    store.transition(c.job_id, c.fence, JobState.FAILED, error=err())
    assert store.retry(j.job_id, "r").attempt == 2


def test_retry_key_reuse_for_other_job_conflicts(store):
    a = store.claim(store.submit(JobKind.DOWNLOAD, "a", REQ, RES).job_id)
    store.transition(a.job_id, a.fence, JobState.FAILED, error=err())
    b = store.claim(store.submit(JobKind.DOWNLOAD, "b", REQ, RES).job_id)
    store.transition(b.job_id, b.fence, JobState.FAILED, error=err())
    store.retry(a.job_id, "rk")
    with pytest.raises(LabError) as e:
        store.retry(b.job_id, "rk")
    assert code(e) == "CONFLICT"


def test_ui06_events_replay_for_reconnect(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    c = store.claim(j.job_id)
    store.update(j.job_id, c.fence, stage="download")
    store.transition(j.job_id, c.fence, JobState.SUCCEEDED)
    ev = store.events(j.job_id)
    seqs = [e["seq"] for e in ev]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert [e["state"] for e in ev][-1] == "SUCCEEDED"
    assert ev[-1]["seq"] == store.get(j.job_id).seq
    after = store.events(j.job_id, since_seq=seqs[1])
    assert [e["seq"] for e in after] == seqs[2:]
    assert {"seq", "state", "stage", "ts"} <= set(ev[0])


def test_events_append_only(store):
    j = store.submit(JobKind.DOWNLOAD, "k", REQ, RES)
    conn = store._conn()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE job_events SET state='X'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM job_events")
    assert store.events(j.job_id)


def test_list_active_only_and_limit(store):
    a = store.submit(JobKind.DOWNLOAD, "a", REQ, RES)
    store.submit(JobKind.DOWNLOAD, "b", REQ, RES)
    store.request_cancel(a.job_id)
    assert len(store.list()) == 2
    assert len(store.list(active_only=True)) == 1
    assert len(store.list(limit=1)) == 1


def test_a_failed_commit_leaves_no_open_transaction(store):
    job = store.submit(JobKind.DOWNLOAD, "commit-fails", {}, ResourceRequest())
    with pytest.raises(sqlite3.IntegrityError):
        with store._tx() as c:
            # A deferred foreign key is only checked by COMMIT, which then keeps the transaction open.
            c.execute("PRAGMA defer_foreign_keys=ON")
            c.execute("INSERT INTO job_events(job_id, seq, state, stage, ts) VALUES('nobody', 1, 'QUEUED', '', '')")
    assert not store._conn().in_transaction
    assert store.claim(job.job_id).state is JobState.RUNNING
