import errno
import json
import os
import sqlite3
import sys
import threading
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from threading import Event
from types import ModuleType

import pytest

from cognia.application import wiring
from cognia.application.models import PlanSelection
from cognia.contracts.lab import (
    DownloadPlan, ErrorInfo, GpuInfo, HostCapabilities, JobKind, JobState, LabError, ModelProfile, RepoRef,
    ResourceRequest, canonical_digest)
from cognia.lab.artifacts import install as install_module
from cognia.lab.artifacts._safety import error
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.engines import llamacpp
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.lab.engines.runtime_bundle import read_bundles
from cognia.lab.engines.transformers_engine import TransformersEngine
from cognia.runtime.admission import AdmissionDecision, ResourceAdmission, Verdict
from cognia.runtime.jobs import SQLiteJobStore
from cognia.storage import namespace
from tests.lab.artifacts.test_qw2_planner import E5_LARGE, E5, GGUF, INDEX, QW1, Catalog, hf_files, hf_siblings


MODELS = [
    ("e5-small", E5, "transformers", "embedding", "cpu"),
    ("e5-large", E5_LARGE, "transformers", "embedding", "cpu"),
    ("llm-extract", QW1, "llama.cpp", "chat", "cuda:0+cpu"),
]


def no_load(*args, **kwargs):
    pytest.fail("Factory or acquisition attempted to load a model")


class NeverCancelled:
    def cancelled(self):
        return False


def fake_host():
    return HostCapabilities(os="Windows 11", python="3.12", cpu_logical=8,
                            ram_total_bytes=16 << 30, ram_free_bytes=12 << 30,
                            disk_free_bytes=16 << 30, engines={"cuda": "13.5"},
                            gpus=tuple(GpuInfo(index=i, name=f"fixture GPU {i}", backend="cuda",
                                               vram_total_bytes=16 << 30, vram_free_bytes=12 << 30)
                                       for i in (1, 0)))


def runtime_receipt(root):
    bundle = read_bundles()["cuda13"]
    release = bundle.release
    runtime = root / "runtimes" / "llama.cpp" / "b13171-cuda13"
    runtime.mkdir(parents=True)
    binary = runtime / "llama-server.exe"
    binary.write_bytes(b"fixture executable")
    (runtime / "fixture.dll").write_bytes(b"fixture CUDA companion")
    (runtime / ".cognia-runtime.json").write_text(json.dumps({
        "executable": binary.name, "sha256": release.sha256, "size": release.size, "asset": release.asset,
    }), encoding="utf-8")
    (runtime / ".cognia-cuda.json").write_text(json.dumps({
        "sha256": bundle.dll_sha256, "files": ["fixture.dll"],
    }), encoding="utf-8")
    return binary


def wired_service(root, monkeypatch, build):
    catalog = Catalog({
        E5: {**hf_files(E5), "pytorch_model.bin": b"pickle", "model.onnx": b"onnx"},
        E5_LARGE: hf_files(E5_LARGE),
        QW1: {GGUF: b"GGUF fixture", "README.md": b"readme"},
    })

    class Transport:
        def __init__(self):
            self.transfers = []
            self.index_reads = []
            self.on_transfer = None

        def inspect_index(self, repo, file, cancel):
            assert file.path == INDEX and not cancel.cancelled()
            self.index_reads.append((repo, file.path))
            return json.loads(catalog.content(repo)[file.path])

        def fetch(self, repo, path, dest, expected, cancel):
            assert not cancel.cancelled()
            self.transfers.append((repo, path))
            Path(dest).write_bytes(catalog.content(repo)[path])
            if self.on_transfer is not None:
                self.on_transfer()

    transport = Transport()
    binary = runtime_receipt(root)
    monkeypatch.setattr(wiring.SystemHostProbe, "probe", lambda self: fake_host())
    monkeypatch.setattr(llamacpp, "local_host", lambda root: fake_host())
    monkeypatch.setattr(wiring.constants, "HF_HUB_OFFLINE", False)
    monkeypatch.setattr(wiring, "HfHubCatalog", lambda: catalog)
    monkeypatch.setattr(wiring, "HttpsFetcher", lambda: transport)
    monkeypatch.setattr(TransformersEngine, "version", lambda self: "fixture")
    monkeypatch.setitem(sys.modules, "sentencepiece", ModuleType("sentencepiece"))
    monkeypatch.setitem(sys.modules, "google.protobuf", ModuleType("google.protobuf"))
    monkeypatch.setattr(TransformersEngine, "load", no_load)
    monkeypatch.setattr(LlamaCppEngine, "load", no_load)
    service = build(root)
    try:
        yield service, root.resolve(), catalog, transport, binary.resolve()
    finally:
        service.wait_idle()
        service.store.close()


@pytest.fixture
def wired(publication_root, monkeypatch):
    claims = publication_root / "namespace"
    claims.mkdir(mode=0o700)
    monkeypatch.setattr(namespace, "_REGISTRY", claims)
    yield from wired_service(publication_root / "data", monkeypatch, wiring.build_service)


