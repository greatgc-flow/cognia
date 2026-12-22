"""Deterministic fakes of the lab ports. No network, no real files, no randomness."""
from __future__ import annotations

import hashlib
import re
import threading
import time
from pathlib import Path
from typing import Iterator

from cognia.application.lab_service import LabService
from cognia.application.planner import plan_download
from cognia.application.ports import StagedInstall
from cognia.contracts.lab import (
    CancelToken, ChatMessage, Compatibility, DownloadPlan, ErrorInfo, GenerateEvent, HostCapabilities,
    InstalledArtifact, JobKind, JobReceipt, JobState, LabError, LoadedModel, ModelProfile, PinnedRepo,
    PlannedFile, RepoRef, ResourceRequest, SamplingParams, StaleFenceError, transition_allowed,
)

GIB = 1 << 30


def _err(code: str, stage: str, message: str, action: str | None = None) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, retryable=False, message=message, action=action))


def _pf(path: str, size: int, role: str = "weights") -> PlannedFile:
    if role == "weights":
        return PlannedFile(path=path, size=size, sha256=hashlib.sha256(path.encode()).hexdigest(),
                           digest_source="upstream", role="weights")
    return PlannedFile(path=path, size=size, sha256=None, digest_source="none", role=role)


class FakeCatalog:
    def __init__(self, fail_resolve: LabError | None = None) -> None:
        self.calls: list[str] = []
        self._rev: dict[str, int] = {}
        self._fail = fail_resolve
        self.repos = {
            "acme/tiny-gguf": dict(files=[_pf("tiny-Q4_K_M.gguf", 4_000_000), _pf("tiny-Q8_0.gguf", 8_000_000),
                                          _pf("README.md", 1000, "other")],
                                   card={"license": "apache-2.0", "gated": False, "tags": ["gguf", "text-generation"],
                                         "pipeline_tag": "text-generation", "description": "Tiny test model."}),
            "acme/safetensors-model": dict(files=[_pf("model.safetensors", 5_000_000), _pf("config.json", 500, "config")],
                                           card={"license": "mit", "gated": False}),
            "acme/evil-card": dict(files=[_pf("evil-Q4_K_M.gguf", 1_000_000)],
                                   card={"license": "<img src=x onerror=alert(1)>", "gated": False,
                                         "description": "<script>alert(1)</script>", "secret_field": "ignored"}),
            "acme/gated-model": dict(files=[], card={"license": "other", "gated": True}),
        }

    @staticmethod
    def commit_for(repo_id: str, bump: int = 0) -> str:
        return hashlib.sha1(f"{repo_id}:{bump}".encode()).hexdigest()

    def bump_revision(self, repo_id: str) -> None:
        self._rev[repo_id] = self._rev.get(repo_id, 0) + 1

    def resolve(self, ref: RepoRef) -> PinnedRepo:
        self.calls.append("resolve")
        if self._fail:
            raise self._fail
        if ref.repo_id not in self.repos:
            raise _err("NOT_FOUND", "resolve", "Repository not found.", "Check the id or URL.")
        if re.fullmatch(r"[0-9a-f]{40}", ref.revision):
            return PinnedRepo(kind=ref.kind, repo_id=ref.repo_id, commit=ref.revision)
        return PinnedRepo(kind=ref.kind, repo_id=ref.repo_id, commit=self.commit_for(ref.repo_id, self._rev.get(ref.repo_id, 0)))

    def list_files(self, repo: PinnedRepo) -> list[PlannedFile]:
        self.calls.append("list_files")
        entry = self.repos[repo.repo_id]
        if entry["card"].get("gated"):
            raise _err("GATED", "list_files", "This repository is gated.",
                       "Accept the license on the Hugging Face page and add your access token locally.")
        return list(entry["files"])

    def card(self, repo: PinnedRepo) -> dict:
        self.calls.append("card")
        return dict(self.repos[repo.repo_id]["card"])


class FakeHostProbe:
    def __init__(self, *, engines: dict[str, str] | None = None, disk_free_bytes: int = 500 * GIB,
                 ram_free_bytes: int = 16 * GIB, online: bool | None = True) -> None:
        self.engines = {"llama.cpp": "fake-1.0"} if engines is None else engines
        self.disk, self.ram, self.online = disk_free_bytes, ram_free_bytes, online

    def probe(self) -> HostCapabilities:
        return HostCapabilities(os="fake-os", python="3.12", cpu_logical=8, ram_total_bytes=32 * GIB,
                                ram_free_bytes=self.ram, disk_free_bytes=self.disk, engines=dict(self.engines),
                                online=self.online)


