import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import pytest

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.ports import RefV1
from cognia.domain.anchors import make_anchor
from cognia.retrieval import lexical


SOURCE: RefV1 = {"namespace": "fixture", "kind": "source_version", "id": "S1", "revision": 1}
PARSER_FP = sha256(b"fixture-parser").hexdigest()
STAGED = "staged"
OTHER = "other"


@dataclass
class FakePublisher:
    published: list[str] = field(default_factory=list)

    def __call__(self, generation: str) -> None:
        self.published.append(generation)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(tmp_path / "lexical.sqlite")) as connection:
        yield connection


def span_fixture(*parts: tuple[str | None, str]) -> tuple[SpanBatch, bytes, dict[int, str]]:
    encoded = [(unit_id, text.encode("utf-8")) for unit_id, text in parts]
    raw = b"".join(body for _, body in encoded)
    primary: list[PrimarySpan] = []
    unit_ids: dict[int, str] = {}
    start = 0
    for unit_id, body in encoded:
        end = start + len(body)
        if unit_id is None:
            primary.append(PrimarySpan(start, end, sha256(body).hexdigest(), "pending", None))
        else:
            anchor = make_anchor(SOURCE, raw, start, end, PARSER_FP)
            primary.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
            unit_ids[start] = unit_id
        start = end
    return SpanBatch(SOURCE, PARSER_FP, tuple(primary), {}), raw, unit_ids


def test_mfx17_literal(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("12", "0012"), ("0012", "archive"))
    index.stage(STAGED, batch, raw, unit_ids)

    assert [hit.unit_id for hit in index.lookup(STAGED, "0012")] == ["0012", "12"]


def test_mfx23_gap(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("present", "alpha"), (None, "\n"), ("missing", "beta"))
    index.stage(STAGED, batch, raw, unit_ids, only={"present"})
    index.stage(OTHER, batch, raw, unit_ids, only={"missing"})
    publisher = FakePublisher()

    gaps = index.verify_and_publish(STAGED, batch, unit_ids, publisher)

    assert (gaps, publisher.published) == ({"missing"}, [])


def test_mfx23_repair(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("present", "alpha"), (None, "\n"), ("missing", "beta"))
    index.stage(STAGED, batch, raw, unit_ids, only={"present"})
    index.stage(OTHER, batch, raw, unit_ids, only={"present"})
    publisher = FakePublisher()

    before = index.verify_and_publish(STAGED, batch, unit_ids, publisher)
    index.stage(STAGED, batch, raw, unit_ids, only=before)
    after = index.verify_and_publish(STAGED, batch, unit_ids, publisher)
    other_gaps = index.verify(OTHER, batch, unit_ids)

    assert (before, after, other_gaps, publisher.published) == ({"missing"}, set(), {"missing"}, [STAGED])


def test_at13_korean(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("other", "prefix"), ("korean", "한국어 검색"))
    index.stage(STAGED, batch, raw, unit_ids)

    matches = [
        [(hit.unit_id, hit.anchor) for hit in index.lookup(STAGED, query)]
        for query in ("한국어 검색", "한국어검색")
    ]

    assert matches == [[("korean", batch.primary[1].anchor)], [("korean", batch.primary[1].anchor)]]


def test_lexical_escape(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("decoy", "beacon"))
    index.stage(STAGED, batch, raw, unit_ids)

    assert not list(index.lookup(STAGED, '"absent" OR "beacon"'))
