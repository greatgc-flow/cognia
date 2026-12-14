"""Build and compare an independent reference snapshot of stage outputs."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from cognia.contracts.ports import RefV1
from cognia.storage.dependencies import DirtyPlan, LineageEdge


_RefKey = tuple[str, str, str, int]
_EdgeKey = tuple[_RefKey, _RefKey, str]
_MismatchValue = RefV1 | LineageEdge | str | None


@dataclass(frozen=True)
class StageOutput:
    ref: RefV1
    owner: str
    edges: tuple[LineageEdge, ...]


@dataclass(frozen=True)
class BuildMismatch:
    kind: str
    ref: RefV1
    expected: _MismatchValue
    actual: _MismatchValue


class StageBuilder(Protocol):
    def __call__(self, ref: RefV1, *, use_cache: bool) -> StageOutput: ...


def _ref_key(ref: RefV1) -> _RefKey:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def build_reference(
    dirty_plan: DirtyPlan, *, inventory: Iterable[RefV1], build_stage: StageBuilder
) -> tuple[StageOutput, ...]:
    """Build every inventory ref from pinned inputs with cache reads disabled.

    The dirty page supplies a preferred order. The pinned inventory determines
    membership, and the callback builds each output directly from pinned inputs.
    """
    pending = {_ref_key(ref): ref for ref in inventory}
    ordered: list[RefV1] = []
    for planned_ref in dirty_plan.ordered:
        ref = pending.pop(_ref_key(planned_ref), None)
        if ref is not None:
            ordered.append(ref)
    ordered.extend(pending.values())
    return tuple(build_stage(ref, use_cache=False) for ref in ordered)


def _edges_by_key(outputs: Iterable[StageOutput]) -> dict[_EdgeKey, LineageEdge]:
    return {
        (_ref_key(edge["from_ref"]), _ref_key(edge["to_ref"]), edge["relation"]): edge
        for output in outputs
        for edge in output.edges
    }


def compare_builds(
    *, reference: Iterable[StageOutput], incremental: Iterable[StageOutput]
) -> tuple[BuildMismatch, ...]:
    """Report differences in output membership, lineage edges, and ownership."""
    expected_outputs = {_ref_key(output.ref): output for output in reference}
    actual_outputs = {_ref_key(output.ref): output for output in incremental}
    mismatches: list[BuildMismatch] = []

    for key in sorted(expected_outputs.keys() - actual_outputs.keys()):
        ref = expected_outputs[key].ref
        mismatches.append(BuildMismatch("missing_output", ref, ref, None))
    for key in sorted(actual_outputs.keys() - expected_outputs.keys()):
        ref = actual_outputs[key].ref
        mismatches.append(BuildMismatch("unexpected_output", ref, None, ref))
    for key in sorted(expected_outputs.keys() & actual_outputs.keys()):
        expected, actual = expected_outputs[key], actual_outputs[key]
        if expected.owner != actual.owner:
            mismatches.append(BuildMismatch("owner", expected.ref, expected.owner, actual.owner))

    expected_edges = _edges_by_key(expected_outputs.values())
    actual_edges = _edges_by_key(actual_outputs.values())
    for key in sorted(expected_edges.keys() - actual_edges.keys()):
        edge = expected_edges[key]
        mismatches.append(BuildMismatch("missing_edge", edge["from_ref"], edge, None))
    for key in sorted(actual_edges.keys() - expected_edges.keys()):
        edge = actual_edges[key]
        mismatches.append(BuildMismatch("unexpected_edge", edge["from_ref"], None, edge))

    return tuple(mismatches)
