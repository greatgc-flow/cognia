"""Offline QW2b oracles at the real comparison and Q4 boundaries."""

import json
import re
import socket
import stat
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from importlib.resources import files
from ipaddress import ip_address
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import huggingface_hub
import pytest

from cognia.application import qw2_compare, wiring
from cognia.application.compare_live import CompareLive
from cognia.application.lab_compare import open_lab_compare
from cognia.application.lab_service import LabService
from cognia.application.qw2_compare import OfflineComparison
from cognia.cli import main as cli
from cognia.contracts.lab import (
    CaseResult, Compatibility, DownloadPlan, ErrorInfo, GenerateEvent, InstalledArtifact, JobKind, JobState,
    LabError, LoadedModel, PinnedRepo, PlannedFile, ResourceRequest, RunSpec, canonical_digest,
)
from cognia.lab.artifacts.install import install
from cognia.lab.artifacts.planner import ADAPTER_VERSION
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore
from cognia.lab.datasets.sample import build_sample
from cognia.lab.experiments import smoke
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.runtime.jobs import SQLiteJobStore


ARMS = ("lexical", "e5-small", "e5-large", "llm-extract")
C1_PATH = "datasets/synthetic_cks/examples.jsonl"
C1_SHA = "b2e88559584482c78c8a8c7cef76b25d8d4f54f5ec54b2ede139096097c7383c"
C1_REVISION = "2856f0919d7c72dee6768c7da214525921ab59ce"
C1_LICENSE = "original, authored for this project"
C1_SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_cks"
EXTRACTION_TEMPLATE = (
    "/no_think\nExtract one named entity or identifier from the passage. "
    "Reply with its text only.\n{source_text}"
)
MODEL_PINS = {
    "e5-small": ("intfloat/multilingual-e5-small", "2", "mit", "mean", "384"),
    "e5-large": ("intfloat/multilingual-e5-large", "3", "mit", "mean", "1024"),
    "llm-extract": ("unsloth/Qwen3-1.7B-GGUF", "4", "apache-2.0", "none", "none"),
}


def canonical_bytes(document):
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def source_sample():
    rows = [json.loads(line) for line in (C1_SOURCE / "examples.jsonl").read_bytes().splitlines()]
    repo = PinnedRepo(kind="dataset", repo_id="cognia/synthetic-cks", commit=C1_REVISION)
    sample = build_sample(
        repo, "synthetic", "test", 7, [("examples.jsonl", rows)], {"text": "source_text"},
        n=20, id_column="id", stratify_by="language",
    )
    by_id = {f"id:{row['id']}": row["source_text"] for row in rows}
    return sample, {case_id: by_id[case_id] for case_id in sample.row_ids}


def _inventory(files):
    return canonical_digest([
        {"path": file.path, "size": file.size, "sha256": file.sha256}
        for file in sorted(files, key=lambda file: file.path)
    ])


def _register(store, arm, *, changed=False, weight_repetitions=1, install_view=False):
    repo_id, revision_digit, license_name, pooling, dimensions = MODEL_PINS[arm]
    gguf = arm == "llm-extract"
    entry = "Qwen3-1.7B-Q4_K_M.gguf" if gguf else ""
    inventory = [(entry, "weights")] if gguf else [
        ("tokenizer.json", "tokenizer"), ("model.safetensors", "weights"), ("config.json", "config"),
    ]
    records = []
    plan_files = []
    payloads = {}
    for filename, role in inventory:
        suffix = ":changed" if changed and role == "weights" else ""
        data = f"offline fixture:{arm}:{filename}{suffix}".encode()
        if role == "weights":
            data *= weight_repetitions
        payloads[filename] = data
        plan_file = PlannedFile(path=filename, size=len(data), digest_source="none", role=role)
        plan_files.append(plan_file)
    repo = PinnedRepo(kind="model", repo_id=repo_id, commit=revision_digit * 40)
    engine = "llama.cpp" if gguf else "transformers"
    plan = DownloadPlan(
        repo=repo, files=tuple(plan_files), license=license_name, gated=False,
        engine=engine, adapter_version=ADAPTER_VERSION,
    )
    artifact_id = plan.plan_digest
    registry = SQLiteArtifactRegistry(store)
    if install_view:
        def fetch(repo, path, dest, expected, cancel):
            Path(dest).write_bytes(payloads[path])

        installed = install(
            plan, artifact_id, store, registry, SimpleNamespace(fetch=fetch),
            SimpleNamespace(cancelled=lambda: False), job_id=arm,
        )
        artifact = registry.set_pinned(installed.artifact_id, True)
    else:
        view = store.root / "artifacts" / artifact_id
        view.mkdir(parents=True)
        for file in plan.files:
            data = payloads[file.path]
            digest = sha256(data).hexdigest()
            blob = store.blob_path(digest)
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(data)
            (view / file.path).write_bytes(data)
            records.append(file.model_copy(update={"sha256": digest, "digest_source": "local"}))
        artifact = InstalledArtifact(
            artifact_id=artifact_id, plan_digest=artifact_id, pinned=True, verified="local", repo=repo,
            files=tuple(records), local_dir=str(view), installed_at="2026-12-17T00:00:00Z",
        )
        registry.register(artifact)
    digest = _inventory(artifact.files)
    pins = {
        "profile_id": arm, "artifact_id": artifact_id, "repo_id": repo_id,
        "revision": artifact.repo.commit, "license": license_name, "asset_sha256": digest,
        "engine": engine,
        "task": "chat" if gguf else "embedding", "entry_file": entry,
        "quantization": "Q4_K_M" if gguf else "",
        "tokenizer": digest if gguf else _inventory(file for file in artifact.files if file.role == "tokenizer"),
        "pooling": pooling, "prefix": '{"passage":"passage: ","query":"query: "}' if not gguf else "",
        "normalize": "none" if gguf else "true", "dimensions": dimensions,
        "device": "cuda:0+cpu" if gguf else "cpu",
        "runtime": "llama.cpp/b13171" if gguf else "transformers",
    }
    return artifact, pins


def _embedding_index(text, dimensions):
    text = text.removeprefix("passage: ").removeprefix("query: ")
    first_word = re.search(r"[^\W_]+", text).group().casefold()
    return int(sha256(first_word.encode()).hexdigest(), 16) % dimensions


