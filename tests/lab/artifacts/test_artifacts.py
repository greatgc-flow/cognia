import hashlib
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cognia.contracts.lab import HostCapabilities, LabError, PlannedFile

def _gguf_variant(*files):
    from cognia.contracts.lab import Compatibility
    from cognia.lab.artifacts.planner import Variant

    planned = tuple(PlannedFile(path=name, size=size, digest_source="none") for name, size in files)
    return Variant("gguf:m", planned, Compatibility(status="SUPPORTED", engine="llama.cpp"))


def _fit_host(vram, ram):
    from cognia.contracts.lab import GpuInfo

    gpu = GpuInfo(index=0, name="fixture", backend="cuda", vram_total_bytes=vram, vram_free_bytes=vram)
    return HostCapabilities(os="Windows", python="3.12", cpu_logical=8, ram_total_bytes=64 << 30,
                            ram_free_bytes=ram, disk_free_bytes=1 << 40, gpus=(gpu,))


def test_fits_uses_shared_need():
    from cognia.lab.artifacts.planner import _fits

    variant = _gguf_variant(("Qwen3-8B-Q4_K_M.gguf", 5_030_000_000))
    assert _fits(variant, _fit_host(7 << 30, 6 << 30))
    assert not _fits(variant, _fit_host(5 << 30, 5 << 30))


def test_planner_and_engine_agree(tmp_path):
    from cognia.contracts.lab import ModelProfile
    from cognia.lab.engines._common import gguf_need
    from cognia.lab.engines.llamacpp import LlamaCppEngine

    files = (("Qwen3-8B-Q4_K_M.gguf", 5_030_000_000), ("mmproj-F16.gguf", 1_395_864_371))
    planned = [PlannedFile(path=name, size=size, digest_source="none") for name, size in files]
    host = _fit_host(24 << 30, 32 << 30)
    binary = tmp_path / "llama-server.exe"
    binary.touch()
    profile = ModelProfile(profile_id="p", artifact_id="a", engine="llama.cpp", entry_file=files[0][0])
    from cognia.lab.artifacts.planner import _fits

    variant_files = _gguf_variant(*files)
    for variant, gpu in (("cpu", False), ("cuda13", True)):
        engine = LlamaCppEngine(tmp_path, binary, "b1", variant=variant, host=lambda: host)
        request = engine.estimate(planned, profile, host)
        assert (request.ram_bytes, request.vram_bytes) == gguf_need(5_030_000_000, 1_395_864_371, 4096, None, gpu)
        ram, vram = request.ram_bytes, request.vram_bytes
        if gpu:
            assert _fits(variant_files, _fit_host(vram, ram))
            assert not _fits(variant_files, _fit_host(vram - 1, ram))
            assert not _fits(variant_files, _fit_host(vram, ram - 1))
        else:
            assert _fits(variant_files, _fit_host(0, ram))
            assert not _fits(variant_files, _fit_host(0, ram - 1))


DATA = b"weights"
SHA = hashlib.sha256(DATA).hexdigest()
COMMIT = "a" * 40


class FakeApi:
    def repo_info(self, repo_id, *, repo_type, revision):
        return SimpleNamespace(
            sha=COMMIT, card_data={"license": "mit"}, gated=False,
            pipeline_tag="text-generation", tags=["gguf"], library_name="gguf",
        )

    def list_repo_tree(self, repo_id, *, repo_type, revision, recursive):
        assert revision == COMMIT and recursive
        return [
            SimpleNamespace(path="model-Q4_K_M.gguf", size=len(DATA), lfs={"sha256": SHA}),
            SimpleNamespace(path="unsafe.bin", size=1, lfs=None),
        ]


class FakeFetcher:
    supports_range = True

    def __init__(self, data=DATA):
        self.data = data
        self.offsets = []

    def fetch(self, repo, path, dest, expected, cancel):
        assert repo.commit == COMMIT
        part = Path(dest)
        offset = part.stat().st_size if part.exists() else 0
        self.offsets.append(offset)
        with part.open("ab") as output:
            output.write(self.data[offset:])


