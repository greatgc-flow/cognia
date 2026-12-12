"""Application-level view models (not contract families; see proposed additions in the lane reply)."""
from __future__ import annotations

from typing import Any

from cognia.contracts.lab import (
    Compatibility, Frozen, HostCapabilities, InstalledArtifact, PinnedRepo, PlannedFile, RepoRef,
)


class PlanSelection(Frozen):
    variant: str | None = None
    files: tuple[str, ...] | None = None  # advanced: exact repo-relative paths


class VariantInfo(Frozen):
    variant_id: str
    label: str
    files: tuple[PlannedFile, ...]
    total_bytes: int
    compatibility: Compatibility
    recommended: bool = False


class InspectResult(Frozen):
    ref: RepoRef
    repo: PinnedRepo
    card: dict[str, Any]  # allowlisted keys only; untrusted text, clients must render inert
    variants: tuple[VariantInfo, ...]
    compatibility: Compatibility


class DoctorCheck(Frozen):
    id: str
    ok: bool
    message: str
    action: str | None = None


class DoctorReport(Frozen):
    ready: bool
    host: HostCapabilities
    checks: tuple[DoctorCheck, ...]


class ModelEntry(Frozen):
    artifact: InstalledArtifact
    loaded: bool = False
    profile_id: str | None = None