class _Engine:
    def __init__(self, lab, arm, pins, device):
        self.lab = lab
        self.arm = arm
        self.pins = pins
        self.device = device
        self.engine_id = pins["engine"]

    def version(self):
        return self.pins["runtime"].rsplit("/", 1)[-1]

    def compatibility(self, files, card):
        return Compatibility(status="SUPPORTED", engine=self.engine_id)

    def estimate(self, files, profile, host):
        return ResourceRequest(
            ram_bytes=1_048_576, vram_bytes=1_048_576 if self.device.startswith("cuda:") else 0,
            gpu_exclusive=self.device.startswith("cuda:"), network=False,
        )

    def load(self, profile, artifact):
        self.lab.active.add(self.arm)
        self.lab.peak = max(self.lab.peak, len(self.lab.active))
        self.lab.lifecycle.append(("load", self.arm))
        return LoadedModel(handle=self.arm, profile_id=profile.profile_id, engine=self.engine_id, device=self.device)

    def unload(self, model):
        self.lab.active.remove(model.profile_id)
        self.lab.lifecycle.append(("unload", model.profile_id))

    def embed(self, model, texts):
        assert model.profile_id in self.lab.active
        self.lab.embeddings[self.arm].extend(texts)
        if self.lab.block_e5 and self.arm == "e5-small":
            self.lab.e5_entered.set()
            if not self.lab.release_e5.wait(15):
                raise AssertionError("The cancellation test did not release E5.")
        dimensions = int(self.pins["dimensions"])
        output = []
        for text in texts:
            vector = [0.0] * dimensions
            vector[_embedding_index(text, dimensions)] = 1.0
            output.append(vector)
        return output

    def generate(self, model, messages, params, cancel):
        assert model.profile_id in self.lab.active
        self.lab.generations.append((tuple(messages), params))
        ordinal = len(self.lab.generations)
        if ordinal == self.lab.fail_generation:
            raise LabError(ErrorInfo(
                code="BAD_REQUEST", stage="evaluate", message="Injected extraction error.", retryable=False,
            ))
        chunks = self.lab.generation_chunks.get(ordinal, (f"entity-{ordinal}",))
        for seq, chunk in enumerate(chunks):
            yield GenerateEvent(seq=seq, type="delta", text=chunk)
        self.lab.completed_generations += 1
        yield GenerateEvent(seq=len(chunks), type="done")


class OfflineLab:
    def __init__(self, root):
        self.root = root.resolve()
        self.store = BlobStore(self.root)
        self.pins = {}
        self.artifacts = {}
        self.pin_reads = []
        self.resolutions = []
        self.lifecycle = []
        self.active = set()
        self.peak = 0
        self.q4_calls = []
        self.embeddings = {arm: [] for arm in ARMS[1:3]}
        self.generations = []
        self.generation_chunks = {}
        self.completed_generations = 0
        self.fail_generation = None
        self.block_e5 = False
        self.e5_entered = Event()
        self.release_e5 = Event()

    def register_models(self, *, changed_arm=None, e5_weight_repetitions=1, install_views=False):
        for arm in ARMS[1:]:
            self.artifacts[arm], self.pins[arm] = _register(
                self.store, arm, changed=arm == changed_arm,
                weight_repetitions=e5_weight_repetitions if arm == "e5-small" else 1,
                install_view=install_views,
            )

    def read_arm_pins(self, data_root, profile_id):
        assert Path(data_root).resolve() == self.root
        self.pin_reads.append(profile_id)
        if profile_id not in self.pins:
            raise LabError(ErrorInfo(code="UNPINNED", stage="pins", message="Model pin absent.", retryable=False))
        return self.pins[profile_id].copy()

    def resolve_arm_engine(self, profile, artifact, *, data_root, device):
        assert Path(data_root).resolve() == self.root
        self.resolutions.append((profile, artifact, device))
        assert artifact == self.artifacts[profile.profile_id]
        return _Engine(self, profile.profile_id, self.pins[profile.profile_id], device)

    def args(self):
        return ["--data-root", str(self.root)]

    def compare(self, capsys, *options):
        code = cli.main([*self.args(), "lab", "compare", "--suite", "smoke", "--offline", "--json", *options])
        captured = capsys.readouterr()
        return code, json.loads(captured.out) if captured.out.strip() else None, captured.err

    def report(self, capsys, job_id):
        code = cli.main([*self.args(), "lab", "report", job_id, "--format", "jsonl"])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return [json.loads(line) for line in captured.out.splitlines()]

    @contextmanager
    def jobs(self):
        jobs = SQLiteJobStore(self.root / "jobs.sqlite3")
        try:
            yield jobs
        finally:
            jobs.close()

    def web(self, monkeypatch):
        served = []
        service = Mock(spec=LabService)
        monkeypatch.setattr(cli, "build_service", lambda root: service)
        monkeypatch.setattr(cli, "serve", lambda svc, **options: served.append((svc, options)))
        assert cli.main([*self.args(), "serve", "--no-browser"]) == 0
        [(actual_service, options)] = served
        assert actual_service is service and options["open_browser"] is False
        assert isinstance(options.get("compare"), CompareLive), "serve must receive the real CompareLive"
        return service, options["compare"]


@pytest.fixture
def make_qw2(tmp_path, monkeypatch):
    attempts = []

    def check(host):
        try:
            allowed = ip_address(host).is_loopback
        except ValueError:
            allowed = host in (None, "localhost")
        if not allowed:
            attempts.append(host)
            raise AssertionError("The offline comparison attempted outbound network I/O.")

    def guard_connect(method):
        def guarded(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                check(address[0])
            return method(sock, address)
        return guarded

    getaddrinfo = socket.getaddrinfo

    def guarded_lookup(host, *args, **kwargs):
        check(host)
        return getaddrinfo(host, *args, **kwargs)

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, guard_connect(getattr(socket.socket, name)))
    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)
    run_smoke = smoke.run_smoke

    def make(*, models=True, changed_arm=None):
        root = tmp_path / f"lab-{len(tuple(tmp_path.glob('lab-*')))}"
        root.mkdir()
        lab = OfflineLab(root)
        if models:
            lab.register_models(changed_arm=changed_arm)
        monkeypatch.setattr(wiring, "read_arm_pins", lab.read_arm_pins, raising=False)
        monkeypatch.setattr(wiring, "resolve_arm_engine", lab.resolve_arm_engine, raising=False)

        def observe(jobs, runner, spec, pins, profiles, **options):
            receipt, manifest = run_smoke(jobs, runner, spec, pins, profiles, **options)
            lab.q4_calls.append((spec, dict(pins), tuple(profiles), options["resources"], receipt, manifest))
            return receipt, manifest

        monkeypatch.setattr(smoke, "run_smoke", observe)
        return lab

    yield make
    assert attempts == []


@pytest.fixture
def qw2_lab(make_qw2):
    return make_qw2()


def completed_comparison(lab, capsys, *options):
    code, result, error = lab.compare(capsys, *options)
    assert code == 0, error or (result and result["arms"])
    assert result["state"] == "SUCCEEDED"
    return result


def ordered_cases(rows):
    return {arm: [row["case_id"] for row in rows if row["profile_id"] == arm] for arm in ARMS}


