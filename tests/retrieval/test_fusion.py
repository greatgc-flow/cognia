from __future__ import annotations

from array import array
from hashlib import sha256

import pytest

from cognia.contracts.ports import RefV1
from cognia.domain.anchors import Anchor
from cognia.retrieval import fusion
from cognia.retrieval.exact_dense import scan_exact_dense


def _source(item_id: str, revision: int = 1) -> RefV1:
    return {
        "namespace": "toy",
        "kind": "source_version",
        "id": item_id,
        "revision": revision,
    }


def _shard(
    logical_shard_id: str,
    *rows: fusion.RankedRow,
    family: tuple[str, str] = ("fts", "toy"),
    replica_id: str = "primary",
) -> fusion.RankedShard:
    return fusion.RankedShard(
        family=family, logical_shard_id=logical_shard_id, replica_id=replica_id, rows=rows,
    )


def _anchor(revision: int) -> Anchor:
    return {
        "source": _source("origin", revision),
        "start_byte": 0,
        "end_byte": 1,
        "quote_hash": sha256(b"x").hexdigest(),
        "parser_fp": sha256(b"toy parser").hexdigest(),
    }


def test_mfx21_replicas():
    row = fusion.RankedRow(rank=1, canonical_ref=_source("alpha"))
    shards = (_shard("west", row, replica_id=f"copy-{index}") for index in range(10))

    assert tuple(hit.score for hit in fusion.fuse_ranked(shards, limit=10)) == (1 / 61,)


def test_mfx21_origin():
    first, second = _anchor(1), _anchor(2)
    ref = _source("alpha")
    shards = (
        _shard("west", fusion.RankedRow(rank=1, canonical_ref=ref, anchors=(second,))),
        _shard("east", fusion.RankedRow(rank=1, canonical_ref=ref, anchors=(second, first))),
    )

    assert tuple(hit.anchors for hit in fusion.fuse_ranked(shards, limit=2)) == ((first, second),)


def test_at41_ties():
    """Full shards match global order. Local top-1 drops both revision rows."""
    alpha, zulu = _source("alpha"), _source("zulu")
    exact, newer = _source("lookup"), _source("lookup", 2)
    # Exhaustive ranking for this single family over the same corpus.
    global_ranking = (alpha, zulu, newer, exact)
    oracle = tuple(
        ref for _, ref in sorted(
            enumerate(global_ranking, start=1),
            key=lambda entry: (entry[1] != exact, -1 / (60 + entry[0])),
        )
    )

    alpha_row = fusion.RankedRow(rank=1, canonical_ref=alpha)
    zulu_row = fusion.RankedRow(rank=1, canonical_ref=zulu)
    newer_row = fusion.RankedRow(rank=2, canonical_ref=newer)
    exact_row = fusion.RankedRow(rank=3, canonical_ref=exact, exact_identifier=True)
    # One shard has an additional equivalent row and is returned by two replicas.
    east_rows = (alpha_row, fusion.RankedRow(rank=2, canonical_ref=alpha), exact_row)
    full_shards = (
        _shard("west", zulu_row, newer_row),
        _shard("east", *east_rows),
        _shard("east", *east_rows, replica_id="secondary"),
    )
    truncated_shards = (_shard("west", zulu_row), _shard("east", alpha_row))

    assert tuple(
        tuple(hit.canonical_ref for hit in fusion.fuse_ranked(shards, limit=4))
        for shards in (full_shards, full_shards[::-1], truncated_shards)
    ) == (oracle, oracle, (alpha, zulu))


def _dense_shard(
    profile: str, query: tuple[float, ...], vectors: dict[str, tuple[float, ...]],
    metadata: dict[str, RefV1],
) -> fusion.RankedShard:
    def read_batches(row_ids, profile_id, dimension, max_batch_bytes):
        yield {row_id: memoryview(array("f", vectors[row_id])) for row_id in row_ids}

    ranking = scan_exact_dense(
        query, profile_id=profile, dimension=len(query), authorized_ids=set(vectors),
        read_batches=read_batches, limit=len(vectors),
    )
    rows = tuple(
        fusion.RankedRow(rank=rank, canonical_ref=metadata[row_id])
        for rank, (row_id, _) in enumerate(ranking, start=1)
    )
    return _shard("whole", *rows, family=("dense", profile))


def test_at41_profiles():
    alpha, zulu = _source("alpha"), _source("zulu")
    metadata = {"row-a": alpha, "row-z": zulu}
    first = _dense_shard(
        "p2", (1.0, 0.0), {"row-a": (3.0, 4.0), "row-z": (1.0, 0.0)}, metadata,
    )
    # The raw score sum would favor zulu. The opposing ranks tie.
    second = _dense_shard(
        "p3", (1.0, 0.0, 0.0), {"row-a": (0.0, 1.0, 0.0), "row-z": (-1.0, 10.0, 0.0)},
        metadata,
    )
    score = 1 / 61 + 1 / 62

    assert tuple(
        (hit.canonical_ref, hit.score) for hit in fusion.fuse_ranked((first, second), limit=2)
    ) == ((alpha, score), (zulu, score))


def test_fusion_rank():
    row = fusion.RankedRow(rank=1, evidence_unit_key="excerpt-a")

    assert tuple(hit.score for hit in fusion.fuse_ranked((_shard("west", row),), limit=1)) == (1 / 61,)


@pytest.mark.parametrize(("limit", "rank", "key"), [
    pytest.param(-1, 1, "excerpt-a", id="negative-limit"),
    pytest.param(1.0, 1, "excerpt-a", id="non-integer-limit"),
    pytest.param(1, 1.0, "excerpt-a", id="non-integer-rank"),
    pytest.param(1, 0, "excerpt-a", id="rank-below-one"),
    pytest.param(1, 1, None, id="missing-group-key"),
    pytest.param(1, 1, "", id="empty-group-key"),
])
def test_fusion_rejects_invalid_request(limit, rank, key):
    row = fusion.RankedRow(rank=rank, evidence_unit_key=key)

    with pytest.raises(ValueError, match="^INVALID_REQUEST$"):
        fusion.fuse_ranked((_shard("west", row),), limit=limit)
