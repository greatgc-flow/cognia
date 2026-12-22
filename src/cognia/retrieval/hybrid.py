"""Search a pinned generation through its authorized retrieval views."""

from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from json import dumps
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from typing import Literal, cast

from cognia.contracts.ports import RefV1
from cognia.domain.anchors import Anchor
from cognia.retrieval.context import ContextGroup, ContextReader, ContextResult, Policy
from cognia.retrieval.exact_dense import scan_exact_dense
from cognia.retrieval.fusion import RankedRow, RankedShard, fuse_ranked
from cognia.retrieval.lexical import LexicalIndex
from cognia.retrieval.materialize import DensePlacement, MaterializationResult, read_dense_placement
from cognia.retrieval.view_units import ViewUnit, ViewUnitMap
from cognia.runtime.profiles import ProfileSpec


_MAX_CACHE_ENTRIES = 64
_MAX_CURSORS = 128
_Request = tuple[str, str, bool, int]
_CacheKey = tuple[_Request, int, bytes]
_HitKey = str | tuple[str, str, str, int]


@dataclass(frozen=True)
class HybridHit:
    unit_id: str
    view: str
    score: float
    canonical_ref: RefV1 | None
    evidence_unit_key: str | None
    anchors: tuple[Anchor, ...]
    exact_identifier: bool


@dataclass(frozen=True)
class HybridSearchResult:
    generation: str
    policy_epoch: int
    status: Literal["OK", "PARTIAL", "FAILED"]
    hits: tuple[HybridHit, ...]
    context: ContextResult | None
    next_cursor: str | None
    insufficient_budget: bool
    error_code: Literal["INCOMPLETE_COVERAGE"] | None
    query_embed_calls: int


@dataclass(frozen=True)
class _Ranking:
    hits: tuple[HybridHit, ...]
    anchor_permissions: tuple[tuple[str, bool], ...]
    incomplete: bool


@dataclass(frozen=True)
class _Cursor:
    request: _Request
    policy_epoch: int
    authorized_digest: bytes
    ranking: _Ranking
    offset: int


def _hit_key(ref: RefV1 | None, evidence_key: str | None) -> _HitKey:
    if ref is not None:
        return ref["namespace"], ref["kind"], ref["id"], ref["revision"]
    assert evidence_key is not None
    return evidence_key


def _filter_context(context: ContextResult, policy: Policy) -> ContextResult:
    groups: list[ContextGroup] = []
    for group in context.groups:
        members = tuple(member for member in group["members"] if policy.allows(member[0]))
        if members or not group["members"]:
            groups.append(ContextGroup(id=group["id"], members=members))
    return replace(
        context,
        groups=tuple(groups),
        used_tokens=sum(cost for group in groups for _, cost in group["members"]),
    )


