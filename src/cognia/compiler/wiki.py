"""Compiler entry points for Wiki projection and structured edits."""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from html import escape
from urllib.parse import quote

from cognia.compiler.taxonomy import (
    MaintenanceProposal,
    Placement,
    _catalog_depths,
    plan_maintenance,
)


DEFAULT_WIKI_COOLDOWN_SECONDS = 604_800


def active_cooldown_nodes(
    last_moved_at: Mapping[str, datetime], *, now: datetime,
    cooldown_seconds: int = DEFAULT_WIKI_COOLDOWN_SECONDS,
) -> frozenset[str]:
    if type(cooldown_seconds) is not int or cooldown_seconds < 0 or now.utcoffset() is None:
        raise ValueError("INVALID_COOLDOWN")
    if any(moved_at.utcoffset() is None for moved_at in last_moved_at.values()):
        raise ValueError("INVALID_COOLDOWN")
    duration = timedelta(seconds=cooldown_seconds)
    now_utc = now.astimezone(UTC)
    return frozenset(
        node for node, moved_at in last_moved_at.items()
        if now_utc - moved_at.astimezone(UTC) < duration
    )


@dataclass(frozen=True)
class WikiMaintenancePlan:
    touched_nodes: tuple[str, ...]
    deferred_nodes: tuple[str, ...]
    proposals: tuple[MaintenanceProposal, ...]
    blocked_cooldown_nodes: tuple[str, ...]
    applied_moves: tuple[()] = ()


def plan_wiki_maintenance(
    parents: Mapping[str, str | None],
    token_counts: Mapping[str, int],
    *,
    cooldown_active: Set[str],
    max_nodes: int = 64,
    split_threshold: int = 3000,
    merge_threshold: int = 1250,
    last_moved_at: Mapping[str, datetime] | None = None,
    now: datetime | None = None,
    cooldown_seconds: int = DEFAULT_WIKI_COOLDOWN_SECONDS,
) -> WikiMaintenancePlan:
    """Plan reviewed Wiki moves subject to the cooldown on each page."""
    if last_moved_at is not None:
        if now is None:
            raise ValueError("INVALID_COOLDOWN")
        cooldown_active = cooldown_active | active_cooldown_nodes(
            last_moved_at, now=now, cooldown_seconds=cooldown_seconds,
        )
    # Collect eligible merges as well as splits before applying Wiki cooldown.
    plan = plan_maintenance(
        parents,
        token_counts,
        cooldown_active=frozenset(),
        max_nodes=max_nodes,
        split_threshold=split_threshold,
        merge_threshold=merge_threshold,
    )
    proposals: list[MaintenanceProposal] = []
    blocked_nodes: list[str] = []
    for proposal in plan.proposals:
        if proposal.node_id in cooldown_active:
            blocked_nodes.append(proposal.node_id)
        else:
            proposals.append(proposal)
    return WikiMaintenancePlan(
        touched_nodes=plan.touched_nodes,
        deferred_nodes=plan.deferred_nodes,
        proposals=tuple(proposals),
        blocked_cooldown_nodes=tuple(sorted(blocked_nodes)),
    )


def _item_link(page_id: str, item_id: str) -> str:
    label = escape(item_id).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"[{label}]({quote(page_id, safe='')}#{quote(item_id, safe='')})"


def render_wiki_pages(
    parents: Mapping[str, str | None],
    items: Mapping[str, str],
    exception_links: Mapping[str, str],
    placements: Iterable[Placement],
) -> dict[str, str]:
    """Render primary content, secondary references, and rule-to-exception links."""
    _catalog_depths(parents)
    owners: dict[str, str] = {}
    references: dict[str, set[str]] = defaultdict(set)
    for placement in placements:
        if placement.kind == "pending":
            continue
        item_id, page_id = placement.item_id, placement.node_id
        if page_id is None or page_id not in parents:
            raise ValueError("UNKNOWN_PAGE")
        if item_id not in items:
            raise ValueError("UNKNOWN_ITEM")
        if placement.kind == "primary":
            if item_id in owners and owners[item_id] != page_id:
                raise ValueError("DUPLICATE_OWNER")
            owners[item_id] = page_id
        else:
            references[page_id].add(item_id)

    exceptions: dict[str, list[str]] = defaultdict(list)
    unplaced: dict[str, int] = defaultdict(int)
    for exception_id, rule_id in sorted(exception_links.items()):
        if rule_id not in owners:
            continue
        if exception_id in owners:
            exceptions[rule_id].append(exception_id)
        else:
            unplaced[rule_id] += 1

    sections: dict[str, list[str]] = {page_id: [] for page_id in sorted(parents)}
    for item_id, page_id in sorted(owners.items()):
        section = [f'<a id="{escape(item_id)}"></a>', f"## {item_id}", items[item_id]]
        section.extend(
            f"Exception: {_item_link(owners[exception_id], exception_id)}"
            for exception_id in exceptions.get(item_id, ())
        )
        if unplaced.get(item_id):
            section.append(f"Exceptions not placed: {unplaced[item_id]}")
        sections[page_id].append("\n\n".join(section))

    for page_id, item_ids in references.items():
        sections[page_id].extend(
            f"See {_item_link(owners[item_id], item_id)}"
            for item_id in sorted(item_ids)
            if item_id in owners and owners[item_id] != page_id
        )
    return {page_id: "\n\n".join(parts) for page_id, parts in sections.items()}


