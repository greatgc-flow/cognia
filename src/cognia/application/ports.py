"""Local Protocols for ports the lab contract does not define yet (proposed contract additions)."""
from __future__ import annotations

from typing import Callable, Protocol, Sequence, runtime_checkable

from cognia.contracts.lab import (
    CancelToken, DownloadPlan, EngineId, Engine, HubCatalog, InstalledArtifact, RepoRef,
)

ProgressFn = Callable[[str, int, "int | None"], None]  # (stage, bytes_done, bytes_total or None)


class Planner(Protocol):
    def __call__(self, catalog: HubCatalog, ref: RepoRef, *, paths: Sequence[str], engine: EngineId) -> DownloadPlan: ...


@runtime_checkable
class Installer(Protocol):
    def install(self, plan: DownloadPlan, progress: ProgressFn, cancel: CancelToken) -> InstalledArtifact:
        """Fetch + verify + stage exactly plan.files; raise LabError(CANCELLED) when cancelled.
        The service (not the installer) registers the artifact and owns job state."""


@runtime_checkable
class EngineRegistry(Protocol):
    def get(self, engine_id: str) -> Engine | None: ...
    def all(self) -> list[Engine]: ...
