"""Ranked catalogue routing and partial-tier statistics (wave 1240)."""

import sqlite3
from collections.abc import Sequence
from contextlib import closing

import pytest

from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import publish
from tests.storage.test_catalogue import _catalogue_file, _drop_catalogue, _lexical_opens
from tests.storage.test_publish import CTX, Lab, lexical_lab  # noqa: F401
from tests.storage.test_publish_rank import PARTIAL_PARTS, publish_sources


_NO_MATCH = (("s3a", b"unrelated one\n"), ("s3b", b"unrelated two\n"), ("s3c", b"unrelated three\n"))


@pytest.mark.parametrize(("query", "units", "partial"), [
    ("alpha", {"s1a", "s4a"}, 0),
    ("alpha gamma", {"s1a", "s2a", "s4a"}, 2),
    ("s1a", {"s1a"}, 0),
])
def test_index_ranked_equals_per_source(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, query: str, units: set[str], partial: int,
) -> None:
    """R11a ranked preserves the complete lookup while skipping a no-match source."""
    generations = publish_sources(lexical_lab, {
        **PARTIAL_PARTS, 3: _NO_MATCH, 4: (("s4a", b"alpha gamma\n"),),
    })
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    rank = publish.Ranking(10)

    with reader.pin(CTX, generations[-1]) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank)
        indexed_keys = {target.split("/")[-2] for target in opened}
        opened.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank)

    assert indexed == per_source
    assert not indexed.stale and not indexed.missing and not indexed.legacy
    assert indexed.searched == len(generations)
    assert {hit.unit_id for _, hit, _ in indexed.hits} == units
    assert indexed.partial == partial
    assert {target.split("/")[-2] for target in opened} == set(generations)
    assert indexed_keys == {key for key, _, _ in indexed.hits}


def test_index_part_counts_equal_sum(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """Partial weights count rows from catalogued nonmatches and uncatalogued members."""
    _, uncatalogued, nonmatch = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        db.execute("DELETE FROM catalogue_member WHERE gen = ?", (uncatalogued,))

    counted: list[str] = []
    observed: list[tuple[int, tuple[int, ...]]] = []
    part_counts = LexicalIndex.part_counts
    weights = publish.weights

    def record_counts(index: LexicalIndex, key: str, parts: Sequence[str]) -> tuple[int, tuple[int, ...]]:
        counted.append(key)
        return part_counts(index, key, parts)

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return weights(n, dfs)

    monkeypatch.setattr(LexicalIndex, "part_counts", record_counts)
    monkeypatch.setattr(publish, "weights", record_weights)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, nonmatch) as token:
        found = reader.search_pinned(CTX, token, "alpha gamma", rank=publish.Ranking(10))

    assert not found.stale and not found.missing
    assert found.searched == 3 and found.partial == 2
    assert {hit.unit_id for _, hit, _ in found.hits} == {"s1a", "s2a"}
    assert observed == [(4 + 2 + 3, (1, 1))]
    assert nonmatch not in counted