@pytest.fixture
def data_parent():
    # Windows mode 0700 denies access to the sandbox identity.
    path = Path(tempfile.gettempdir()) / f"cognia-artifacts-{uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)


@pytest.fixture
def setup(data_parent):
    from cognia.lab.artifacts.hub import HfHubCatalog
    from cognia.lab.artifacts.planner import build_plan
    from cognia.lab.artifacts.refs import parse_repo_ref
    from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
    from cognia.lab.artifacts.store import BlobStore

    store = BlobStore(data_parent / "data")
    registry = SQLiteArtifactRegistry(store)
    catalog = HfHubCatalog(FakeApi())
    ref = parse_repo_ref("owner/model")
    host = HostCapabilities(
        os="test", python="3.12", cpu_logical=1, ram_total_bytes=8 << 30,
        ram_free_bytes=4 << 30, disk_free_bytes=100,
    )
    plan = build_plan(catalog, ref, store, host, reserve_bytes=5).plan
    assert plan is not None
    return store, registry, catalog, ref, host, plan


@pytest.mark.parametrize("url", [
    "http://huggingface.co/a/b", "https://huggingface.co.evil/a/b",
    "https://evil" + "@huggingface.co/a/b", "https://huggingface.co:443/a/b",
    "https://huggingface.co/a/b?", "https://huggingface.co/a/b#",
    "https://huggingface.co/a/b/blob/main/%252e%252e/file",
    "https://huggingface.co/a/b/blob/main/../file",
    "https://huggingface.co/a/b\n", "https://huggingface.co/a/b/blob/main/NUL.txt",
])
def test_ui02_rejects_malicious_url(url):
    from cognia.lab.artifacts.refs import parse_repo_ref

    with pytest.raises(LabError, match="INVALID_REF"):
        parse_repo_ref(url)


def test_ui02_url_and_id_resolve_equivalently(setup):
    from cognia.lab.artifacts.refs import parse_repo_ref

    _, _, catalog, ref, _, _ = setup
    assert catalog.resolve(parse_repo_ref("https://hf.co/owner/model/tree/main")) == catalog.resolve(ref)
    assert parse_repo_ref("https://huggingface.co/datasets/owner/data/blob/v1/dir/a%20b").kind == "dataset"
    assert parse_repo_ref("https://hf.co/owner/model/tree/refs%2Fpr%2F1").revision == "refs/pr/1"
    assert parse_repo_ref("https://hf.co/model/tree/tree").revision == "tree"


def test_ui03_preview_and_cancel_without_download(setup):
    from cognia.lab.artifacts.install import install
    from cognia.lab.artifacts.planner import build_plan

    store, registry, catalog, ref, host, plan = setup
    preview = build_plan(catalog, ref, store, host, reserve_bytes=5)
    assert preview.plan == plan and preview.required_bytes == 13
    assert [(f.path, f.digest_source) for f in plan.files] == [("model-Q4_K_M.gguf", "upstream")]
    assert preview.recommended is not None and plan.cached_bytes == 0
    assert catalog.card(plan.repo)["library"] == "gguf"
    fetcher = FakeFetcher()
    with pytest.raises(LabError, match="CANCELLED"):
        install(plan, plan.plan_digest, store, registry, fetcher, SimpleNamespace(cancelled=lambda: True), job_id="cancel")
    assert fetcher.offsets == [] and registry.list() == []


