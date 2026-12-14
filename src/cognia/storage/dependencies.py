"""Dependency planning over scoped T3 lineage."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from dataclasses import asdict, dataclass, field
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from typing import TypeVar, TypedDict

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion


_RefKey = tuple[str, str, str, int]
_PlanningItem = TypeVar("_PlanningItem")
_DEFAULT_MAX_PLANNING_WORK = 100_000
_BUILD_RELATIONS = frozenset(
    {"parsed_from", "chunk_of", "extracted_from", "represents", "derived_from", "renders", "indexes"}
)


class LineageEdge(TypedDict):
    from_ref: RefV1
    to_ref: RefV1
    relation: str


class PlanningWorkLimitExceeded(ValueError):
    """Initial dirty planning exhausted its input work limit."""


@dataclass(frozen=True)
class _DirtyCheckpoint:
    plan_digest: str
    view_token: str
    ordered: tuple[RefV1, ...] = field(repr=False, compare=False)


@dataclass(frozen=True)
class DirtyCursor:
    offset: int
    _checkpoint: _DirtyCheckpoint = field(repr=False)

    @property
    def plan_digest(self) -> str:
        return self._checkpoint.plan_digest


@dataclass(frozen=True)
class DirtyPlan:
    ordered: tuple[RefV1, ...]
    cursor: DirtyCursor | None


@dataclass(frozen=True)
class SourceFingerprints:
    content: str
    provenance: str


class StageInputs(TypedDict):
    namespace: str
    raw_digest: str
    normalized_text_digest: str
    parser: str
    embedding_profile: str
    trust: str
    policy_epoch: int
    effective_scope_ids: tuple[str, ...]


def _ref_key(ref: RefV1) -> _RefKey:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def _digest(domain: str, *parts: object) -> str:
    payload = json.dumps((domain, *parts), sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def _reverse_closure(
    roots: set[_RefKey], dependents: Mapping[_RefKey, set[_RefKey]], allowed: Set[_RefKey]
) -> set[_RefKey]:
    affected = {root for root in roots if root in allowed}
    pending = list(affected)
    while pending:
        key = pending.pop()
        children = {
            child for child in dependents.get(key, ()) if child in allowed and child not in affected
        }
        affected.update(children)
        pending.extend(children)
    return affected


def _dirty_page(checkpoint: _DirtyCheckpoint, offset: int, budget: int) -> DirtyPlan:
    end = offset + budget
    cursor = DirtyCursor(end, checkpoint) if end < len(checkpoint.ordered) else None
    return DirtyPlan(tuple(ref.copy() for ref in checkpoint.ordered[offset:end]), cursor)


def plan_dirty(
    edges: Iterable[LineageEdge] | None = None,
    changed: Iterable[RefV1] | None = None,
    *,
    budget: int,
    max_planning_work: int = _DEFAULT_MAX_PLANNING_WORK,
    visible_refs: Callable[[Iterable[RefV1]], Iterable[RefV1]] | None = None,
    cursor: DirtyCursor | None = None,
    view_token: str | None = None,
) -> DirtyPlan:
    """Plan a page from a pinned T3 view using a scope-bound A5 visibility callback.

    For pagination, the caller supplies a view token from the pinned lineage
    and authorization snapshot, including the effective scope. On resume,
    supply only the cursor, budget, and a freshly resolved token for the current
    view and visibility. The token must change when either snapshot changes.
    The in-process cursor retains the plan after visibility and cycle checks.

    Initial planning shares max_planning_work across iterator advances for
    changed refs, lineage edges and visibility results, including the advances
    that detect exhaustion. This bounds the input to both closure walks and
    the topological sort. Exhausting the budget raises PlanningWorkLimitExceeded
    before a page is emitted.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError("budget must be a positive integer")

    if cursor is not None:
        if edges is not None or changed is not None or visible_refs is not None:
            raise ValueError("resume with the cursor, budget and current view token")
        checkpoint = cursor._checkpoint
        if view_token != checkpoint.view_token or not 0 < cursor.offset < len(checkpoint.ordered):
            raise ValueError("stale dirty plan cursor")
        return _dirty_page(checkpoint, cursor.offset, budget)

    if edges is None or changed is None or visible_refs is None:
        raise ValueError("initial planning requires lineage, changed refs and visibility")

    if type(max_planning_work) is not int or max_planning_work < 1:
        raise ValueError("max_planning_work must be a positive integer")
    remaining_work = max_planning_work

    def bounded_input(items: Iterable[_PlanningItem]) -> Iterator[_PlanningItem]:
        nonlocal remaining_work
        iterator = iter(items)
        while remaining_work:
            remaining_work -= 1
            try:
                item = next(iterator)
            except StopIteration:
                return
            yield item
        raise PlanningWorkLimitExceeded(f"dirty planning work limit of {max_planning_work} exceeded")

    refs = {_ref_key(ref): ref for ref in bounded_input(changed)}
    roots = set(refs)
    namespaces = {key[0] for key in roots}
    if len(namespaces) > 1:
        raise ValueError("dirty roots must share a namespace")

    dependents: dict[_RefKey, set[_RefKey]] = defaultdict(set)
    prerequisites: dict[_RefKey, set[_RefKey]] = defaultdict(set)
    for edge in bounded_input(edges):
        if edge["relation"] not in _BUILD_RELATIONS:
            continue
        dependent, prerequisite = edge["from_ref"], edge["to_ref"]
        if dependent["namespace"] != prerequisite["namespace"] or dependent["namespace"] not in namespaces:
            continue
        child, parent = _ref_key(dependent), _ref_key(prerequisite)
        refs[child], refs[parent] = dependent, prerequisite
        dependents[parent].add(child)
        prerequisites[child].add(parent)

    candidates = _reverse_closure(roots, dependents, refs.keys())
    visible_candidates = visible_refs(refs[key] for key in sorted(candidates))
    visible = {_ref_key(ref) for ref in bounded_input(visible_candidates)}
    affected = _reverse_closure(roots, dependents, candidates & visible)

    graph = {key: sorted(prerequisites[key] & affected) for key in sorted(affected)}
    try:
        ordered = tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("dependency cycle") from exc

    if len(ordered) <= budget:
        return DirtyPlan(tuple(refs[key].copy() for key in ordered), None)
    if not view_token:
        raise ValueError("dirty plan pagination requires a view token")
    checkpoint = _DirtyCheckpoint(
        plan_digest=_digest("dirty-plan-v2", view_token, sorted(roots), list(graph.items())),
        view_token=view_token,
        ordered=tuple(refs[key].copy() for key in ordered),
    )
    return _dirty_page(checkpoint, 0, budget)


