"""Frozen lab (Workbench) contracts — Execution Plan Rev.3 §4.3/§4.8, Q0 freeze.

Owner: lead (single contract owner). Lab contracts are independent of the normative CKS
Rev.5 §22 DTOs; CKS operations never use these types. Changes are additive and versioned.
Pure module: no I/O, network, SQL or adapter imports.
"""
from __future__ import annotations

import enum
import hashlib
import json
import re
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

LAB_CONTRACT_VERSION = "lab/1"


class Frozen(BaseModel):
    """Immutable, strict model. Dumped computed fields (digests) round-trip: on load they are
    recomputed and must match the supplied value, so a tampered digest is rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="wrap")
    @classmethod
    def _roundtrip_computed(cls, data, handler):
        supplied = {}
        if isinstance(data, dict) and cls.model_computed_fields:
            data = dict(data)
            for name in cls.model_computed_fields:
                if name in data:
                    supplied[name] = data.pop(name)
        obj = handler(data)
        for name, value in supplied.items():
            if getattr(obj, name) != value:
                raise ValueError(f"{name} does not match content")
        return obj


def canonical_digest(obj: object) -> str:
    """SHA-256 of canonical JSON (sorted keys, no whitespace, UTF-8)."""
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --- jobs -------------------------------------------------------------------------------

class JobState(str, enum.Enum):
    PLANNED = "PLANNED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"

    @property
    def terminal(self) -> bool:
        return self in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED)


_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.PLANNED: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED}),
    JobState.RUNNING: frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCEL_REQUESTED, JobState.INTERRUPTED}),
    JobState.CANCEL_REQUESTED: frozenset({JobState.CANCELLED, JobState.INTERRUPTED}),
    JobState.INTERRUPTED: frozenset({JobState.FAILED}),  # retry = new attempt with a new fence
}


def transition_allowed(src: JobState, dst: JobState) -> bool:
    return dst in _TRANSITIONS.get(src, frozenset())


class JobKind(str, enum.Enum):
    DOWNLOAD = "download"
    LOAD = "load"
    GENERATE = "generate"
    DATASET = "dataset"
    EXPERIMENT = "experiment"
    RUNTIME_INSTALL = "runtime_install"


class ResourceRequest(Frozen):
    ram_bytes: int = Field(0, ge=0)
    vram_bytes: int = Field(0, ge=0)
    disk_bytes: int = Field(0, ge=0)
    gpu_exclusive: bool = False
    network: bool = False


class JobReceipt(Frozen):
    """Durable job view returned to every client; the store is the authority."""
    job_id: str
    attempt: int = Field(ge=1)
    retry_of: str | None = None
    kind: JobKind
    state: JobState
    fence: int = Field(ge=0)
    idempotency_key: str
    stage: str = ""
    progress_bytes: int | None = None
    total_bytes: int | None = None  # None => unknown; never fabricate a percentage
    seq: int = Field(0, ge=0)  # monotonic event sequence for reconnect
    error: ErrorInfo | None = None
    result_ref: str | None = None
    created_at: str
    updated_at: str


# --- errors -----------------------------------------------------------------------------

class ErrorInfo(Frozen):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    stage: str
    retryable: bool
    message: str = Field(max_length=2000)  # safe, redacted
    action: str | None = None  # suggested user correction


JobReceipt.model_rebuild()


class LabError(Exception):
    """Raised by use cases; carries a safe ErrorInfo."""

    def __init__(self, info: ErrorInfo):
        super().__init__(f"{info.code}: {info.message}")
        self.info = info


# --- Hub references ---------------------------------------------------------------------

_SEG = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9])?"
_REPO_ID = re.compile(rf"^(?:{_SEG}/)?{_SEG}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_REVISION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")

RepoKind = Literal["model", "dataset"]


def _check_repo_id(v: str) -> str:
    if not _REPO_ID.match(v) or ".." in v or "--" in v:
        raise ValueError("invalid Hugging Face repo id")
    return v


class RepoRef(Frozen):
    kind: RepoKind
    repo_id: str
    revision: str = "main"

    _v_id = field_validator("repo_id")(classmethod(lambda cls, v: _check_repo_id(v)))

    @field_validator("revision")
    @classmethod
    def _v_rev(cls, v: str) -> str:
        if not _REVISION.match(v) or ".." in v:
            raise ValueError("invalid revision")
        return v


class PinnedRepo(Frozen):
    kind: RepoKind
    repo_id: str
    commit: str

    _v_id = field_validator("repo_id")(classmethod(lambda cls, v: _check_repo_id(v)))

    @field_validator("commit")
    @classmethod
    def _v_commit(cls, v: str) -> str:
        if not _COMMIT.match(v):
            raise ValueError("commit must be a 40-hex immutable sha")
        return v


def check_relative_path(v: str) -> str:
    """Repo-relative POSIX path: no absolute, drive, backslash, '..' or empty segments."""
    if not v or v.startswith("/") or "\\" in v or re.match(r"^[A-Za-z]:", v) or len(v) > 512:
        raise ValueError("unsafe path")
    if any(seg in ("", ".", "..") for seg in v.split("/")):
        raise ValueError("unsafe path")
    return v


# --- artifacts --------------------------------------------------------------------------

DigestSource = Literal["upstream", "local", "none"]  # upstream = trusted expected hash (LFS sha256)
EngineId = Literal["llama.cpp", "transformers", "none"]


class PlannedFile(Frozen):
    path: str
    size: int = Field(ge=0)
    sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    digest_source: DigestSource
    role: Literal["weights", "shard", "auxiliary", "tokenizer", "config", "data", "other"] = "other"

    _v_path = field_validator("path")(classmethod(lambda cls, v: check_relative_path(v)))

    @model_validator(mode="after")
    def _digest_consistent(self) -> "PlannedFile":
        if (self.sha256 is None) != (self.digest_source == "none"):
            raise ValueError("sha256 and digest_source must agree")
        return self


class Compatibility(Frozen):
    status: Literal["SUPPORTED", "UNSUPPORTED", "UNKNOWN"]
    engine: EngineId = "none"
    reasons: tuple[str, ...] = ()


class DownloadPlan(Frozen):
    """Immutable acquisition plan; consent binds to plan_digest (UI17)."""
    contract: Literal["lab/1"] = LAB_CONTRACT_VERSION
    repo: PinnedRepo
    files: tuple[PlannedFile, ...]
    license: str | None
    gated: bool
    cached_bytes: int = Field(0, ge=0)
    engine: EngineId
    adapter_version: str
    warnings: tuple[str, ...] = ()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def new_bytes(self) -> int:
        return max(0, self.total_bytes - self.cached_bytes)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def plan_digest(self) -> str:
        body = self.model_dump(mode="json", exclude={"plan_digest", "total_bytes", "new_bytes", "cached_bytes", "warnings"})
        return canonical_digest(body)


class InstalledArtifact(Frozen):
    artifact_id: str
    plan_digest: str
    repo: PinnedRepo
    files: tuple[PlannedFile, ...]
    local_dir: str  # absolute path under the registered data root (server-side only)
    verified: Literal["upstream", "local"]
    pinned: bool = False
    installed_at: str


# --- host -------------------------------------------------------------------------------

class GpuInfo(Frozen):
    index: int
    name: str
    vram_total_bytes: int
    vram_free_bytes: int | None
    backend: Literal["cuda", "vulkan", "metal", "other"]


class HostCapabilities(Frozen):
    os: str
    python: str
    cpu_logical: int
    ram_total_bytes: int
    ram_free_bytes: int
    disk_free_bytes: int  # at data root
    gpus: tuple[GpuInfo, ...] = ()
    engines: dict[str, str] = Field(default_factory=dict)  # engine id -> version or "missing"
    online: bool | None = None  # None = not probed
    remediation: tuple[str, ...] = ()


# --- runtime ----------------------------------------------------------------------------

class SamplingParams(Frozen):
    temperature: float = Field(0.7, ge=0, le=2)
    top_p: float = Field(0.95, gt=0, le=1)
    max_tokens: int = Field(512, ge=1, le=32768)
    seed: int | None = None


class ChatMessage(Frozen):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=200_000)


class ModelProfile(Frozen):
    profile_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,79}$")
    artifact_id: str
    engine: EngineId
    entry_file: str | None = None  # first GGUF shard or None for transformers dirs
    quantization: str | None = None
    task: Literal["chat", "embedding"] = "chat"
    context_tokens: int = Field(4096, ge=256, le=1_048_576)
    gpu_layers: int | None = None  # None = engine default/auto
    params: SamplingParams = SamplingParams()


class GenerateEvent(Frozen):
    seq: int = Field(ge=0)
    type: Literal["delta", "usage", "done", "error"]
    text: str = ""
    usage: dict[str, float] | None = None  # prompt_tokens, completion_tokens, tok_per_s, peak_vram_bytes...
    error: ErrorInfo | None = None
    finish_reason: Literal["stop", "length"] | None = None  # set on "done" by engines that report it


# --- datasets and experiments -----------------------------------------------------------

class SampleManifest(Frozen):
    repo: PinnedRepo
    config: str | None
    split: str
    seed: int
    row_ids: tuple[str, ...]
    field_map: dict[str, str]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sample_digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json", exclude={"sample_digest"}))


class RunSpec(Frozen):
    contract: Literal["lab/1"] = LAB_CONTRACT_VERSION
    task: Literal["chat", "retrieval", "extraction", "qa", "nli"]
    profiles: tuple[str, ...]
    dataset: SampleManifest
    prompt_version: str
    seed: int | None
    max_output_tokens: int = Field(ge=1)
    evaluator: str
    network_policy: Literal["offline", "allow_hub"]
    budget_seconds: int | None = None
    comparison_axis: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def spec_digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json", exclude={"spec_digest"}))


class CaseResult(Frozen):
    case_id: str
    profile_id: str | None = None
    status: Literal["PASS", "FAIL", "NOT_RUN", "ERROR"]
    reason: str | None = None
    output_ref: str | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    elapsed_ms: float | None = None
    attempt: int = 1

    @model_validator(mode="after")
    def _reason(self) -> "CaseResult":
        if self.status in ("NOT_RUN", "ERROR") and not self.reason:
            raise ValueError("NOT_RUN/ERROR requires a reason")
        return self


# --- ports (replaceable adapters) -------------------------------------------------------

@runtime_checkable
class HubCatalog(Protocol):
    def resolve(self, ref: RepoRef) -> PinnedRepo: ...
    def list_files(self, repo: PinnedRepo) -> list[PlannedFile]: ...
    def card(self, repo: PinnedRepo) -> dict: ...  # license, gated, tags, pipeline (untrusted text)


@runtime_checkable
class Fetcher(Protocol):
    def fetch(self, repo: PinnedRepo, path: str, dest: str, expected: PlannedFile, cancel: "CancelToken") -> None: ...


@runtime_checkable
class CancelToken(Protocol):
    def cancelled(self) -> bool: ...


@runtime_checkable
class HostProbe(Protocol):
    def probe(self) -> HostCapabilities: ...


# --- stable error codes (additive only) ---------------------------------------------------

ERROR_CODES = frozenset({
    "INVALID_REF", "NOT_FOUND", "GATED", "ACCESS_DENIED", "OFFLINE", "UPSTREAM_ERROR",
    "UNSUPPORTED", "MISSING_ARTIFACT", "ENGINE_MISSING", "STALE_CONSENT", "INTEGRITY_FAILED",
    "INSUFFICIENT_DISK", "INSUFFICIENT_MEMORY", "INSUFFICIENT_VRAM", "QUOTA_EXCEEDED",
    "STALE_FENCE", "INVALID_TRANSITION", "CONFLICT", "BUSY", "CANCELLED", "INTERRUPTED",
    "IN_USE", "PINNED", "UNSAFE_PATH", "UNAUTHORIZED", "CSRF", "BAD_REQUEST", "INTERNAL",
    # wave 1 additions (lead decision 2026-12-13): Q1 freeze_run, D1b comparison
    "DUPLICATE_CASE", "SAMPLE_MISMATCH", "UNPINNED", "UNSUPPORTED_FORMAT", "INVALID_MAPPING", "SPLIT_MISSING",
    # first-run addition (lead decision 2026-12-18): unusable/unsafe data root, actionable
    "STORAGE_UNAVAILABLE",
})


class StaleFenceError(LabError):
    pass


# --- more ports ------------------------------------------------------------------------

@runtime_checkable
class JobStore(Protocol):
    """Durable job authority. Mutations are fenced; terminal states are immutable."""

    def submit(self, kind: JobKind, idempotency_key: str, request: dict, resources: ResourceRequest) -> JobReceipt:
        """Idempotent: same key + same request returns the existing receipt; same key with a
        different request raises LabError(CONFLICT)."""
    def get(self, job_id: str) -> JobReceipt: ...
    def list(self, *, active_only: bool = False, limit: int = 100) -> list[JobReceipt]: ...
    def request(self, job_id: str) -> dict: ...
    def claim(self, job_id: str) -> JobReceipt:
        """QUEUED -> RUNNING with a new fence (PLANNED jobs are queued first)."""
    def update(self, job_id: str, fence: int, *, stage: str | None = None,
               progress_bytes: int | None = None, total_bytes: int | None = None) -> JobReceipt: ...
    def transition(self, job_id: str, fence: int, dst: JobState, *, error: ErrorInfo | None = None,
                   result_ref: str | None = None) -> JobReceipt:
        """Raises StaleFenceError when fence is not current, LabError(INVALID_TRANSITION) otherwise."""
    def request_cancel(self, job_id: str) -> JobReceipt: ...
    def reconcile_startup(self) -> list[JobReceipt]:
        """RUNNING/CANCEL_REQUESTED left by a dead process become INTERRUPTED; never SUCCEEDED."""
    def retry(self, job_id: str, idempotency_key: str) -> JobReceipt:
        """INTERRUPTED/FAILED -> new attempt (new job id, retry_of=old) with original request."""


@runtime_checkable
class ArtifactRegistry(Protocol):
    def register(self, artifact: InstalledArtifact) -> InstalledArtifact: ...
    def get(self, artifact_id: str) -> InstalledArtifact: ...
    def list(self) -> list[InstalledArtifact]: ...
    def set_pinned(self, artifact_id: str, pinned: bool) -> InstalledArtifact: ...
    def remove(self, artifact_id: str, *, in_use: frozenset[str] = frozenset()) -> None:
        """Refuses pinned or in-use artifacts (PINNED / IN_USE); deletes only inside the data root."""


class LoadedModel(Frozen):
    handle: str
    profile_id: str
    engine: EngineId
    device: str  # e.g. "cuda:0", "cpu", "cuda:0+cpu"
    measured: dict[str, float] = Field(default_factory=dict)  # load_s, ram_bytes, vram_bytes (observed only)


@runtime_checkable
class Engine(Protocol):
    engine_id: EngineId

    def version(self) -> str | None:
        """Installed engine version or None when missing (ENGINE_MISSING)."""
    def compatibility(self, files: list[PlannedFile], card: dict) -> Compatibility: ...
    def estimate(self, files: list[PlannedFile], profile: ModelProfile, host: HostCapabilities) -> ResourceRequest:
        """Conservative estimate; never a fit promise."""
    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel: ...
    def generate(self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams,
                 cancel: CancelToken) -> "Iterator[GenerateEvent]": ...
    def embed(self, model: LoadedModel, texts: list[str]) -> list[list[float]]: ...
    def unload(self, model: LoadedModel) -> None: ...


from typing import Iterator  # noqa: E402  (used in annotations above)
