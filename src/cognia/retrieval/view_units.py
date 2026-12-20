"""Build a pinned retrieval unit inventory from preauthorized inputs."""

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal

from cognia.retrieval.catalog import CatalogVerification
from cognia.retrieval.context import Policy


VIEW_NAMES: tuple[str, ...] = ("evidence", "atom", "knowledge", "wiki")
ViewName = Literal["evidence", "atom", "knowledge", "wiki"]


@dataclass(frozen=True)
class ViewUnit:
    """Candidate or staged unit with refs in the RefV1 shape."""

    unit_id: str
    view: ViewName
    partition: str
    leaf_id: str
    source_ref: Mapping[str, object]
    text: str
    lineage_refs: tuple[Mapping[str, object], ...]


@dataclass(frozen=True)
class ViewUnitMap:
    generation: str
    namespace: str
    revision: int
    policy_epoch: int
    units_by_view: Mapping[str, tuple[ViewUnit, ...]]
    fts_map: Mapping[str, str]
    lineage_by_unit: Mapping[str, tuple[Mapping[str, object], ...]]


def build_view_units(
    *,
    generation: str,
    namespace: str,
    revision: int,
    catalog: CatalogVerification,
    policy: Policy,
    candidates: Iterable[ViewUnit],
    valid_lineage_refs: Set[tuple[str, str, str, int]],
) -> ViewUnitMap:
    """Validate ownership and resolve lineage for units visible at the pinned epoch."""
    if catalog.generation != generation:
        raise ValueError("GENERATION_MISMATCH")
    if revision < 1:
        raise ValueError("INVALID_REVISION")

    epoch = policy.epoch
    seen: set[str] = set()
    staged: dict[str, list[ViewUnit]] = {view: [] for view in VIEW_NAMES}
    for candidate in candidates:
        if candidate.view not in VIEW_NAMES:
            raise ValueError("UNKNOWN_VIEW")
        unit_id = candidate.unit_id
        if not isinstance(unit_id, str) or not unit_id:
            raise ValueError("INVALID_UNIT_ID")
        if unit_id in seen:
            raise ValueError("DUPLICATE_UNIT")
        seen.add(unit_id)
        owner = catalog.owners_by_leaf.get(candidate.leaf_id)
        if owner is None or owner != candidate.partition:
            raise ValueError("OWNER_MISMATCH")

        # RefV1 values are scalars, so copying the mapping detaches every field.
        source_ref = MappingProxyType(dict(candidate.source_ref))
        lineage_refs = tuple(MappingProxyType(dict(ref)) for ref in candidate.lineage_refs)
        if (
            source_ref["namespace"] != namespace
            or not policy.allows(unit_id)
            or not policy.allows(candidate.leaf_id)
        ):
            continue
        if not lineage_refs or any(
            (ref["namespace"], ref["kind"], ref["id"], ref["revision"]) not in valid_lineage_refs
            for ref in lineage_refs
        ):
            raise ValueError("UNRESOLVED_LINEAGE")
        staged[candidate.view].append(
            replace(candidate, source_ref=source_ref, lineage_refs=lineage_refs)
        )

    units_by_view = {
        view: tuple(sorted(units, key=lambda unit: (unit.partition, unit.leaf_id, unit.unit_id)))
        for view, units in staged.items()
    }
    fts_map = {unit.unit_id: unit.text for units in units_by_view.values() for unit in units}
    lineage_by_unit = {
        unit.unit_id: unit.lineage_refs for units in units_by_view.values() for unit in units
    }
    if policy.epoch != epoch:
        units_by_view = {view: () for view in VIEW_NAMES}
        fts_map = {}
        lineage_by_unit = {}

    return ViewUnitMap(
        generation=generation,
        namespace=namespace,
        revision=revision,
        policy_epoch=epoch,
        units_by_view=MappingProxyType(units_by_view),
        fts_map=MappingProxyType(fts_map),
        lineage_by_unit=MappingProxyType(lineage_by_unit),
    )
