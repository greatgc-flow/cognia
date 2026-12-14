"""Oracles for A6 dependency planning."""

from dataclasses import replace
from hashlib import sha256

import pytest

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion
from cognia.storage import dependencies


def _ref(kind: str, key: str, revision: int = 1) -> RefV1:
    return RefV1(namespace="test", kind=kind, id=key, revision=revision)


def _edge(dependent: RefV1, prerequisite: RefV1, relation: str) -> dict:
    return {"from_ref": dependent, "to_ref": prerequisite, "relation": relation}


def _digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def test_mfx11_dirty():
    source = _ref("source_version", "source-42")
    span = _ref("span", "span-42")
    chunks = tuple(_ref("chunk", f"chunk-{i:02}") for i in range(20))
    indexes = tuple(_ref("index_unit", f"index-{i:02}") for i in range(20))
    dirty = (source, span, *chunks, *indexes)
    denied = _ref("index_unit", "denied-index")
    unrelated = tuple(
        (_ref("source_version", f"other-source-{i:02}"), _ref("span", f"other-span-{i:02}"))
        for i in range(28)
    )
    unrelated_chunk = _ref("chunk", "other-chunk")
    visible = (*dirty, *(ref for pair in unrelated for ref in pair), unrelated_chunk)
    assert len(visible) + 1 == 100
    edges = (
        *(_edge(index, chunk, "indexes") for index, chunk in zip(indexes, chunks, strict=True)),
        _edge(denied, span, "indexes"),
        *(_edge(chunk, span, "chunk_of") for chunk in chunks),
        *(_edge(other_span, other_source, "parsed_from") for other_source, other_span in unrelated),
        _edge(unrelated_chunk, unrelated[0][1], "chunk_of"),
        _edge(span, source, "parsed_from"),
    )

    def visible_refs(refs):
        # Synthetic equivalent of A5's filter_visible result for one scope.
        return tuple(ref for ref in refs if ref in visible)

    plan = dependencies.plan_dirty(edges, (source,), budget=42, visible_refs=visible_refs)
    ordered = tuple(plan.ordered)
    assert len(ordered) == 42
    assert all(ref in ordered for ref in dirty)
    assert plan.cursor is None
    for edge in edges:
        if edge["from_ref"] in ordered:
            assert ordered.index(edge["to_ref"]) < ordered.index(edge["from_ref"])

    first = dependencies.plan_dirty(
        edges, (source,), budget=17, visible_refs=visible_refs, view_token="lineage-1:visibility-1"
    )
    assert len(first.ordered) == 17
    assert first.cursor is not None
    second = dependencies.plan_dirty(
        budget=25, cursor=first.cursor, view_token="lineage-1:visibility-1"
    )
    assert (*first.ordered, *second.ordered) == ordered
    assert second.cursor is None


def test_dirty_planning_work_limit_stops_wide_lineage_before_visibility():
    source = _ref("source_version", "wide-source")
    work_limit = 16
    input_reads = 0

    def changed():
        nonlocal input_reads
        input_reads += 1
        yield source

    def edges():
        nonlocal input_reads
        for i in range(256):
            input_reads += 1
            yield _edge(_ref("chunk", f"chunk-{i:03}"), source, "chunk_of")

    def visible_refs(_refs):
        pytest.fail("visibility ran after planning exhausted its work limit")

    with pytest.raises(ValueError, match="planning work limit") as caught:
        dependencies.plan_dirty(
            edges(),
            changed(),
            budget=1,
            max_planning_work=work_limit,
            visible_refs=visible_refs,
            view_token="lineage-1:visibility-1",
        )
    assert isinstance(caught.value, dependencies.PlanningWorkLimitExceeded)
    assert 0 < input_reads <= work_limit


def test_dirty_continuations_do_not_revisit_wide_graph(monkeypatch):
    source = _ref("source_version", "wide-source")
    chunks = tuple(_ref("chunk", f"chunk-{i:03}") for i in range(256))
    edge_reads = visibility_reads = sorts = 0
    sorter = dependencies.TopologicalSorter

    def count_sort(graph):
        nonlocal sorts
        sorts += 1
        return sorter(graph)

    monkeypatch.setattr(dependencies, "TopologicalSorter", count_sort)

    class WideLineage:
        def __iter__(self):
            nonlocal edge_reads
            for chunk in chunks:
                edge_reads += 1
                yield _edge(chunk, source, "chunk_of")

    def visible_refs(refs):
        nonlocal visibility_reads
        result = tuple(refs)
        visibility_reads += len(result)
        return result

    view_token = "lineage-1:visibility-1"
    page = dependencies.plan_dirty(
        WideLineage(),
        (source,),
        budget=16,
        max_planning_work=1024,
        visible_refs=visible_refs,
        view_token=view_token,
    )
    assert (edge_reads, visibility_reads, sorts) == (256, 257, 1)
    ordered = list(page.ordered)
    while page.cursor is not None:
        page = dependencies.plan_dirty(budget=16, cursor=page.cursor, view_token=view_token)
        assert len(page.ordered) <= 16
        assert (edge_reads, visibility_reads, sorts) == (256, 257, 1)
        ordered.extend(page.ordered)
    assert ordered == [source, *chunks]


