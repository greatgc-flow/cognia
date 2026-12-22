import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.retrieval.hybrid import HybridRetriever

from cognia.contracts.ports import Lease, RefV1
from cognia.domain.anchors import Anchor
from cognia.retrieval.catalog import verify_generation
from cognia.retrieval.context import ContextGroup, ContextReader
from cognia.retrieval.lexical import LexicalHit, LexicalIndex
from cognia.retrieval.materialize import (
    DensePlacement,
    materialize_generation,
    read_dense_placement,
)
from cognia.retrieval.view_units import ViewUnit, build_view_units
from cognia.runtime.profiles import DevicePolicy, ProfileSpec


GENERATION = "hybrid-r2"
NAMESPACE = "hybrid-test"
EPOCH = 7
QUERY = "rules"
GROUP_ID = "whole-rule-group"


@dataclass
class SearchPolicy:
    epoch: int = EPOCH
    denied: frozenset[str] = frozenset()

    def allows(self, ref: str) -> bool:
        return ref not in self.denied


class FakeLeaseGuard:
    def guard(self, lease: Lease) -> nullcontext[None]:
        return nullcontext()


def _source(source_id: str, namespace: str = NAMESPACE) -> RefV1:
    return RefV1(namespace=namespace, kind="source_version", id=source_id, revision=1)


def _anchor(source: RefV1, text: str) -> Anchor:
    raw = text.encode("utf-8")
    return Anchor(
        source=source,
        start_byte=0,
        end_byte=len(raw),
        quote_hash=sha256(raw).hexdigest(),
        parser_fp="test-parser-v1",
    )


def _embed_query(text: str) -> tuple[float, float]:
    return (1.0, 0.0)


def _fetch_with_p2_timeout(root: Path, placement: DensePlacement) -> Mapping[str, memoryview]:
    if placement.partition == "P2":
        raise TimeoutError("P2 unavailable")
    return read_dense_placement(root, placement)


def _fetch_context(generation: str, partition: str, leaf: str) -> tuple[ContextGroup, ...]:
    if (generation, partition, leaf) != (GENERATION, "P1", "leaf-primary"):
        return ()
    return (ContextGroup(id=GROUP_ID, members=(("rule-one", 30), ("leaf-restricted", 40))),)


