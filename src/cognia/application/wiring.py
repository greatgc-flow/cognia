"""Composition root for the local lab and its real adapters."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from pathlib import Path
from threading import Condition

from huggingface_hub import constants

from cognia.application.lab_service import LabService, _StoreCancel, log
from cognia.application.ports import ProgressFn
from cognia.application.redact import redact, redact_info
from cognia.contracts.lab import (
    CancelToken, DownloadPlan, Engine, EngineId, ErrorInfo, HostCapabilities, HubCatalog, InstalledArtifact,
    JobKind, JobReceipt, JobState, LabError, PinnedRepo, RepoRef, ResourceRequest,
)
from cognia.lab.artifacts.hub import HfHubCatalog
from cognia.lab.artifacts.install import HttpsFetcher, install
from cognia.lab.artifacts.planner import build_plan, discover_variants
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore, check_cancelled
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.lab.engines.runtime_bundle import RuntimeSource, read_bundles, select_bundle
from cognia.runtime.admission import ResourceAdmission, Verdict
from cognia.runtime.jobs import SQLiteJobStore
from cognia.storage.namespace import open_namespace
from cognia.system.host import SystemHostProbe


class _EngineSet:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def all(self) -> list[Engine]:
        return [self._engine]

    def get(self, engine_id: str) -> Engine | None:
        return self._engine if engine_id == self._engine.engine_id else None


class _Host:
    def __init__(self, system: SystemHostProbe, cuda: str | None) -> None:
        self.system = system
        self.cuda = cuda
        self.engine: Engine | None = None

    def snapshot(self, caps: HostCapabilities) -> HostCapabilities:
        engines = {**caps.engines, "llama.cpp": (self.engine.version() if self.engine else None) or "missing"}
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
                                     requires_mmproj=card.get("pipeline_tag") == "image-text-to-text")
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


class _Jobs(SQLiteJobStore):
    def __init__(self, path: Path, caps: HostCapabilities, *, gpu_generation: bool) -> None:
        super().__init__(path)
        self._admission = ResourceAdmission(caps)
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
        req = self.resources(job_id)
        with self._gate:
            while self.get(job_id).state in (JobState.PLANNED, JobState.QUEUED):
                decision = self._admission.admit(job_id, req)
                if decision.verdict == Verdict.QUEUE:
                    self._gate.wait()
                    continue
                try:
                    receipt = super().claim(job_id)
                except LabError:
                    self._admission.release(job_id)
                    self._gate.notify_all()
                    raise
                if decision.verdict == Verdict.REJECT:
                    assert decision.error is not None
                    self.transition(job_id, receipt.fence, JobState.FAILED, error=decision.error)
                    raise LabError(decision.error)
                return receipt
            return super().claim(job_id)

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
        return self.run(plan, progress, cancel, job_id=plan.plan_digest, registry=self.registry)

    def run(self, plan: DownloadPlan, progress: ProgressFn, cancel: CancelToken, *, job_id: str,
            registry: SQLiteArtifactRegistry) -> InstalledArtifact:
        return install(plan, plan.plan_digest, self.registry.store, registry, self.fetcher, cancel,
                       job_id=job_id, progress=progress)


class _Publication(SQLiteArtifactRegistry):
    def __init__(self, registry: SQLiteArtifactRegistry, jobs: _Jobs, job_id: str, fence: int,
                 cancel: CancelToken) -> None:
        super().__init__(registry.store)
        self._jobs, self._job_id, self._fence, self._cancel = jobs, job_id, fence, cancel

    def publish(self, artifact_id: str, materialize: Callable[[], InstalledArtifact]) -> InstalledArtifact:
        # B1 calls this for both lookup and final publication. Transfer runs outside this
        # gate. Hold it across SQLite publication and job completion to serialize Stop.
        with self._jobs._gate:
            check_cancelled(self._cancel)
            artifact = super().publish(artifact_id, materialize)
            self._jobs.update(self._job_id, self._fence, stage="registered")
            self._jobs.transition(self._job_id, self._fence, JobState.SUCCEEDED, result_ref=artifact.artifact_id)
            return artifact


class _WiredLabService(LabService):
    store: _Jobs
    registry: SQLiteArtifactRegistry
    installer: _Installer

    def _run_install(self, job_id: str, plan: DownloadPlan) -> None:
        # B1 owns verified publication. The base worker is for stage-only installers.
        try:
            fence = self.store.claim(job_id).fence
        except LabError:
            return
        cancel = _StoreCancel(self.store, job_id, fence)

        def progress(stage: str, done: int, total: int | None) -> None:
            if stage != "registered":
                self.store.update(job_id, fence, stage=stage, progress_bytes=done, total_bytes=total)

        try:
            publication = _Publication(self.registry, self.store, job_id, fence, cancel)
            self.installer.run(plan, progress, cancel, job_id=job_id, registry=publication)
        except LabError as exc:
            if cancel.cancelled():
                self._finish(job_id, fence, JobState.CANCELLED)
            else:
                self._finish(job_id, fence, JobState.FAILED, redact_info(exc.info))
        except Exception as exc:
            log.error("install job %s failed: %s", job_id, type(exc).__name__)
            self._finish(job_id, fence, JobState.FAILED, ErrorInfo(
                code="INTERNAL", stage="install", retryable=False, message="Unexpected internal error."))


def build_service(data_root: Path | str, *, install_llama: bool = False,
                  runtime_archives: Path | None = None) -> _WiredLabService:
    """Build the local service. Runtime acquisition requires an explicit install request."""
    blobs = BlobStore(Path(data_root).absolute())
    root = blobs.root.resolve(strict=True)
    name = "lab:" + os.path.normcase(str(root))
    with ExitStack() as ownership:
        ownership.enter_context(open_namespace(
            name, authorities=[(name, root / "publication.sqlite")], import_roots={},
        ))
        service = _build_owned_service(blobs, install_llama, runtime_archives)
        # Keep the namespace claimed until the service closes its job connections.
        service.store._ownership = ownership.pop_all()
        return service


def _build_owned_service(blobs: BlobStore, install_llama: bool, runtime_archives: Path | None) -> _WiredLabService:
    root = blobs.root
    system = SystemHostProbe(root)
    caps = system.probe()
    host = _Host(system, _cuda_version(caps))
    caps = host.snapshot(caps)
    bundles = read_bundles()
    bundle = select_bundle(caps, bundles) if caps.os.lower().startswith("win") or install_llama else bundles["cpu"]
    release = bundle.release
    if install_llama:
        binary = bundle.install(root, RuntimeSource(bundle, runtime_archives), caps)
    else:
        binary = bundle.installed(root)
        if binary is None and release.variant != "cpu":
            cpu = bundles["cpu"]
            if fallback := cpu.installed(root):
                binary, release = fallback, cpu.release
    engine = LlamaCppEngine(root, binary or root, release.tag, variant=release.variant, host=host.probe)
    host.engine = engine
    registry = SQLiteArtifactRegistry(blobs)
    for name in ("jobs.sqlite3", "jobs.sqlite3-wal", "jobs.sqlite3-shm", "jobs.sqlite3-journal"):
        blobs.child(root, name)
    jobs = _Jobs(root / "jobs.sqlite3", caps, gpu_generation=release.variant != "cpu")
    with ExitStack() as startup:
        startup.callback(jobs.close)
        jobs.reconcile_startup()
        service = _WiredLabService(catalog=HfHubCatalog(), planner=_Planner(blobs, host),
                                   installer=_Installer(registry, HttpsFetcher()), registry=registry,
                                   jobs=jobs, engines=_EngineSet(engine), host=host, data_root=root)
        startup.pop_all()
        return service