def test_ui04_resume_verify_and_reuse_cache(setup):
    from cognia.lab.artifacts.install import install
    from cognia.lab.artifacts.planner import build_plan

    store, registry, catalog, ref, host, plan = setup
    part = store.part_path("resume", plan.plan_digest, plan.files[0].path)
    part.write_bytes(DATA[:2])
    fetcher = FakeFetcher()
    events = []
    cancel = SimpleNamespace(cancelled=lambda: False)
    artifact = install(plan, plan.plan_digest, store, registry, fetcher, cancel, job_id="resume",
                       progress=lambda *event: events.append(event))
    assert fetcher.offsets == [2] and artifact.verified == "upstream"
    assert (Path(artifact.local_dir) / plan.files[0].path).read_bytes() == DATA
    assert events[-1][1:] == (len(DATA), len(DATA))
    cached = build_plan(catalog, ref, store, host, reserve_bytes=5).plan
    assert cached.cached_bytes == len(DATA) and cached.plan_digest == plan.plan_digest
    assert install(cached, cached.plan_digest, store, registry, fetcher, cancel, job_id="reuse") == artifact
    assert fetcher.offsets == [2]


@pytest.mark.parametrize("bad_bytes", [b"", b"corrupt"])
def test_ui04_never_registers_partial_or_mismatched_bytes(setup, bad_bytes):
    from cognia.lab.artifacts.install import install

    store, registry, _, _, _, plan = setup
    with pytest.raises(LabError, match="INTEGRITY_FAILED"):
        install(plan, plan.plan_digest, store, registry, FakeFetcher(bad_bytes),
                SimpleNamespace(cancelled=lambda: False), job_id="bad")
    assert registry.list() == [] and not store.blob_path(SHA).exists()


def test_ui04_records_local_digest_and_cancels_before_publication(setup):
    from cognia.lab.artifacts.install import install

    store, registry, _, _, _, plan = setup
    file = PlannedFile(path="config.json", size=len(DATA), digest_source="none")
    plan = plan.model_copy(update={"files": (file,)})
    fetcher = FakeFetcher()
    cancel = SimpleNamespace(cancelled=lambda: bool(fetcher.offsets))
    with pytest.raises(LabError, match="CANCELLED"):
        install(plan, plan.plan_digest, store, registry, fetcher, cancel, job_id="local")
    assert registry.list() == []
    artifact = install(plan, plan.plan_digest, store, registry, fetcher,
                       SimpleNamespace(cancelled=lambda: False), job_id="local")
    assert artifact.verified == "local"
    assert (artifact.files[0].sha256, artifact.files[0].digest_source) == (SHA, "local")


def test_ui12_protects_pinned_active_shared_and_outside_paths(setup, data_parent):
    from cognia.lab.artifacts.install import install

    store, registry, _, _, _, plan = setup
    fetcher = FakeFetcher()
    cancel = SimpleNamespace(cancelled=lambda: False)
    first = install(plan, plan.plan_digest, store, registry, fetcher, cancel, job_id="one")
    second_plan = plan.model_copy(update={"adapter_version": "two"})
    second = install(second_plan, second_plan.plan_digest, store, registry, fetcher, cancel, job_id="two")
    assert fetcher.offsets == [0]
    assert registry.set_pinned(first.artifact_id, True).pinned
    with pytest.raises(LabError, match="PINNED"):
        registry.remove(first.artifact_id)
    registry.set_pinned(first.artifact_id, False)
    with pytest.raises(LabError, match="IN_USE"):
        registry.remove(first.artifact_id, in_use=frozenset({first.artifact_id}))
    outside = data_parent / "outside"
    outside.mkdir()
    with pytest.raises(LabError, match="UNSAFE_PATH"):
        registry.register(first.model_copy(update={"local_dir": str(outside)}))
    registry.remove(first.artifact_id)
    assert store.blob_path(SHA).exists()
    registry.remove(second.artifact_id)
    assert not store.blob_path(SHA).exists() and outside.is_dir()


def test_ui17_rejects_modified_plan_before_fetching(setup):
    from cognia.lab.artifacts.install import install

    store, registry, _, _, _, plan = setup
    changed = plan.model_copy(update={"repo": plan.repo.model_copy(update={"commit": "b" * 40})})
    fetcher = FakeFetcher()
    with pytest.raises(LabError, match="STALE_CONSENT"):
        install(changed, plan.plan_digest, store, registry, fetcher,
                SimpleNamespace(cancelled=lambda: False), job_id="stale")
    assert fetcher.offsets == [] and registry.list() == []


