import threading

import pytest

from cognia.application.lab_service import LabService
from cognia.contracts.lab import JobKind, ResourceRequest
from cognia.runtime.jobs import SQLiteJobStore
from tests.hang_report import reporting


def test_a_timed_out_job_wait_reports_every_thread_and_the_job(tmp_path):
    store = SQLiteJobStore(tmp_path / "jobs.sqlite3")
    release = threading.Event()

    def stuck_worker():
        release.wait()

    thread = threading.Thread(target=stuck_worker, name="install-stuck", daemon=True)
    thread.start()
    try:
        service = LabService.__new__(LabService)
        service.store, service._lock = store, threading.RLock()
        job = store.submit(JobKind.DOWNLOAD, "key", {}, ResourceRequest())
        with pytest.raises(TimeoutError) as raised:
            reporting(LabService.wait)(service, job.job_id, timeout=0)
    finally:
        release.set()
        thread.join()
        store.close()
    text = "\n".join(raised.value.__notes__)
    assert "install-stuck" in text and "stuck_worker" in text
    assert f"job row: JobReceipt(job_id='{job.job_id}'" in text and "JobState.QUEUED" in text
    assert "job events: [" in text and "job service lock: " in text
