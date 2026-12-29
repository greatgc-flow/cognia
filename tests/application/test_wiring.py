import hashlib
import io
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from cognia.application.compare_live import CompareLive
from cognia.application.models import PlanSelection
from cognia.application.qw2_compare import OfflineComparison
from cognia.contracts.lab import (
    ChatMessage, GenerateEvent, GpuInfo, HostCapabilities, JobState, LabError, LoadedModel, PinnedRepo, PlannedFile,
    StaleFenceError,
)
from cognia.contracts.ports import NotFound
from cognia.lab.engines.llamacpp_dist import RuntimeRelease
from cognia.runtime.jobs import SQLiteJobStore


def archive(**members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zipped:
        for name, content in members.items():
            zipped.writestr(name, content)
    return data.getvalue()


@pytest.mark.usefixtures("runtime_install_scratch")
def test_qw1_runtime_bundle_verifies_local_archives_and_survives_restart(tmp_path):
    from cognia.lab.engines.runtime_bundle import RuntimeBundle, RuntimeSource

    root = tmp_path / "data"
    root.mkdir()
    source_dir = tmp_path / "zips"
    source_dir.mkdir()
    base = "https://github.com/ggml-org/llama.cpp/releases/download/b1/"
    main = archive(**{"llama-server.exe": b"server"})
    dll = archive(**{"cudart64_13.dll": b"cuda"})
    main_name, dll_name = "llama-main.zip", "cudart-llama-test.zip"
    (source_dir / main_name).write_bytes(main)
    (source_dir / dll_name).write_bytes(b"corrupt")
    release = RuntimeRelease("b1", main_name, base + main_name, len(main), hashlib.sha256(main).hexdigest(), "cuda13")
    bundle = RuntimeBundle(release, dll_name, len(dll), hashlib.sha256(dll).hexdigest())
    source = RuntimeSource(bundle, source_dir)
    host = capabilities()

    with pytest.raises(LabError, match="INTEGRITY_FAILED"):
        bundle.install(root, source, host)
    assert bundle.installed(root) is None

    (source_dir / dll_name).write_bytes(dll)
    executable = bundle.install(root, source, host)
    assert executable.read_bytes() == b"server"
    assert executable.with_name("cudart64_13.dll").read_bytes() == b"cuda"
    assert bundle.installed(root) == executable


def capabilities(**updates):
    host = HostCapabilities(os="Windows 11", python="3.12", cpu_logical=8,
                            ram_total_bytes=16 << 30, ram_free_bytes=12 << 30,
                            disk_free_bytes=16 << 30)
    return host.model_copy(update=updates)


@pytest.fixture
def startup_root(publication_root, monkeypatch):
    from cognia.application import wiring
    from cognia.storage import namespace

    registry = publication_root / "registry"
    root = publication_root / "service"
    for path in (registry, root):
        path.mkdir(mode=0o700)
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(wiring.SystemHostProbe, "probe", lambda self: capabilities())
    monkeypatch.setattr(wiring, "HfHubCatalog", object)
    monkeypatch.setattr(wiring, "HttpsFetcher", object)
    return root


def test_imp13_ui20_restart_fences_both_downloads_once_and_releases_disk(startup_root):
    from cognia.application import wiring

    digest = "a" * 64
    with closing(SQLiteJobStore(startup_root / "jobs.sqlite3")) as store:
        def running(key):
            job = store.submit_download(key, {"plan_digest": digest}, disk_bytes=5, disk_budget=10)
            return store.claim(job.job_id)

        first = running("running")
        second = store.request_cancel(running("stopping").job_id)
        assert second.state == JobState.CANCEL_REQUESTED
        with pytest.raises(LabError) as blocked:
            store.submit_download("next", {}, disk_bytes=1, disk_budget=10)
        assert blocked.value.info.code == "INSUFFICIENT_DISK"
        # Simulate process loss without a worker completion or cancellation acknowledgement.

    service = wiring.build_service(startup_root)
    with closing(service.store) as store:
        for old in (first, second):
            receipt = service.install_confirmed(digest, digest, old.idempotency_key)
            assert receipt.state == JobState.INTERRUPTED
            assert receipt.job_id == old.job_id and receipt.fence > old.fence
            assert receipt.seq == old.seq + 1
            assert receipt.error and receipt.error.retryable
            assert [e["state"] for e in store.events(old.job_id, old.seq)] == ["INTERRUPTED"]
            with pytest.raises(StaleFenceError):
                store.transition(old.job_id, old.fence, JobState.SUCCEEDED, result_ref="late")
            assert service.job(old.job_id) == receipt
        queued = store.submit_download("next", {}, disk_bytes=10, disk_budget=10)
        assert queued.state == JobState.QUEUED
        snapshot = [(job, store.events(job.job_id)) for job in store.list()]

    restarted = wiring.build_service(startup_root)
    with closing(restarted.store) as store:
        assert [(job, store.events(job.job_id)) for job in store.list()] == snapshot


def test_imp13_second_client_cannot_interrupt_namespace_owner(startup_root, monkeypatch):
    from cognia.application import wiring
    from cognia.storage import namespace

    claims = []
    claim = namespace._claim

    def observe_claim(stack, name, path, *rest):
        claim(stack, name, path, *rest)
        claims.append(path.parent)

    monkeypatch.setattr(namespace, "_claim", observe_claim)
    reconcile = SQLiteJobStore.reconcile_startup
    recoveries = []

    def observe_recovery(store):
        assert claims == [startup_root.resolve() / "lab"]
        recoveries.append(store)
        return reconcile(store)

    monkeypatch.setattr(SQLiteJobStore, "reconcile_startup", observe_recovery)
    owner = wiring.build_service(startup_root)
    with closing(owner.store) as store:
        job = store.submit_download("active", {}, disk_bytes=1, disk_budget=1)
        active = store.claim(job.job_id)
        try:
            client = wiring.build_service(startup_root)
        except NotFound:
            pass  # IMP-7 may refuse a competing startup.
        else:
            with closing(client.store):
                assert client.job(job.job_id) == active
        assert owner.job(job.job_id) == active
        done = store.transition(job.job_id, active.fence, JobState.SUCCEEDED, result_ref="installed")
        assert done.state == JobState.SUCCEEDED
        assert claims == [startup_root.resolve() / "lab"]
        assert recoveries == [store]


def test_qw1_install_pinned_gguf_through_real_store(startup_root, monkeypatch):
    from cognia.application import wiring

    gguf = b"GGUF fixture"
    name = "Qwen3-1.7B-Q4_K_M.gguf"
    commit = "a" * 40

    class Catalog:
        def resolve(self, ref):
            assert ref.revision in {"main", commit}
            return PinnedRepo(kind="model", repo_id=ref.repo_id, commit=commit)

        def list_files(self, repo):
            assert repo.commit == commit
            return [
                PlannedFile(path=name, size=len(gguf), sha256=hashlib.sha256(gguf).hexdigest(),
                            digest_source="upstream"),
                PlannedFile(path="README.md", size=4, digest_source="none"),
            ]

        def card(self, repo):
            return {"license": "apache-2.0"}

    class Fetcher:
        def fetch(self, repo, path, dest, expected, cancel):
            assert repo.commit == commit and path == name
            assert not cancel.cancelled()
            Path(dest).write_bytes(gguf)

    class Host:
        def __init__(self, root):
            pass

        def probe(self):
            return capabilities()

    monkeypatch.setattr(wiring, "HfHubCatalog", Catalog)
    monkeypatch.setattr(wiring, "HttpsFetcher", Fetcher)
    monkeypatch.setattr(wiring, "SystemHostProbe", Host)
    service = wiring.build_service(startup_root)
    engine = service.engines.get("llama.cpp")
    assert engine is not None
    monkeypatch.setattr(engine, "version", lambda: "b13171")
    monkeypatch.setattr(engine, "load", lambda profile, artifact: LoadedModel(
        handle="fixture", profile_id=profile.profile_id, engine="llama.cpp", device="cpu"))
    monkeypatch.setattr(engine, "generate", lambda model, messages, params, cancel: iter([
        GenerateEvent(seq=0, type="delta", text="Fixture reply"),
        GenerateEvent(seq=1, type="done"),
    ]))
    monkeypatch.setattr(engine, "unload", lambda model: None)
    try:
        plan = service.plan("https://huggingface.co/unsloth/Qwen3-1.7B-GGUF",
                            PlanSelection(files=(name,)))
        assert plan.repo.commit == commit and [file.path for file in plan.files] == [name]
        assert plan.license == "apache-2.0"
        receipt = service.install(plan, plan.plan_digest, "qw1-fake")
        result = service.wait(receipt.job_id)
        assert result.state == JobState.SUCCEEDED, result.error
        assert service.install(plan, plan.plan_digest, "qw1-fake") == result
        [entry] = service.list_models()
        assert entry.artifact.artifact_id == result.result_ref
        assert (Path(entry.artifact.local_dir) / name).read_bytes() == gguf
        assert service.plan("unsloth/Qwen3-1.7B-GGUF").cached_bytes == len(gguf)
        profile = service.load_default(entry.artifact.artifact_id)
        chat = service.start_chat(profile.profile_id, [ChatMessage(role="user", content="Hello")], None)
        events = list(service.chat_events(chat.job_id, timeout=5))
        assert "".join(e.text for e in events if e.type == "delta") == "Fixture reply"
        assert [e.type for e in events][-1] == "done" and {e.type for e in events} == {"delta", "done"}
        assert service.wait(chat.job_id).state == JobState.SUCCEEDED
        assert not service.store.resources(chat.job_id).gpu_exclusive
    finally:
        service.wait_idle()
        service.unload()
        service.store.close()


def test_qw1_serve_entry_point_uses_real_factory(monkeypatch, tmp_path):
    from cognia.cli import main

    service = object()
    calls = []
    builds = []

    def build(root, **kwargs):
        builds.append((root, kwargs))
        return service

    monkeypatch.setattr(main, "build_service", build)
    monkeypatch.setattr(main, "serve", lambda svc, **kwargs: calls.append((svc, kwargs)))
    assert main.main(["--data-root", str(tmp_path), "serve", "--no-browser"]) == 0
    [(served_service, options)] = calls
    assert served_service is service
    compare = options.pop("compare")
    assert options == {"port": 8765, "open_browser": False}
    assert isinstance(compare, CompareLive)
    assert isinstance(compare.runner, OfflineComparison)
    assert main.main(["--data-root", str(tmp_path), "serve", "--no-browser", "--install-runtime",
                      "--runtime-archives", str(tmp_path)]) == 0
    assert builds == [(tmp_path, {}), (tmp_path, {"install_llama": True, "runtime_archives": tmp_path})]


@pytest.mark.parametrize("selector", ["flag", "env"])
def test_serve_port_in_use_through_cli(startup_root, monkeypatch, capfd, selector):
    """W05: both data-root selectors preserve the original bind error and knowledge files."""
    from cognia.cli import main as cli
    from tests.web.test_server_browser import assert_port_advice, listening_port

    build, built = cli.build_service, []
    roots = []

    def build_service(root, **kwargs):
        roots.append(root)
        service = build(root, **kwargs)
        built.append(service)
        return service

    monkeypatch.setattr(cli, "build_service", build_service)

    config = startup_root.parent / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.delenv("COGNIA_HOME", raising=False)
    args = ["--data-root", str(startup_root)] if selector == "flag" else []
    if selector == "env":
        monkeypatch.setenv("COGNIA_HOME", str(startup_root))
    guarded = [config, *(startup_root / name for name in (
        "capture.sqlite", "publication.sqlite", "projections", "evidence-receipts",
    ))]
    assert all(not path.exists() for path in guarded)

    try:
        with listening_port() as port, pytest.raises(SystemExit) as stop:
            cli.main([*args, "serve", "--port", str(port), "--no-browser"])
    finally:  # in a real run the exiting process releases the lock
        for service in built:
            service.store.close()

    assert stop.value.code == 3
    assert roots == [startup_root]
    stderr = capfd.readouterr().err
    assert f"error while attempting to bind on address ('127.0.0.1', {port})" in stderr
    assert all(not path.exists() for path in guarded)
    assert_port_advice(stderr, port)


def test_qw1_manifest_selects_only_supported_gpu_runtime():
    from cognia.lab.engines.runtime_bundle import read_bundles, select_bundle

    bundles = read_bundles()
    assert set(bundles) == {"cpu", "cuda13", "vulkan"}
    assert bundles["cuda13"].dll_size == 426314199
    gpu = GpuInfo(index=0, name="fixture", backend="cuda", vram_total_bytes=12 << 30, vram_free_bytes=11 << 30)
    assert select_bundle(capabilities(gpus=(gpu,), engines={"cuda": "13.5"}), bundles).release.variant == "cuda13"
    assert select_bundle(capabilities(gpus=(gpu,), engines={"cuda": "12.8"}), bundles).release.variant == "cpu"
    # CUDA minor-version compatibility: the 13.5 build runs on any 13.x driver (verified on 610.88 / UMD 13.3).
    assert select_bundle(capabilities(gpus=(gpu,), engines={"cuda": "13.3"}), bundles).release.variant == "cuda13"
    assert select_bundle(capabilities(gpus=(gpu,), engines={"cuda": "13.10"}), bundles).release.variant == "cuda13"


def test_installer_install_fails_closed():
    from cognia.application import wiring
    from cognia.contracts.lab import LabError

    installer = wiring._Installer(object(), object())
    with pytest.raises(LabError) as failed:
        installer.install(None, None, None)
    assert failed.value.info.code == "INTERNAL"


@pytest.mark.parametrize("header,expected", [
    ("| NVIDIA-SMI 580.10    Driver Version: 580.10    CUDA Version: 13.0     |", "13.0"),
    ("| NVIDIA-SMI 610.88    KMD Version: 610.88    CUDA UMD Version: 13.3     |", "13.3"),
    ("| NVIDIA-SMI 610.88    no cuda here |", None),
    ("CUDA  UMD   Version :13.10", "13.10"),
    ("CUDA Version:12.4", "12.4"),
    ("CUDA Version: n/a", None),
])
def test_qw1_cuda_version_parses_old_and_umd_nvidia_smi_headers(header, expected):
    from cognia.application.wiring import _parse_cuda_version

    assert _parse_cuda_version(header) == expected


@pytest.mark.parametrize("command", [("doctor",), ("doctor", "--json"), ("web", "--no-browser")],
                         ids=["doctor", "doctor-json", "web"])
def test_newer_lab_ledger_reports_startup_refusal(startup_root, monkeypatch, capsys, command):
    """Every Lab-backed start names the newer ledger before JSON output or a port bind."""
    from cognia.application import wiring
    from cognia.cli import main as cli
    from tests.application.test_facade import NEWER_LAB
    from tests.storage.test_migrations import crash_after_newer_step, ledger_files

    monkeypatch.delenv("COGNIA_SERVICE_CONFIG", raising=False)
    wiring.build_service(startup_root).store.close()
    path = startup_root / "lab" / "publication.sqlite"
    crash_after_newer_step(path, shm=False)
    registry = startup_root.parent / "registry"
    before = ledger_files(path), {p.name: p.read_bytes() for p in registry.glob("*.binding")}
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(args), raising=False)

    code = cli.main(["--data-root", str(startup_root), *command])

    output = capsys.readouterr()
    assert (code, output.out, output.err) == (1, "", f"error STORAGE_UNAVAILABLE: {NEWER_LAB}\n")
    assert served == []
    assert (ledger_files(path), {p.name: p.read_bytes() for p in registry.glob("*.binding")}) == before


def test_newer_kb_ledger_alone_permits_lab_startup(startup_root):
    from cognia.application import wiring
    from cognia.storage.migrations import MIGRATIONS, migrate
    from tests.storage.test_migrations import add_newer_step, committed

    path = startup_root / "publication.sqlite"
    with closing(sqlite3.connect(path)) as db:
        migrate(db, MIGRATIONS)
    add_newer_step(path)
    before = committed(path)
    wiring.build_service(startup_root).store.close()
    assert committed(path) == before