def test_ui18_missing_gguf_shard_blocks_plan(setup):
    from cognia.lab.artifacts.planner import build_plan, discover_variants

    store, _, catalog, ref, host, _ = setup
    file = PlannedFile(path="nested/x-Q4_K_M-00001-of-00002.gguf", size=1, digest_source="none")
    catalog.list_files = lambda _: [file]
    variant, = discover_variants([file])
    assert variant.quantization == "Q4_K_M"
    assert variant.compatibility.status == "UNSUPPORTED"
    assert variant.compatibility.reasons == ("MISSING_ARTIFACT",)
    preview = build_plan(catalog, ref, store, host, selection=variant.key, reserve_bytes=0)
    assert preview.plan is None and preview.compatibility == variant.compatibility


def test_ui18_safetensors_includes_exact_index_shards_and_dependencies():
    from cognia.lab.artifacts.planner import discover_variants

    names = ("config.json", "tokenizer.json", "model.safetensors.index.json",
             "a.safetensors", "b.safetensors", "unused.safetensors")
    files = [PlannedFile(path=f"nested/{name}", size=1, digest_source="none") for name in names]
    indexes = {"nested/model.safetensors.index.json": {"weight_map": {"a": "a.safetensors", "b": "b.safetensors"}}}
    variant, = discover_variants(files, indexes=indexes)
    assert variant.compatibility.status == "SUPPORTED"
    assert {file.path for file in variant.files} == {f"nested/{name}" for name in names[:-1]}
    missing, = discover_variants([file for file in files if not file.path.endswith("/b.safetensors")], indexes=indexes)
    assert missing.compatibility.reasons == ("MISSING_ARTIFACT",)


def test_ui19_disk_admission_rounds_up_and_reserves(setup):
    from cognia.lab.artifacts.planner import build_plan

    store, _, catalog, ref, host, _ = setup
    with pytest.raises(LabError, match="INSUFFICIENT_DISK"):
        build_plan(catalog, ref, store, host.model_copy(update={"disk_free_bytes": 12}), reserve_bytes=5)


def test_ui02_catalog_rejects_direct_contract_values_before_egress():
    from cognia.contracts.lab import RepoRef
    from cognia.lab.artifacts.hub import HfHubCatalog

    api = FakeApi()
    calls = []
    api.repo_info = lambda *args, **kwargs: calls.append(args)
    with pytest.raises(LabError, match="INVALID_REF"):
        HfHubCatalog(api).resolve(RepoRef(kind="model", repo_id="owner/model", revision="main/."))
    assert calls == []


def test_ui03_pinned_index_metadata_and_preview(setup):
    from cognia.lab.artifacts.planner import build_plan

    store, _, catalog, _, host, plan = setup
    index = {"weight_map": {"dense.weight": "weights.safetensors"}}
    names = ("config.json", "tokenizer.json", "model.safetensors.index.json", "weights.safetensors")
    catalog.list_files = lambda repo: [PlannedFile(path=name, size=1, digest_source="none") for name in names]
    catalog.resolve = lambda ref: pytest.fail("preview must use the same commit as the inspected index")
    result = build_plan(catalog, plan.repo, store, host, indexes={names[2]: index}, reserve_bytes=0)
    assert result.plan.repo == plan.repo
    assert {file.path for file in result.plan.files} == set(names)


