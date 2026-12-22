"""Repro H1: Korean lookup finds a noun with an attached particle and inside a longer spaced run."""

import sqlite3
from contextlib import closing
from hashlib import sha256

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.domain.anchors import make_anchor
from cognia.retrieval.lexical import LexicalIndex

SOURCE = {"namespace": "fixture", "kind": "source_version", "id": "S1", "revision": 1}
PARSER_FP = sha256(b"fixture-parser").hexdigest()
GEN = "staged"


def _fixture(*parts):
    encoded = [(unit_id, text.encode("utf-8")) for unit_id, text in parts]
    raw = b"".join(body for _, body in encoded)
    primary, unit_ids, start = [], {}, 0
    for unit_id, body in encoded:
        end = start + len(body)
        anchor = make_anchor(SOURCE, raw, start, end, PARSER_FP)
        primary.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
        unit_ids[start] = unit_id
        start = end
    return SpanBatch(SOURCE, PARSER_FP, tuple(primary), {}), raw, unit_ids


def _ids(parts, query):
    with closing(sqlite3.connect(":memory:")) as db:
        index = LexicalIndex(db)
        batch, raw, unit_ids = _fixture(*parts)
        index.stage(GEN, batch, raw, unit_ids)
        return [hit.unit_id for hit in index.lookup(GEN, query)]


def test_noun_query_finds_sentence_with_attached_particle():
    # unicode61 tokenises "검색은" as one token, so the noun "검색" never matches.
    parts = (("other", "prefix line\n"), ("korean", "한국어 검색은 빠르다\n"))
    assert _ids(parts, "검색") == ["korean"]


def test_compact_query_finds_longer_spaced_run():
    # The compact column stores "한국어검색기능" as one token; "한국어검색" is not a token of it.
    parts = (("other", "prefix line\n"), ("korean", "한국어 검색 기능\n"))
    assert _ids(parts, "한국어검색") == ["korean"]