@pytest.fixture
def wired_fix1(tmp_path, monkeypatch):
    # Exercise the real wired service after namespace acquisition, which is
    # covered separately by the publication_root fixture.
    def build(root):
        return wiring._build_owned_service(wiring.BlobStore(root), False, None)

    yield from wired_service(tmp_path / "data", monkeypatch, build)


@pytest.mark.parametrize(("has_prior", "disk_full"), [(False, False), (True, False), (True, True)],
                         ids=["False", "True", "prior-pin-disk-full"])
def test_qw2_pin_publication_restores_selection_on_job_write_failure(wired_fix1, monkeypatch, has_prior, disk_full):
    service, root, catalog, transport, _ = wired_fix1
    pin_dir = root / "qw2" / "pins"
    pin = pin_dir / "llm-extract.json"
    plan = service.plan(QW1)
    if has_prior:
        assert install(service, plan, "old-revision").state == JobState.SUCCEEDED
        prior = pin.read_bytes()
        catalog.revisions[QW1] = "f" * 40
        plan = service.plan(QW1)

    conn = service.store._conn()
    conn.execute("""CREATE TRIGGER fail_success BEFORE UPDATE OF state ON jobs
                    WHEN NEW.state = 'SUCCEEDED'
                    BEGIN SELECT RAISE(ABORT, 'injected job write failure'); END""")
    original_open = Path.open
    transition = service.store.transition
    reject_pin_writes = False

    def open_pin(path, mode="r", *args, **kwargs):
        if reject_pin_writes and path.parent == pin_dir and any(flag in mode for flag in "wax+"):
            raise OSError(errno.ENOSPC, "injected pin write failure")
        return original_open(path, mode, *args, **kwargs)

    def complete(job_id, fence, state, **kwargs):
        nonlocal reject_pin_writes
        if state == JobState.SUCCEEDED:
            assert wiring.read_arm_pins(root, "llm-extract")["artifact_id"] == plan.plan_digest
            reject_pin_writes = True
        return transition(job_id, fence, state, **kwargs)

    try:
        with monkeypatch.context() as fault:
            if disk_full:
                fault.setattr(Path, "open", open_pin)
                fault.setattr(service.store, "transition", complete)
            failed = install(service, plan, "write-failure")
        assert not disk_full or reject_pin_writes
        assert failed.state == JobState.FAILED and failed.result_ref is None
        assert "SUCCEEDED" not in [event["state"] for event in service.store.events(failed.job_id, 0)]
        assert Path(service.registry.get(plan.plan_digest).local_dir).is_dir()
        if has_prior:
            assert pin.read_bytes() == prior
            assert list(pin_dir.iterdir()) == [pin]
        else:
            assert not pin.exists()
    finally:
        conn.execute("DROP TRIGGER fail_success")
    transfer_count = len(transport.transfers)
    assert install(service, plan, "write-retry").state == JobState.SUCCEEDED
    assert len(transport.transfers) == transfer_count
    assert wiring.read_arm_pins(root, "llm-extract")["artifact_id"] == plan.plan_digest


def observe_busy(store, monkeypatch):
    """Return an event that is set when a worker finds the staging lease held."""
    job_lock = store.job_lock
    observed = Event()

    @contextmanager
    def observing(*args, **kwargs):
        with ExitStack() as lease:
            try:
                lease.enter_context(job_lock(*args, **kwargs))
            except LabError as exc:
                if exc.info.code == "BUSY":
                    observed.set()
                raise
            yield

    monkeypatch.setattr(store, "job_lock", observing)
    return observed


@pytest.mark.parametrize("staging_busy", [False, True], ids=["idle", "staging-busy"])
def test_qw2_pin_publication_replays_legacy_receipt_and_pins_on_fresh_request(
    wired_fix1, monkeypatch, staging_busy,
):
    service, root, _, transport, _ = wired_fix1
    plan = service.plan(QW1)
    pin = root / "qw2" / "pins" / "llm-extract.json"
    with monkeypatch.context() as legacy:
        legacy.setattr(wiring, "_arm_profile", lambda *args: None)
        old = install(service, plan, "legacy-install")
    assert old.state == JobState.SUCCEEDED and old.result_ref == plan.plan_digest
    installed = service.registry.get(plan.plan_digest)
    assert not installed.pinned and not pin.exists()
    transfer_count = len(transport.transfers)
    assert install(service, plan, "legacy-install") == old
    assert not pin.exists()

    service.wait_idle()
    # Cleanup can still hold the staging lease after success is visible.
    lease = service.registry.store.job_lock(plan.plan_digest) if staging_busy else nullcontext()
    with lease:
        observed_busy = observe_busy(service.registry.store, monkeypatch)
        fresh = service.install_confirmed(plan.plan_digest, plan.plan_digest, "pin-legacy-install")
        if staging_busy:
            assert observed_busy.wait(8), service.job(fresh.job_id).error
    fresh = service.wait(fresh.job_id)
    assert fresh.state == JobState.SUCCEEDED, fresh.error
    assert fresh.job_id != old.job_id
    assert fresh.result_ref == old.result_ref and len(transport.transfers) == transfer_count
    assert wiring.read_arm_pins(root, "llm-extract")["artifact_id"] == old.result_ref
    assert service.registry.get(plan.plan_digest) == installed.model_copy(update={"pinned": True})


