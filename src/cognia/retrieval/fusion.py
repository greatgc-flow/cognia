"""Fuse preauthorized rankings for one pinned namespace and generation."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from math import fsum
from typing import Literal

from cognia.contracts.ports import RefV1
from cognia.domain.anchors import Anchor


_Family = tuple[str, str]
_RefKey = tuple[str, str, str, int]
_GroupKey = tuple[Literal["ref"], _RefKey] | tuple[Literal["evidence"], str]
_AnchorKey = tuple[_RefKey, int, int]


@dataclass(frozen=True)
class RankedRow:
    rank: int
    canonical_ref: RefV1 | None = None
    evidence_unit_key: str | None = None
    anchors: tuple[Anchor, ...] = ()
    exact_identifier: bool = False


@dataclass(frozen=True)
class RankedShard:
    """One replica's ranking for a (channel, profile) family and logical shard."""

    family: _Family
    logical_shard_id: str
    replica_id: str
    rows: tuple[RankedRow, ...]


@dataclass(frozen=True)
class FusedHit:
    score: float
    canonical_ref: RefV1 | None
    evidence_unit_key: str | None
    anchors: tuple[Anchor, ...]
    exact_identifier: bool


@dataclass
class _Group:
    ranks: dict[_Family, int] = field(default_factory=dict)
    anchors: dict[_AnchorKey, Anchor] = field(default_factory=dict)
    exact_identifier: bool = False


def _ref_key(ref: RefV1) -> _RefKey:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def _group_key(row: RankedRow) -> _GroupKey:
    if row.canonical_ref is not None:
        return "ref", _ref_key(row.canonical_ref)
    if row.evidence_unit_key:
        return "evidence", row.evidence_unit_key
    raise ValueError("INVALID_REQUEST")


def _anchor_metadata(anchor: Anchor) -> tuple[str, str]:
    return anchor["quote_hash"], anchor["parser_fp"]


def _add_row(group: _Group, family: _Family, row: RankedRow) -> None:
    # The family minimum collapses replicas and equivalent rows in one pass.
    group.ranks[family] = min(row.rank, group.ranks.get(family, row.rank))
    group.exact_identifier |= row.exact_identifier
    for anchor in row.anchors:
        key = _ref_key(anchor["source"]), anchor["start_byte"], anchor["end_byte"]
        previous = group.anchors.get(key)
        if previous is None or _anchor_metadata(anchor) < _anchor_metadata(previous):
            group.anchors[key] = anchor


def _fused_hit(key: _GroupKey, group: _Group, score: float) -> FusedHit:
    canonical_ref: RefV1 | None = None
    evidence_unit_key = None
    if key[0] == "ref":
        namespace, kind, item_id, revision = key[1]
        canonical_ref = RefV1(namespace=namespace, kind=kind, id=item_id, revision=revision)
    else:
        evidence_unit_key = key[1]
    return FusedHit(
        score=score,
        canonical_ref=canonical_ref,
        evidence_unit_key=evidence_unit_key,
        anchors=tuple(group.anchors[key] for key in sorted(group.anchors)),
        exact_identifier=group.exact_identifier,
    )


def fuse_ranked(shards: Iterable[RankedShard], *, limit: int) -> tuple[FusedHit, ...]:
    """Rank groups by exact identifier status, then reciprocal rank and group key.

    Shard-local ranks approximate a global ranking. Local top-k truncation can
    omit groups and family votes that an exhaustive ranking would include.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("INVALID_REQUEST")
    groups: dict[_GroupKey, _Group] = {}
    for shard in shards:
        for row in shard.rows:
            if type(row.rank) is not int or row.rank < 1:
                raise ValueError("INVALID_REQUEST")
            key = _group_key(row)
            group = groups.get(key)
            if group is None:
                group = groups[key] = _Group()
            _add_row(group, shard.family, row)

    ranked_groups = []
    for key, group in groups.items():
        score = fsum(1 / (60 + group.ranks[family]) for family in sorted(group.ranks))
        ranked_groups.append((not group.exact_identifier, -score, key))
    ranked_groups.sort()
    return tuple(
        _fused_hit(key, groups[key], -negative_score)
        for _, negative_score, key in ranked_groups[:limit]
    )