class HybridRetriever:
    def __init__(
        self, *, root: Path, materialized: MaterializationResult, unit_map: ViewUnitMap,
        profile: ProfileSpec, embed_query: Callable[[str], Sequence[float]],
        lexical: LexicalIndex | None = None, context_reader: ContextReader | None = None,
        anchors_by_unit: Mapping[str, Sequence[Anchor]] | None = None,
        replicas_by_partition: Mapping[str, Sequence[str]] | None = None,
        partition_fetch: Callable[[Path, DensePlacement], Mapping[str, memoryview]] | None = None,
    ) -> None:
        if materialized.generation != unit_map.generation:
            raise ValueError("GENERATION_MISMATCH")
        if materialized.profile_id != profile.profile_id or materialized.dimension != profile.dimensions:
            raise ValueError("INVALID_PROFILE")
        self._root = root
        self._materialized = materialized
        self._unit_map = unit_map
        self._units = {
            unit.unit_id: unit for units in unit_map.units_by_view.values() for unit in units
            if unit.source_ref.get("namespace") == unit_map.namespace
        }
        self._profile = profile
        self._embed_query = embed_query
        self._lexical = lexical
        self._context_reader = context_reader
        self._anchors = {
            unit_id: deepcopy(tuple(anchors)) for unit_id, anchors in (anchors_by_unit or {}).items()
        }
        self._replicas = {
            partition: tuple(replicas) for partition, replicas in (replicas_by_partition or {}).items()
        }
        self._fetch = read_dense_placement if partition_fetch is None else partition_fetch
        self._lock = Lock()
        self._cache: OrderedDict[_CacheKey, _Ranking] = OrderedDict()
        self._cursors: OrderedDict[str, _Cursor] = OrderedDict()

    @staticmethod
    def _allows_unit(unit: ViewUnit, policy: Policy) -> bool:
        if not policy.allows(unit.unit_id) or not policy.allows(unit.leaf_id):
            return False
        if unit.view == "evidence":
            return True
        ref_id = unit.source_ref.get("id")
        return isinstance(ref_id, str) and policy.allows(ref_id)

    def _rank(
        self, query: str, policy: Policy, authorized: set[str], strict: bool, limit: int,
    ) -> tuple[_Ranking, int]:
        generation = self._materialized.generation
        shards: list[RankedShard] = []
        representatives: dict[_HitKey, str] = {}
        permissions: dict[str, bool] = {}

        def row(unit_id: str, rank: int, extra_anchors: tuple[Anchor, ...] = ()) -> RankedRow:
            unit = self._units[unit_id]
            canonical_ref = None if unit.view == "evidence" else cast(RefV1, dict(unit.source_ref))
            evidence_key = unit_id if canonical_ref is None else None
            key = _hit_key(canonical_ref, evidence_key)
            current = representatives.get(key)
            if current is None or (unit_id != query, unit_id) < (current != query, current):
                representatives[key] = unit_id
            anchors = []
            for anchor in (*self._anchors.get(unit_id, ()), *extra_anchors):
                source = anchor["source"]
                if source["namespace"] != self._unit_map.namespace:
                    continue
                source_id = source["id"]
                if source_id not in permissions:
                    permissions[source_id] = policy.allows(source_id)
                if permissions[source_id]:
                    anchors.append(anchor)
            return RankedRow(rank, canonical_ref, evidence_key, tuple(anchors), unit_id == query)

        lexical_matches: dict[str, tuple[Anchor, ...]] = {}
        if query in authorized and query in self._unit_map.fts_map:
            lexical_matches[query] = ()
        if self._lexical is not None:
            for hit in self._lexical.lookup(generation, query):
                if hit.unit_id in authorized:
                    lexical_matches[hit.unit_id] = (hit.anchor,)
        if lexical_matches:
            rows = tuple(
                row(unit_id, rank, anchors)
                for rank, (unit_id, anchors) in enumerate(lexical_matches.items(), 1)
            )
            shards.append(RankedShard(("lexical", "fts5"), "fts5", "fts5", rows))

        calls = 0
        incomplete = False
        placements = self._materialized.placements
        if any(authorized.intersection(placement.unit_ids) for placement in placements):
            vector = self._embed_query(f"{self._profile.query_prefix or ''}{query}")
            calls = 1
            best: dict[str, float] = {}
            for placement in placements:
                placement_ids = authorized.intersection(placement.unit_ids)
                if not placement_ids:
                    continue
                try:
                    batch = self._fetch(self._root, placement)
                except TimeoutError:
                    incomplete = True
                    if strict:
                        return _Ranking((), tuple(permissions.items()), True), calls
                    continue
                ranked = scan_exact_dense(
                    vector, profile_id=self._profile.profile_id, dimension=self._materialized.dimension,
                    authorized_ids=placement_ids, limit=len(placement_ids),
                    read_batches=lambda *_: (batch,),
                )
                del batch
                for unit_id, score in ranked:
                    best[unit_id] = max(score, best.get(unit_id, float("-inf")))
            if best:
                ordered = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))
                rows = tuple(row(unit_id, rank) for rank, (unit_id, _) in enumerate(ordered, 1))
                shards.append(RankedShard(
                    ("dense", self._profile.profile_id), "dense", self._profile.profile_id, rows,
                ))

        hits = []
        for fused in fuse_ranked(shards, limit=limit):
            unit_id = representatives[_hit_key(fused.canonical_ref, fused.evidence_unit_key)]
            hits.append(HybridHit(
                unit_id, self._units[unit_id].view, fused.score, fused.canonical_ref,
                fused.evidence_unit_key, fused.anchors, fused.exact_identifier,
            ))
        return _Ranking(tuple(hits), tuple(permissions.items()), incomplete), calls

    def search(
        self, *, query: str, policy: Policy, limit: int = 10, page_size: int | None = None,
        cursor: str | None = None, strict: bool = False, expand_context: bool = False,
        max_leaves: int = 16, max_tokens: int = 512,
    ) -> HybridSearchResult:
        if (not isinstance(query, str) or not query.strip() or type(limit) is not int or limit < 1
            or (page_size is not None and (type(page_size) is not int or page_size < 1))):
            raise ValueError("INVALID_REQUEST")
        generation = self._materialized.generation
        epoch = policy.epoch
        request = (generation, query, strict, limit)
        state = None
        if cursor is not None:
            with self._lock:
                state = self._cursors.get(cursor)
            if state is None or state.request != request:
                raise ValueError("CURSOR_INVALID")
            if state.policy_epoch != epoch or epoch != self._materialized.policy_epoch:
                raise ValueError("CURSOR_EXPIRED")

        calls = 0

        def empty(*, failed: bool = False, context: ContextResult | None = None) -> HybridSearchResult:
            return HybridSearchResult(
                generation, epoch, "FAILED" if failed else "OK", (), context, None,
                bool(context and context.omitted_group_ids),
                "INCOMPLETE_COVERAGE" if failed else None, calls,
            )

        if epoch != self._materialized.policy_epoch:
            return empty()
        authorized = {
            unit_id for unit_id, unit in self._units.items() if self._allows_unit(unit, policy)
        }
        if policy.epoch != epoch:
            return empty()

        authorized_digest = sha256(dumps(sorted(authorized)).encode("utf-8")).digest()
        key = (request, epoch, authorized_digest)
        if state is None:
            with self._lock:
                ranking = self._cache.get(key)
            if ranking is None or any(
                policy.allows(source) != allowed for source, allowed in ranking.anchor_permissions
            ):
                ranking, calls = self._rank(query, policy, authorized, strict, limit)
            offset = 0
        else:
            ranking = state.ranking
            if state.authorized_digest != authorized_digest or any(
                policy.allows(source) != allowed for source, allowed in ranking.anchor_permissions
            ):
                raise ValueError("CURSOR_EXPIRED")
            offset = state.offset

        if policy.epoch != epoch:
            return empty()
        if strict and ranking.incomplete:
            return empty(failed=True)

        remaining = ranking.hits[offset:]
        context = None
        if expand_context and self._context_reader is not None:
            context = self._context_reader.build(
                seed_leaves=(self._units[hit.unit_id].leaf_id for hit in remaining), policy=policy,
                strict=strict, max_leaves=max_leaves, max_tokens=max_tokens,
            )
            context = _filter_context(context, policy)

        page_hits = remaining[:page_size]
        next_offset = offset + len(page_hits)
        page = deepcopy(tuple(
            hit for hit in page_hits if self._allows_unit(self._units[hit.unit_id], policy)
        ))
        # A fused hit can carry anchors contributed by another authorized unit.
        if (
            any(policy.allows(source) != allowed for source, allowed in ranking.anchor_permissions)
            or policy.epoch != epoch
        ):
            return empty()
        if context is not None and context.status == "FAILED":
            return empty(failed=True, context=context)

        next_cursor = None
        with self._lock:
            if state is None and not ranking.incomplete:
                self._cache[key] = ranking
                self._cache.move_to_end(key)
                if len(self._cache) > _MAX_CACHE_ENTRIES:
                    self._cache.popitem(last=False)
            if next_offset < len(ranking.hits):
                next_cursor = token_urlsafe(24)
                self._cursors[next_cursor] = _Cursor(request, epoch, authorized_digest, ranking, next_offset)
                if len(self._cursors) > _MAX_CURSORS:
                    self._cursors.popitem(last=False)

        partial = ranking.incomplete or (context is not None and context.status == "PARTIAL")
        if policy.epoch != epoch:
            return empty()
        return HybridSearchResult(
            generation, epoch, "PARTIAL" if partial else "OK", page, context, next_cursor,
            bool(context and context.omitted_group_ids), None, calls,
        )
