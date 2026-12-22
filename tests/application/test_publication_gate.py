"""T-B1, T-B2: publication does not hold the jobs gate, and a late Stop keeps the registration."""
import threading
import time

import pytest

from cognia.application import wiring
from cognia.contracts.lab import (
    DownloadPlan, ErrorInfo, InstalledArtifact, JobState, LabError, PinnedRepo, PlannedFile,
)
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore
from tests.application.test_wiring import capabilities

SHA = "b" * 64


@pytest.fixture
def env(tmp_path):
    store = BlobStore(tmp_path / "data")
    registry = SQLiteArtifactRegistry(store)
    jobs = wiring._Jobs(store.root / "jobs.sqlite3", capabilities(), gpu_generation=False,
                        disk_free_floor_bytes=0)
    try:
        yield store, registry, jobs
    finally:
        jobs.close()


def make_plan():
    return DownloadPlan(
        repo=PinnedRepo(kind="model", repo_id="o/m", commit="a" * 40),
        files=(PlannedFile(path="f.bin", size=1, sha256=SHA, digest_source="upstream"),),
        license="mit", gated=False, engine="llama.cpp", adapter_version="t")


def running_job(jobs, key):
    receipt = jobs.submit_download(key, {"plan_digest": key}, disk_bytes=1, disk_budget=1 << 30)
    return receipt.job_id, jobs.claim(receipt.job_id).fence


class Token:
    def __init__(self, jobs, job_id, fence):
        self.cancel = wiring._StoreCancel(jobs, job_id, fence)

    def cancelled(self):
        return self.cancel.cancelled()


def materializer(store, plan, entered, release):
    view = store.root / "artifacts" / "v1"

    def materialize():
        entered.set()
        assert release.wait(10)
        view.mkdir(parents=True)
        (view / "f.bin").write_bytes(b"x")
        return InstalledArtifact(
            artifact_id=plan.plan_digest, plan_digest=plan.plan_digest, repo=plan.repo, files=plan.files,
            local_dir=str(view), verified="upstream", installed_at="2026-12-23T00:00:00+00:00")

    return materialize, view


def test_tb1_slow_publish_does_not_block_stop_of_other_jobs(env):
    store, registry, jobs = env
    plan = make_plan()
    job_id, fence = running_job(jobs, "one")
    other = jobs.submit_download("two", {"plan_digest": "two"}, disk_bytes=1, disk_budget=1 << 30).job_id
    pub = wiring._Publication(registry, jobs, job_id, fence, Token(jobs, job_id, fence), complete=True)
    entered, release = threading.Event(), threading.Event()

    def blocked():
        assert release.wait(10)
        raise LabError(ErrorInfo(code="INTERNAL", stage="t", retryable=False, message="stop"))

    outcome = []

    def publish():
        try:
            pub.publish(plan.plan_digest, lambda: (entered.set(), blocked())[1])
        except LabError as exc:
            outcome.append(exc)

    worker = threading.Thread(target=publish)
    worker.start()
    try:
        assert entered.wait(5)
        started = time.monotonic()
        cancel_thread = threading.Thread(target=lambda: jobs.request_cancel(other))
        cancel_thread.start()
        cancel_thread.join(1.0)
        assert not cancel_thread.is_alive(), "request_cancel blocked behind publication"
        assert time.monotonic() - started < 1.0
    finally:
        release.set()
        worker.join(10)


def test_tb2_stop_during_publish_keeps_registration_and_view(env):
    store, registry, jobs = env
    plan = make_plan()
    job_id, fence = running_job(jobs, plan.plan_digest)
    pub = wiring._Publication(registry, jobs, job_id, fence, Token(jobs, job_id, fence), complete=True)
    entered, release = threading.Event(), threading.Event()
    materialize, view = materializer(store, plan, entered, release)
    result, errors = [], []

    def publish():
        try:
            result.append(pub.publish(plan.plan_digest, materialize))
        except BaseException as exc:  # noqa: BLE001 - reported by the assertions below
            errors.append(exc)

    worker = threading.Thread(target=publish)
    worker.start()
    try:
        assert entered.wait(5)
        jobs.request_cancel(job_id)
    finally:
        release.set()
        worker.join(10)

    assert errors == []
    assert result and result[0].artifact_id == plan.plan_digest
    assert jobs.get(job_id).state is JobState.CANCEL_REQUESTED
    assert (view / "f.bin").exists()
    assert registry.get(plan.plan_digest).local_dir == str(view)