class FakeEngine:
    """Streams `echo: <last user words>` one word per delta, honouring cancel."""
    engine_id = "llama.cpp"

    def __init__(self, version: str | None = "fake-1.0", token_delay: float = 0.002) -> None:
        self._version, self.token_delay = version, token_delay
        self.loaded: list[str] = []
        self.unloaded: list[str] = []

    def version(self) -> str | None:
        return self._version

    def compatibility(self, files: list[PlannedFile], card: dict) -> Compatibility:
        ggufs = [f.path for f in files if f.path.lower().endswith(".gguf")]
        if not ggufs:
            return Compatibility(status="UNSUPPORTED", reasons=("No GGUF weights; this engine loads GGUF only.",))
        shards = [re.search(r"-(\d{5})-of-(\d{5})\.gguf$", p) for p in ggufs]
        for m in filter(None, shards):
            if len([s for s in shards if s and s.group(2) == m.group(2)]) != int(m.group(2)):
                return Compatibility(status="UNSUPPORTED", reasons=("Missing GGUF shard.",))
        return Compatibility(status="SUPPORTED", engine="llama.cpp")

    def estimate(self, files, profile, host) -> ResourceRequest:
        return ResourceRequest(ram_bytes=sum(f.size for f in files))

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        self.loaded.append(profile.profile_id)
        return LoadedModel(handle=f"h-{profile.profile_id}", profile_id=profile.profile_id, engine="llama.cpp",
                           device="cpu", measured={"load_s": 0.0})

    def generate(self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams,
                 cancel: CancelToken) -> Iterator[GenerateEvent]:
        last = next((m.content for m in reversed(messages) if m.role == "user"), "")
        words = ["echo:"] + last.split()
        words = words[: params.max_tokens]
        t0 = time.monotonic()
        seq = 0
        for w in words:
            if cancel.cancelled():
                return
            if self.token_delay:
                time.sleep(self.token_delay)
            yield GenerateEvent(seq=seq, type="delta", text=w + " ")
            seq += 1
        el = max(time.monotonic() - t0, 1e-6)
        yield GenerateEvent(seq=seq, type="usage", usage={"prompt_tokens": float(len(last.split())),
                                                          "completion_tokens": float(len(words)),
                                                          "tok_per_s": len(words) / el})
        yield GenerateEvent(seq=seq + 1, type="done")

    def embed(self, model, texts):
        return [[float(len(t))] for t in texts]

    def unload(self, model: LoadedModel) -> None:
        self.unloaded.append(model.profile_id)


class FakeEngineRegistry:
    def __init__(self, *engines) -> None:
        self._e = {e.engine_id: e for e in engines}

    def get(self, engine_id: str):
        return self._e.get(engine_id)

    def all(self) -> list:
        return list(self._e.values())


class FakeArtifactRegistry:
    def __init__(self) -> None:
        self._a: dict[str, InstalledArtifact] = {}

    def register(self, artifact: InstalledArtifact) -> InstalledArtifact:
        self._a[artifact.artifact_id] = artifact
        return artifact

    def unregister(self, artifact_id: str) -> None:
        artifact = self._a.get(artifact_id)
        if artifact is None:
            return
        if artifact.pinned:
            raise _err("PINNED", "registry", "Unpin the artifact before removing it.")
        del self._a[artifact_id]

    def get(self, artifact_id: str) -> InstalledArtifact:
        if artifact_id not in self._a:
            raise _err("NOT_FOUND", "registry", "Unknown artifact.")
        return self._a[artifact_id]

    def list(self) -> list[InstalledArtifact]:
        return sorted(self._a.values(), key=lambda a: a.artifact_id)

    def set_pinned(self, artifact_id: str, pinned: bool) -> InstalledArtifact:
        self._a[artifact_id] = self.get(artifact_id).model_copy(update={"pinned": pinned})
        return self._a[artifact_id]

    def remove(self, artifact_id: str, *, in_use: frozenset[str] = frozenset()) -> None:
        a = self.get(artifact_id)
        if a.pinned:
            raise _err("PINNED", "remove", "Artifact is pinned.", "Unpin it first.")
        if artifact_id in in_use:
            raise _err("IN_USE", "remove", "Artifact is loaded or in use.", "Unload the model first.")
        del self._a[artifact_id]


