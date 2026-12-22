"""T-A1..T-A4, T-A9, T-B2b: resume by plan digest, no residue, startup sweep, late Stop."""
import hashlib
import os
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from cognia.application.models import PlanSelection
from cognia.contracts.lab import JobState, PinnedRepo, PlannedFile
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.runtime.jobs import SQLiteJobStore
from tests.application.test_wiring import (  # noqa: F401 - fixtures
    _publication_run, capabilities, publication_root, startup_root,
)

DATA = bytes(range(256)) * 4
NAME = "model-Q4_K_M.gguf"
COMMIT = "a" * 40
HALF = len(DATA) // 2


class Catalog:
    def resolve(self, ref):
        return PinnedRepo(kind="model", repo_id=ref.repo_id, commit=COMMIT)

    def list_files(self, repo):
        return [PlannedFile(path=NAME, size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest(),
                            digest_source="upstream")]

    def card(self, repo):
        return {"license": "mit"}


class Host:
    def __init__(self, root):
        pass

    def probe(self):
        return capabilities()


class RangeFetcher:
    supports_range = True

    def __init__(self):
        self.offsets = []
        self.fail_first = True
        self.started = threading.Event()
        self.release = None  # set to an Event to block mid-transfer

    def fetch(self, repo, path, dest, expected, cancel):
        part = Path(dest)
        offset = part.stat().st_size if part.exists() else 0
        self.offsets.append(offset)
        if self.fail_first and len(self.offsets) == 1:
            part.write_bytes(DATA[:HALF])
            raise OSError("connection lost")
        if self.release is not None:
            part.write_bytes(DATA[:HALF])
            self.started.set()
            assert self.release.wait(10)
            return
        with part.open("ab") as out:
            out.write(DATA[offset:])


@pytest.fixture
def make(startup_root, monkeypatch):
    from cognia.application import wiring

    built = []

    def build(fetcher):
        monkeypatch.setattr(wiring, "HfHubCatalog", Catalog)
        monkeypatch.setattr(wiring, "HttpsFetcher", lambda: fetcher)
        monkeypatch.setattr(wiring, "SystemHostProbe", Host)
        service = wiring.build_service(startup_root)
        engine = service.engines.get("llama.cpp")
        monkeypatch.setattr(engine, "version", lambda: "b13171")
        plan = service.plan("https://huggingface.co/owner/model", PlanSelection(files=(NAME,)))
        built.append(service)
        return service, plan

    yield build
    for service in built:
        service.wait_idle()
        service.store.close()


def staging_files(root):
    return sorted(p for p in (root / "staging").rglob("*")) if (root / "staging").exists() else []


def test_ta1_retry_with_new_key_resumes_the_partial(make):
    fetcher = RangeFetcher()
    service, plan = make(fetcher)

    first = service.wait(service.install(plan, plan.plan_digest, "key-1").job_id)
    assert first.state == JobState.FAILED
    second = service.wait(service.install(plan, plan.plan_digest, "key-2").job_id)

    assert second.state == JobState.SUCCEEDED, second.error
    assert fetcher.offsets == [0, HALF]


def test_ta2_second_worker_for_same_plan_fails_busy(make, startup_root):
    fetcher = RangeFetcher()
    fetcher.fail_first = False
    service, plan = make(fetcher)
    store = service.registry.store
    part = store.part_path(plan.plan_digest, plan.plan_digest, NAME)
    part.write_bytes(b"keep")

    with store.job_lock(plan.plan_digest):
        result = service.wait(service.install(plan, plan.plan_digest, "key-busy").job_id)

    assert result.state == JobState.FAILED
    assert result.error.code == "BUSY" and result.error.retryable is True
    assert part.read_bytes() == b"keep"
    assert fetcher.offsets == []


def test_ta3_success_leaves_nothing_in_staging(make, startup_root):
    fetcher = RangeFetcher()
    fetcher.fail_first = False
    service, plan = make(fetcher)

    done = service.wait(service.install(plan, plan.plan_digest, "key-1").job_id)
    assert done.state == JobState.SUCCEEDED, done.error
    service.wait_idle()  # cleanup runs right after the job is marked SUCCEEDED
    assert staging_files(startup_root) == []

    again = service.wait(service.install(plan, plan.plan_digest, "key-2").job_id)  # already registered
    assert again.state == JobState.SUCCEEDED, again.error
    service.wait_idle()
    assert staging_files(startup_root) == []


def test_ta4_cancel_keeps_the_partial_and_a_new_install_resumes_it(make, startup_root):
    fetcher = RangeFetcher()
    fetcher.fail_first = False
    fetcher.release = threading.Event()
    service, plan = make(fetcher)
    receipt = service.install(plan, plan.plan_digest, "key-1")
    try:
        assert fetcher.started.wait(10)
        service.cancel(receipt.job_id)
    finally:
        fetcher.release.set()
    cancelled = service.wait(receipt.job_id)

    assert cancelled.state == JobState.CANCELLED
    parts = list((startup_root / "staging").rglob("*.part"))
    assert len(parts) == 1 and parts[0].stat().st_size == HALF

    fetcher.release = None
    resumed = service.wait(service.install(plan, plan.plan_digest, "key-2").job_id)
    assert resumed.state == JobState.SUCCEEDED, resumed.error
    assert fetcher.offsets[-1] == HALF


def test_ta9_startup_sweeps_legacy_partials_but_not_queued_jobs(startup_root, monkeypatch):
    from cognia.application import wiring

    digest, legacy_digest = "c" * 64, "d" * 64
    with closing(SQLiteJobStore(startup_root / "jobs.sqlite3")) as jobs:
        queued = jobs.submit_download("queued", {"plan_digest": digest}, disk_bytes=1, disk_budget=10)
        assert queued.state == JobState.QUEUED
    queued_part = startup_root / "staging" / digest / digest / "x.part"
    legacy_part = startup_root / "staging" / "job-legacy" / legacy_digest / "y.part"
    for part in (queued_part, legacy_part):
        part.parent.mkdir(parents=True)
        part.write_bytes(b"partial")
    old = time.time() - 30 * 24 * 3600
    for top in (startup_root / "staging" / digest,):
        for current, dirs, files in os.walk(top, topdown=False):
            for name in (*files, *dirs):
                os.utime(os.path.join(current, name), (old, old))
        os.utime(top, (old, old))
    monkeypatch.setattr(wiring, "HfHubCatalog", object)
    monkeypatch.setattr(wiring, "HttpsFetcher", object)

    service = wiring.build_service(startup_root)
    with closing(service.store):
        assert queued_part.read_bytes() == b"partial"
        assert not legacy_part.exists()


def test_tb2b_stop_arriving_during_publication_ends_cancelled_with_artifact_intact(make, monkeypatch):
    fetcher = RangeFetcher()
    fetcher.fail_first = False
    service, plan = make(fetcher)
    real = SQLiteArtifactRegistry.publish

    def publish_then_stop(self, artifact_id, materialize):
        ran = []

        def spy():
            ran.append(True)
            return materialize()

        artifact = real(self, artifact_id, spy)
        if ran:
            [job] = service.store.list(active_only=True)
            service.cancel(job.job_id)
        return artifact

    monkeypatch.setattr(SQLiteArtifactRegistry, "publish", publish_then_stop)
    receipt = service.install(plan, plan.plan_digest, "key-1")
    final = service.wait(receipt.job_id)

    assert final.state == JobState.CANCELLED
    [artifact] = service.registry.list()
    assert (Path(artifact.local_dir) / NAME).read_bytes() == DATA