@pytest.mark.parametrize("install_views", [False, True], ids=["artifact-id", "installer-uuid"])
def test_qw2_integrated_factory(tmp_path, monkeypatch, capsys, install_views):
    forbidden = Mock(side_effect=AssertionError("The offline comparison attempted Hub or network I/O."))
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(wiring, "HfHubCatalog", forbidden)
    monkeypatch.setattr(wiring, "HttpsFetcher", forbidden)
    monkeypatch.setattr(huggingface_hub.HfApi, "repo_info", forbidden)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", forbidden)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", forbidden)

    lab = OfflineLab(tmp_path)
    lab.register_models(install_views=install_views)
    if install_views:
        for artifact in lab.artifacts.values():
            view = Path(artifact.local_dir)
            assert view.parent == lab.root / "artifacts"
            assert UUID(view.name).version == 4
    pin_dir = lab.root / "qw2" / "pins"
    pin_dir.mkdir(parents=True)
    for arm, pins in lab.pins.items():
        (pin_dir / f"{arm}.json").write_bytes(canonical_bytes(pins))
    assert {arm: wiring.read_arm_pins(lab.root, arm) for arm in ARMS[1:]} == lab.pins
    resolutions = []

    def embedding(root, *, cpu_embedding):
        assert root == lab.root
        arm = {("mean", 384): "e5-small", ("mean", 1024): "e5-large"}[cpu_embedding]
        resolutions.append(arm)
        return _Engine(lab, arm, lab.pins[arm], "cpu")

    def extraction(root, binary, version, *, variant, host):
        assert (root, binary, version, variant) == (lab.root, executable, "b13171", "cuda13")
        resolutions.append("llm-extract")
        return _Engine(lab, "llm-extract", lab.pins["llm-extract"], "cuda:0+cpu")

    executable = lab.root / "llama-server.exe"
    installed = Mock(return_value=executable)
    bundle = SimpleNamespace(release=SimpleNamespace(tag="b13171", variant="cuda13"), installed=installed)
    monkeypatch.setattr(wiring, "TransformersEngine", embedding)
    monkeypatch.setattr(wiring, "LlamaCppEngine", extraction)
    monkeypatch.setattr(wiring, "read_bundles", lambda: {"cuda13": bundle})

    exported = lab.root / "first.json"
    replayed = lab.root / "replay.json"
    first = completed_comparison(lab, capsys, "--export-manifest", str(exported))
    replay = completed_comparison(lab, capsys, "--manifest", str(exported), "--export-manifest", str(replayed))
    assert resolutions == list(ARMS[1:]) * 2
    assert installed.call_args_list == [((lab.root,), {})] * 2

    assert first["job_id"] != replay["job_id"]
    frozen = exported.read_bytes()
    if install_views:
        assert all(Path(artifact.local_dir).name.encode() not in frozen for artifact in lab.artifacts.values())
    assert replayed.read_bytes() == frozen
    assert first["manifest_digest"] == replay["manifest_digest"] == sha256(frozen).hexdigest()
    sample, _ = source_sample()
    for result in (first, replay):
        assert result["coverage"] == {"completed": 80, "total": 80, "unavailable": 0, "completed_arms": 4}
        assert [arm["arm_id"] for arm in result["arms"]] == list(ARMS)
        rows = lab.report(capsys, result["job_id"])
        assert len(rows) == 80 and all(row["status"] == "PASS" and row["output_ref"] for row in rows)
        assert ordered_cases(rows) == dict.fromkeys(ARMS, list(sample.row_ids))
    forbidden.assert_not_called()


@pytest.mark.parametrize(("damage", "message"), [
    ("size", "A smoke input differs from its registered size."),
    ("hash", "A smoke input differs from its pinned digest."),
])
def test_qw2_installer_view_rejects_tampered_file(make_qw2, capsys, damage, message):
    lab = make_qw2(models=False)
    artifact, lab.pins["e5-small"] = _register(lab.store, "e5-small", install_view=True)
    weight = Path(artifact.local_dir) / "model.safetensors"
    content = weight.read_bytes()
    weight.write_bytes(content + b"!" if damage == "size" else bytes([content[0] ^ 1]) + content[1:])

    code, result, error = lab.compare(capsys)
    assert result is not None, error
    arm = result["arms"][1]
    assert code != 0 and arm["job_id"] is None
    assert (arm["error"]["code"], arm["error"]["message"]) == ("INTEGRITY_FAILED", message)
    assert not lab.resolutions


@pytest.mark.parametrize("bad_view", ["nested", "reparse", "parent", "resolved_parent"])
def test_qw2_rejects_unmanaged_registered_view(make_qw2, capsys, monkeypatch, bad_view):
    lab = make_qw2(models=False)
    artifact, lab.pins["e5-small"] = _register(lab.store, "e5-small", install_view=True)
    view = Path(artifact.local_dir)
    if bad_view != "reparse":
        target = view.parent / ".."
        if bad_view == "resolved_parent":
            checked = BlobStore.checked

            def resolve_parent(store, path, *args, **kwargs):
                if path == target:
                    return target.resolve(strict=True)
                return checked(store, path, *args, **kwargs)

            monkeypatch.setattr(BlobStore, "checked", resolve_parent)
        if bad_view == "nested":
            target = view.parent / "nested" / view.name
            target.parent.mkdir()
            view.rename(target)
        artifact = artifact.model_copy(update={"local_dir": str(target)})
        get = SQLiteArtifactRegistry.get

        def get_registered(registry, artifact_id):
            return artifact if artifact_id == artifact.artifact_id else get(registry, artifact_id)

        monkeypatch.setattr(SQLiteArtifactRegistry, "get", get_registered)
    else:
        lstat = Path.lstat

        def mark_reparse_point(path):
            if path == view:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return lstat(path)

        monkeypatch.setattr(Path, "lstat", mark_reparse_point)

    code, result, error = lab.compare(capsys)
    assert result is not None, error
    arm = result["arms"][1]
    assert code != 0 and arm["job_id"] is None
    assert arm["error"]["code"] == "INTEGRITY_FAILED"
    assert arm["error"]["message"] == "The model registration does not point to a managed artifact directory."
    assert not lab.resolutions


def test_qw2_c1_frozen(qw2_lab, capsys):
    source = (C1_SOURCE / "examples.jsonl").read_bytes()
    original = json.loads((C1_SOURCE / "MANIFEST.json").read_bytes())
    rows = [json.loads(line) for line in source.splitlines()]
    assert sha256(source).hexdigest() == original["files"]["examples.jsonl"]["sha256"] == C1_SHA
    assert len(rows) == len({row["id"] for row in rows}) == original["count"] == 20
    assert len({row["category"] for row in rows}) == 6
    assert original["license"] == C1_LICENSE
    package = files("cognia.application").joinpath("qw2_data")
    assert package.joinpath("examples.jsonl").is_file(), "The runtime package must contain the frozen C1 bytes"
    assert package.joinpath("examples.jsonl").read_bytes() == source
    manifest = json.loads(package.joinpath("MANIFEST.json").read_bytes())
    assert (manifest["count"], manifest["license"], manifest["revision"]) == (20, C1_LICENSE, C1_REVISION)
    assert manifest["source_path"] == "tests/fixtures/synthetic_cks/examples.jsonl"
    assert manifest["source_sha256"] == C1_SHA

    completed_comparison(qw2_lab, capsys)
    staged = qw2_lab.root / C1_PATH
    assert staged.read_bytes() == source
    sample, _ = source_sample()
    assert sample.sample_digest != C1_SHA
    assert [spec.dataset for spec, *_ in qw2_lab.q4_calls] == [sample] * 4
    for _, pins, *_ in qw2_lab.q4_calls:
        assert (pins["dataset_path"], pins["dataset_sha256"], pins["dataset_license"], pins["dataset_revision"]) == (
            C1_PATH, C1_SHA, C1_LICENSE, C1_REVISION,
        )
    drifted = source[:-1] + bytes([source[-1] ^ 1])
    staged.write_bytes(drifted)
    before = qw2_lab.lifecycle.copy()
    code, _, error = qw2_lab.compare(capsys)
    assert code != 0 and "INTEGRITY_FAILED" in error
    assert qw2_lab.lifecycle == before and staged.read_bytes() == drifted