class FakeInstaller:
    """Reports per-file progress; no files are written. `gate` blocks until set (late completion tests)."""

    def __init__(self, data_root: Path | str, *, gate: threading.Event | None = None, honor_cancel: bool = True,
                 fail_with: Exception | None = None) -> None:
        self.root, self.gate, self.honor_cancel, self.fail_with = Path(data_root), gate, honor_cancel, fail_with
        self.calls: list[str] = []
        self.started = threading.Event()
        self.progress_reported = threading.Event()

    def install(self, plan: DownloadPlan, progress, cancel: CancelToken) -> StagedInstall:
        self.calls.append(plan.plan_digest)
        self.started.set()
        if self.fail_with:
            raise self.fail_with
        done = 0
        total = plan.total_bytes
        progress("download", 0, total)
        self.progress_reported.set()
        for f in plan.files:
            while self.gate is not None and not self.gate.wait(0.005):
                if self.honor_cancel and cancel.cancelled():
                    raise _err("CANCELLED", "download", "Cancelled.")
            if self.honor_cancel and cancel.cancelled():
                raise _err("CANCELLED", "download", "Cancelled.")
            done += f.size
            progress("download", done, total)
        progress("verify", done, total)
        aid = "art-" + plan.plan_digest[:12]
        verified = "upstream" if all(f.digest_source == "upstream" for f in plan.files if f.role == "weights") else "local"
        artifact = InstalledArtifact(artifact_id=aid, plan_digest=plan.plan_digest, repo=plan.repo, files=plan.files,
                                     local_dir=str(self.root / "artifacts" / aid), verified=verified,
                                     installed_at="2026-01-01T00:00:00Z")
        return StagedInstall(artifact, lambda: None)


