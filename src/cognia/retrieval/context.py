"""Pinned retrieval context and lineage consumer."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
from typing import Literal, Protocol, TypedDict

from cognia.retrieval.catalog import CatalogVerification


_MAX_TRACE_CURSORS = 128


class Policy(Protocol):
    @property
    def epoch(self) -> int: ...

    def allows(self, ref: str) -> bool: ...


class ContextGroup(TypedDict):
    id: str
    members: tuple[tuple[str, int], ...]


class TraceEdge(TypedDict):
    ref: str


class TracePage(TypedDict):
    refs: tuple[str, ...]
    next_cursor: str | None
    depth_limited: bool


@dataclass(frozen=True)
class ContextResult:
    generation: str
    status: Literal["OK", "PARTIAL", "FAILED"]
    gaps: tuple[tuple[str, str | None], ...]
    groups: tuple[ContextGroup, ...] = ()
    used_tokens: int = 0
    # These whole groups were omitted because they exceeded the remaining budget.
    omitted_group_ids: tuple[str, ...] = ()
    error_code: Literal["INCOMPLETE_COVERAGE"] | None = None


@dataclass(frozen=True)
class _TraceState:
    root: str
    policy: Policy
    epoch: int
    max_depth: int
    # A parent may have unscanned edges when the page reaches its budget.
    frontier: tuple[tuple[str, int, int], ...]
    # First discovery emits the ref. A shorter path can reopen its subtree.
    best_depth: dict[str, int]


class ContextReader:
    """Read a single F3 catalog generation through shard and lineage adapters.

    The shard supplies already authorized groups for each requested leaf.
    The lineage adapter supplies an indexed sequence of authorized edges
    in stable order for the pinned generation and policy epoch. Offsets and
    edge budgets apply to this view, so denied edges cannot affect paging.
    Trace cursors are local to this reader, root, policy instance, and epoch.
    """

    def __init__(
        self,
        *,
        pin: CatalogVerification,
        required: Iterable[tuple[str, str]],
        fetch: Callable[[str, str, str], Iterable[ContextGroup]],
        neighbors: Callable[[str, Policy], Sequence[TraceEdge]],
    ) -> None:
        self._pin = pin
        self._required_partitions = frozenset(partition for partition, _ in required)
        self._fetch = fetch
        self._neighbors = neighbors
        self._cursors: dict[str, _TraceState] = {}
        self._cursor_lock = Lock()

    def lookup(self, leaf: str) -> str | None:
        """Look up ownership directly in the pinned catalog."""
        return self._pin.owners_by_leaf.get(leaf)

    def build(
        self,
        *,
        seed_leaves: Iterable[str],
        policy: Policy,
        strict: bool,
        max_leaves: int,
        max_tokens: int,
    ) -> ContextResult:
        """Read eligible shards within the leaf budget and pack whole groups.

        Like trace(), discard the entire result if the policy epoch changes.
        Return the pinned generation with OK and no groups, gaps or omissions,
        just as when no leaves are authorized.
        """
        if max_leaves < 0 or max_tokens < 0:
            raise ValueError("Context budgets must be nonnegative")

        epoch = policy.epoch

        def publish(result: ContextResult) -> ContextResult:
            if policy.epoch != epoch:
                return ContextResult(self._pin.generation, "OK", ())
            return result

        eligible = {
            leaf: partition
            for leaf, partition in self._pin.owners_by_leaf.items()
            if partition in self._required_partitions and policy.allows(leaf)
        }
        route = dict.fromkeys(leaf for leaf in seed_leaves if leaf in eligible)
        if strict:
            route.update(dict.fromkeys(sorted(eligible)))
        selected = tuple(route)[:max_leaves]
        eligible_partitions = set(eligible.values())
        catalog_gaps = tuple(gap for gap in self._pin.gaps if gap[0] in eligible_partitions)
        missing_receipts = {partition for partition, placement in catalog_gaps if placement is None}
        unvisited = eligible.keys() - set(selected)
        missing = missing_receipts | {eligible[leaf] for leaf in unvisited}

        candidates: list[ContextGroup] = []
        for leaf in selected:
            partition = eligible[leaf]
            if partition in missing_receipts:
                continue
            try:
                groups = tuple(
                    group.copy() for group in self._fetch(self._pin.generation, partition, leaf)
                )
            except TimeoutError:
                missing.add(partition)
            else:
                candidates.extend(groups)

        coverage_gaps = {(partition, None) for partition in missing}
        uncovered_placements = {gap for gap in catalog_gaps if gap[0] not in missing}
        gaps = tuple(sorted(coverage_gaps | uncovered_placements, key=lambda gap: (gap[0], gap[1] or "")))
        if strict and gaps:
            return publish(ContextResult(
                self._pin.generation, "FAILED", gaps, error_code="INCOMPLETE_COVERAGE",
            ))

        packed: list[ContextGroup] = []
        omitted: list[str] = []
        used_tokens = 0
        for group in candidates:
            costs = tuple(cost for _, cost in group["members"])
            if any(cost < 0 for cost in costs):
                raise ValueError("Group token counts must be nonnegative")
            group_tokens = sum(costs)
            if used_tokens + group_tokens > max_tokens:
                omitted.append(group["id"])
                continue
            packed.append(group)
            used_tokens += group_tokens
        return publish(ContextResult(
            self._pin.generation, "PARTIAL" if gaps else "OK", gaps,
            tuple(packed), used_tokens, tuple(omitted),
        ))

    def trace(
        self,
        root: str,
        *,
        policy: Policy,
        max_nodes: int,
        cursor: str | None = None,
        max_depth: int = 8,
        max_edges: int = 1_000,
    ) -> TracePage:
        """Page through authorized descendants, bounding expansions and output."""
        if min(max_nodes, max_depth, max_edges) <= 0:
            raise ValueError("Trace budgets must be positive")
        epoch = policy.epoch
        if cursor is None:
            state = _TraceState(root, policy, epoch, max_depth, ((root, 0, 0),), {root: 0})
        else:
            with self._cursor_lock:
                state = self._cursors.get(cursor)
            if (
                state is None or state.root != root or state.policy is not policy
                or state.epoch != epoch or state.max_depth != max_depth
            ):
                raise ValueError("Invalid trace cursor")
        empty: TracePage = {"refs": (), "next_cursor": None, "depth_limited": False}
        if not policy.allows(root):
            return empty

        frontier = list(state.frontier)
        best_depth = state.best_depth.copy()
        refs: list[str] = []
        loaded: dict[str, Sequence[TraceEdge]] = {}
        scanned = 0
        depth_limited = False
        while frontier and scanned < max_edges and len(refs) < max_nodes:
            parent, depth, offset = frontier.pop()
            if not policy.allows(parent):
                continue
            if parent not in loaded:
                if len(loaded) == max_nodes:
                    frontier.append((parent, depth, offset))
                    break
                loaded[parent] = self._neighbors(parent, policy)
            edges = loaded[parent]
            child = None
            while offset < len(edges) and scanned < max_edges:
                ref = edges[offset]["ref"]
                scanned += 1
                offset += 1
                previous = best_depth.get(ref)
                if previous is not None and previous <= depth + 1:
                    continue
                if not policy.allows(ref):
                    continue
                best_depth[ref] = depth + 1
                if previous is None:
                    refs.append(ref)
                child = ref
                break
            if offset < len(edges):
                frontier.append((parent, depth, offset))
            if child is not None:
                if depth + 1 < max_depth:
                    frontier.append((child, depth + 1, 0))
                else:
                    depth_limited = True

        if policy.epoch != epoch or not policy.allows(root):
            return empty
        visible = tuple(ref for ref in refs if policy.allows(ref))
        # Even the final visibility checks may have crossed an epoch boundary.
        if policy.epoch != epoch:
            return empty
        next_cursor = None
        if frontier:
            next_cursor = token_urlsafe(24)
            with self._cursor_lock:
                if len(self._cursors) == _MAX_TRACE_CURSORS:
                    self._cursors.pop(next(iter(self._cursors)))
                self._cursors[next_cursor] = _TraceState(
                    root, policy, epoch, max_depth, tuple(frontier), best_depth,
                )
        return {"refs": visible, "next_cursor": next_cursor, "depth_limited": depth_limited}