def test_qw2_four_serial(qw2_lab, capsys):
    result = completed_comparison(qw2_lab, capsys)
    parent_id = result["job_id"]
    assert result["partial"] is False
    assert len(qw2_lab.q4_calls) == 4
    assert [spec.profiles for spec, *_ in qw2_lab.q4_calls] == [(arm,) for arm in ARMS]
    assert [spec.task for spec, *_ in qw2_lab.q4_calls] == ["retrieval"] * 3 + ["extraction"]
    assert [profile.profile_id for profile, _, _ in qw2_lab.resolutions] == list(ARMS[1:])
    assert qw2_lab.pin_reads == list(ARMS[1:])
    assert qw2_lab.lifecycle == [(action, arm) for arm in ARMS[1:] for action in ("load", "unload")]
    assert qw2_lab.peak == 1 and not qw2_lab.active
    child_ids = [receipt.job_id for *_, receipt, _ in qw2_lab.q4_calls]
    assert [(arm["arm_id"], arm["job_id"]) for arm in result["arms"]] == list(zip(ARMS, child_ids, strict=True))
    sample, pool = source_sample()
    with qw2_lab.jobs() as jobs:
        parent = jobs.get(parent_id)
        assert parent.result_ref and parent.kind.value == "experiment"
        assert {job.job_id for job in jobs.list()} == {parent_id, *child_ids}
        runner = ExperimentRunner(jobs, qw2_lab.root / "evidence")
        for arm, (spec, pins, profiles, resources, receipt, manifest) in zip(ARMS, qw2_lab.q4_calls, strict=True):
            assert len(profiles) == 1 and not resources.network
            engine, profile, artifact = profiles[0]
            assert (profile.profile_id, profile.engine) == (arm, engine.engine_id)
            assert receipt.state == JobState.SUCCEEDED and jobs.get(receipt.job_id) == receipt
            assert manifest["manifest_version"] == 1 and manifest["cases"] == list(sample.row_ids)
            assert pins.keys() >= {
                "revision", "tokenizer", "pooling", "prefix", "chunk", "prompt", "evaluator", "code", "device", "limits",
            }
            assert json.loads(pins["limits"]) == {
                "budget_seconds": spec.budget_seconds, "max_output_tokens": spec.max_output_tokens,
            }
            if arm == "lexical":
                assert engine.engine_id == "none" and artifact.repo.commit == C1_REVISION
                assert artifact.pinned and [file.sha256 for file in artifact.files] == [C1_SHA]
            else:
                assert resources.ram_bytes > 0
                for key in ("license", "revision", "asset_sha256"):
                    assert pins[f"profile.{arm}.{key}"] == qw2_lab.pins[arm][key]
            evidence = runner.read_evidence(receipt.job_id)
            assert [row.case_id for row in evidence] == list(sample.row_ids)
            for row in evidence:
                assert row.status == "PASS" and row.output_ref
                path = qw2_lab.root / "evidence" / row.output_ref
                assert path.is_file()
                if arm == "lexical":
                    output = json.loads(path.read_bytes())
                    assert row.case_id in output["exact"] and row.case_id in output["fts5"]
                    assert set(output["exact"]) | set(output["fts5"]) <= pool.keys()

    rows = qw2_lab.report(capsys, parent_id)
    assert len(rows) == 80 and ordered_cases(rows) == dict.fromkeys(ARMS, list(sample.row_ids))


def test_qw2_embedding_inputs(qw2_lab, capsys):
    completed_comparison(qw2_lab, capsys)
    sample, pool = source_sample()
    queries_by_arm = {}
    with qw2_lab.jobs() as jobs:
        runner = ExperimentRunner(jobs, qw2_lab.root / "evidence")
        for arm, dimensions in (("e5-small", 384), ("e5-large", 1024)):
            inputs = qw2_lab.embeddings[arm]
            assert len(inputs) == 40
            passages, queries = inputs[:20], inputs[20:]
            assert Counter(passages) == Counter("passage: " + text for text in pool.values())
            assert all(text.startswith("query: ") and not text[7:].startswith("query: ") for text in queries)
            queries = [text.removeprefix("query: ") for text in queries]
            queries_by_arm[arm] = queries
            _, pins, profiles, _, receipt, _ = qw2_lab.q4_calls[ARMS.index(arm)]
            assert int(profiles[0][0].pins["dimensions"]) == dimensions
            assert pins["pooling"] == qw2_lab.pins[arm]["pooling"] and pins["device"] == "cpu"
            evidence = runner.read_evidence(receipt.job_id)
            assert [row.case_id for row in evidence] == list(sample.row_ids)
            for row, query in zip(evidence, queries, strict=True):
                output = json.loads((qw2_lab.root / "evidence" / row.output_ref).read_bytes())
                query_index = _embedding_index(query, dimensions)
                expected = sorted(pool, key=lambda doc: (_embedding_index(pool[doc], dimensions) != query_index, doc))
                assert output["cosine"] == expected
    assert queries_by_arm["e5-small"] == queries_by_arm["e5-large"]


def test_qw2_extract_pins(qw2_lab, capsys):
    manifest_path = qw2_lab.root / "extract-manifest.json"
    completed_comparison(qw2_lab, capsys, "--export-manifest", str(manifest_path))
    _, pool = source_sample()
    expected_hash = sha256(EXTRACTION_TEMPLATE.encode("utf-8")).hexdigest()
    assert expected_hash == "05be82601871c67f67abcaccd51ad841982d7f5ab01e266cd1544f011d50c9f2"
    spec, pins, profiles, resources, receipt, manifest = qw2_lab.q4_calls[-1]
    assert expected_hash in pins.values()
    assert manifest["device"] == "cuda:0+cpu" and manifest["limits"]["max_output_tokens"] == 32
    assert spec.task == "extraction" and spec.max_output_tokens == 32 and spec.seed == 7
    assert spec.prompt_version and resources.vram_bytes > 0
    engine, profile, artifact = profiles[0]
    assert engine.version() == "b13171" and profile.quantization == "Q4_K_M" and profile.task == "chat"
    assert profile.entry_file == "Qwen3-1.7B-Q4_K_M.gguf"
    assert artifact.repo.repo_id == "unsloth/Qwen3-1.7B-GGUF"
    assert len(qw2_lab.generations) == qw2_lab.completed_generations == 20
    for (messages, params), text in zip(qw2_lab.generations, pool.values(), strict=True):
        assert [(message.role, message.content) for message in messages] == [
            ("user", EXTRACTION_TEMPLATE.format(source_text=text)),
        ]
        assert (params.temperature, params.seed, params.max_tokens) == (0, 7, 32)
    with qw2_lab.jobs() as jobs:
        runner = ExperimentRunner(jobs, qw2_lab.root / "evidence")
        outputs = [
            json.loads((qw2_lab.root / "evidence" / row.output_ref).read_bytes())["extraction"]
            for row in runner.read_evidence(receipt.job_id)
        ]
    assert outputs == [f"entity-{number}" for number in range(1, 21)]