class InMemoryJobStore:
    """Satisfies the JobStore port: fenced, idempotent, terminal-immutable."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, JobReceipt] = {}
        self._req: dict[str, dict] = {}
        self._resources: dict[str, ResourceRequest] = {}
        self._keys: dict[str, str] = {}
        self._n = 0
        self._tick = 0

    def _now(self) -> str:
        self._tick += 1
        return f"2026-01-01T00:00:00.{self._tick:06d}Z"

    def _put(self, r: JobReceipt, **kw) -> JobReceipt:
        new = r.model_copy(update={**kw, "seq": r.seq + 1, "updated_at": self._now()})
        self._jobs[r.job_id] = new
        return new

    def _get(self, job_id: str) -> JobReceipt:
        if job_id not in self._jobs:
            raise _err("NOT_FOUND", "jobs", "Unknown job.")
        return self._jobs[job_id]

    def submit(self, kind, idempotency_key, request, resources) -> JobReceipt:
        with self._lock:
            if idempotency_key in self._keys:
                jid = self._keys[idempotency_key]
                if (self._jobs[jid].kind != kind or self._req[jid] != request
                        or self._resources[jid] != resources):
                    raise _err("CONFLICT", "submit", "Idempotency key reused with a different request.",
                               "Use a new idempotency key.")
                return self._jobs[jid]
            self._n += 1
            jid = f"job-{self._n}"
            now = self._now()
            r = JobReceipt(job_id=jid, attempt=1, kind=kind, state=JobState.PLANNED, fence=0,
                           idempotency_key=idempotency_key, created_at=now, updated_at=now)
            self._jobs[jid], self._req[jid], self._keys[idempotency_key] = r, dict(request), jid
            self._resources[jid] = resources
            return r

    def find_by_key(self, idempotency_key: str) -> JobReceipt | None:
        with self._lock:
            job_id = self._keys.get(idempotency_key)
            return self._jobs[job_id] if job_id is not None else None

    def submit_download(self, idempotency_key: str, request: dict, *,
                        disk_bytes: int, disk_budget: int) -> JobReceipt:
        with self._lock:
            if idempotency_key not in self._keys:
                reserved = sum(self._resources[job_id].disk_bytes for job_id, receipt in self._jobs.items()
                               if not receipt.state.terminal and receipt.state is not JobState.INTERRUPTED)
                if reserved + disk_bytes > disk_budget:
                    raise _err("INSUFFICIENT_DISK", "install", "Not enough unreserved disk space.",
                               "Free disk space or choose a smaller variant.")
            return self.submit(JobKind.DOWNLOAD, idempotency_key, request,
                               ResourceRequest(disk_bytes=disk_bytes, network=True))

    def get(self, job_id: str) -> JobReceipt:
        with self._lock:
            return self._get(job_id)

    def list(self, *, active_only: bool = False, limit: int = 100) -> list[JobReceipt]:
        with self._lock:
            rs = [r for r in self._jobs.values() if not (active_only and r.state.terminal)]
            # Newest first; ties on created_at fall back to reverse insertion, as SQLiteJobStore does.
            ordered = sorted(rs, key=lambda r: r.created_at)[::-1]
            return ordered[:max(0, limit)]

    def request(self, job_id: str) -> dict:
        with self._lock:
            self._get(job_id)
            return dict(self._req[job_id])

    def claim(self, job_id: str) -> JobReceipt:
        with self._lock:
            r = self._get(job_id)
            if r.state not in (JobState.PLANNED, JobState.QUEUED):
                raise _err("INVALID_TRANSITION", "claim", f"Cannot claim a {r.state.value} job.")
            if r.state is JobState.PLANNED:
                r = self.transition(job_id, r.fence, JobState.QUEUED)
            return self._put(r, state=JobState.RUNNING, fence=r.fence + 1)

    def _check_fence(self, r: JobReceipt, fence: int) -> None:
        if fence != r.fence:
            raise StaleFenceError(ErrorInfo(code="STALE_FENCE", stage="jobs", retryable=False, message="Stale fence."))

    def update(self, job_id, fence, *, stage=None, progress_bytes=None, total_bytes=None) -> JobReceipt:
        with self._lock:
            r = self._get(job_id)
            self._check_fence(r, fence)
            if r.state not in (JobState.RUNNING, JobState.CANCEL_REQUESTED):
                raise _err("INVALID_TRANSITION", "update", "Job is not running.")
            kw = {k: v for k, v in dict(stage=stage, progress_bytes=progress_bytes, total_bytes=total_bytes).items()
                  if v is not None}
            return self._put(r, **kw)

    def transition(self, job_id, fence, dst, *, error=None, result_ref=None) -> JobReceipt:
        with self._lock:
            r = self._get(job_id)
            self._check_fence(r, fence)
            if not transition_allowed(r.state, dst):
                raise _err("INVALID_TRANSITION", "transition", f"{r.state.value} -> {dst.value} is not allowed.")
            return self._put(r, state=dst, error=error if error is not None else r.error,
                             result_ref=result_ref if result_ref is not None else r.result_ref)

    def request_cancel(self, job_id: str) -> JobReceipt:
        with self._lock:
            r = self._get(job_id)
            if r.state is JobState.CANCELLED or r.state is JobState.CANCEL_REQUESTED:
                return r
            if r.state in (JobState.PLANNED, JobState.QUEUED):
                return self._put(r, state=JobState.CANCELLED, fence=r.fence + 1)
            if r.state is JobState.RUNNING:
                return self._put(r, state=JobState.CANCEL_REQUESTED)
            raise _err("INVALID_TRANSITION", "cancel", f"Cannot cancel a {r.state.value} job.")

    def reconcile_startup(self) -> list[JobReceipt]:
        info = ErrorInfo(code="INTERRUPTED", stage="startup", retryable=True,
                         message="The worker stopped before the job finished; retry to run it again.")
        with self._lock:
            out = []
            for r in list(self._jobs.values()):
                if r.state in (JobState.RUNNING, JobState.CANCEL_REQUESTED):
                    out.append(self._put(r, state=JobState.INTERRUPTED, fence=r.fence + 1, error=info))
            return out

    def retry(self, job_id: str, idempotency_key: str) -> JobReceipt:
        with self._lock:
            r = self._get(job_id)
            existing = self.find_by_key(idempotency_key)
            if existing is not None:
                if existing.retry_of != r.job_id:
                    raise _err("CONFLICT", "retry", "Retry key belongs to a different attempt.",
                               "Use a new idempotency key.")
                return existing
            if r.state not in (JobState.INTERRUPTED, JobState.FAILED):
                raise _err("INVALID_TRANSITION", "retry", "Only failed or interrupted jobs can be retried.")
            new = self.submit(r.kind, idempotency_key, self._req[job_id], self._resources[job_id])
            self._jobs[new.job_id] = new.model_copy(update={"attempt": r.attempt + 1, "retry_of": r.job_id})
            return self._jobs[new.job_id]


def build_fake_service(data_root: Path | str, *, catalog=None, installer=None, host=None, engine_version="fake-1.0",
                       store=None, engine=None) -> LabService:
    root = Path(data_root)
    eng = engine or FakeEngine(version=engine_version)
    return LabService(
        catalog=catalog or FakeCatalog(), planner=plan_download, installer=installer or FakeInstaller(root),
        registry=FakeArtifactRegistry(), jobs=store or InMemoryJobStore(), engines=FakeEngineRegistry(eng),
        host=host or FakeHostProbe(), data_root=root,
    )
