"""Dependency planning over scoped T3 lineage."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import asdict, dataclass
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from typing import TypedDict

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion


_RefKey = tuple[str, str, str, int]
_BUILD_RELATIONS = frozenset(
    {"parsed_from", "chunk_of", "extracted_from", "represents", "derived_from", "renders", "indexes"}
)


class LineageEdge(TypedDict):
    from_ref: RefV1
    to_ref: RefV1
    relation: str


@dataclass(frozen=True)
class DirtyCursor:
    plan_digest: str
    offset: int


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


def plan_dirty(
    edges: Iterable[LineageEdge],
    changed: Iterable[RefV1],
    *,
    budget: int,
    visible_refs: Callable[[Iterable[RefV1]], Iterable[RefV1]],
    cursor: DirtyCursor | None = None,
) -> DirtyPlan:
    """Plan a page from a pinned T3 view using a scope-bound A5 visibility callback.

    Each page checks visibility for the reachable refs and validates the
    affected graph before emitting up to budget refs. Restart if the cursor
    is stale.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError("budget must be a positive integer")

    refs = {_ref_key(ref): ref for ref in changed}
    roots = set(refs)
    namespaces = {key[0] for key in roots}
    if len(namespaces) > 1:
        raise ValueError("dirty roots must share a namespace")

    dependents: dict[_RefKey, set[_RefKey]] = defaultdict(set)
    prerequisites: dict[_RefKey, set[_RefKey]] = defaultdict(set)
    for edge in edges:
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
    visible = {_ref_key(ref) for ref in visible_refs(refs[key] for key in sorted(candidates))}
    affected = _reverse_closure(roots, dependents, candidates & visible)

    graph = {key: sorted(prerequisites[key] & affected) for key in sorted(affected)}
    try:
        ordered = tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("dependency cycle") from exc

    plan_digest = _digest("dirty-plan-v1", sorted(roots), list(graph.items()))
    offset = 0
    if cursor is not None:
        if cursor.plan_digest != plan_digest or not 0 < cursor.offset < len(ordered):
            raise ValueError("stale dirty plan cursor")
        offset = cursor.offset
    end = offset + budget
    next_cursor = DirtyCursor(plan_digest, end) if end < len(ordered) else None
    return DirtyPlan(tuple(refs[key].copy() for key in ordered[offset:end]), next_cursor)


def move_source_alias(
    aliases: Mapping[SourceOrigin, RefV1], old: SourceOrigin, new: SourceOrigin
) -> dict[SourceOrigin, RefV1]:
    """Apply an explicit move in a registry scoped and authorized by the caller."""
    source = aliases[old]
    existing = aliases.get(new)
    if existing is not None and _ref_key(existing)[:3] != _ref_key(source)[:3]:
        raise ValueError("destination alias belongs to another source")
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
