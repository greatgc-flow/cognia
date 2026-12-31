"""Composition root for the local lab and its real adapters."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
import tomllib
from importlib import metadata
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from threading import Condition
from uuid import uuid4

from huggingface_hub import constants

from cognia.application import evidence_config, schema_refusal
from cognia.application.facade import classified_storage_text
from cognia.application.lab_service import (
    LabService, UnwrittenEnd, _StoreCancel, _err, _guard, _safe_card, log, unexpected_end,
)
from cognia.application.models import DoctorCheck, DoctorReport, InspectResult, PlanSelection, VariantInfo
from cognia.application.policy_config import (
    PolicyConfig, PolicyConfigError, parse_policy_slo_config, service_config_path,
)
from cognia.application.ports import ProgressFn
from cognia.application.redact import redact, redact_info
from cognia.application.refs import parse_ref
from cognia.compiler.wiki import WikiMaintenancePlan, plan_wiki_maintenance
from cognia.contracts.lab import (
    CancelToken, Compatibility, DownloadPlan, Engine, EngineId, ErrorInfo, HostCapabilities, HubCatalog,
    InstalledArtifact, JobKind, JobReceipt, JobState, LabError, ModelProfile, PinnedRepo, PlannedFile,
    RepoRef, ResourceRequest, canonical_digest,
)
from cognia.contracts.ports import NotFound
from cognia.domain.review import validate_review
from cognia.lab.artifacts.hub import HfHubCatalog
from cognia.lab.artifacts.install import HttpsFetcher, install
from cognia.lab.artifacts.planner import (
    ADAPTER_VERSION, EMBEDDING_INDEX, EMBEDDING_REPOS, EMBEDDING_WEIGHTS,
    build_plan, discover_variants, embedding_variants,
)
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore, check_cancelled
from cognia.lab.engines._common import requires_projector
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.lab.engines.runtime_bundle import RuntimeSource, read_bundles, select_bundle
from cognia.lab.engines.transformers_engine import TransformersEngine
from cognia.runtime.admission import ResourceAdmission, Verdict
from cognia.runtime.jobs import SQLiteJobStore
from cognia.storage.faults import storage_fault
from cognia.storage.migrations import SchemaNewer
from cognia.storage.namespace import NamespaceBusy, open_namespace, prepare_data_root
from cognia.system.host import SystemHostProbe


_EMBEDDINGS = {
    "e5-small": ("intfloat/multilingual-e5-small", "mean", 384, '{"passage":"passage: ","query":"query: "}'),
    "e5-large": ("intfloat/multilingual-e5-large", "mean", 1024, '{"passage":"passage: ","query":"query: "}'),
}
_EXTRACT_REPO = "unsloth/Qwen3-1.7B-GGUF"
_EXTRACT_DEVICE = "cuda:0+cpu"
_LICENSES = frozenset({"apache-2.0", "mit"})
_ARM_PROFILE_FIELDS = {"context_tokens", "params", "gpu_layers"}
_PIN_KEYS = frozenset({
    "profile_id", "artifact_id", "repo_id", "revision", "license", "asset_sha256", "engine", "task",
    "entry_file", "quantization", "tokenizer", "pooling", "prefix", "normalize", "dimensions", "device", "runtime",
})


def _arm_profile(artifact_id: str, repo: PinnedRepo, files: Sequence[PlannedFile]) -> ModelProfile | None:
    if repo.kind != "model":
        return None
    for profile_id, (repo_id, _, _, _) in _EMBEDDINGS.items():
        if repo.repo_id == repo_id:
            return ModelProfile(profile_id=profile_id, artifact_id=artifact_id, engine="transformers", task="embedding")
    if repo.repo_id == _EXTRACT_REPO:
        for variant in discover_variants(files):
            if (variant.quantization == "Q4_K_M" and variant.compatibility.status == "SUPPORTED"
                    and {file.path for file in variant.files} == {file.path for file in files}):
                entry = variant.files[0].path
                if re.fullmatch(r"Qwen3-1\.7B-Q4_K_M(?:-00001-of-\d{5})?\.gguf", entry):
                    return ModelProfile(profile_id="llm-extract", artifact_id=artifact_id, engine="llama.cpp",
                                        entry_file=entry, quantization="Q4_K_M")
    return None


def resolve_arm_engine(profile: ModelProfile, artifact: InstalledArtifact, *,
                       data_root: Path, device: str) -> Engine:
    if not artifact.pinned:
        raise _err("UNPINNED", "load", "The comparison artifact must be pinned.")
    expected = _arm_profile(artifact.artifact_id, artifact.repo, artifact.files)
    if expected is None or profile.model_dump(exclude=_ARM_PROFILE_FIELDS) != expected.model_dump(
        exclude=_ARM_PROFILE_FIELDS
    ):
        raise _err("UNSUPPORTED", "load", "The artifact does not match the comparison profile.")
    if profile.task == "embedding" and device == "cpu":
        _, pooling, dimensions, _ = _EMBEDDINGS[profile.profile_id]
        return TransformersEngine(data_root, cpu_embedding=(pooling, dimensions))
    if profile.task != "chat" or device != _EXTRACT_DEVICE or profile.gpu_layers == 0:
        raise _err("UNSUPPORTED", "load", "The comparison profile requires its pinned device.")
    bundle = read_bundles()["cuda13"]
    binary = bundle.installed(data_root.resolve()) if bundle.release.tag == "b13171" else None
    if binary is None:
        raise _err("ENGINE_MISSING", "load", "The pinned b13171 CUDA runtime is unavailable.")
    probe = SystemHostProbe(data_root)

    def gpu_zero() -> HostCapabilities:
        caps = probe.probe()
        return caps.model_copy(update={"gpus": tuple(gpu for gpu in caps.gpus
                                                     if gpu.backend == "cuda" and gpu.index == 0)})

    return LlamaCppEngine(data_root, binary, bundle.release.tag, variant=bundle.release.variant, host=gpu_zero)


def _inventory_digest(files: Sequence[PlannedFile]) -> str:
    if not files or len({file.path for file in files}) != len(files) or any(not file.sha256 for file in files):
        raise _err("INTEGRITY_FAILED", "pins", "The registered inventory is incomplete or ambiguous.")
    return canonical_digest([{"path": f.path, "size": f.size, "sha256": f.sha256}
                             for f in sorted(files, key=lambda f: f.path)])


def runtime_label(hf: bool) -> str:
    if not hf:
        return "llama.cpp/b13171"

    def installed(name: str) -> str:
        try:
            return metadata.version(name) or "unknown"
        except metadata.PackageNotFoundError:
            return "unknown"

    return f"transformers/{installed('transformers')}+torch/{installed('torch')}"


def _pin_record(profile: ModelProfile, artifact: InstalledArtifact, license_id: str) -> dict[str, str]:
    asset = _inventory_digest(artifact.files)
    hf = profile.task == "embedding"
    runtime = runtime_label(hf)
    if "unknown" in runtime:
        raise _err("INTEGRITY_FAILED", "pins", "The transformers or torch version cannot be determined.")
    _, pooling, dimensions, prefix = _EMBEDDINGS.get(profile.profile_id, ("", "none", "none", ""))
    return {
        "profile_id": profile.profile_id, "artifact_id": artifact.artifact_id, "repo_id": artifact.repo.repo_id,
        "revision": artifact.repo.commit, "license": license_id, "asset_sha256": asset,
        "engine": profile.engine, "task": profile.task, "entry_file": profile.entry_file or "",
        "quantization": profile.quantization or "", "pooling": pooling, "prefix": prefix,
        "tokenizer": _inventory_digest([f for f in artifact.files if f.role == "tokenizer"]) if hf else asset,
        "normalize": "true" if hf else "none", "dimensions": str(dimensions),
        "device": "cpu" if hf else _EXTRACT_DEVICE, "runtime": runtime,
    }


def _pin_path(blobs: BlobStore, profile_id: str) -> Path:
    if profile_id not in _EMBEDDINGS and profile_id != "llm-extract":
        raise _err("UNPINNED", "pins", "There is no pin for this comparison profile.")
    return blobs.child(blobs.root, f"qw2/pins/{profile_id}.json")


def _replace_arm_pin(blobs: BlobStore, path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = blobs.child(path.parent, f".{uuid4().hex}.tmp")
    stream = temp.open("xb")
    try:
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(blobs.checked(temp), blobs.checked(path))
    except Exception:
        blobs.checked(temp).unlink(missing_ok=True)
        raise


def read_arm_pins(data_root: Path, profile_id: str) -> dict[str, str]:
    root = data_root.absolute()
    if not root.is_dir():
        raise _err("UNPINNED", "pins", "There is no pin for this comparison profile.")
    blobs = BlobStore(root)
    path = _pin_path(blobs, profile_id)
    try:
        def unique_object(pairs: list[tuple[str, str]]) -> dict[str, str]:
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("Duplicate pin fields.")
            return obj

        record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except FileNotFoundError:
        raise _err("UNPINNED", "pins", "There is no pin for this comparison profile.") from None
    except (OSError, ValueError, RecursionError):
        raise _err("INTEGRITY_FAILED", "pins", "The comparison pin is unreadable.") from None
    if not isinstance(record, dict) or not _PIN_KEYS <= record.keys():
        raise _err("UNPINNED", "pins", "The comparison pin is incomplete.")
    if any(not isinstance(value, str) for value in record.values()) or record["license"] not in _LICENSES:
        raise _err("INTEGRITY_FAILED", "pins", "The comparison pin has invalid fields.")
    registry = SQLiteArtifactRegistry(blobs)
    try:
        artifact = registry.get(record["artifact_id"])
    except LabError as exc:
        if exc.info.code != "NOT_FOUND":
            raise
        raise _err("INTEGRITY_FAILED", "pins", "The comparison artifact is no longer registered.") from None
    if not artifact.pinned:
        raise _err("UNPINNED", "pins", "The comparison artifact is no longer pinned.")
    profile = _arm_profile(artifact.artifact_id, artifact.repo, artifact.files)
    if profile is not None and profile.profile_id == profile_id and record["runtime"] == "transformers":
        raise _err("INTEGRITY_FAILED", "pins", "The comparison pin predates version pinning; re-run install to refresh the pin.")
    if profile is None or profile.profile_id != profile_id or record != _pin_record(profile, artifact, record["license"]):
        raise _err("INTEGRITY_FAILED", "pins", "The comparison pin differs from the registered artifact.")
    # B1 retains the planned ordering and marks hashes computed during acquisition as local.
    # Rebuild the consent identity to check the recorded license against that original plan.
    files = tuple(f.model_copy(update={"sha256": None, "digest_source": "none"})
                  if f.digest_source == "local" else f for f in artifact.files)
    if artifact.artifact_id != artifact.plan_digest or not any(
        DownloadPlan(repo=artifact.repo, files=files, license=record["license"], gated=gated,
                     engine=profile.engine, adapter_version=ADAPTER_VERSION).plan_digest == artifact.plan_digest
        for gated in (False, True)
    ):
        raise _err("INTEGRITY_FAILED", "pins", "The comparison pin differs from the approved acquisition plan.")
    registry._validate_files(artifact)
    return record


class _EngineSet:
    def __init__(self, *engines: Engine) -> None:
        self._engines: dict[str, Engine] = {engine.engine_id: engine for engine in engines}

    def all(self) -> list[Engine]:
        return list(self._engines.values())

    def get(self, engine_id: str) -> Engine | None:
        return self._engines.get(engine_id)


class _Host:
    def __init__(self, system: SystemHostProbe, cuda: str | None) -> None:
        self.system = system
        self.cuda = cuda
        self.engine: Engine | None = None
        self.transformers: Engine | None = None

    def snapshot(self, caps: HostCapabilities) -> HostCapabilities:
        engines = {**caps.engines, "llama.cpp": (self.engine.version() if self.engine else None) or "missing"}
        engines["transformers"] = (self.transformers.version() if self.transformers else None) or "missing"
        if self.cuda:
            engines["cuda"] = self.cuda
        return caps.model_copy(update={"engines": engines, "online": False if constants.HF_HUB_OFFLINE else caps.online})

    def probe(self) -> HostCapabilities:
        return self.snapshot(self.system.probe())


def _cuda_version(caps: HostCapabilities) -> str | None:
    if "cuda" in caps.engines:
        return caps.engines["cuda"]
    if not any(gpu.backend == "cuda" for gpu in caps.gpus):
        return None
    try:
        info = subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=5, check=False, shell=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _parse_cuda_version(info.stdout) if info.returncode == 0 else None


def _parse_cuda_version(text: str) -> str | None:
    """nvidia-smi header: 'CUDA Version: X.Y' (<= 590 drivers) or 'CUDA UMD Version: X.Y' (610+)."""
    match = re.search(r"CUDA[ \t]+(?:UMD[ \t]+)?Version[ \t]*:[ \t]*(\d+\.\d+)", text)
    return match[1] if match else None


class _Planner:
    def __init__(self, blobs: BlobStore, host: _Host) -> None:
        self.blobs, self.host = blobs, host

    def __call__(self, catalog: HubCatalog, ref: RepoRef, *, paths: Sequence[str], engine: EngineId) -> DownloadPlan:
        repo = PinnedRepo(kind=ref.kind, repo_id=ref.repo_id, commit=ref.revision)
        # D1 groups GGUFs with repository metadata. Resolve that selection to the B1
        # variant that owns the weights and required GGUF companions.
        selected = {path for path in paths if path.lower().endswith(".gguf")}
        card = catalog.card(repo)
        variants = discover_variants(catalog.list_files(repo),
                                     requires_mmproj=requires_projector(card))
        match = next((variant for variant in variants if variant.compatibility.engine == engine
                      and {file.path for file in variant.files} == selected), None)
        if match is None:
            raise LabError(ErrorInfo(code="UNSUPPORTED", stage="plan", retryable=False,
                                     message="Select one complete GGUF variant."))
        plan = build_plan(catalog, repo, self.blobs, self.host.probe(), selection=match.key).plan
        if plan is None:
            raise LabError(ErrorInfo(code="UNSUPPORTED", stage="plan", retryable=False,
                                     message="The selected GGUF variant is incomplete."))
        return plan.model_copy(update={"license": redact(plan.license)[:2000]}) if plan.license else plan


class _MetadataRead:
    def cancelled(self) -> bool:
        return False


class _Jobs(SQLiteJobStore):
    def __init__(self, path: Path, caps: HostCapabilities, *, gpu_generation: bool,
                 disk_free_floor_bytes: int,
                 probe: Callable[[], HostCapabilities] | None = None) -> None:
        super().__init__(path)
        self._admission = ResourceAdmission(caps, disk_free_floor_bytes=disk_free_floor_bytes, probe=probe)
        self._gate = Condition()
        self._gpu_generation = gpu_generation
        self._ownership: ExitStack | None = None

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self._ownership is not None:
                self._ownership.close()

    def submit(self, kind: JobKind, idempotency_key: str, request: dict, resources: ResourceRequest) -> JobReceipt:
        if kind == JobKind.GENERATE and not self._gpu_generation:
            resources = resources.model_copy(update={"gpu_exclusive": False})
        return super().submit(kind, idempotency_key, request, resources)

    def claim(self, job_id: str) -> JobReceipt:
        self._admission.refresh()
        req = self.resources(job_id)
        with self._gate:
            while self.get(job_id).state in (JobState.PLANNED, JobState.QUEUED):
                decision = self._admission.admit(job_id, req)
                if decision.verdict == Verdict.QUEUE:
                    self._gate.wait()
                    continue
                try:
                    receipt = super().claim(job_id)
                except Exception:  # nothing was committed: a lease left behind would queue later jobs for good
                    self._admission.release(job_id)
                    self._gate.notify_all()
                    raise
                if decision.verdict == Verdict.REJECT:
                    assert decision.error is not None
                    try:
                        self.transition(job_id, receipt.fence, JobState.FAILED, error=decision.error)
                    except Exception as exc:
                        raise UnwrittenEnd(receipt.fence, JobState.FAILED, decision.error) from exc
                    raise LabError(decision.error)
                return receipt
            return super().claim(job_id)

    def release(self, job_id: str) -> None:
        with self._gate:
            self._admission.release(job_id)
            self._gate.notify_all()

    def request_cancel(self, job_id: str) -> JobReceipt:
        with self._gate:
            receipt = super().request_cancel(job_id)
            self._gate.notify_all()
            return receipt

    def transition(self, job_id: str, fence: int, dst: JobState, *, error: ErrorInfo | None = None,
                   result_ref: str | None = None) -> JobReceipt:
        with self._gate:
            receipt = super().transition(job_id, fence, dst, error=error, result_ref=result_ref)
            self._admission.on_state(receipt)
            self._gate.notify_all()
            return receipt


class _Installer:
    def __init__(self, registry: SQLiteArtifactRegistry, fetcher: HttpsFetcher) -> None:
        self.registry, self.fetcher = registry, fetcher

    def install(self, plan: DownloadPlan, progress: ProgressFn, cancel: CancelToken) -> InstalledArtifact:
        raise LabError(ErrorInfo(code="INTERNAL", stage="install", retryable=False,
                                 message="Use run(); the wired service installs through _Publication."))

    def run(self, plan: DownloadPlan, progress: ProgressFn, cancel: CancelToken, *, job_id: str,
            registry: SQLiteArtifactRegistry) -> InstalledArtifact:
        return install(plan, plan.plan_digest, self.registry.store, registry, self.fetcher, cancel,
                       job_id=job_id, progress=progress)


class _Publication(SQLiteArtifactRegistry):
    def __init__(self, registry: SQLiteArtifactRegistry, jobs: _Jobs, job_id: str, fence: int,
                 cancel: CancelToken, *, complete: bool) -> None:
        super().__init__(registry.store)
        self._jobs, self._job_id, self._fence, self._cancel = jobs, job_id, fence, cancel
        self._complete = complete

    def publish(self, artifact_id: str, materialize: Callable[[], InstalledArtifact]) -> InstalledArtifact:
        # B1 calls this for both lookup and final publication. The jobs gate is not held:
        # hashing and fsync of large files must not block Stop or other jobs.
        check_cancelled(self._cancel)
        artifact = super().publish(artifact_id, materialize)
        if self._complete:
            try:
                self._jobs.update(self._job_id, self._fence, stage="registered")
                self._jobs.transition(self._job_id, self._fence, JobState.SUCCEEDED, result_ref=artifact.artifact_id)
            except LabError:
                # Stop after the registry commit: the registration stands and the caller ends CANCELLED.
                # Only CANCEL_REQUESTED may be swallowed; FAILED/INTERRUPTED must still surface.
                if self._jobs.get(self._job_id).state is not JobState.CANCEL_REQUESTED:
                    raise
        return artifact


class _WiredLabService(LabService):
    store: _Jobs
    registry: SQLiteArtifactRegistry
    installer: _Installer
    validate_review: Callable[..., str]
    plan_wiki_maintenance: Callable[..., WikiMaintenancePlan]
    runtime_damage: str | None = None

    def doctor(self) -> DoctorReport:
        report = super().doctor()
        if not self.runtime_damage:
            return report
        checks = []
        for check in report.checks:
            if check.id == "engine":
                check = DoctorCheck(
                    id=check.id, ok=check.ok,
                    message=f"{check.message} The llama.cpp runtime {self.runtime_damage} is damaged "
                            "(receipt present, files missing).",
                    action=check.action or "Run the install command (--install-runtime) to repair it.")
            checks.append(check)
        return report.model_copy(update={"checks": tuple(checks)})

    def _compat(self, files: list[PlannedFile], card: dict) -> Compatibility:
        # Ordinary acquisition uses the GGUF planner. Approved embedding
        # repositories use their own inventory and compatibility checks.
        engine = self.engines.get("llama.cpp")
        assert engine is not None
        return engine.compatibility(files, card)

    def _inspect_embedding(self, ref: RepoRef) -> tuple[InspectResult, dict[str, object]]:
        repo = self.catalog.resolve(ref)
        files = self.catalog.list_files(repo)
        card = _safe_card(self.catalog.card(repo))
        indexes: dict[str, object] = {}
        if all(file.path != EMBEDDING_WEIGHTS for file in files):
            index = next((file for file in files if file.path == EMBEDDING_INDEX), None)
            if index is not None:
                indexes[index.path] = self.installer.fetcher.inspect_index(repo, index, _MetadataRead())
        variants = []
        for variant in embedding_variants(files, indexes):
            compat = variant.compatibility
            if compat.status == "SUPPORTED":
                engine = self.engines.get("transformers")
                assert engine is not None
                compat = engine.compatibility(list(variant.files), card)
                if compat.status == "SUPPORTED":
                    issue = TransformersEngine.embedding_tokenizer_issue({file.path for file in variant.files})
                    if issue is not None:
                        compat = Compatibility(status="UNSUPPORTED", engine="transformers", reasons=(issue,))
            variants.append(VariantInfo(variant_id=variant.key, label=variant.key, files=variant.files,
                                        total_bytes=sum(file.size for file in variant.files), compatibility=compat,
                                        recommended=compat.status == "SUPPORTED"))
        compat = variants[0].compatibility if variants else Compatibility(
            status="UNSUPPORTED", engine="transformers", reasons=("No complete embedding variant.",))
        return InspectResult(ref=ref, repo=repo, card=card, variants=tuple(variants), compatibility=compat), indexes

    @_guard
    def inspect(self, ref_text: str) -> InspectResult:
        ref = parse_ref(ref_text)
        if ref.kind == "model" and ref.repo_id in EMBEDDING_REPOS:
            info, _ = self._inspect_embedding(ref)
            return info
        return super().inspect(ref_text)

    @_guard
    def plan(self, ref_text: str, selection: PlanSelection | None = None) -> DownloadPlan:
        ref = parse_ref(ref_text)
        if ref.kind != "model" or ref.repo_id not in EMBEDDING_REPOS:
            return super().plan(ref_text, selection)
        info, indexes = self._inspect_embedding(ref)
        sel = selection or PlanSelection()
        chosen = next((v for v in info.variants if v.recommended
                       and (sel.variant is None or v.variant_id == sel.variant)), None)
        if chosen is None:
            raise _err("UNSUPPORTED", "plan", "Select a complete supported embedding variant.")
        if sel.files is not None and (len(sel.files) != len(chosen.files)
                                      or set(sel.files) != {file.path for file in chosen.files}):
            raise _err("BAD_REQUEST", "plan", "Select the exact files from the embedding variant.")
        host = self.host.probe()
        preview = build_plan(self.catalog, info.repo, self.registry.store, host,
                             selection=chosen.variant_id, indexes=indexes)
        plan = preview.plan
        if plan is None or plan.files != chosen.files:
            raise _err("INTEGRITY_FAILED", "plan", "The pinned embedding inventory changed during planning.")
        # The approved embedding inventory has one CPU variant. B1 only
        # recommends it when it fits and the runtime is available.
        if preview.recommended is None and host.engines.get(plan.engine) != "missing":
            raise _err("INSUFFICIENT_MEMORY", "plan", "The embedding estimate exceeds available RAM.", retryable=True)
        plan = plan.model_copy(update={"license": info.card.get("license")})
        with self._lock:
            self._plans[plan.plan_digest] = plan
        return plan

    def default_profile(self, artifact_id: str) -> ModelProfile:
        artifact = self.registry.get(artifact_id)
        if artifact.repo.kind == "model" and artifact.repo.repo_id in EMBEDDING_REPOS:
            raise _err("UNSUPPORTED", "load", "This model is reserved for embedding.")
        return super().default_profile(artifact_id)

    def _claim_to_end(self, job_id: str) -> JobReceipt:
        # Past admission: a claim that only ends the job needs no resources and must not wait for them.
        return SQLiteJobStore.claim(self.store, job_id)

    def _release_job(self, job_id: str) -> None:
        self.store.release(job_id)

    def _run_install(self, job_id: str, plan: DownloadPlan, fence: int) -> None:
        # B1 owns verified publication. The base worker is for stage-only installers.
        cancel = _StoreCancel(self.store, job_id, fence)

        def progress(stage: str, done: int, total: int | None) -> None:
            if stage != "registered":
                self.store.update(job_id, fence, stage=stage, progress_bytes=done, total_bytes=total)

        try:
            profile = _arm_profile(plan.plan_digest, plan.repo, plan.files)
            license_id = plan.license
            needs_pin = profile is not None and profile.engine == plan.engine and license_id in _LICENSES
            publication = _Publication(self.registry, self.store, job_id, fence, cancel, complete=not needs_pin)
            # Stage under the plan digest so a retry with a new key resumes the same partial.
            artifact = self.installer.run(plan, progress, cancel, job_id=plan.plan_digest, registry=publication)
            # Not a bare check: cancelled() is also true for SUCCEEDED and would turn every success into CANCELLED.
            if self.store.get(job_id).state is JobState.CANCEL_REQUESTED:
                check_cancelled(cancel)
            if needs_pin:
                assert profile is not None and license_id is not None
                # Registration has committed. A failed companion can be retried
                # against this view without entering B1's materialization cleanup.
                with self.store._gate:
                    check_cancelled(cancel)
                    artifact = self.registry.set_pinned(artifact.artifact_id, True)
                    profile = profile.model_copy(update={"artifact_id": artifact.artifact_id})
                    blobs = self.registry.store
                    path = _pin_path(blobs, profile.profile_id)
                    record = _pin_record(profile, artifact, license_id)
                    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    self.store.update(job_id, fence, stage="registered")
                    try:
                        prior = path.read_bytes()
                    except FileNotFoundError:
                        backup = None
                    else:
                        backup = blobs.child(path.parent, f".{uuid4().hex}.bak")
                        _replace_arm_pin(blobs, backup, prior)
                    try:
                        _replace_arm_pin(blobs, path, payload)
                    except Exception:
                        if backup is not None:
                            blobs.checked(backup).unlink()
                        raise
                    try:
                        self.store.transition(job_id, fence, JobState.SUCCEEDED, result_ref=artifact.artifact_id)
                    except Exception:
                        # Restore the selection using the staged bytes even if
                        # the job write failed because the disk is full.
                        if backup is None:
                            blobs.checked(path).unlink()
                        else:
                            os.replace(blobs.checked(backup), blobs.checked(path))
                        raise
                    else:
                        if backup is not None:
                            blobs.checked(backup).unlink()
        except LabError as exc:
            if cancel.cancelled():
                self._finish(job_id, fence, JobState.CANCELLED)
            else:
                self._finish(job_id, fence, JobState.FAILED, redact_info(exc.info))
        except Exception as exc:
            log.error("install job %s failed: %s", job_id, type(exc).__name__)
            self._finish(job_id, fence, JobState.FAILED, unexpected_end(exc))
        # Success leaves nothing in staging; failure and Stop keep the partial. Decide by job state:
        # the "already registered" path raises after the job has SUCCEEDED (cancelled() is true then).
        if self.store.get(job_id).state is JobState.SUCCEEDED:
            self.registry.store.discard_staging(plan.plan_digest)


STAGING_TTL_SECONDS = 7 * 24 * 3600.0


def _sweep_staging(blobs: BlobStore, jobs: _Jobs) -> None:
    """Startup cleanup of idle staging keys; plans of unfinished download jobs are kept."""
    try:
        keep = set()
        for receipt in jobs.list(active_only=True, limit=1000):
            digest = jobs.request(receipt.job_id).get("plan_digest")
            if isinstance(digest, str):
                keep.add(digest)
        removed = blobs.sweep_staging(now=time.time(), max_age=STAGING_TTL_SECONDS, keep=frozenset(keep))
        if removed:
            log.info("staging sweep removed %d idle download folders", len(removed))
    except Exception as exc:  # cleanup must never stop the service from starting
        log.warning("staging sweep skipped: %s", type(exc).__name__)


_STORAGE_STARTUP_ACTIONS = {
    "full": "Free space on the drive, then start again.",
    "io": "Check the drive, then start again.",
    "locked": "Close the program using the file, then start again.",
    "damaged": "Check or restore the database, then start again.",
}


def storage_error(exc: NotFound | OSError | sqlite3.Error | SchemaNewer) -> LabError:
    if isinstance(exc, SchemaNewer):
        return LabError(ErrorInfo(
            code="STORAGE_UNAVAILABLE", stage="startup", retryable=False,
            message=schema_refusal.message(saved=exc.saved, kb=False),
        ))
    if isinstance(exc, NamespaceBusy):
        return LabError(ErrorInfo(
            code="BUSY", stage="request", retryable=True,
            message=("Cognia is already running on this data root "
                     "(another cognia command or cognia web). Close it, then retry."),
            action="Close the other cognia window, or use a different --data-root.",
        ))
    kind = storage_fault(exc)
    message = classified_storage_text(exc)
    if kind is not None and message is not None:
        return LabError(ErrorInfo(
            code="STORAGE_UNAVAILABLE", stage="startup", retryable=True,
            message=message, action=_STORAGE_STARTUP_ACTIONS[kind],
        ))
    return LabError(ErrorInfo(
        code="STORAGE_UNAVAILABLE", stage="startup", retryable=False,
        message="Private storage is unavailable.",
        action="Use the default --data-root under your user profile or fix private directory permissions.",
    ))


def read_service_document(source: Path | None) -> dict:
    if source is None:
        return {}
    try:
        with source.open("rb") as stream:
            return tomllib.load(stream)
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise PolicyConfigError("INVALID_CONFIG_SYNTAX", "Invalid service TOML") from None


def _bind_policy(service: evidence_config._LocalEvidenceConfig | _WiredLabService, policy: PolicyConfig) -> None:
    configured = policy.approval_ttl_max_seconds

    def bound_validate_review(*args: object, max_approval_ttl_seconds: int | None = None, **kwargs: object) -> str:
        cap = configured
        if max_approval_ttl_seconds is not None:
            if type(max_approval_ttl_seconds) is not int or max_approval_ttl_seconds < 1:
                raise ValueError("NONCANONICAL")
            cap = max_approval_ttl_seconds if cap is None else min(cap, max_approval_ttl_seconds)
        return validate_review(*args, max_approval_ttl_seconds=cap, **kwargs)  # type: ignore[arg-type]

    service.validate_review = bound_validate_review
    service.plan_wiki_maintenance = partial(plan_wiki_maintenance, cooldown_seconds=policy.wiki_cooldown_seconds)


def _service_config_locations(location: Path, data_root: Path) -> tuple[Path, Path]:
    given, resolved = Path(os.path.abspath(location)), evidence_config.resolve_config_path(location)
    roots = (Path(os.path.abspath(data_root)), evidence_config.resolve_config_path(data_root))
    if any(path.is_relative_to(root) for path in (given, resolved) for root in roots):
        raise PolicyConfigError("CONFIG_LOCATION", "Service TOML must be outside the data root")
    return given, resolved


def load_evidence_config(data_root: Path) -> evidence_config._LocalEvidenceConfig | None:
    location = service_config_path()
    if location is None:
        return None
    try:
        requested = evidence_config.resolve_config_path(data_root)
        locations = _service_config_locations(location, data_root)
    except (OSError, RuntimeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        return None
    try:
        document = read_service_document(locations[1])
    except OSError as exc:
        if storage_fault(exc):
            raise
        return None
    settings = parse_policy_slo_config(document)
    config = evidence_config.provision(
        requested, locations, document.get("evidence", []), settings.slo,
        max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds,
    )
    if config is not None:
        _bind_policy(config, settings.policy)
    return config


def build_service(data_root: Path | str, *, install_llama: bool = False,
                  runtime_archives: Path | None = None) -> _WiredLabService:
    """Build the local service. Runtime acquisition requires an explicit install request."""
    requested = Path(data_root)
    try:
        location = service_config_path()
        if location is not None:
            _, location = _service_config_locations(location, requested)
        document = read_service_document(location)
    except OSError as exc:
        if storage_fault(exc):
            raise storage_error(exc) from None
        raise
    settings = parse_policy_slo_config(document)
    with ExitStack() as ownership:
        try:
            root = prepare_data_root(requested.absolute())
            # The lab claims its own folder, so the data root stays free for CLI commands.
            lab = prepare_data_root(root / "lab")
        except (NotFound, OSError) as exc:
            raise storage_error(exc) from None
        name = "lab2:" + os.path.normcase(str(root))
        try:
            ownership.enter_context(open_namespace(
                name, authorities=[(name, lab / "publication.sqlite")], import_roots={},
            ))
            disk_floor = settings.slo.disk_free_floor_bytes
            disk_options = {"disk_free_floor_bytes": disk_floor} if disk_floor else {}
            service = _build_owned_service(BlobStore(root), install_llama, runtime_archives, **disk_options)
            _bind_policy(service, settings.policy)
        except NamespaceBusy:
            raise
        except (NotFound, SchemaNewer) as exc:
            raise storage_error(exc) from None
        except (OSError, sqlite3.Error) as exc:
            if storage_fault(exc):
                raise storage_error(exc) from None
            raise
        # Keep the namespace claimed until the service closes its job connections.
        service.store._ownership = ownership.pop_all()
        return service


def _installed_or_none(bundle, root: Path, damaged: list[str]) -> Path | None:
    """The installed binary, or None when absent or damaged (damage is logged and recorded)."""
    try:
        return bundle.installed(root)
    except LabError as exc:
        if exc.info.code != "INTEGRITY_FAILED":
            raise
        name = bundle._destination(root).name
        log.warning("llama.cpp runtime %s is damaged; run --install-runtime to repair it.", name)
        damaged.append(name)
        return None


def _build_owned_service(blobs: BlobStore, install_llama: bool, runtime_archives: Path | None, *,
                         disk_free_floor_bytes: int = 0) -> _WiredLabService:
    root = blobs.root
    system = SystemHostProbe(root)
    caps = system.probe()
    host = _Host(system, _cuda_version(caps))
    caps = host.snapshot(caps)
    bundles = read_bundles()
    bundle = select_bundle(caps, bundles) if caps.os.lower().startswith("win") or install_llama else bundles["cpu"]
    release = bundle.release
    damaged: list[str] = []
    if install_llama:
        binary = bundle.install(root, RuntimeSource(bundle, runtime_archives), caps)
    else:
        binary = _installed_or_none(bundle, root, damaged)
        if binary is None and release.variant != "cpu":
            cpu = bundles["cpu"]
            if fallback := _installed_or_none(cpu, root, damaged):
                binary, release = fallback, cpu.release
    engine = LlamaCppEngine(root, binary or root, release.tag, variant=release.variant, host=host.probe)
    host.engine = engine
    transformers = TransformersEngine(root, host=host.probe)
    host.transformers = transformers
    registry = SQLiteArtifactRegistry(blobs)
    for name in ("jobs.sqlite3", "jobs.sqlite3-wal", "jobs.sqlite3-shm", "jobs.sqlite3-journal"):
        blobs.child(root, name)
    jobs = _Jobs(root / "jobs.sqlite3", caps, gpu_generation=release.variant != "cpu",
                 disk_free_floor_bytes=disk_free_floor_bytes, probe=host.probe)
    with ExitStack() as startup:
        startup.callback(jobs.close)
        jobs.reconcile_startup()
        _sweep_staging(blobs, jobs)
        service = _WiredLabService(catalog=HfHubCatalog(), planner=_Planner(blobs, host),
                                   installer=_Installer(registry, HttpsFetcher()), registry=registry,
                                   jobs=jobs, engines=_EngineSet(engine, transformers), host=host, data_root=root)
        if damaged and binary is None:
            service.runtime_damage = damaged[0]
        startup.pop_all()
        return service