@pytest.mark.parametrize("change", ["visibility", "lineage"])
def test_dirty_cursor_rejects_view_change_outside_affected_plan(change):
    source = _ref("source_version", "source")
    sibling = _ref("chunk", "sibling")
    denied = _ref("span", "denied")
    downstream = _ref("chunk", "downstream")
    edges = (
        _edge(sibling, source, "chunk_of"),
        _edge(denied, source, "parsed_from"),
        _edge(downstream, denied, "chunk_of"),
    )
    hidden = [denied]

    def visible_refs(refs):
        return tuple(ref for ref in refs if ref not in hidden)

    first = dependencies.plan_dirty(
        edges, (source,), budget=1, visible_refs=visible_refs, view_token="lineage-1:visibility-1"
    )
    assert first.ordered == (source,)
    assert first.cursor is not None
    if change == "visibility":
        hidden.append(downstream)
        view_token = "lineage-1:visibility-2"
    else:
        edges = edges[:-1]
        view_token = "lineage-2:visibility-1"
    with pytest.raises(ValueError, match="stale dirty plan cursor"):
        dependencies.plan_dirty(budget=1, cursor=first.cursor, view_token=view_token)
    fresh = dependencies.plan_dirty(edges, (source,), budget=2, visible_refs=visible_refs)
    assert fresh.ordered == (source, sibling)


def test_dirty_pagination_requires_a_view_token():
    source = _ref("source_version", "source")
    chunk = _ref("chunk", "chunk")
    edges = (_edge(chunk, source, "chunk_of"),)

    with pytest.raises(ValueError, match="view token"):
        dependencies.plan_dirty(edges, (source,), budget=1, visible_refs=tuple)


def test_mfx36_alias():
    old = SourceOrigin(kind="file", root_id="registered", key="old/document.md")
    new = SourceOrigin(kind="file", root_id="registered", key="new/document.md")
    other_root = SourceOrigin(kind="file", root_id="other", key=old.key)
    source = _ref("source_version", "stable-source")
    unrelated = _ref("source_version", "other-source")

    aliases = dependencies.move_source_alias({old: source, other_root: unrelated}, old, new)

    assert aliases[old]["id"] == aliases[new]["id"] == source["id"]
    assert aliases[other_root] == unrelated


def test_mfx36_alias_move_replay_preserves_newer_destination_revision():
    old = SourceOrigin(kind="file", root_id="registered", key="old/document.md")
    new = SourceOrigin(kind="file", root_id="registered", key="new/document.md")
    source = _ref("source_version", "stable-source")
    newer = _ref("source_version", "stable-source", 2)
    aliases = dependencies.move_source_alias({old: source}, old, new)
    aliases[new] = newer

    assert dependencies.move_source_alias(aliases, old, new) == {old: source, new: newer}


def test_mfx36_provenance():
    old = SourceVersion(
        source_ref=_ref("source_version", "stable-source"),
        origin=SourceOrigin(kind="file", root_id="registered", key="old/document.md"),
        raw_ref=_ref("raw", _digest(b"same text")),
    )
    moved = SourceVersion(
        source_ref=_ref("source_version", "stable-source", 2),
        origin=SourceOrigin(kind="file", root_id="registered", key="new/document.md"),
        raw_ref=old.raw_ref,
    )
    text_digest = _digest(b"same text")
    before = dependencies.source_fingerprints(
        old, normalized_text_digest=text_digest, origin_valid_until="2026-12-14T00:00:00Z"
    )
    after = dependencies.source_fingerprints(
        moved, normalized_text_digest=text_digest, origin_valid_until="2026-12-15T00:00:00Z"
    )
    validity_only = dependencies.source_fingerprints(
        old, normalized_text_digest=text_digest, origin_valid_until="2026-12-15T00:00:00Z"
    )

    assert before.content == after.content == validity_only.content
    assert before.provenance != after.provenance
    assert before.provenance != validity_only.provenance


def test_mfx36_provenance_changes_with_origin_only():
    old = SourceVersion(
        source_ref=_ref("source_version", "stable-source"),
        origin=SourceOrigin(kind="file", root_id="registered", key="old/document.md"),
        raw_ref=_ref("raw", _digest(b"same text")),
    )
    moved = replace(old, origin=replace(old.origin, key="new/document.md"))
    text_digest = _digest(b"same text")
    validity = "2026-12-14T00:00:00Z"
    before = dependencies.source_fingerprints(
        old, normalized_text_digest=text_digest, origin_valid_until=validity
    )
    after = dependencies.source_fingerprints(
        moved, normalized_text_digest=text_digest, origin_valid_until=validity
    )
    assert before.content == after.content
    assert before.provenance != after.provenance


def test_dependency_cycle():
    first = _ref("knowledge_rev", "first")
    second = _ref("knowledge_rev", "second")
    edges = (_edge(first, second, "derived_from"), _edge(second, first, "derived_from"))

    with pytest.raises(ValueError, match="(?i)cycle"):
        dependencies.plan_dirty(edges, (first,), budget=1, visible_refs=tuple)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        pytest.param(
            {"raw_digest": _digest(b"one  two\n")},
            {"parse", "lineage"},
            id="formatting",
        ),
        pytest.param({"trust": "reviewed"}, {"lineage", "visibility"}, id="trust"),
        pytest.param(
            {"parser": "parser-v2", "normalized_text_digest": _digest(b"one\ntwo")},
            {"parse", "embed", "lineage"},
            id="parser",
        ),
        pytest.param(
            {"policy_epoch": 8, "effective_scope_ids": ("restricted",)},
            {"embed", "lineage", "visibility"},
            id="policy",
        ),
    ],
)
def test_at38_stages(change, expected):
    baseline = {
        "namespace": "test",
        "raw_digest": _digest(b"one two\n"),
        "normalized_text_digest": _digest(b"one two"),
        "parser": "parser-v1",
        "embedding_profile": "embed-v1",
        "trust": "unreviewed",
        "policy_epoch": 7,
        "effective_scope_ids": ("team",),
    }

    assert set(dependencies.dirty_stages(baseline, baseline | change)) == expected
