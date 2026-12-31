import threading

import pytest

from cognia.application.lab_service import LabService
from cognia.contracts.lab import JobKind, ResourceRequest
from cognia.runtime.jobs import SQLiteJobStore
from tests import hang_report


def waiting_service(tmp_path):
    store = SQLiteJobStore(tmp_path / "jobs.sqlite3")
    service = LabService.__new__(LabService)
    service.store, service._lock = store, threading.RLock()
    return service, store, store.submit(JobKind.DOWNLOAD, "key", {}, ResourceRequest())


def test_a_timed_out_job_wait_reports_every_thread_and_the_job(tmp_path):
    release = threading.Event()

    def stuck_worker():
        release.wait()

    service, store, job = waiting_service(tmp_path)
    thread = threading.Thread(target=stuck_worker, name="install-stuck", daemon=True)
    thread.start()
    try:
        with pytest.raises(TimeoutError) as raised:
            service.wait(job.job_id, timeout=0)
    finally:
        release.set()
        thread.join()
        store.close()
    text = "\n".join(raised.value.__notes__)
    assert "install-stuck" in text and "stuck_worker" in text
    assert f"job row: JobReceipt(job_id='{job.job_id}'" in text and "JobState.QUEUED" in text
    assert "job events: [" in text and "job service lock: " in text


def test_a_long_job_history_never_cuts_the_stacks(tmp_path, monkeypatch):
    service, store, job = waiting_service(tmp_path)
    events = [{"seq": seq, "state": "RUNNING", "stage": "s" * 200, "ts": ""} for seq in range(500)]
    monkeypatch.setattr(store, "events", lambda job_id: events)
    with pytest.raises(TimeoutError) as raised:
        service.wait(job.job_id, timeout=0)
    store.close()
    text = "\n".join(raised.value.__notes__)
    assert "thread MainThread" in text and "test_a_long_job_history_never_cuts_the_stacks" in text
    assert "'seq': 499" in text


def test_a_broken_capture_keeps_the_timeout(tmp_path, monkeypatch):
    service, store, job = waiting_service(tmp_path)

    def broken(tb):
        raise RuntimeError("capture failed")

    monkeypatch.setattr(hang_report, "hang_report", broken)
    with pytest.raises(TimeoutError) as raised:
        service.wait(job.job_id, timeout=0)
    store.close()
    assert "RuntimeError" in "\n".join(raised.value.__notes__)


def test_a_note_that_cannot_be_attached_keeps_the_timeout():
    class Unannotatable(TimeoutError):
        def add_note(self, note):
            raise RuntimeError("cannot attach")

    original = Unannotatable()

    def wait():
        raise original

    with pytest.raises(TimeoutError) as raised:
        hang_report.reporting(wait)()
    assert raised.value is original