@pytest.fixture
def retriever_factory(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[partial[HybridRetriever]]:
    records = (
        ("primary", "P1", "leaf-primary", "rules 0012", (1.0, 0.0)),
        ("0012", "P1", "leaf-exact", "literal identifier", (0.0, 1.0)),
        ("unit-restricted", "P2", "leaf-open", "rules unit", (0.8, 0.6)),
        ("unit-open", "P2", "leaf-restricted", "rules leaf", (0.6, 0.8)),
    )
    sources = {unit_id: _source(f"source-{unit_id}") for unit_id, *_ in records}
    units = tuple(
        ViewUnit(
            unit_id, "atom" if unit_id == "primary" and getattr(request, "param", False) else "evidence",
            partition, leaf, sources[unit_id], body, (sources[unit_id],),
        )
        for unit_id, partition, leaf, body, _ in records
    )
    required = (("P1", "placement-p1"), ("P2", "placement-p2"))
    catalog = verify_generation(
        GENERATION,
        (
            (partition, frozenset(unit.leaf_id for unit in units if unit.partition == partition))
            for partition, _ in required
        ),
        required,
        ((GENERATION, partition, placement) for partition, placement in required),
    )
    policy = SearchPolicy()
    unit_map = build_view_units(
        generation=GENERATION,
        namespace=NAMESPACE,
        revision=1,
        catalog=catalog,
        policy=policy,
        candidates=units,
        valid_lineage_refs={
            (source["namespace"], source["kind"], source["id"], source["revision"])
            for source in sources.values()
        },
    )
    profile = ProfileSpec(
        profile_id="test-dense",
        repo_id="test/synthetic",
        device_policy=DevicePolicy(allowlist=("cpu",), ram_cap=0),
        required_ram=0,
        dimensions=2,
        query_prefix="query: ",
        passage_prefix="passage: ",
    )
    vectors = {f"passage: {body}": vector for _, _, _, body, vector in records}

    def embed(texts: Sequence[str]) -> list[tuple[float, float]]:
        return [vectors[body] for body in texts]

    instant = datetime(2030, 1, 1, tzinfo=UTC)
    materialized = materialize_generation(
        root=tmp_path,
        unit_map=unit_map,
        catalog=catalog,
        profile=profile,
        policy=policy,
        lease=Lease("hybrid-build", EPOCH, 1, instant, instant),
        lease_guard=FakeLeaseGuard(),
        embed=embed,
        required_placements=required,
    )
    context_reader = ContextReader(
        pin=materialized.catalog, required=required, fetch=_fetch_context,
        neighbors=lambda ref, policy: (),
    )
    anchors = {
        "primary": (
            _anchor(sources["primary"], "rules 0012"),
            _anchor(_source("source-second"), "second source"),
            _anchor(_source("source-restricted"), "restricted source"),
        ),
    }
    with closing(sqlite3.connect(":memory:")) as db:
        lexical = LexicalIndex(db)
        # Keep the exact ID in the unit map only while FTS finds the decoy body.
        for unit_id, _, _, body, _ in records:
            if unit_id == "0012":
                continue
            row = db.execute(
                "INSERT INTO lexical_units (generation, unit_id, anchor) VALUES (?, ?, ?)",
                (GENERATION, unit_id, json.dumps(_anchor(sources[unit_id], body))),
            )
            db.execute(
                "INSERT INTO lexical_fts (rowid, body, compact) VALUES (?, ?, ?)",
                (row.lastrowid, body, body),
            )
        yield partial(
            HybridRetriever,
            root=tmp_path,
            materialized=materialized,
            unit_map=unit_map,
            profile=profile,
            embed_query=_embed_query,
            lexical=lexical,
            context_reader=context_reader,
            anchors_by_unit=anchors,
        )


def test_mfx16_hidden(retriever_factory: partial[HybridRetriever]) -> None:
    anchors = (
        _anchor(_source("source-primary"), "rules 0012"),
        _anchor(_source("source-restricted"), "restricted source"),
        _anchor(_source("source-foreign", "other-namespace"), "foreign source"),
    )
    retriever = retriever_factory(anchors_by_unit={"primary": anchors})
    denied = frozenset({"unit-restricted", "leaf-restricted", "source-restricted"})

    result = retriever.search(query=QUERY, policy=SearchPolicy(denied=denied))

    assert result.status == "OK"
    assert {hit.unit_id for hit in result.hits} == {"primary", "0012"}
    assert tuple(anchor for hit in result.hits for anchor in hit.anchors) == anchors[:1]
    assert all(ref not in repr(result.hits) for ref in denied | {"unit-open", "source-foreign"})


def test_mfx16_cache(retriever_factory: partial[HybridRetriever]) -> None:
    retriever = retriever_factory()
    broad = retriever.search(query=QUERY, policy=SearchPolicy())
    assert "unit-restricted" in {hit.unit_id for hit in broad.hits}
    assert any(
        anchor["source"]["id"] == "source-restricted"
        for hit in broad.hits for anchor in hit.anchors
    )

    restricted_sources = SearchPolicy(denied=frozenset({"source-restricted"}))
    narrower = retriever.search(query=QUERY, policy=restricted_sources)
    assert {hit.unit_id for hit in narrower.hits} == {hit.unit_id for hit in broad.hits}
    assert "source-restricted" not in repr(narrower.hits)

    restricted_units = SearchPolicy(denied=frozenset({"source-restricted", "unit-restricted"}))
    narrowest = retriever.search(query=QUERY, policy=restricted_units)
    assert {hit.unit_id for hit in narrowest.hits} == {"primary", "0012", "unit-open"}
    assert "source-restricted" not in repr(narrowest.hits)


@pytest.mark.parametrize("retriever_factory", [True], indirect=True)
@pytest.mark.parametrize("warm", [False, True], ids=["cold", "warm"])
def test_mfx16_denied_canonical_ref_is_absent(
    retriever_factory: partial[HybridRetriever], warm: bool,
) -> None:
    ref = _source("source-primary")
    retriever = retriever_factory(lexical=None, anchors_by_unit={})
    policy = SearchPolicy()
    if warm:
        broad = retriever.search(query=QUERY, policy=policy)
        assert any(hit.unit_id == "primary" and hit.canonical_ref == ref for hit in broad.hits)
        cached = retriever.search(query=QUERY, policy=policy)
        assert cached.hits == broad.hits
        assert cached.query_embed_calls == 0

    policy.denied = frozenset({ref["id"]})
    result = retriever.search(query=QUERY, policy=policy)

    assert ref["id"] not in repr(result.hits)
    assert {hit.unit_id for hit in result.hits} == {"0012", "unit-restricted", "unit-open"}


def test_mfx17_exact(retriever_factory: partial[HybridRetriever]) -> None:
    result = retriever_factory().search(query="0012", policy=SearchPolicy())

    assert result.hits[0].unit_id == "0012"
    assert result.hits[0].exact_identifier is True
    assert any(hit.unit_id == "primary" for hit in result.hits[1:])


def test_mfx18_budget(retriever_factory: partial[HybridRetriever]) -> None:
    retriever = retriever_factory()
    policy = SearchPolicy()
    result = retriever.search(query=QUERY, policy=policy, expand_context=True, max_tokens=50)

    assert result.context is not None
    assert len(result.context.groups) == 0
    assert result.context.used_tokens == 0

    enough = retriever.search(query=QUERY, policy=policy, expand_context=True, max_tokens=70)
    assert enough.context is not None
    assert tuple(group["id"] for group in enough.context.groups) == (GROUP_ID,)
    assert enough.context.used_tokens == 70


def test_mfx18_reason(retriever_factory: partial[HybridRetriever]) -> None:
    result = retriever_factory().search(
        query=QUERY, policy=SearchPolicy(), expand_context=True, max_tokens=50,
    )

    assert result.insufficient_budget is True
    assert result.context is not None
    assert result.context.omitted_group_ids == (GROUP_ID,)


def test_mfx16_context_excludes_denied_group_member(
    retriever_factory: partial[HybridRetriever],
) -> None:
    retriever = retriever_factory()
    policy = SearchPolicy()
    broad = retriever.search(query=QUERY, policy=policy, expand_context=True)
    assert "leaf-restricted" in repr(broad.context)

    policy.denied = frozenset({"leaf-restricted"})
    result = retriever.search(query=QUERY, policy=policy, expand_context=True)

    assert result.context is not None
    assert "leaf-restricted" not in repr(result.context)
    assert result.context.groups == (ContextGroup(id=GROUP_ID, members=(("rule-one", 30),)),)
    assert result.context.used_tokens == 30


def test_mfx20_partial(retriever_factory: partial[HybridRetriever]) -> None:
    retriever = retriever_factory(lexical=None, partition_fetch=_fetch_with_p2_timeout)

    result = retriever.search(query=QUERY, policy=SearchPolicy(), strict=False)

    assert result.status == "PARTIAL"
    assert {hit.unit_id for hit in result.hits} == {"primary", "0012"}
    assert result.error_code is None


def test_mfx20_strict(retriever_factory: partial[HybridRetriever]) -> None:
    retriever = retriever_factory(partition_fetch=_fetch_with_p2_timeout)

    result = retriever.search(query=QUERY, policy=SearchPolicy(), strict=True, page_size=1)

    assert result.status == "FAILED"
    assert result.error_code == "INCOMPLETE_COVERAGE"
    assert result.hits == ()
    assert result.context is None
    assert result.next_cursor is None


@pytest.mark.parametrize("strict", [True, False])
def test_mfx20_skips_timeout_partition_without_authorized_units(
    retriever_factory: partial[HybridRetriever], strict: bool,
) -> None:
    fetch = Mock(wraps=_fetch_with_p2_timeout)
    retriever = retriever_factory(partition_fetch=fetch)
    policy = SearchPolicy(denied=frozenset({"unit-restricted", "leaf-restricted"}))

    result = retriever.search(query=QUERY, policy=policy, strict=strict)

    assert result.status == "OK"
    assert result.error_code is None
    assert {hit.unit_id for hit in result.hits} == {"primary", "0012"}
    assert [call.args[1].partition for call in fetch.call_args_list] == ["P1"]


def test_mfx21_real(retriever_factory: partial[HybridRetriever]) -> None:
    policy = SearchPolicy()
    single = retriever_factory(lexical=None).search(query=QUERY, policy=policy)
    replicated = retriever_factory(
        lexical=None, replicas_by_partition={"P1": tuple(f"replica-{i}" for i in range(10))},
    ).search(query=QUERY, policy=policy)

    single_score = next(hit.score for hit in single.hits if hit.unit_id == "primary")
    replicated_score = next(hit.score for hit in replicated.hits if hit.unit_id == "primary")
    assert single_score == pytest.approx(1 / (60 + 1), rel=0, abs=1e-12)
    assert replicated_score == pytest.approx(single_score, rel=0, abs=1e-12)


def test_mfx21_anchor(retriever_factory: partial[HybridRetriever]) -> None:
    policy = SearchPolicy(denied=frozenset({"source-restricted"}))
    result = retriever_factory().search(query=QUERY, policy=policy)

    hit = next(hit for hit in result.hits if hit.unit_id == "primary")
    assert len(hit.anchors) == 2
    assert {anchor["source"]["id"] for anchor in hit.anchors} == {"source-primary", "source-second"}


def test_mfx24_query(retriever_factory: partial[HybridRetriever]) -> None:
    retriever = retriever_factory()
    policy = SearchPolicy()
    first = retriever.search(query=QUERY, policy=policy, page_size=1)
    assert first.next_cursor is not None
    second = retriever.search(query=QUERY, policy=policy, page_size=1, cursor=first.next_cursor)
    assert len(first.hits) == len(second.hits) == 1
    assert first.hits[0].unit_id != second.hits[0].unit_id
    assert second.next_cursor is not None

    revoked_unit = second.hits[0].unit_id
    policy.denied = frozenset({revoked_unit})
    narrowed = retriever.search(query=QUERY, policy=policy)
    assert narrowed.hits
    assert revoked_unit not in {hit.unit_id for hit in narrowed.hits}

    policy.epoch += 1
    expired = retriever.search(query=QUERY, policy=policy, page_size=1)
    assert expired.hits == ()
    assert expired.next_cursor is None
    assert expired.query_embed_calls == 0
    with pytest.raises(ValueError, match="^CURSOR_EXPIRED$"):
        retriever.search(query=QUERY, policy=policy, page_size=1, cursor=second.next_cursor)


@pytest.mark.parametrize("revoke_served", [True, False])
def test_mfx24_cursor_expires_on_revocation_without_epoch_bump(
    retriever_factory: partial[HybridRetriever], revoke_served: bool,
) -> None:
    retriever = retriever_factory()
    policy = SearchPolicy()
    first = retriever.search(query=QUERY, policy=policy, page_size=1)
    assert first.next_cursor is not None
    ranked = retriever.search(query=QUERY, policy=policy)
    assert len(ranked.hits) > 1
    revoked_unit = first.hits[0].unit_id if revoke_served else ranked.hits[1].unit_id

    policy.denied = frozenset({revoked_unit})
    with pytest.raises(ValueError, match="^CURSOR_EXPIRED$"):
        retriever.search(query=QUERY, policy=policy, page_size=1, cursor=first.next_cursor)

    restarted = retriever.search(query=QUERY, policy=policy)
    assert {hit.unit_id for hit in restarted.hits} == {hit.unit_id for hit in ranked.hits} - {revoked_unit}


def test_mfx24_cursor_expires_on_revocation_below_limit(
    retriever_factory: partial[HybridRetriever],
) -> None:
    retriever = retriever_factory()
    policy = SearchPolicy()
    ranked = retriever.search(query=QUERY, policy=policy, limit=3)
    third = ranked.hits[2].unit_id
    assert third in {"primary", "unit-open", "unit-restricted"}
    first = retriever.search(query=QUERY, policy=policy, limit=2, page_size=1)
    assert first.next_cursor is not None

    policy.denied = frozenset({third})
    with pytest.raises(ValueError, match="^CURSOR_EXPIRED$"):
        retriever.search(query=QUERY, policy=policy, limit=2, page_size=1, cursor=first.next_cursor)


def test_mfx20_cursor_keeps_original_window_after_partition_recovery(
    retriever_factory: partial[HybridRetriever],
) -> None:
    recovered = False

    def fetch(root: Path, placement: DensePlacement) -> Mapping[str, memoryview]:
        if recovered:
            return read_dense_placement(root, placement)
        return _fetch_with_p2_timeout(root, placement)

    lexical = Mock(spec=LexicalIndex)
    lexical.lookup.return_value = [
        LexicalHit(unit_id, _anchor(_source(f"source-{unit_id}"), QUERY))
        for unit_id in ("unit-restricted", "unit-open")
    ]
    retriever = retriever_factory(lexical=lexical, partition_fetch=fetch)
    policy = SearchPolicy()
    window = retriever.search(query=QUERY, policy=policy, limit=2)
    assert tuple(hit.unit_id for hit in window.hits) == ("primary", "unit-restricted")
    first = retriever.search(query=QUERY, policy=policy, limit=2, page_size=1)
    assert first.status == "PARTIAL"
    assert first.next_cursor is not None

    recovered = True
    second = retriever.search(query=QUERY, policy=policy, limit=2, page_size=1, cursor=first.next_cursor)

    assert first.hits + second.hits == window.hits
    assert second.next_cursor is None
    assert second.query_embed_calls == 0
    fresh = retriever.search(query=QUERY, policy=policy, limit=2)
    assert fresh.status == "OK"
    assert {hit.unit_id for hit in fresh.hits} == {"unit-restricted", "unit-open"}


@pytest.mark.parametrize(
    ("retriever_factory", "revoked_id"), [(False, "leaf-primary"), (True, "source-primary")],
    indirect=["retriever_factory"],
)
def test_mfx16_final_recheck_drops_only_hits_revoked_after_ranking(
    retriever_factory: partial[HybridRetriever], revoked_id: str,
) -> None:
    policy = SearchPolicy()

    def fetch_and_revoke(generation: str, partition: str, leaf: str) -> tuple[ContextGroup, ...]:
        policy.denied = frozenset({revoked_id})
        return _fetch_context(generation, partition, leaf)

    materialized = retriever_factory.keywords["materialized"]
    reader = ContextReader(
        pin=materialized.catalog,
        required=tuple((placement.partition, placement.placement_id) for placement in materialized.placements),
        fetch=fetch_and_revoke,
        neighbors=lambda ref, policy: (),
    )
    fetch = Mock(wraps=read_dense_placement)
    retriever = retriever_factory(
        partition_fetch=fetch, context_reader=reader, anchors_by_unit={}, lexical=None,
    )

    result = retriever.search(query=QUERY, policy=policy, expand_context=True)

    assert "primary" not in {hit.unit_id for hit in result.hits}
    assert {hit.unit_id for hit in result.hits} == {"0012", "unit-restricted", "unit-open"}
    assert [call.args[1].partition for call in fetch.call_args_list] == ["P1", "P2"]


def test_hybrid_four_word_query_dense_hit_without_lexical(
    retriever_factory: partial[HybridRetriever],
) -> None:
    query = "rules unit leaf absent"
    lexical: LexicalIndex = retriever_factory.keywords["lexical"]

    result = retriever_factory().search(query=query, policy=SearchPolicy())

    assert lexical.lookup(GENERATION, query) == []
    assert "primary" in {hit.unit_id for hit in result.hits}


def test_hybrid_embed(retriever_factory: partial[HybridRetriever]) -> None:
    embed_query = Mock(side_effect=_embed_query)
    partition_fetch = Mock(wraps=read_dense_placement)
    retriever = retriever_factory(
        embed_query=embed_query,
        lexical=None,
        partition_fetch=partition_fetch,
        replicas_by_partition={"P1": ("p1-a", "p1-b"), "P2": ("p2-a", "p2-b")},
    )

    result = retriever.search(query=QUERY, policy=SearchPolicy())

    assert result.status == "OK"
    assert {call.args[1].partition for call in partition_fetch.call_args_list} == {"P1", "P2"}
    assert result.query_embed_calls == 1
    embed_query.assert_called_once_with("query: rules")


def test_fu11_dense_partitions_share_one_ranking(retriever_factory: partial[HybridRetriever]) -> None:
    result = retriever_factory(lexical=None, anchors_by_unit={}).search(
        query=QUERY, policy=SearchPolicy(),
    )

    assert [hit.unit_id for hit in result.hits] == ["primary", "unit-restricted", "unit-open", "0012"]
    assert [hit.score for hit in result.hits] == pytest.approx(
        [1 / 61, 1 / 62, 1 / 63, 1 / 64], rel=0, abs=1e-12,
    )