def test_qw2_partial_evidence(qw2_lab, capsys):
    qw2_lab.fail_generation = 5
    destination = qw2_lab.root / "manifest.json"
    code, result, error = qw2_lab.compare(capsys, "--export-manifest", str(destination))
    assert result is not None, error
    assert code != 0 and result["partial"] is True
    assert qw2_lab.q4_calls[-1][-2].state == JobState.SUCCEEDED
    rows = qw2_lab.report(capsys, result["job_id"])
    sample, _ = source_sample()
    assert len(rows) == 80 and ordered_cases(rows) == dict.fromkeys(ARMS, list(sample.row_ids))
    assert sum(bool(row["output_ref"]) for row in rows) == 79
    [failure] = [row for row in rows if row["status"] == "ERROR"]
    assert (failure["profile_id"], failure["case_id"]) == ("llm-extract", sample.row_ids[4])
    assert "Injected extraction error." in failure["reason"]
    if destination.exists():
        assert json.loads(destination.read_bytes())["complete"] is False
        before = qw2_lab.lifecycle.copy()
        replay_code, _, _ = qw2_lab.compare(capsys, "--manifest", str(destination))
        assert replay_code != 0 and qw2_lab.lifecycle == before


@pytest.mark.parametrize("scope", ["parent", "child"])
def test_qw2_lab_compare_cancel_scope(qw2_lab, monkeypatch, scope):
    qw2_lab.block_e5 = True
    original_cancel = OfflineComparison.cancel
    dispatched = Mock(side_effect=original_cancel)
    monkeypatch.setattr(OfflineComparison, "cancel", lambda self, job_id: dispatched(self, job_id))

    with qw2_lab.jobs() as jobs, qw2_lab.jobs() as cancel_jobs, ThreadPoolExecutor(max_workers=1) as worker:
        lab = open_lab_compare(qw2_lab.root, jobs=jobs)
        canceller = open_lab_compare(qw2_lab.root, jobs=cancel_jobs)
        pending = worker.submit(lab.offline_smoke, offline=True, manifest=None, export_manifest=None)
        try:
            assert qw2_lab.e5_entered.wait(10), "The second arm did not begin evaluating."
            receipts = cancel_jobs.list()
            [parent] = [job for job in receipts if "qw2" in cancel_jobs.request(job.job_id)]
            [child] = [
                job for job in receipts if job.job_id != parent.job_id and job.state == JobState.RUNNING
            ]
            target = parent if scope == "parent" else child
            cancelled = canceller.cancel(target.job_id)
            assert cancelled.job_id == target.job_id and cancelled.state == JobState.CANCEL_REQUESTED
            assert cancel_jobs.get(child.job_id).state == JobState.CANCEL_REQUESTED
            assert [call.args[1] for call in dispatched.call_args_list] == [target.job_id]
        finally:
            qw2_lab.release_e5.set()

        result = pending.result(timeout=15)
        assert cancel_jobs.get(child.job_id).state == JobState.CANCELLED
        assert result["partial"] is True
        assert result["coverage"]["completed"] == (20 if scope == "parent" else 60)
        assert result["state"] == ("CANCELLED" if scope == "parent" else "SUCCEEDED")


@pytest.mark.parametrize("failure", [OSError, LabError])
def test_qw2_link_write_failure(qw2_lab, capsys, monkeypatch, failure):
    submitted, result = _check_failed_link(qw2_lab, capsys, monkeypatch, failure)
    retry = completed_comparison(qw2_lab, capsys)
    assert retry["job_id"] != result["job_id"]
    assert retry["coverage"] == {"completed": 80, "total": 80, "unavailable": 0, "completed_arms": 4}
    ids = [receipt.job_id for *_, receipt, _ in qw2_lab.q4_calls[-4:]]
    assert len(set(ids)) == 4 and submitted.job_id not in ids
    assert [(slot["arm_id"], slot["job_id"]) for slot in retry["arms"]] == list(zip(ARMS, ids, strict=True))
    assert qw2_lab.peak == 1 and not qw2_lab.active


@pytest.mark.parametrize("failure", [LabError, OSError])
@pytest.mark.parametrize("scenario", ["transient", "terminal", "persistent"])
def test_qw2_link_cancel_recovery(qw2_lab, capsys, monkeypatch, failure, scenario):
    _check_failed_link(qw2_lab, capsys, monkeypatch, OSError, failure, scenario)


def _check_failed_link(qw2_lab, capsys, monkeypatch, failure, cancel_failure=None, scenario=None):
    write = OfflineComparison._write
    evaluate = qw2_compare._evaluate
    failed_links = []
    evaluations = Counter()
    detail = "private-ledger-detail"
    cancel_detail = "private-cancellation-detail"
    request_cancel = SQLiteJobStore.request_cancel
    get = SQLiteJobStore.get
    attempts = []
    reads = []
    winners = []

    def observe_get(self, job_id, *args, **kwargs):
        receipt = get(self, job_id, *args, **kwargs)
        if attempts and job_id == failed_links[0].job_id:
            reads.append(receipt.state)
        return receipt

    def interrupt_cancel(self, job_id):
        if not failed_links or job_id != failed_links[0].job_id:
            return request_cancel(self, job_id)
        attempts.append(tuple(reads))
        if len(attempts) > 10:
            pytest.fail("Unlinked cancellation did not stop under persistent storage failure.")
        if len(attempts) > 1 and scenario != "persistent":
            return request_cancel(self, job_id)
        if scenario == "terminal":
            with qw2_lab.jobs() as competing:
                winners.append(request_cancel(competing, job_id))
            reads.clear()
        if cancel_failure is OSError:
            raise OSError(cancel_detail)
        raise LabError(ErrorInfo(code="INTERNAL", stage="cancel", message=cancel_detail, retryable=False))

    def fail_first_link(self, job_id, ledger):
        child_id = ledger["arms"][0]["job_id"]
        if child_id and not failed_links:
            failed_links.append(self.jobs.get(child_id))
            if failure is OSError:
                raise OSError(detail)
            raise LabError(ErrorInfo(code="INTERNAL", stage="ledger", message=detail, retryable=False))
        return write(self, job_id, ledger)

    def count_evaluations(arm, pool):
        callback = evaluate(arm, pool)

        def observed(*args, **kwargs):
            evaluations[arm.profile.profile_id] += 1
            return callback(*args, **kwargs)

        return observed

    monkeypatch.setattr(OfflineComparison, "_write", fail_first_link)
    monkeypatch.setattr(qw2_compare, "_evaluate", count_evaluations)
    if cancel_failure:
        monkeypatch.setattr(SQLiteJobStore, "get", observe_get)
        monkeypatch.setattr(SQLiteJobStore, "request_cancel", interrupt_cancel)
    code, result, stderr = qw2_lab.compare(capsys)
    [submitted] = failed_links
    assert submitted.state in (JobState.PLANNED, JobState.QUEUED)
    assert all(root != qw2_lab.root for root, _ in qw2_compare._ACTIVE_CHILDREN)
    if scenario == "terminal":
        assert len(attempts) == 1 and JobState.CANCELLED in reads
    with qw2_lab.jobs() as jobs:
        child = jobs.get(submitted.job_id)
        assert child.result_ref is None
        if scenario == "persistent":
            assert child.state == submitted.state and len(attempts) >= 2
        else:
            assert child.state == JobState.CANCELLED
        if scenario == "terminal":
            assert winners == [child]
        if scenario == "transient":
            assert len(attempts) == 2 and submitted.state in attempts[1]
        assert len(jobs.list()) == 5
        assert all(job.state.terminal for job in jobs.list() if job.job_id != child.job_id)
        reopened = open_lab_compare(qw2_lab.root, jobs=jobs)._offline
        status = reopened.status(result["job_id"])
        rows = reopened.history(result["job_id"])["cases"]
        with pytest.raises(LabError) as rejected:
            reopened.download_manifest(result["job_id"])
        assert rejected.value.info.code == "CONFLICT"
    assert evaluations == Counter({arm: 20 for arm in ARMS[1:]})
    assert code != 0 and status["partial"] and "manifest_digest" not in status
    assert status["coverage"] == {"completed": 60, "total": 80, "unavailable": 20, "completed_arms": 3}
    [failed] = [slot for slot in status["arms"] if slot["error"]]
    assert failed["arm_id"] == "lexical" and failed["job_id"] is None
    assert failed["error"]["code"] == "INTERNAL"
    assert failed["state"] is None and "manifest_digest" not in result
    public = json.dumps([result, status, rows, stderr])
    assert detail not in public and cancel_detail not in public
    assert failed["error"]["message"] == "The comparison child could not be linked."
    missing = [row for row in rows if row["profile_id"] == "lexical"]
    assert len(missing) == 20 and all(row["status"] == "NOT_RUN" and not row["output_ref"] for row in missing)

    return submitted, result


