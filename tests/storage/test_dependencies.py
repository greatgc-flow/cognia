"""Phase 1 oracles for A6 dependency planning."""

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

    first = dependencies.plan_dirty(edges, (source,), budget=17, visible_refs=visible_refs)
    assert len(first.ordered) == 17
    assert first.cursor is not None
    second = dependencies.plan_dirty(
        edges, (source,), budget=25, visible_refs=visible_refs, cursor=first.cursor
    )
    assert (*first.ordered, *second.ordered) == ordered
    assert second.cursor is None


def test_mfx36_alias():
    old = SourceOrigin(kind="file", root_id="registered", key="old/document.md")
    new = SourceOrigin(kind="file", root_id="registered", key="new/document.md")
    other_root = SourceOrigin(kind="file", root_id="other", key=old.key)
    source = _ref("source_version", "stable-source")
    unrelated = _ref("source_version", "other-source")

    aliases = dependencies.move_source_alias({old: source, other_root: unrelated}, old, new)

    assert aliases[old]["id"] == aliases[new]["id"] == source["id"]
    assert aliases[other_root] == unrelated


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
