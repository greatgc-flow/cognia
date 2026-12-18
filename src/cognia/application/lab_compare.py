"""Compose experiment jobs, frozen smoke manifests, reports and prune previews."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Literal, TypedDict
from uuid import uuid4

from cognia.application import reports
from cognia.application.qw2_compare import OfflineComparison
from cognia.contracts.lab import (
    ArtifactRegistry, CancelToken, CaseResult, Engine, ErrorInfo, InstalledArtifact,
    JobKind, JobReceipt, JobState, JobStore, LabError, LoadedModel, ModelProfile, PinnedRepo,
    PlannedFile, ResourceRequest, RunSpec, SampleManifest, canonical_digest,
)
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore
from cognia.lab.experiments.manifest import manifest_bytes, read_manifest
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.lab.experiments.spec import freeze_run
from cognia.runtime.jobs import SQLiteJobStore

_Profile = tuple[Engine, ModelProfile, InstalledArtifact]
_Evaluator = Callable[[Engine, LoadedModel, str, CancelToken], tuple[CaseResult, bytes | None]]
_Task = Literal["retrieval", "extraction"]


class _FrozenRequest(TypedDict):
    spec_digest: str
    pins_digest: str
    case_ids: list[str]


def _error(code: str, stage: str, message: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, retryable=False, message=message))


def _freeze(
    spec: RunSpec, pins: Mapping[str, str], profiles: Sequence[_Profile],
) -> tuple[_FrozenRequest, dict[str, str]]:
    # Include model identity in the companion pins passed to both the job store and Q3.
    identity = [
        {
            "profile": profile.model_dump(mode="json"),
            "repo": artifact.repo.model_dump(mode="json"),
            "files": [file.model_dump(mode="json") for file in artifact.files],
        }
        for _, profile, artifact in profiles
    ]
    bound_pins = {**pins, "model_identity": canonical_digest(identity)}
    spec_digest, pins_digest, cases = freeze_run(spec, bound_pins, spec.dataset.row_ids)
    return {"spec_digest": spec_digest, "pins_digest": pins_digest, "case_ids": list(cases)}, bound_pins


class LabCompare:
    def __init__(
        self, *, jobs: JobStore, registry: ArtifactRegistry, runner: ExperimentRunner, data_root: Path, probe=None,
    ) -> None:
        self._jobs = jobs
        self._registry = registry
        self._runner = runner
        self._store = BlobStore(data_root)
        self._submission_lock = Lock()
        self._offline = OfflineComparison(jobs, registry, runner, self._store, probe=probe)

    def compare(
        self, spec: RunSpec, pins: Mapping[str, str], profiles: Sequence[_Profile], *,
        evaluate: _Evaluator, idempotency_key: str, resources: ResourceRequest,
    ) -> JobReceipt:
        return self._compare(spec, pins, profiles, evaluate, idempotency_key, resources)

    def _compare(
        self, spec: RunSpec, pins: Mapping[str, str], profiles: Sequence[_Profile],
        evaluate: _Evaluator, idempotency_key: str, resources: ResourceRequest,
        *, manifest_digest: str | None = None,
    ) -> JobReceipt:
        profiles = tuple(profiles)
        profile_ids = tuple(profile.profile_id for _, profile, _ in profiles)
        if (
            not profile_ids or profile_ids != spec.profiles or len(set(profile_ids)) != len(profile_ids)
            or any(
                engine.engine_id != profile.engine or profile.artifact_id != artifact.artifact_id
                or not self._managed_view(artifact)
                for engine, profile, artifact in profiles
            )
        ):
            raise _error("BAD_REQUEST", "compare", "The profiles must match the frozen run and registered root.")
        if spec.network_policy == "offline" and resources.network:
            raise _error("OFFLINE", "compare", "An offline comparison cannot request network access.")
        frozen, bound_pins = _freeze(spec, pins, profiles)
        request = dict(frozen)
        if manifest_digest is not None:
            request["manifest_digest"] = manifest_digest
        with self._submission_lock:
            receipt = self._jobs.submit(JobKind.EXPERIMENT, idempotency_key, request, resources)
            if receipt.state not in (JobState.PLANNED, JobState.QUEUED):
                return receipt
            return self._runner.run(receipt.job_id, spec, bound_pins, profiles, evaluate=evaluate)

    def cancel(self, job_id: str) -> JobReceipt:
        if self._offline.owns_job(job_id):
            return JobReceipt.model_validate(self._offline.cancel(job_id))
        return self._runner.cancel(job_id)

    def report(self, job_id: str, format: Literal["jsonl", "csv", "html"]) -> str:
        if "qw2" in self._jobs.request(job_id):
            return self._offline.export(job_id, format)
        try:
            cases = self._runner.read_evidence(job_id)
        except LabError as exc:
            if exc.info.code != "INVALID_TRANSITION":
                raise
            if self._jobs.get(job_id).state == JobState.CANCELLED:
                raise _error("CANCELLED", "report", "The experiment was cancelled.") from None
            raise _error("CONFLICT", "report", "The experiment has no committed evidence.") from None
        return reports.export([case.model_dump(mode="json") for case in cases], format)

    def _managed_view(self, artifact: InstalledArtifact) -> bool:
        view = Path(artifact.local_dir)
        if view.parent != self._store.root / "artifacts":
            return False
        try:
            self._store.checked(view)
        except (LabError, OSError, ValueError):
            return False
        return True

    def prune_preview(self, *, in_use: frozenset[str] | None) -> tuple[str, ...]:
        if in_use is None:
            return ()
        return tuple(sorted(
            artifact.artifact_id for artifact in self._registry.list()
            if not artifact.pinned and artifact.artifact_id not in in_use and self._managed_view(artifact)
        ))

    def smoke(
        self, *, task: _Task, offline: bool, fake: bool, manifest: Path | None, export_manifest: Path | None,
    ) -> JobReceipt:
        if not offline:
            raise _error("OFFLINE", "compare", "The smoke suite requires --offline.")
        source = self._manifest_path(manifest)
        target = self._manifest_path(export_manifest)
        supplied = read_manifest(source) if source is not None else None
        if not fake:
            raise _error("UNPINNED", "compare", "The live smoke suite has no approved local pins.")
        spec, pins, profile, limits = _fake_smoke(task, self._store.root)
        profiles = (profile,)
        request, _ = _freeze(spec, pins, profiles)
        frozen = _smoke_manifest(spec, pins, profile, limits, request)
        if supplied is not None and supplied != frozen:
            raise _error("INTEGRITY_FAILED", "manifest", "The manifest differs from the resolved smoke pins.")
        digest = sha256(frozen).hexdigest()
        if target is not None:
            if target.exists():
                raise _error("CONFLICT", "manifest", "The manifest export already exists.")
            if not target.parent.is_dir():
                raise _error("BAD_REQUEST", "manifest", "The manifest export parent must be an existing directory.")
        receipt = self._compare(
            spec, pins, profiles, _evaluate_smoke, f"{digest}:{uuid4().hex}", ResourceRequest(),
            manifest_digest=digest,
        )
        if target is not None and receipt.state == JobState.SUCCEEDED:
            _write_manifest(target, frozen)
        return receipt

    def offline_smoke(self, *, offline: bool, manifest: Path | None, export_manifest: Path | None) -> dict:
        if not offline:
            raise _error("OFFLINE", "compare", "The smoke suite requires --offline.")
        source = self._manifest_path(manifest)
        target = self._manifest_path(export_manifest)
        if target is not None:
            if target.exists():
                raise _error("CONFLICT", "manifest", "The manifest export already exists.")
            if not target.parent.is_dir():
                raise _error("BAD_REQUEST", "manifest", "The manifest export parent must be an existing directory.")
        return self._offline.run_cli(source, target)

    def web_comparison(self):
        return self._offline.web()

    def _manifest_path(self, path: Path | None) -> Path | None:
        if path is None:
            return None
        try:
            absolute = path if path.is_absolute() else self._store.root / path
            return self._store.checked(absolute)
        except (LabError, OSError, ValueError):
            raise _error("BAD_REQUEST", "manifest", "Manifest paths must be inside the registered data root.") from None


def open_lab_compare(data_root: Path, *, jobs: JobStore | None = None, probe=None) -> LabCompare:
    store = BlobStore(data_root)
    for name in ("jobs.sqlite3", "jobs.sqlite3-wal", "jobs.sqlite3-shm", "jobs.sqlite3-journal"):
        store.child(store.root, name)
    if jobs is None:
        jobs = SQLiteJobStore(store.root / "jobs.sqlite3")
    runner = ExperimentRunner(jobs, store.child(store.root, "evidence"))
    return LabCompare(jobs=jobs, registry=SQLiteArtifactRegistry(store), runner=runner, data_root=store.root, probe=probe)


def _smoke_manifest(
    spec: RunSpec, pins: Mapping[str, str], profile: _Profile,
    limits: dict[str, int], request: _FrozenRequest,
) -> bytes:
    dataset = spec.dataset
    _, model, artifact = profile
    return manifest_bytes({
        "manifest_version": 1,
        "spec_digest": request["spec_digest"],
        "pins_digest": request["pins_digest"],
        "dataset": {
            "id": dataset.repo.repo_id, "config": dataset.config or "default", "split": dataset.split,
            "sample_digest": dataset.sample_digest,
        },
        "cases": request["case_ids"],
        "profiles": [{
            "profile_id": model.profile_id, "asset_sha256": artifact.files[0].sha256,
            "revision": artifact.repo.commit,
        }],
        "evaluator": spec.evaluator,
        "device": pins["device"],
        "limits": limits,
    })


def _write_manifest(path: Path, data: bytes) -> None:
    try:
        with path.open("xb") as output:
            output.write(data)
    except FileExistsError:
        raise _error("CONFLICT", "manifest", "The manifest export already exists.") from None
    except OSError:
        raise _error("BAD_REQUEST", "manifest", "The manifest could not be exported.") from None


class _SmokeEngine(Engine):
    engine_id: Literal["llama.cpp"] = "llama.cpp"

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        return LoadedModel(handle="synthetic-smoke", profile_id=profile.profile_id, engine=self.engine_id, device="cpu")

    def unload(self, model: LoadedModel) -> None:
        pass


def _fake_smoke(
    task: _Task, root: Path,
) -> tuple[RunSpec, dict[str, str], _Profile, dict[str, int]]:
    dataset = SampleManifest(
        repo=PinnedRepo(kind="dataset", repo_id="synthetic/smoke", commit="a" * 40),
        config="default", split="test", seed=0, row_ids=("smoke-1",),
        field_map={"text": "text"},
    )
    profile = ModelProfile(profile_id="synthetic-smoke", artifact_id="synthetic-smoke", engine="llama.cpp")
    limits = {"max_output_tokens": 32}
    spec = RunSpec(
        task=task, profiles=(profile.profile_id,), dataset=dataset, prompt_version="smoke-v1", seed=0,
        max_output_tokens=limits["max_output_tokens"], evaluator="smoke-v1", network_policy="offline",
    )
    revision = "b" * 40
    weights = b"synthetic-smoke-v1"
    asset_digest = sha256(weights).hexdigest()
    artifact = InstalledArtifact(
        artifact_id=profile.artifact_id, plan_digest=asset_digest,
        repo=PinnedRepo(kind="model", repo_id="synthetic/smoke", commit=revision),
        files=(PlannedFile(
            path="smoke.gguf", size=len(weights), sha256=asset_digest,
            digest_source="local", role="weights",
        ),),
        local_dir=str(root / "artifacts" / profile.artifact_id), verified="local",
        installed_at="2026-12-13T00:00:00Z",
    )
    pins = {
        "revision": revision, "tokenizer": "smoke-v1", "pooling": "none", "prefix": "",
        "chunk": "whole-case", "prompt": spec.prompt_version, "evaluator": spec.evaluator,
        "code": "smoke-v1", "device": "cpu", "limits": json.dumps(limits, sort_keys=True, separators=(",", ":")),
    }
    return spec, pins, (_SmokeEngine(), profile, artifact), limits


def _evaluate_smoke(
    engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken,
) -> tuple[CaseResult, bytes | None]:
    return CaseResult(case_id=case_id, status="PASS"), None