def test_qw2_stop_ends_an_install_that_waits_for_the_cleanup(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    plan = service.plan(QW1)
    assert install(service, plan, "seed").state == JobState.SUCCEEDED
    service.wait_idle()
    with service.registry.store.job_lock(plan.plan_digest):
        observed_busy = observe_busy(service.registry.store, monkeypatch)
        waiting = service.install_confirmed(plan.plan_digest, plan.plan_digest, "waiting")
        assert observed_busy.wait(8)
        service.cancel(waiting.job_id)
        assert service.wait(waiting.job_id, timeout=5).state == JobState.CANCELLED
    assert len(transport.transfers) == 1


def test_qw2_install_reopens_lease_after_cleanup_removes_staging(wired_fix1, monkeypatch):
    service, root, _, transport, _ = wired_fix1
    store = service.registry.store
    plan = service.plan(QW1)
    cleanup_holds_lease = Event()
    release_cleanup = Event()
    cleanup_finished = Event()
    contender_open_pending = Event()
    open_errors = []
    prune = store._prune
    discard = store.discard_staging
    connect = store.connect

    def hold_prune(top):
        if not cleanup_finished.is_set():
            cleanup_holds_lease.set()
            assert release_cleanup.wait(10)
        return prune(top)

    def observe_discard(key):
        result = discard(key)
        cleanup_finished.set()
        return result

    def delay_open(path, *, timeout=30):
        if path.name == "lease.sqlite3" and cleanup_holds_lease.is_set() and not contender_open_pending.is_set():
            assert path.parent.is_dir()
            contender_open_pending.set()
            assert cleanup_finished.wait(10)
            assert not path.parent.exists()
            try:
                return connect(path, timeout=timeout)
            except sqlite3.OperationalError as exc:
                open_errors.append(exc.sqlite_errorcode)
                raise
        return connect(path, timeout=timeout)

    monkeypatch.setattr(store, "_prune", hold_prune)
    monkeypatch.setattr(store, "discard_staging", observe_discard)
    monkeypatch.setattr(store, "connect", delay_open)
    first = service.install_confirmed(plan.plan_digest, plan.plan_digest, "first")
    try:
        assert cleanup_holds_lease.wait(8)
        assert service.wait(first.job_id).state == JobState.SUCCEEDED
        installed = service.registry.get(plan.plan_digest)
        second = service.install_confirmed(plan.plan_digest, plan.plan_digest, "second")
        assert contender_open_pending.wait(8)
    finally:
        release_cleanup.set()

    second = service.wait(second.job_id)
    assert open_errors == [sqlite3.SQLITE_CANTOPEN]
    assert second.state == JobState.SUCCEEDED, second.error
    assert second.result_ref == installed.artifact_id
    assert service.registry.get(plan.plan_digest) == installed
    assert wiring.read_arm_pins(root, "llm-extract")["artifact_id"] == installed.artifact_id
    assert len(transport.transfers) == 1


@pytest.mark.parametrize("registry_read_fails", [False, True], ids=["unpublished", "registry-read-fails"])
def test_qw2_competing_install_returns_retryable_busy_during_publication(
    wired_fix1, monkeypatch, registry_read_fails,
):
    service, _, _, transport, _ = wired_fix1
    plan = service.plan(QW1)
    store = service.registry.store
    publishing = Event()
    release_publication = Event()
    publish = store.publish

    def hold_publication(part, file):
        publishing.set()
        assert release_publication.wait(10)
        return publish(part, file)

    def fail_registry_read(*args):
        raise sqlite3.OperationalError("injected registry read failure")

    monkeypatch.setattr(store, "publish", hold_publication)
    first = service.install(plan, plan.plan_digest, "first")
    try:
        assert publishing.wait(10)
        with monkeypatch.context() as contender:
            if registry_read_fails:
                contender.setattr(wiring._Publication, "get", fail_registry_read)
            second = service.install(plan, plan.plan_digest, "second")
            second = service.wait(second.job_id, timeout=5)
    finally:
        release_publication.set()

    assert service.wait(first.job_id).state == JobState.SUCCEEDED
    assert len(transport.transfers) == 1
    assert second.state == JobState.FAILED
    assert second.error is not None and second.error.code == "BUSY", second.error
    assert second.error.retryable


def test_qw2_overlapping_reuse_of_an_installed_plan_returns_retryable_busy(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    plan = service.plan(QW1)
    assert install(service, plan, "seed").state == JobState.SUCCEEDED
    service.wait_idle()
    monkeypatch.setattr(install_module, "_CLEANUP_WAIT_SECONDS", 0.2, raising=False)
    store = service.registry.store
    validating = Event()
    release_validation = Event()
    cached = store.cached

    def hold_validation(*args, **kwargs):
        validating.set()
        assert release_validation.wait(10)
        return cached(*args, **kwargs)

    monkeypatch.setattr(store, "cached", hold_validation)
    first = service.install_confirmed(plan.plan_digest, plan.plan_digest, "reuse-first")
    try:
        assert validating.wait(10)
        second = service.install_confirmed(plan.plan_digest, plan.plan_digest, "reuse-second")
        second = service.wait(second.job_id, timeout=5)
    finally:
        release_validation.set()

    assert service.wait(first.job_id).state == JobState.SUCCEEDED
    assert len(transport.transfers) == 1
    assert second.state == JobState.FAILED
    assert second.error is not None and second.error.code == "BUSY", second.error
    assert second.error.retryable


def test_qw2_distinct_revisions_reuse_shared_blob_without_second_fetch(wired_fix1, monkeypatch):
    service, _, catalog, transport, _ = wired_fix1
    first_plan = service.plan(QW1)
    content = catalog.content(first_plan.repo)
    catalog.revisions[QW1] = "f" * 40
    second_plan = service.plan(QW1)
    assert first_plan.repo.commit != second_plan.repo.commit
    assert first_plan.plan_digest != second_plan.plan_digest
    assert first_plan.files == second_plan.files
    [shared_file] = first_plan.files
    assert shared_file.sha256
    monkeypatch.setattr(catalog, "content", lambda repo: content)

    first_publishing = Event()
    second_ready = Event()
    release_first = Event()
    store = service.registry.store
    publish_blob = store.publish
    publish_artifact = wiring._Publication.publish
    fetch = transport.fetch

    def hold_first_blob(part, file):
        if first_plan.plan_digest in part.parts:
            first_publishing.set()
            assert release_first.wait(10)
        return publish_blob(part, file)

    def observe_publication(publication, artifact_id, materialize):
        if artifact_id == second_plan.plan_digest:
            second_ready.set()
        return publish_artifact(publication, artifact_id, materialize)

    def fetch_first_only(repo, path, dest, expected, cancel):
        if repo == second_plan.repo:
            second_ready.set()
            raise error("OFFLINE", "acquire", "Fetching is disabled for the second revision.")
        fetch(repo, path, dest, expected, cancel)

    monkeypatch.setattr(store, "publish", hold_first_blob)
    monkeypatch.setattr(wiring._Publication, "publish", observe_publication)
    monkeypatch.setattr(transport, "fetch", fetch_first_only)
    first = service.install(first_plan, first_plan.plan_digest, "first")
    try:
        assert first_publishing.wait(10)
        second = service.install(second_plan, second_plan.plan_digest, "second")
        assert second_ready.wait(5)
    finally:
        release_first.set()

    assert service.wait(first.job_id).state == JobState.SUCCEEDED
    second = service.wait(second.job_id)
    assert second.state == JobState.SUCCEEDED, second.error
    assert second.result_ref == second_plan.plan_digest
    assert transport.transfers == [(first_plan.repo, shared_file.path)]


def test_qw2_embedding_plan_rejects_insufficient_cpu_ram(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    assert service.plan(E5).engine == "transformers"
    low_ram = fake_host().model_copy(update={"ram_free_bytes": 512 << 20})
    monkeypatch.setattr(wiring.SystemHostProbe, "probe", lambda self: low_ram)
    with pytest.raises(LabError) as exc:
        service.plan(E5)
    assert (exc.value.info.code, exc.value.info.stage) == ("INSUFFICIENT_MEMORY", "plan")
    assert not transport.transfers


def test_qw2_rejects_transformers_recommendations_for_unapproved_repo(wired_fix1, monkeypatch):
    service, _, catalog, _, _ = wired_fix1
    other = "fixture/other-model"
    catalog.inventories[other] = hf_files(E5)
    catalog.revisions[other] = "e" * 40
    info = service.inspect(other)
    assert info.compatibility.status == "UNSUPPORTED"
    assert info.variants and all(not variant.recommended for variant in info.variants)
    monkeypatch.setattr(service, "planner", lambda *args, **kwargs: pytest.fail("Planner reached"))
    for selection in (None, PlanSelection(files=list(hf_files(E5)))):
        with pytest.raises(LabError) as exc:
            service.plan(other, selection)
        assert exc.value.info.code == "UNSUPPORTED"


def test_qw2_inspect_e5_large_selects_root_safetensors(wired_fix1):
    service, _, catalog, transport, _ = wired_fix1
    catalog.inventories[E5_LARGE] = hf_siblings(E5_LARGE)
    info = service.inspect(E5_LARGE)
    assert info.compatibility.status == "SUPPORTED"
    [variant] = info.variants
    assert variant.variant_id == "safetensors:." and variant.recommended
    assert {file.path for file in variant.files} == {
        "config.json", "model.safetensors", "1_Pooling/config.json", "sentencepiece.bpe.model",
        "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json",
    }
    assert not transport.index_reads and not transport.transfers


def test_qw2_rejects_slow_only_tokenizer_without_protobuf(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    monkeypatch.setitem(sys.modules, "google.protobuf", None)
    info = service.inspect(E5_LARGE)
    assert info.compatibility.status == "UNSUPPORTED"
    assert any("protobuf" in reason for reason in info.compatibility.reasons)
    with pytest.raises(LabError) as exc:
        service.plan(E5_LARGE)
    assert exc.value.info.code == "UNSUPPORTED"
    assert not transport.transfers


@pytest.mark.parametrize("failing_write", ["claim", "finish"])
def test_qw2_install_job_ends_when_its_job_write_fails_once(wired_fix1, monkeypatch, failing_write):
    service, _, _, transport, _ = wired_fix1
    plan = service.plan(QW1)
    owner, name = ((SQLiteJobStore, "claim") if failing_write == "claim" else (SQLiteJobStore, "transition"))
    original = getattr(owner, name)
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(name)
            raise sqlite3.OperationalError("database is locked")
        return original(*args, **kwargs)

    def broken_transfer():
        raise RuntimeError("injected transfer failure")

    if failing_write == "finish":
        transport.on_transfer = broken_transfer
    monkeypatch.setattr(owner, name, fail_once)

    ended = install(service, plan, "job-write-fails-once")
    service.wait_idle()  # the lease is dropped just after the end state becomes visible

    assert failures == [name]
    assert ended.state == JobState.FAILED and ended.error.code == "INTERNAL" and not ended.error.retryable
    assert not service.store._admission.active_leases()


def test_qw2_claim_that_raises_holds_no_lease(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    job = service.store.submit(JobKind.DOWNLOAD, "unclaimable", {}, ResourceRequest())

    def unwritable(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(SQLiteJobStore, "claim", unwritable)
    with pytest.raises(sqlite3.OperationalError):
        service.store.claim(job.job_id)
    assert not service.store._admission.active_leases()


def locked_database():
    exc = sqlite3.OperationalError("database is locked")
    exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return exc


def run_install_to_its_end(service, plan, monkeypatch, key):
    """Start the install and join its worker; return the job and what escaped the thread."""
    escaped = []
    monkeypatch.setattr(threading, "excepthook", lambda args: escaped.append(args.exc_type.__name__))
    receipt = service.install_confirmed(plan.plan_digest, plan.plan_digest, key)
    service.wait_idle()
    return service.job(receipt.job_id), escaped


@pytest.mark.parametrize(("fault", "retryable"), [(RuntimeError, False), (locked_database, True)])
def test_qw2_failed_claim_is_recorded_with_a_usable_error(wired_fix1, monkeypatch, fault, retryable):
    service = wired_fix1[0]
    claim, calls = SQLiteJobStore.claim, []

    def fail_once(store, job_id):
        calls.append(job_id)
        if len(calls) == 1:
            raise fault()
        return claim(store, job_id)

    monkeypatch.setattr(SQLiteJobStore, "claim", fail_once)
    ended, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "claim-fails")

    assert ended.state == JobState.FAILED and not escaped
    assert ended.error.retryable is retryable
    assert ended.error.action == "Preview and confirm the install again."


def test_qw2_worker_leaves_a_competing_claimants_job_alone(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    claim, competitor = SQLiteJobStore.claim, []

    def lose_the_race(store, job_id):
        if not competitor:
            competitor.append(claim(store, job_id))
            raise locked_database()
        return claim(store, job_id)

    monkeypatch.setattr(SQLiteJobStore, "claim", lose_the_race)
    job, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "lost-race")

    assert (job.state, job.fence) == (JobState.RUNNING, competitor[0].fence) and not escaped


def test_qw2_cancel_before_the_second_claim_stays_cancelled(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    claim, calls = SQLiteJobStore.claim, []

    def cancel_in_between(store, job_id):
        calls.append(job_id)
        if len(calls) == 1:
            raise locked_database()
        SQLiteJobStore.request_cancel(store, job_id)
        return claim(store, job_id)

    monkeypatch.setattr(SQLiteJobStore, "claim", cancel_in_between)
    job, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "cancelled")

    assert job.state == JobState.CANCELLED and len(calls) == 2 and not escaped
    assert not service.store._admission.active_leases()


def test_qw2_replay_starts_a_job_whose_worker_could_not_claim_it(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    plan = service.plan(QW1)
    calls = []

    def unwritable(store, job_id):
        calls.append(job_id)
        raise locked_database()

    with monkeypatch.context() as fault:
        fault.setattr(SQLiteJobStore, "claim", unwritable)
        job, escaped = run_install_to_its_end(service, plan, fault, "same-key")
    assert job.state == JobState.QUEUED and len(calls) == 2
    assert not service.store._admission.active_leases()
    assert install(service, plan, "same-key").state == JobState.SUCCEEDED
    assert not escaped


def test_qw2_job_that_cannot_be_ended_holds_no_lease(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    attempts = []

    def broken_transfer():
        raise RuntimeError("injected transfer failure")

    def unwritable(*args, **kwargs):
        attempts.append(args)
        raise locked_database()

    transport.on_transfer = broken_transfer
    monkeypatch.setattr(SQLiteJobStore, "transition", unwritable)
    job, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "never-ends")

    # RUNNING until the next start of the service marks it INTERRUPTED.
    assert job.state == JobState.RUNNING and len(attempts) == 2
    assert not service.store._admission.active_leases()
    assert not escaped


def test_qw2_failed_end_write_keeps_the_original_error(wired_fix1, monkeypatch):
    service, _, _, transport, _ = wired_fix1
    transition, calls = SQLiteJobStore.transition, []

    def upstream_failure():
        raise error("UPSTREAM_ERROR", "acquire", "The Hub connection failed.", retryable=True)

    def fail_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise locked_database()
        return transition(*args, **kwargs)

    transport.on_transfer = upstream_failure
    monkeypatch.setattr(SQLiteJobStore, "transition", fail_once)
    job, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "keeps-error")

    assert job.state == JobState.FAILED and not escaped
    assert (job.error.code, job.error.message) == ("UPSTREAM_ERROR", "The Hub connection failed.")


def test_qw2_claim_interrupted_after_its_commit_keeps_the_lease(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    job = service.store.submit(JobKind.DOWNLOAD, "interrupted", {}, ResourceRequest())
    claim = SQLiteJobStore.claim

    def interrupted(store, job_id):
        claim(store, job_id)
        raise KeyboardInterrupt

    monkeypatch.setattr(SQLiteJobStore, "claim", interrupted)
    with pytest.raises(KeyboardInterrupt):
        service.store.claim(job.job_id)
    assert job.job_id in service.store._admission.active_leases()


def test_qw2_recovery_claim_does_not_wait_for_resources(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    admission, claim, calls = service.store._admission, SQLiteJobStore.claim, []

    def fail_once_then_disk_is_taken(store, job_id):
        calls.append(job_id)
        if len(calls) == 1:
            admission.release(job_id)
            admission.admit("another-job", ResourceRequest(disk_bytes=fake_host().disk_free_bytes))
            raise locked_database()
        return claim(store, job_id)

    monkeypatch.setattr(SQLiteJobStore, "claim", fail_once_then_disk_is_taken)
    try:
        ended, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "disk-taken")
        assert ended.state == JobState.FAILED and not escaped
        assert list(admission.active_leases()) == ["another-job"]
    finally:
        service.store.release("another-job") if hasattr(service.store, "release") else admission.release("another-job")


def test_qw2_failed_rejection_write_is_retried_with_the_rejection(wired_fix1, monkeypatch):
    service = wired_fix1[0]
    rejection = ErrorInfo(code="INSUFFICIENT_DISK", stage="admission", retryable=True, message="No room.")
    transition, calls = SQLiteJobStore.transition, []

    def fail_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise locked_database()
        return transition(*args, **kwargs)

    plan = service.plan(QW1)
    monkeypatch.setattr(ResourceAdmission, "admit", lambda *args: AdmissionDecision(Verdict.REJECT, rejection))
    monkeypatch.setattr(SQLiteJobStore, "transition", fail_once)
    job, escaped = run_install_to_its_end(service, plan, monkeypatch, "rejected")

    assert (job.state, job.error) == (JobState.FAILED, rejection) and not escaped


def test_qw2_transient_progress_write_failure_is_retryable(wired_fix1, monkeypatch):
    service = wired_fix1[0]

    def locked(*args, **kwargs):
        raise locked_database()

    monkeypatch.setattr(SQLiteJobStore, "update", locked)
    job, escaped = run_install_to_its_end(service, service.plan(QW1), monkeypatch, "progress")

    assert job.state == JobState.FAILED and job.error.retryable and not escaped
    assert job.error.action == "Preview and confirm the install again."


def install(service, plan, key):
    receipt = service.install_confirmed(plan.plan_digest, plan.plan_digest, key)
    return service.wait(receipt.job_id)


def inventory_digest(files):
    return canonical_digest([
        {"path": f.path, "size": f.size, "sha256": f.sha256}
        for f in sorted(files, key=lambda f: f.path)
    ])


def expected_pin(model, artifact, license_id):
    profile_id, repo_id, engine, task, device = model
    hf = task == "embedding"
    asset = inventory_digest(artifact.files)
    return {
        "profile_id": profile_id, "artifact_id": artifact.artifact_id, "repo_id": repo_id,
        "revision": artifact.repo.commit, "license": license_id, "asset_sha256": asset,
        "engine": engine, "task": task, "entry_file": "" if hf else GGUF,
        "quantization": "" if hf else "Q4_K_M",
        "tokenizer": inventory_digest(f for f in artifact.files if f.role == "tokenizer") if hf else asset,
        "pooling": {"e5-small": "mean", "e5-large": "mean"}.get(profile_id, "none"),
        "prefix": '{"passage":"passage: ","query":"query: "}' if hf else "",
        "normalize": "true" if hf else "none",
        "dimensions": {"e5-small": "384", "e5-large": "1024"}.get(profile_id, "none"),
        "device": device, "runtime": wiring.runtime_label(hf),
    }


@pytest.mark.parametrize("model", MODELS, ids=[model[0] for model in MODELS])
def test_qw2_web_plan_install(wired, model):
    service, root, catalog, transport, _ = wired
    profile_id, repo_id, engine, task, _ = model
    info = service.inspect(repo_id)
    [variant] = [item for item in info.variants if item.recommended]
    assert variant.compatibility.engine == engine
    plan = service.plan(repo_id, PlanSelection(variant=variant.variant_id))
    assert plan.repo == info.repo and plan.repo.commit == catalog.revisions[repo_id]
    expected_paths = hf_files(repo_id).keys() if task == "embedding" else {GGUF}
    assert {item.path for item in plan.files} == expected_paths
    inspected_paths = {item.path for item in variant.files}
    # D1's existing GGUF inspection may show repository documentation.
    assert (inspected_paths if task == "embedding" else inspected_paths - {"README.md"}) == expected_paths
    if repo_id == E5_LARGE:
        assert transport.index_reads and set(transport.index_reads) == {(plan.repo, INDEX)}
    if repo_id == E5:
        with pytest.raises(LabError):
            service.plan(repo_id, PlanSelection(files=(*sorted(expected_paths), "pytorch_model.bin")))
    with pytest.raises(LabError, match="STALE_CONSENT"):
        service.install_confirmed(plan.plan_digest, "0" * 64, profile_id)
    assert transport.transfers == []
    done = install(service, plan, profile_id)
    assert done.state == JobState.SUCCEEDED, done.error
    assert install(service, plan, profile_id) == done
    [artifact] = service.registry.list()
    assert artifact.artifact_id == done.result_ref == plan.plan_digest
    assert artifact.repo == plan.repo and artifact.pinned
    assert len(transport.transfers) == len(expected_paths)
    for item in artifact.files:
        data = (Path(artifact.local_dir) / item.path).read_bytes()
        assert data == catalog.content(plan.repo)[item.path]
        assert (item.size, item.sha256) == (len(data), sha256(data).hexdigest())
        if item.path == "added_tokens.json":
            assert item.digest_source == "local"
    expected = expected_pin(model, artifact, catalog.card(plan.repo)["license"])
    path = root / "qw2" / "pins" / f"{profile_id}.json"
    assert json.loads(path.read_bytes()) == expected
    assert path.read_bytes() == json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
    service.wait_idle()
    service.store.close()
    reopened = wiring.build_service(root)
    try:
        assert reopened.registry.get(artifact.artifact_id) == artifact
        assert reopened.install_confirmed(plan.plan_digest, plan.plan_digest, profile_id) == done
        pins = wiring.read_arm_pins(root, profile_id)
        assert pins == expected
        pins["license"] = "mutated caller copy"
        assert wiring.read_arm_pins(root, profile_id) == expected
        if task == "embedding":
            try:
                profile = reopened.default_profile(artifact.artifact_id)
            except LabError as exc:
                assert exc.info.code == "UNSUPPORTED"
            else:
                assert profile.task == "embedding"
        path.write_text(json.dumps({**expected, "revision": "f" * 40}), encoding="utf-8")
        with pytest.raises(LabError, match="INTEGRITY_FAILED"):
            wiring.read_arm_pins(root, profile_id)
        incomplete = {key: value for key, value in expected.items() if key != "license"}
        path.write_text(json.dumps(incomplete), encoding="utf-8")
        with pytest.raises(LabError, match="UNPINNED"):
            wiring.read_arm_pins(root, profile_id)
    finally:
        reopened.store.close()


@pytest.mark.parametrize("case", ["cached", "cancel", "metadata", "replace"])
def test_qw2_pin_publication(wired, monkeypatch, case):
    service, root, catalog, transport, _ = wired
    plan = service.plan(QW1)
    pin = root / "qw2" / "pins" / "llm-extract.json"
    prior = None
    if case == "cached":
        # Seed the registry through the B1 installer, as with a pre-QW2 installation.
        cached = service.installer.run(
            plan, lambda *args: None, NeverCancelled(), job_id=plan.plan_digest, registry=service.installer.registry)
        assert not cached.pinned and not pin.exists()
        transport.transfers.clear()
    elif case == "cancel":
        def stop_transfer():
            [running] = [job for job in service.store.list() if job.state == JobState.RUNNING]
            service.cancel(running.job_id)

        transport.on_transfer = stop_transfer
    elif case == "replace":
        assert install(service, plan, "old-revision").state == JobState.SUCCEEDED
        prior = pin.read_bytes()
        catalog.revisions[QW1] = "f" * 40
        plan = service.plan(QW1)

    original_replace = os.replace

    def fail_replace(src, dst, *args, **kwargs):
        if Path(dst).name == pin.name:
            raise OSError("injected companion replacement failure")
        return original_replace(src, dst, *args, **kwargs)

    def fail_pin(self, artifact_id, pinned):
        raise OSError("injected registry pin failure")

    with monkeypatch.context() as fault:
        if case == "metadata":
            fault.setattr(SQLiteArtifactRegistry, "set_pinned", fail_pin)
        if case == "replace":
            fault.setattr(os, "replace", fail_replace)
        first = install(service, plan, f"{case}-first")
        service.wait_idle()
    transport.on_transfer = None
    if case == "cached":
        assert first.state == JobState.SUCCEEDED
        assert first.result_ref == cached.artifact_id and not transport.transfers
    else:
        assert first.state == (JobState.CANCELLED if case == "cancel" else JobState.FAILED)
        assert first.result_ref is None
        assert "SUCCEEDED" not in [event["state"] for event in service.store.events(first.job_id, 0)]
        assert all(Path(artifact.local_dir).is_dir() for artifact in service.registry.list())
        if prior is None:
            assert not pin.exists()
        else:
            assert pin.read_bytes() == prior
        if case in {"metadata", "replace"}:
            assert Path(service.registry.get(plan.plan_digest).local_dir).is_dir()
        transfer_count = len(transport.transfers)
        repaired = install(service, plan, f"{case}-retry")
        assert repaired.state == JobState.SUCCEEDED, repaired.error
        if case in {"metadata", "replace"}:
            assert len(transport.transfers) == transfer_count
    assert len(service.registry.list()) == (2 if prior else 1)
    artifact = service.registry.get(plan.plan_digest)
    assert artifact.pinned and Path(artifact.local_dir).is_dir()
    assert wiring.read_arm_pins(root, "llm-extract")["artifact_id"] == artifact.artifact_id


@pytest.mark.parametrize("model", MODELS, ids=[model[0] for model in MODELS])
def test_qw2_arm_engine(wired, monkeypatch, model):
    service, root, catalog, transport, binary = wired
    profile_id, repo_id, engine_id, task, device = model
    repo = catalog.resolve(RepoRef(kind="model", repo_id=repo_id, revision="main"))
    paths = hf_files(repo_id).keys() if task == "embedding" else {GGUF}
    role_files = tuple(
        item.model_copy(update={"role": "tokenizer"})
        if "token" in item.path or item.path.endswith(".model") else item
        for item in catalog.list_files(repo) if item.path in paths
    )
    plan = DownloadPlan(repo=repo, engine=engine_id, files=role_files, license=catalog.card(repo)["license"],
                        gated=False, adapter_version="fixture")
    fixture = service.installer.run(
        plan, lambda *args: None, NeverCancelled(), job_id=plan.plan_digest, registry=service.installer.registry)
    artifact = service.registry.set_pinned(fixture.artifact_id, True)
    profile = ModelProfile(profile_id=profile_id, artifact_id=artifact.artifact_id, task=task, engine=engine_id,
                           entry_file=GGUF if task == "chat" else None,
                           quantization="Q4_K_M" if task == "chat" else None)
    counts = len(transport.transfers), len(transport.index_reads)
    engine = wiring.resolve_arm_engine(profile, artifact, data_root=root, device=device)
    assert engine.engine_id == engine_id
    if task == "embedding":
        assert isinstance(engine, TransformersEngine) and not engine._models
    else:
        assert isinstance(engine, LlamaCppEngine) and not engine._servers
        assert (engine.version(), engine._binary, engine._variant) == ("b13171", binary, "cuda13")
        assert [gpu.index for gpu in engine._host().gpus if gpu.backend == "cuda"] == [0]
    wrong_repo = artifact.repo.model_copy(update={"repo_id": "fixture/wrong"})
    for invalid in (artifact.model_copy(update={"repo": wrong_repo}),
                    artifact.model_copy(update={"pinned": False})):
        with pytest.raises(LabError):
            wiring.resolve_arm_engine(profile, invalid, data_root=root, device=device)
    with pytest.raises(LabError):
        wiring.resolve_arm_engine(profile, artifact, data_root=root,
                                  device="cpu" if task == "chat" else "cuda:0")
    if task == "chat":
        monkeypatch.setattr(type(read_bundles()["cuda13"]), "installed", lambda self, root: None)
        with pytest.raises(LabError, match="ENGINE_MISSING"):
            wiring.resolve_arm_engine(profile, artifact, data_root=root, device=device)
    assert (len(transport.transfers), len(transport.index_reads)) == counts