def test_qw2_web_manifest_runner(qw2_lab, capsys, monkeypatch):
    path = qw2_lab.root / "cli.json"
    first = completed_comparison(qw2_lab, capsys, "--export-manifest", str(path))
    raw = path.read_bytes()
    assert canonical_bytes(json.loads(raw)) == raw
    workers = []

    def track_worker(*args, **kwargs):
        worker = Thread(*args, **kwargs)
        workers.append(worker)
        return worker

    def join_worker():
        worker = workers.pop()
        worker.join(timeout=120)
        assert not worker.is_alive()

    monkeypatch.setattr(qw2_compare, "Thread", track_worker)
    with qw2_lab.jobs() as jobs:
        runner = open_lab_compare(qw2_lab.root, jobs=jobs)._offline
        assert runner.download_manifest(first["job_id"]) == raw
        before = {job.job_id for job in jobs.list()}
        lifecycle = qw2_lab.lifecycle.copy()
        large = json.loads(raw)
        large["dataset"]["license"] += "x" * (1_048_577 - len(raw))
        oversized = canonical_bytes(large)
        assert len(oversized) == 1_048_577
        for invalid in (oversized, raw[:-1], raw + b"\n"):
            with pytest.raises(LabError) as rejected:
                runner.replay_manifest(invalid)
            assert rejected.value.info.code == "BAD_REQUEST"
        assert {job.job_id for job in jobs.list()} == before
        assert not workers and qw2_lab.lifecycle == lifecycle

        qw2_lab.block_e5 = True
        try:
            receipt = runner.replay_manifest(raw)
            parent = receipt["job_id"]
            assert parent not in before and receipt["arm_ids"] == list(ARMS)
            assert receipt["state"] in ("PLANNED", "QUEUED")
            assert qw2_lab.e5_entered.wait(10)
            live = runner.status(parent)["arms"]
            assert [slot["state"] for slot in live] == ["SUCCEEDED", "RUNNING", None, None]
            for slot in live[:2]:
                assert slot["state"] == jobs.get(slot["job_id"]).state.value
            with pytest.raises(LabError):
                runner.download_manifest(parent)
        finally:
            qw2_lab.release_e5.set()
            if workers:
                join_worker()

    with qw2_lab.jobs() as jobs:
        runner = open_lab_compare(qw2_lab.root, jobs=jobs)._offline
        qw2_lab.block_e5 = False
        second_replay = runner.replay_manifest(raw)
        join_worker()
        parents = (first["job_id"], parent, second_replay["job_id"])
        assert len(set(parents)) == 3
        sample, _ = source_sample()
        assert len(sample.row_ids) == 20
        for job_id in parents:
            status = runner.status(job_id)
            assert status["state"] == "SUCCEEDED" and status["coverage"]["completed"] == 80
            assert [slot["state"] for slot in status["arms"]] == ["SUCCEEDED"] * 4
            assert status["manifest_digest"] == first["manifest_digest"] == sha256(raw).hexdigest()
            assert runner.download_manifest(job_id) == raw
            assert ordered_cases(runner.history(job_id)["cases"]) == dict.fromkeys(ARMS, list(sample.row_ids))

        qw2_lab.fail_generation = len(qw2_lab.generations) + 1
        partial = runner.replay_manifest(raw)
        join_worker()
        assert runner.status(partial["job_id"])["coverage"]["completed"] == 79
        with pytest.raises(LabError):
            runner.download_manifest(partial["job_id"])

        before = {job.job_id for job in jobs.list()}
        lifecycle = qw2_lab.lifecycle.copy()
        qw2_lab.pin_reads.clear()
        # Change the last local pin after submission, before the worker begins.
        def dispatch_with_drift(*args, **kwargs):
            qw2_lab.pins["llm-extract"]["license"] = "changed-license"
            return track_worker(*args, **kwargs)

        monkeypatch.setattr(qw2_compare, "Thread", dispatch_with_drift)
        drift = runner.replay_manifest(raw)
        join_worker()
        assert {job.job_id for job in jobs.list()} - before == {drift["job_id"]}
        failed = runner.status(drift["job_id"])
        assert failed["state"] == "FAILED" and failed["error"]["code"] == "INTEGRITY_FAILED"
        assert qw2_lab.pin_reads == list(ARMS[1:]) and qw2_lab.lifecycle == lifecycle
        assert all(slot["job_id"] is None and slot["state"] is None for slot in failed["arms"])


def _web_comparison_spec():
    sample, _ = source_sample()
    return RunSpec(
        task="retrieval", profiles=ARMS, dataset=sample, seed=7, prompt_version="retrieval-v1",
        evaluator="recall", network_policy="offline", max_output_tokens=32, budget_seconds=300,
    )


@contextmanager
def _hold_comparison_workers(monkeypatch, *, fail_first_start=False):
    workers = []

    class HeldThread:
        def __init__(self, *, target, args=(), kwargs=None, daemon=None):
            self.target = target
            self.args = args
            self.kwargs = kwargs or {}
            self.pending = False
            workers.append(self)

        def start(self):
            if fail_first_start and len(workers) == 1:
                raise RuntimeError("Injected thread start error.")
            self.pending = True

        def run(self):
            assert self.pending
            self.pending = False
            self.target(*self.args, **self.kwargs)

    monkeypatch.setattr(qw2_compare, "Thread", HeldThread)
    try:
        yield workers
    finally:
        for worker in workers:
            if worker.pending:
                worker.run()


