"""Local Protocols for ports the lab contract does not define yet (proposed contract additions)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol, Sequence, runtime_checkable

from cognia.contracts.lab import (
    ArtifactRegistry, CancelToken, DownloadPlan, EngineId, Engine, HubCatalog, InstalledArtifact,
    JobReceipt, JobStore, RepoRef,
)

ProgressFn = Callable[[str, int, "int | None"], None]  # (stage, bytes_done, bytes_total or None)


class Planner(Protocol):
    def __call__(self, catalog: HubCatalog, ref: RepoRef, *, paths: Sequence[str], engine: EngineId) -> DownloadPlan: ...


@dataclass(frozen=True)
class StagedInstall:
    artifact: InstalledArtifact
    discard: Callable[[], None]  # Removes only files owned by this attempt, including when blobs are shared.


@runtime_checkable
class Installer(Protocol):
    def install(self, plan: DownloadPlan, progress: ProgressFn, cancel: CancelToken) -> StagedInstall:
        """Fetch + verify + stage exactly plan.files; raise LabError(CANCELLED) when cancelled.
        Clean up owned files if staging raises. The service publishes the artifact after staging."""


class InstallRegistry(ArtifactRegistry, Protocol):
    def unregister(self, artifact_id: str) -> None:
        """Discard a registration made by the current publication without deleting files."""


class AdmissionJobStore(JobStore, Protocol):
    def find_by_key(self, idempotency_key: str) -> JobReceipt | None:
        """Look up a durable receipt without creating a job."""

    def submit_download(self, idempotency_key: str, request: dict, *,
                        disk_bytes: int, disk_budget: int) -> JobReceipt:
        """Replay or atomically reserve disk for a new job against active reservations."""


@runtime_checkable
class EngineRegistry(Protocol):
    def get(self, engine_id: str) -> Engine | None: ...
    def all(self) -> list[Engine]: ...
