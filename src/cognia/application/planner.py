"""Default download planner: pins the revision and lists the exact selected files."""
from __future__ import annotations

from typing import Sequence

from cognia.contracts.lab import DownloadPlan, EngineId, ErrorInfo, HubCatalog, LabError, RepoRef

ADAPTER_VERSION = "cognia-plan/1"


def plan_download(catalog: HubCatalog, ref: RepoRef, *, paths: Sequence[str], engine: EngineId) -> DownloadPlan:
    pinned = catalog.resolve(ref)
    by_path = {f.path: f for f in catalog.list_files(pinned)}
    missing = [p for p in paths if p not in by_path]
    if missing:
        raise LabError(ErrorInfo(code="MISSING_ARTIFACT", stage="plan", retryable=False,
                                 message=f"{len(missing)} selected file(s) are not in the repository revision.",
                                 action="Inspect the model again and pick a listed variant."))
    card = catalog.card(pinned)
    lic = card.get("license")
    return DownloadPlan(
        repo=pinned, files=tuple(by_path[p] for p in sorted(set(paths))),
        license=str(lic)[:200] if lic else None, gated=bool(card.get("gated")),
        engine=engine, adapter_version=ADAPTER_VERSION,
    )