@pytest.mark.parametrize("first_route, cancel_first", [
    pytest.param("replay", False, id="start-while-replay-pending"),
    pytest.param("start", False, id="replay-while-start-pending"),
    pytest.param("start", True, id="replay-while-cancelled-worker-pending"),
])
def test_ui10_qw2_worker_admission(make_qw2, monkeypatch, first_route, cancel_first):
    lab = make_qw2()
    spec = _web_comparison_spec()
    with lab.jobs() as jobs:
        first_runner = open_lab_compare(lab.root, jobs=jobs)._offline
        same_root = open_lab_compare(lab.root, jobs=jobs)._offline
        identity, _, _ = first_runner._prepare(None)
        assert identity["complete"]
        replay = canonical_bytes(identity)
        # No arms execute, but the worker still takes the SQLite lock and finishes its receipt.
        monkeypatch.setattr(OfflineComparison, "_prepare", lambda self, supplied, parent: (identity, (), {}))
        submit = Mock(wraps=jobs.submit)
        monkeypatch.setattr(jobs, "submit", submit)

        other_lab = make_qw2(models=False)
        with other_lab.jobs() as other_jobs, _hold_comparison_workers(monkeypatch) as workers:
            other_root = open_lab_compare(other_lab.root, jobs=other_jobs)._offline

            def request(runner, route):
                return runner.start(spec) if route == "start" else runner.replay_manifest(replay)

            next_route = "start" if first_route == "replay" else "replay"
            first = request(first_runner, first_route)
            assert first["state"] in ("PLANNED", "QUEUED")
            [first_worker] = workers
            assert first_worker.pending and submit.call_count == 1
            if cancel_first:
                assert first_runner.cancel(first["job_id"])["state"] == "CANCELLED"

            independent = request(other_root, next_route)
            assert independent["state"] in ("PLANNED", "QUEUED")
            assert [job.job_id for job in other_jobs.list()] == [independent["job_id"]]
            assert len(workers) == 2 and workers[1].pending

            # A contending public request gets a durable BUSY receipt without a worker.
            busy = request(same_root, next_route)
            assert busy["state"] == "FAILED"
            assert busy["error"]["code"] == "BUSY" and busy["error"]["retryable"] is True
            assert submit.call_count == 2 and len(workers) == 2
            assert {job.job_id for job in jobs.list()} == {first["job_id"], busy["job_id"]}

            for contender, route in (
                (first_runner, next_route), (same_root, next_route),
                (first_runner, first_route), (same_root, first_route),
            ):
                rejected = request(contender, route)
                assert rejected["state"] == "FAILED"
                assert rejected["error"]["code"] == "BUSY" and rejected["error"]["retryable"] is True
                assert submit.call_count == len(jobs.list()) and len(workers) == 2
                assert rejected["job_id"] in {job.job_id for job in jobs.list()}

            first_worker.run()
            expected = JobState.CANCELLED if cancel_first else JobState.SUCCEEDED
            assert jobs.get(first["job_id"]).state == expected
            retry = request(same_root, next_route)
            assert retry["state"] in ("PLANNED", "QUEUED")
            assert submit.call_count == 7 and len(workers) == 3 and workers[2].pending
            assert retry["job_id"] not in (first["job_id"], busy["job_id"])
            assert retry["job_id"] in {job.job_id for job in jobs.list()}


@pytest.mark.parametrize("failure", ["thread-start", "initial-ledger"])
def test_ui10_qw2_dispatch_failure_fails_parent_and_admits_retry(make_qw2, monkeypatch, failure):
    lab = make_qw2(models=False)
    spec = _web_comparison_spec()
    monkeypatch.setattr(OfflineComparison, "_prepare", lambda self, supplied, parent: (None, (), {}))
    if failure == "initial-ledger":
        write = OfflineComparison._write

        def fail_initial_write(self, job_id, ledger):
            assert self.jobs.get(job_id).state in (JobState.PLANNED, JobState.QUEUED)
            monkeypatch.setattr(OfflineComparison, "_write", write)
            raise OSError("Injected initial ledger write error.")

        monkeypatch.setattr(OfflineComparison, "_write", fail_initial_write)

    fail_start = failure == "thread-start"
    with lab.jobs() as jobs, _hold_comparison_workers(monkeypatch, fail_first_start=fail_start) as workers:
        runner = open_lab_compare(lab.root, jobs=jobs)._offline
        if fail_start:
            failed = runner.start(spec)
            assert failed["state"] == "FAILED" and failed["error"]["code"] == "INTERNAL"
            assert len(workers) == 1 and not workers[0].pending
        else:
            with pytest.raises(LabError) as rejected:
                runner.start(spec)
            assert rejected.value.info.code == "INTERNAL"
            assert workers == []

        [parent] = jobs.list()
        assert parent.state == JobState.FAILED
        assert parent.error is not None and parent.error.code == "INTERNAL"
        if fail_start:
            assert failed["job_id"] == parent.job_id
        else:
            assert parent.result_ref is None

        retry = runner.start(spec)
        assert retry["state"] in ("PLANNED", "QUEUED")
        assert retry["job_id"] != parent.job_id
        assert {job.job_id for job in jobs.list()} == {parent.job_id, retry["job_id"]}
        assert len(workers) == (2 if fail_start else 1) and workers[-1].pending


def test_ui10_qw2_start_then_raise_holds_slot_until_worker_exits(make_qw2, monkeypatch):
    lab = make_qw2(models=False)
    spec = _web_comparison_spec()
    entered = Event()
    finish = Event()
    real_thread = Thread
    workers = []

    def wait_for_release(self, supplied, parent):
        entered.set()
        assert finish.wait(timeout=10)

    monkeypatch.setattr(OfflineComparison, "_run_background", wait_for_release)

    class StartThenRaise:
        def __init__(self, *, target, args=(), kwargs=None, daemon=None):
            self.worker = real_thread(target=target, args=args, kwargs=kwargs or {}, daemon=daemon)
            workers.append(self.worker)

        def start(self):
            self.worker.start()
            if len(workers) == 1:
                assert entered.wait(timeout=10)
                raise RuntimeError("Injected post-start error.")

    monkeypatch.setattr(qw2_compare, "Thread", StartThenRaise)
    try:
        with lab.jobs() as jobs:
            runner = open_lab_compare(lab.root, jobs=jobs)._offline
            failed = runner.start(spec)
            assert failed["state"] == "FAILED" and failed["error"]["code"] == "INTERNAL"

            busy = runner.start(spec)
            assert busy["state"] == "FAILED"
            assert busy["error"]["code"] == "BUSY" and busy["error"]["retryable"] is True
            assert len(workers) == 1

            finish.set()
            workers[0].join(timeout=10)
            assert not workers[0].is_alive()

            retry = runner.start(spec)
            assert retry["state"] in ("PLANNED", "QUEUED")
            assert len(workers) == 2
    finally:
        finish.set()
        for worker in workers:
            worker.join(timeout=10)
            assert not worker.is_alive()


