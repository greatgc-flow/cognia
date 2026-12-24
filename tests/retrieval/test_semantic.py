"""Unit tests for the pure meaning-search functions (lane SEMCORE)."""

import math
import re

from cognia.retrieval import fusion
from cognia.retrieval import semantic
from cognia.retrieval.fusion import RankedRow, RankedShard


def test_embed_text_strips_newline_and_prefixes():
    assert semantic.embed_text("냉장고 문\r\n") == "passage: 냉장고 문"
    assert semantic.embed_text("a\n") == "passage: a"
    assert semantic.embed_text("  \r\n") is None
    assert semantic.embed_text("") is None


def test_fingerprint_changes_with_each_field():
    base = {
        "repo_id": "org/model",
        "revision": "rev1",
        "asset_sha256": "a" * 64,
        "tokenizer": "tok1",
        "pooling": "mean",
        "prefix": "passage",
        "normalize": "l2",
        "dimensions": "384",
        "device": "cpu",
        "runtime": "transformers/4.0+torch/2.0",
    }
    fp = semantic.fingerprint(base)
    assert isinstance(fp, str)
    assert semantic.fingerprint(dict(base)) == fp
    assert semantic.fingerprint(dict(reversed(list(base.items())))) == fp
    for field in base:
        changed = dict(base)
        changed[field] = base[field] + "x"
        assert semantic.fingerprint(changed) != fp, field


def test_routing_label_matches_opaque_id():
    fp = "3fa9c0d1b2e4" + "0" * 52
    label = semantic.routing_label(fp, 0.82)
    assert label == "sem.3fa9c0d1b2e4.f820"
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", label)


def test_apply_floor_keeps_only_at_or_above():
    rows = [("a", 0.9), ("b", 0.82), ("c", 0.8199), ("d", 0.1)]
    kept = semantic.apply_floor(rows, 0.82)
    assert [row[0] for row in kept] == ["a", "b"]


def test_merge_topk_orders_by_score_then_id():
    parts = [[("b", 0.5), ("a", 0.5)], [("c", 0.9)]]
    assert semantic.merge_topk(parts, 2) == [("c", 0.9), ("a", 0.5)]


def test_fuse_channels_one_group_two_votes():
    lexical = (RankedRow(1, evidence_unit_key="A"),)
    dense = (RankedRow(1, evidence_unit_key="A"), RankedRow(2, evidence_unit_key="B"))
    hits = semantic.fuse_channels(lexical, dense, {"A"})
    assert [h.evidence_unit_key for h in hits] == ["A", "B"]
    assert hits[0].score == math.fsum([1 / 61, 1 / 61])
    assert hits[1].score == 1 / 62
    assert not hits[0].exact_identifier
    assert semantic.fuse_channels((), (), set()) == ()


def test_fuse_channels_exact_identifier_first_and_deterministic():
    lexical = (
        RankedRow(1, evidence_unit_key="X", exact_identifier=True),
        RankedRow(2, evidence_unit_key="Y"),
    )
    dense_a = (RankedRow(1, evidence_unit_key="Y"), RankedRow(2, evidence_unit_key="X"))
    dense_b = (RankedRow(2, evidence_unit_key="X"), RankedRow(1, evidence_unit_key="Y"))
    first = semantic.fuse_channels(lexical, dense_a, {"X", "Y"})
    assert first[0].evidence_unit_key == "X"
    assert first == semantic.fuse_channels(lexical, dense_a, {"X", "Y"})
    assert first == semantic.fuse_channels(lexical, dense_b, {"X", "Y"})


def test_merge_topk_chunk_limit():
    rows = [(f"u{i:05d}", i) for i in range(40_000)]
    reader = (row for row in rows)
    chunks = list(semantic.chunks(reader, 16384))
    assert [len(c) for c in chunks] == [16384, 16384, 7232]
    assert max(len(c) for c in chunks) <= 16384
    assert [row for c in chunks for row in c] == rows
    assert list(semantic.chunks(iter([]), 3)) == []
    try:
        list(semantic.chunks(rows, 0))
    except ValueError:
        pass
    else:
        raise AssertionError("chunks(rows, 0) must raise ValueError")


def test_fuse_channels_tie_prefers_literal():
    lexical = (RankedRow(1, evidence_unit_key="z|u9"),)
    dense = (RankedRow(1, evidence_unit_key="a|u1"),)
    lexical_keys = {"z|u9"}
    hits = semantic.fuse_channels(lexical, dense, lexical_keys)
    assert hits[0].score == 1 / 61
    assert hits[1].score == 1 / 61
    assert [h.evidence_unit_key for h in hits] == ["z|u9", "a|u1"]

    lex_shard = RankedShard(("lexical", "fts"), "lexical", "fts", lexical)
    dense_shard = RankedShard(("dense", "fp16"), "dense", "fp16", dense)
    plain = fusion.fuse_ranked((lex_shard, dense_shard), limit=2)
    assert [h.evidence_unit_key for h in plain] == ["a|u1", "z|u9"]


def test_fuse_channels_swapped_ranks_follow_the_word_order_not_the_id():
    for first, second in (("a|u1", "z|u9"), ("z|u9", "a|u1")):
        lexical = (RankedRow(1, evidence_unit_key=first), RankedRow(2, evidence_unit_key=second))
        dense = (RankedRow(1, evidence_unit_key=second), RankedRow(2, evidence_unit_key=first))
        hits = semantic.fuse_channels(lexical, dense, {first, second})
        assert hits[0].score == hits[1].score
        assert [h.evidence_unit_key for h in hits] == [first, second]


def test_with_neighbours_uses_previous_and_next_lines_in_source_order():
    rows = [("u9", "first\n"), ("u2", "middle\n"), ("u1", "last\n")]

    assert list(semantic.with_neighbours(rows)) == [
        ("u9", "first\nmiddle"),
        ("u2", "first\nmiddle\nlast"),
        ("u1", "middle\nlast"),
    ]


def test_with_neighbours_keeps_a_single_line_and_strips_crlf():
    assert list(semantic.with_neighbours([("only", "  one line  \r\n")])) == [
        ("only", "  one line  "),
    ]


def test_with_neighbours_skips_blank_units_and_reaches_past_them():
    rows = [
        ("blank-first", "\r\n"),
        ("left", "left\r\n"),
        ("blank-middle", " \t\r\n"),
        ("right", "right\n"),
        ("blank-last", ""),
    ]

    assert list(semantic.with_neighbours(rows)) == [
        ("left", "left\nright"),
        ("right", "left\nright"),
    ]


def test_with_neighbours_omits_oversized_previous_but_keeps_next_at_limit():
    line = "가" * 599
    rows = [("previous", "too long\n"), ("center", line + "\n"), ("next", "b\n")]

    assert dict(semantic.with_neighbours(rows))["center"] == line + "\nb"


def test_with_neighbours_prefers_previous_when_only_one_neighbour_fits():
    line = "x" * 599
    rows = [("previous", "a\n"), ("center", line + "\n"), ("next", "b\n")]

    assert dict(semantic.with_neighbours(rows))["center"] == "a\n" + line


def test_with_neighbours_returns_an_over_limit_line_whole():
    line = "x" * 601
    assert list(semantic.with_neighbours([("only", line + "\n")])) == [("only", line)]


def test_text_rule_is_near3_v1():
    assert semantic.TEXT_RULE == "near3-v1"