def test_ui04_https_resume_and_strip_credentials_on_redirect(setup, data_parent, monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    from cognia.lab.artifacts import install as acquisition

    _, _, _, _, _, plan = setup
    part = data_parent / "download.part"
    part.write_bytes(DATA[:2])
    fetcher = acquisition.HttpsFetcher()
    requests = []
    monkeypatch.setattr(acquisition, "get_token", lambda: "fixture-local-token")
    monkeypatch.setattr(acquisition.constants, "HF_HUB_DISABLE_IMPLICIT_TOKEN", False)

    def open_request(request, *, timeout):
        requests.append(request)
        if len(requests) == 1:
            raise HTTPError(request.full_url, 302, "redirect",
                            {"Location": "https://cas-bridge.xethub.hf.co/blob?signature=fixture"}, BytesIO())
        response = BytesIO(DATA[2:])
        response.status = 206
        response.headers = {"Content-Range": f"bytes 2-{len(DATA) - 1}/{len(DATA)}"}
        return response

    monkeypatch.setattr(fetcher._opener, "open", open_request)
    events = []
    file = plan.files[0]
    fetcher.fetch_with_progress(plan.repo, file.path, str(part), file,
                                SimpleNamespace(cancelled=lambda: False), events.append)
    assert part.read_bytes() == DATA and events == [2, len(DATA)]
    assert f"/resolve/{COMMIT}/" in requests[0].full_url
    assert requests[0].get_header("Authorization") == "Bearer fixture-local-token"
    assert requests[1].get_header("Authorization") is None
    assert [request.get_header("Range") for request in requests] == ["bytes=2-", "bytes=2-"]


@pytest.mark.parametrize("location", [
    "https://outside.invalid/weights", "http://us.aws.cdn.hf.co/weights", "https://us.aws.cdn.hf.co./weights",
    "https://user" + "@us.aws.cdn.hf.co/weights", "https://us.aws.cdn.hf.co:8443/weights",
    "https://cdn.hf.co.evil.invalid/weights", "https://evilcdn.hf.co/weights", "https://us.aws.cdn.hf.\u212ao/weights",
    "https://\u212a.cdn.hf.co/weights",  # U+212A lowercases to ASCII "k": isolates the ASCII guard
])
def test_ui04_https_rejects_unapproved_redirect(setup, data_parent, monkeypatch, location):
    from io import BytesIO
    from urllib.error import HTTPError

    from cognia.lab.artifacts import install as acquisition

    _, _, _, _, _, plan = setup
    part = data_parent / "download.part"
    fetcher = acquisition.HttpsFetcher()
    monkeypatch.setattr(acquisition, "get_token", lambda: None)
    requests = []

    def open_request(request, *, timeout):
        requests.append(request)
        raise HTTPError(request.full_url, 302, "redirect", {"Location": location}, BytesIO())

    monkeypatch.setattr(fetcher._opener, "open", open_request)
    file = plan.files[0]
    with pytest.raises(LabError, match="UPSTREAM_ERROR"):
        fetcher.fetch(plan.repo, file.path, str(part), file, SimpleNamespace(cancelled=lambda: False))
    assert len(requests) == 1 and not part.exists()


def test_ui02_catalog_blocks_external_pagination_before_sdk_follows_it(monkeypatch):
    from cognia.contracts.lab import PinnedRepo
    from cognia.lab.artifacts import hub

    class RedirectingApi(FakeApi):
        def __init__(self, *, endpoint):
            assert endpoint == "https://huggingface.co"

        def list_repo_tree(self, *args, **kwargs):
            response = SimpleNamespace(
                url="https://huggingface.co/api/models/owner/model/tree/main",
                status_code=200, headers={},
                links={"next": {"url": "https://outside.invalid/next"}},
            )
            for hook in client.event_hooks["response"]:
                hook(response)
            pytest.fail("the SDK would follow an external pagination URL")

    client = SimpleNamespace(event_hooks={"response": []})
    monkeypatch.setattr(hub, "HfApi", RedirectingApi)
    monkeypatch.setattr(hub, "get_session", lambda: client, raising=False)
    with pytest.raises(LabError, match="UPSTREAM_ERROR"):
        hub.HfHubCatalog().list_files(PinnedRepo(kind="model", repo_id="owner/model", commit=COMMIT))


@pytest.mark.parametrize("unsafe", [
    lambda store: store.checked(store.root / "artifacts" / ".."),
    lambda store: store.checked(store.root / "artifacts" / ".." / "blobs"),
    lambda store: store.checked(store.root / "artifacts" / "x" / ".." / "x"),
    lambda store: store.child(store.root / "artifacts", "../blobs"),
], ids=["parent-to-root", "parent-to-blobs", "parent-to-sibling", "child-parent"])
def test_ui12_checked_rejects_lexical_parent(data_parent, unsafe):
    from cognia.lab.artifacts.store import BlobStore

    store = BlobStore(data_parent / "data")
    before = sorted(str(path) for path in data_parent.rglob("*"))
    with pytest.raises(LabError) as raised:
        unsafe(store)
    assert raised.value.info.code == "UNSAFE_PATH"
    assert sorted(str(path) for path in data_parent.rglob("*")) == before


def test_ui12_checked_accepts_artifact_id_control(data_parent):
    from cognia.lab.artifacts.store import BlobStore

    store = BlobStore(data_parent / "data")
    control = store.root / "artifacts" / uuid4().hex
    before = sorted(str(path) for path in data_parent.rglob("*"))
    assert store.checked(control) == control
    assert sorted(str(path) for path in data_parent.rglob("*")) == before


@pytest.mark.parametrize("host,ok", [
    ("huggingface.co", True), ("cas-bridge.xethub.hf.co", True),
    ("us.aws.cdn.hf.co", True), ("eu.aws.cdn.hf.co", True),
    ("cdn.hf.co.evil.invalid", False), ("evilcdn.hf.co", False), ("cdn.hf.co", False),
    ("user" + "@us.aws.cdn.hf.co", False), ("us.aws.cdn.hf.co:8443", False), ("outside.invalid", False),
])
def test_ui04_redirect_host_allowlist_covers_hf_regional_cdn(host, ok):
    from cognia.lab.artifacts import install as acquisition

    assert acquisition._approved_host(host) is ok


@pytest.fixture(params=["fake", "sqlite"])
def unregister_target(request, setup):
    from cognia.lab.artifacts.install import install
    from cognia.testing.fakes import FakeArtifactRegistry

    store, sqlite_registry, _, _, _, plan = setup
    artifact = install(plan, plan.plan_digest, store, sqlite_registry, FakeFetcher(),
                       SimpleNamespace(cancelled=lambda: False), job_id="contract")
    if request.param == "sqlite":
        return sqlite_registry, artifact, True
    fake = FakeArtifactRegistry()
    fake.register(artifact)
    return fake, artifact, False


# T-C3 / R-L8: unregister contract, run against the fake and the real registry.
def test_registry_unregister_contract(unregister_target):
    from cognia.contracts.lab import LabError

    registry, artifact, is_real = unregister_target
    aid = artifact.artifact_id

    assert registry.get(aid) == artifact
    registry.set_pinned(aid, True)
    with pytest.raises(LabError) as pinned:
        registry.unregister(aid)
    assert pinned.value.info.code == "PINNED"
    assert registry.get(aid).pinned

    registry.set_pinned(aid, False)
    registry.unregister(aid)
    with pytest.raises(LabError) as gone:
        registry.get(aid)
    assert gone.value.info.code == "NOT_FOUND"

    registry.unregister("art-unknown")  # no-op for an unknown id

    if is_real:
        assert Path(artifact.local_dir).joinpath(artifact.files[0].path).is_file()


def test_path_check_accepts_a_file_that_another_job_replaces(tmp_path):
    from threading import Event, Thread

    from cognia.lab.artifacts.store import BlobStore

    store = BlobStore(tmp_path / "root")
    path = store.root / "blob"
    stop = Event()

    def replace():
        while not stop.is_set():
            try:
                path.write_bytes(b"x")
                path.unlink()
            except OSError:
                continue

    worker = Thread(target=replace)
    worker.start()
    try:
        for _ in range(300):
            assert store.checked(path) == path
    finally:
        stop.set()
        worker.join()


def test_path_check_refuses_a_path_outside_the_root(tmp_path):
    from cognia.lab.artifacts.store import BlobStore

    store = BlobStore(tmp_path / "root")
    for path in (tmp_path / "other", store.root / ".." / "other", Path("root")):
        with pytest.raises(LabError, match="UNSAFE_PATH"):
            store.checked(path)