def test_qw2_initial_ledger_write_error_fails_receipt(qw2_lab, capsys, monkeypatch):
    def fail_write(self, job_id, ledger):
        assert self.jobs.get(job_id).state in (JobState.PLANNED, JobState.QUEUED)
        raise OSError("Injected initial ledger write error.")

    monkeypatch.setattr(OfflineComparison, "_write", fail_write)
    code, _, error = qw2_lab.compare(capsys)
    assert code != 0
    with qw2_lab.jobs() as jobs:
        [parent] = jobs.list()
        assert parent.state == JobState.FAILED
        assert parent.error is not None and parent.error.code == "INTERNAL"
        assert "ledger" in parent.error.message and parent.error.message in error
        assert parent.result_ref is None
        lab = open_lab_compare(qw2_lab.root, jobs=jobs)
        assert lab.cancel(parent.job_id) == parent
        assert jobs.get(parent.job_id) == parent
    assert not qw2_lab.q4_calls and not qw2_lab.lifecycle


@pytest.mark.parametrize("state", ["SUCCEEDED", "INTERRUPTED"])
def test_qw2_cancel_finished_parent_returns_receipt(make_qw2, capsys, monkeypatch, state):
    def no_runner_cancel(*args, **kwargs):
        pytest.fail("runner.cancel")

    def check(lab, jobs, parent_id):
        offline = open_lab_compare(lab.root, jobs=jobs)._offline
        ledger_path = offline._path(parent_id)
        before_row = jobs.get(parent_id)
        before_ledger = ledger_path.read_bytes()
        monkeypatch.setattr(ExperimentRunner, "cancel", no_runner_cancel)
        receipt = open_lab_compare(lab.root, jobs=jobs).cancel(parent_id)
        assert receipt == before_row
        assert jobs.get(parent_id) == before_row
        assert ledger_path.read_bytes() == before_ledger

    if state == "SUCCEEDED":
        lab = make_qw2()
        parent_id = completed_comparison(lab, capsys)["job_id"]
        with lab.jobs() as jobs:
            assert jobs.get(parent_id).state == JobState.SUCCEEDED
            check(lab, jobs, parent_id)
        return

    lab = make_qw2(models=False)
    spec = _web_comparison_spec()
    monkeypatch.setattr(OfflineComparison, "_prepare", lambda self, supplied, parent: (None, (), {}))
    with lab.jobs() as jobs, _hold_comparison_workers(monkeypatch) as workers:
        runner = open_lab_compare(lab.root, jobs=jobs)._offline
        parent_id = runner.start(spec)["job_id"]
        jobs.claim(parent_id)
        jobs.reconcile_startup()
        workers[0].pending = False
        assert jobs.get(parent_id).state == JobState.INTERRUPTED
        check(lab, jobs, parent_id)


def test_qw2_history_skips_corrupt_ledger(make_qw2, capsys):
    lab = make_qw2()
    valid_id = completed_comparison(lab, capsys)["job_id"]
    with lab.jobs() as jobs:
        offline = open_lab_compare(lab.root, jobs=jobs)._offline
        for index, damage in enumerate((b"{", b"{}")):
            bad = jobs.submit(
                JobKind.EXPERIMENT, f"bad-{index}", {"qw2": {"row_ids": []}}, ResourceRequest(),
            )
            offline._path(bad.job_id).write_bytes(damage)
        history = offline.history(None)
        assert history["skipped"] == 2
        assert [run["job_id"] for run in history["runs"]] == [valid_id]


@pytest.mark.parametrize("reasoning, trailing", [
    pytest.param("", "", id="empty-block"),
    pytest.param("Dana is the entity.", "", id="reasoning-only"),
    pytest.param("Dana is the entity.", "Dana", id="reasoning-with-answer"),
])
def test_qw2_control_markers_record_error_and_block_manifest(qw2_lab, capsys, reasoning, trailing):
    qw2_lab.generation_chunks[5] = ("<thi", f"nk>{reasoning}</thi", f"nk>{trailing}")
    _assert_unusable_extraction(qw2_lab, capsys)


def test_qw2_punctuation_records_error_and_blocks_manifest(qw2_lab, capsys):
    qw2_lab.generation_chunks[5] = ("...",)
    qw2_lab.generation_chunks[6] = ("서울",)
    qw2_lab.generation_chunks[7] = ("١",)
    _assert_unusable_extraction(qw2_lab, capsys)


def _assert_unusable_extraction(qw2_lab, capsys):
    destination = qw2_lab.root / "manifest.json"
    code, result, error = qw2_lab.compare(capsys, "--export-manifest", str(destination))
    assert result is not None, error
    rows = qw2_lab.report(capsys, result["job_id"])
    sample, _ = source_sample()
    assert len(rows) == 80 and qw2_lab.completed_generations == 20
    [failure] = [row for row in rows if row["status"] == "ERROR"]
    assert (failure["profile_id"], failure["case_id"]) == ("llm-extract", sample.row_ids[4])
    assert failure["output_ref"] is None
    assert code != 0 and result["partial"] is True and result["coverage"]["completed"] == 79
    assert not destination.exists()


def test_qw2_partial_counts_missing_rows_against_planned_total(make_qw2, monkeypatch):
    """T-C4: a succeeded arm with fewer rows than cases keeps the run partial."""
    lab = make_qw2(models=False)
    cases = [f"case-{number}" for number in range(10)]
    row_counts = {"lexical": 7, "e5-small": 10, "e5-large": 10}
    with lab.jobs() as jobs:
        runner = open_lab_compare(lab.root, jobs=jobs)._offline
        parent = runner._submit({"row_ids": cases})
        slots = []
        evidence = {}
        for arm, count in row_counts.items():
            child = jobs.submit(JobKind.EXPERIMENT, f"child-{arm}", {"arm": arm}, ResourceRequest())
            claim = jobs.claim(child.job_id)
            jobs.transition(child.job_id, claim.fence, JobState.SUCCEEDED)
            slots.append({"arm_id": arm, "job_id": child.job_id, "error": None})
            evidence[child.job_id] = [
                CaseResult(case_id=case, profile_id=arm, status="PASS", output_ref=f"{arm}/{case}.json")
                for case in cases[:count]
            ]
        runner._write(parent.job_id, {"identity": None, "arms": slots})
        monkeypatch.setattr(runner.runner, "read_evidence", lambda job_id: evidence[job_id])

        result = runner.status(parent.job_id)

    assert result["partial"] is True
    assert result["coverage"]["total"] == 30
    assert result["coverage"]["completed"] == 27


def test_qw2_unexpected_worker_error_fails_parent_and_releases_slot(make_qw2, monkeypatch):
    """T-C5: a non-LabError failure in the worker still ends the parent job."""
    lab = make_qw2(models=False)
    spec = _web_comparison_spec()

    def explode(self, supplied, parent=None):
        raise RuntimeError("Injected unexpected worker error.")

    monkeypatch.setattr(OfflineComparison, "_prepare", explode)
    with lab.jobs() as jobs, _hold_comparison_workers(monkeypatch) as workers:
        runner = open_lab_compare(lab.root, jobs=jobs)._offline
        first = runner.start(spec)
        [worker] = workers
        worker.run()

        parent = jobs.get(first["job_id"])
        assert parent.state == JobState.FAILED
        assert parent.error is not None and parent.error.code == "INTERNAL"

        retry = runner.start(spec)
        assert retry["state"] in ("PLANNED", "QUEUED")
        assert len(workers) == 2 and workers[1].pending
