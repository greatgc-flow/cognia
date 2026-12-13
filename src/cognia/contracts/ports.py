"""CKS capture, workflow and lease ports shared by the core lanes."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import BinaryIO, ContextManager, Protocol, TypedDict


class RefV1(TypedDict):
    """Reference shape. The CKS v1 schema validates kinds and wire values."""

    namespace: str
    kind: str
    id: str
    revision: int


@dataclass(frozen=True)
class CaptureContext:
    """Capture fields supplied by the service after authorization and snapshot pinning."""

    actor_ref: str
    namespace: str
    effective_scope_ids: tuple[str, ...]
    snapshot: str | None


@dataclass(frozen=True)
class AuthorityContext(CaptureContext):
    """Service-issued identity, role and policy epoch for canonical authority."""

    role: str
    policy_epoch: int


@dataclass(frozen=True)
class SourceOrigin:
    kind: str
    root_id: str
    key: str


@dataclass(frozen=True)
class SourceVersion:
    source_ref: RefV1
    origin: SourceOrigin
    raw_ref: RefV1


@dataclass(frozen=True)
class StoredResult:
    request_digest: str
    result: dict


@dataclass(frozen=True)
class CaptureEvent:
    job_id: str
    source_ref: RefV1


class NotFound(LookupError):
    """An item is absent or hidden from the effective scope."""


class IdempotencyConflict(ValueError):
    """An idempotency key is already bound to another operation payload."""


class RawStorePort(Protocol):
    def put(self, ctx: CaptureContext, sha256: str, stream: BinaryIO, size: int) -> RefV1: ...

    def get(self, ctx: CaptureContext, ref: RefV1, byte_range: tuple[int, int] | None) -> bytes: ...

    def verify(self, ctx: CaptureContext, ref: RefV1) -> str: ...


class UnitOfWork(Protocol):
    """Capture source registry, receipt/idempotency and outbox share this transaction."""

    def lookup_idempotency(self, scope: tuple[str, str, str], key: str) -> StoredResult | None: ...

    def record_idempotency(
        self, scope: tuple[str, str, str], key: str, request_digest: str, result: dict
    ) -> None: ...

    def record_capture(self, origin: SourceOrigin, raw_ref: RefV1) -> tuple[RefV1, bool]:
        """Return the source version ref and whether this transaction created that version."""
        ...

    def append_outbox(self, event: CaptureEvent) -> int: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class AuthorityPort(Protocol):
    def unit_of_work(self, ctx: CaptureContext) -> ContextManager[UnitOfWork]: ...

    def resolve_source(self, ctx: CaptureContext, ref: RefV1) -> SourceVersion: ...


@dataclass(frozen=True)
class TaskSpec:
    id: str
    handler: str
    parents: tuple[str, ...]
    required_batches: int


@dataclass(frozen=True)
class HandlerSpec:
    input_type: str
    output_type: str


@dataclass(frozen=True)
class Lease:
    task: str
    epoch: int
    fence: int
    expires_utc: datetime
    deadline_utc: datetime

    def __post_init__(self) -> None:
        zero_offset = timedelta(0)
        if self.expires_utc.utcoffset() != zero_offset or self.deadline_utc.utcoffset() != zero_offset:
            raise ValueError("Lease expiry and deadline must have a UTC offset of zero.")


class LeaseGuardPort(Protocol):
    """Validate the lease and serialize the caller's short guarded operation."""

    def guard(self, lease: Lease) -> ContextManager[None]: ...


class ApprovalVerifier(Protocol):
    def __call__(self, reviewer_id: str, approval_digest: bytes, signature: bytes, /) -> bool: ...


class CommitAuthorityPort(Protocol):
    def apply_commit(
        self, ctx: AuthorityContext, proposal_id: str, approval_id: str,
        approval_rev: int, key: str, request_digest: str, lease: Lease,
    ) -> StoredResult: ...

    def read_overlay(self, ctx: AuthorityContext, published_rev: int) -> tuple[RefV1, ...]: ...