def split_and_rename_page(
    old_page_id: str,
    new_page_id: str,
    placements: Iterable[Placement],
    split_destinations: Mapping[str, str],
) -> tuple[tuple[Placement, ...], dict[str, str]]:
    """Move placements while retaining the item IDs used by exception links."""
    moved: list[Placement] = []
    for placement in placements:
        if placement.node_id == old_page_id:
            destination = new_page_id
            if placement.kind == "primary":
                destination = split_destinations.get(placement.item_id, new_page_id)
            placement = replace(placement, node_id=destination)
        moved.append(placement)
    aliases = {old_page_id: new_page_id} if old_page_id != new_page_id else {}
    return tuple(moved), aliases


def resolve_alias(page_id: str, aliases: Mapping[str, str]) -> str:
    """Resolve one alias lookup to its recorded page ID."""
    return aliases.get(page_id, page_id)


_PATCH_FIELDS = {"set_title": "title", "set_text": "text", "reorder_items": "items"}
PatchValue = str | tuple[str, ...]
PatchOperations = tuple[tuple[str, PatchValue], ...]


@dataclass(frozen=True)
class WikiPatch:
    page_id: str
    base_rev: int
    ops: PatchOperations
    digest: str


def _patch_digest(page_id: str, base_rev: int, ops: PatchOperations) -> str:
    payload = json.dumps((page_id, base_rev, ops), separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def build_wiki_patch(
    page_id: str, base_rev: int, ops: Iterable[Mapping[str, object]]
) -> WikiPatch:
    """Stage immutable structured operations and digest them in supplied order."""
    parsed_ops: list[tuple[str, PatchValue]] = []
    for operation in ops:
        name, value = operation.get("op"), operation.get("value")
        if not isinstance(name, str) or name not in _PATCH_FIELDS:
            raise ValueError("INVALID_PATCH_OP")
        if name == "reorder_items":
            if not isinstance(value, (tuple, list)) or not all(
                isinstance(item_id, str) for item_id in value
            ):
                raise ValueError("INVALID_PATCH_OP")
            parsed_ops.append((name, tuple(value)))
        else:
            if not isinstance(value, str):
                raise ValueError("INVALID_PATCH_OP")
            parsed_ops.append((name, value))
    frozen_ops = tuple(parsed_ops)
    return WikiPatch(page_id, base_rev, frozen_ops, _patch_digest(page_id, base_rev, frozen_ops))


def apply_wiki_patch(
    page: Mapping[str, object], patch: WikiPatch, *, approved_digest: str
) -> dict[str, object]:
    """Apply an approved edit to a page copy for the caller to stage."""
    if patch.base_rev != page["revision"] or patch.page_id != page["page_id"]:
        raise ValueError("REBASE_REQUIRED")
    if approved_digest != patch.digest or patch.digest != _patch_digest(
        patch.page_id, patch.base_rev, patch.ops
    ):
        raise ValueError("APPROVAL_MISMATCH")
    updated = dict(page)
    for name, value in patch.ops:
        if name not in _PATCH_FIELDS:
            raise ValueError("INVALID_PATCH_OP")
        if name == "reorder_items":
            current_items = updated.get("items")
            if (
                not isinstance(value, tuple)
                or not isinstance(current_items, (list, tuple))
                or len(value) != len(current_items)
                or not all(isinstance(item_id, str) for item_id in current_items)
            ):
                raise ValueError("INVALID_PATCH_OP")
            reordered_ids = set(value)
            if len(reordered_ids) != len(value) or reordered_ids != set(current_items):
                raise ValueError("INVALID_PATCH_OP")
        updated[_PATCH_FIELDS[name]] = list(value) if isinstance(value, tuple) else value
    return updated


LineageRef = tuple[str, str, int]
LineageEdge = tuple[LineageRef, str, LineageRef]
_RELATIONS = {
    "parsed_from": ("span", {"source_version"}),
    "chunk_of": ("chunk", {"span"}),
    "extracted_from": ("atom", {"span"}),
    "represents": ("knowledge_rev", {"atom"}),
    "derived_from": ("knowledge_rev", {"knowledge_rev"}),
    "renders": ("wiki_section", {"knowledge_rev"}),
    "indexes": ("index_unit", {"span", "chunk", "atom", "knowledge_rev", "wiki_section"}),
}


def validate_lineage_edges(edges: Iterable[LineageEdge]) -> None:
    """Validate endpoint kinds and require an acyclic derived-to-input graph."""
    graph: TopologicalSorter[LineageRef] = TopologicalSorter()
    for derived, relation, source in edges:
        allowed = _RELATIONS.get(relation)
        if allowed is None or derived[0] != allowed[0] or source[0] not in allowed[1]:
            raise ValueError("INVALID_LINEAGE_EDGE")
        graph.add(derived, source)
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("CYCLE") from exc