def move_source_alias(
    aliases: Mapping[SourceOrigin, RefV1], old: SourceOrigin, new: SourceOrigin
) -> dict[SourceOrigin, RefV1]:
    """Apply an explicit move in a registry scoped and authorized by the caller."""
    source = aliases[old]
    existing = aliases.get(new)
    if existing is not None:
        if _ref_key(existing)[:3] != _ref_key(source)[:3]:
            raise ValueError("destination alias belongs to another source")
        if existing["revision"] > source["revision"]:
            return dict(aliases)
    return {**aliases, new: source}


def source_fingerprints(
    source: SourceVersion, *, normalized_text_digest: str, origin_valid_until: str | None
) -> SourceFingerprints:
    """Compute independent content and provenance fingerprints within a namespace."""
    return SourceFingerprints(
        content=_digest("source-content-v1", source.source_ref["namespace"], normalized_text_digest),
        provenance=_digest(
            "source-provenance-v1", source.source_ref, source.raw_ref, asdict(source.origin), origin_valid_until
        ),
    )


def _stage_keys(inputs: StageInputs) -> dict[str, str]:
    namespace = inputs["namespace"]
    scopes = sorted(set(inputs["effective_scope_ids"]))
    access = (inputs["policy_epoch"], scopes)
    parse = _digest("parse-v1", namespace, inputs["raw_digest"], inputs["parser"])
    embed = _digest(
        "embed-v1", namespace, inputs["normalized_text_digest"], inputs["embedding_profile"], access
    )
    visibility = _digest("visibility-v1", namespace, inputs["trust"], access)
    return {
        "parse": parse,
        "embed": embed,
        "lineage": _digest("lineage-v1", parse, visibility),
        "visibility": visibility,
    }


def dirty_stages(before: StageInputs, after: StageInputs) -> frozenset[str]:
    """Return stages whose inputs changed. Reuse still requires current authorization."""
    previous = _stage_keys(before)
    return frozenset(stage for stage, key in _stage_keys(after).items() if key != previous[stage])
