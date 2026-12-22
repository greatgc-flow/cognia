"""Synthetic Korean relevance oracle for lexical lookup (wave-1229 DESIGN §4).

Invented text only. "red" cases fail on the pre-wave matcher; "guard" cases pass on it
and fail if the new matcher is too loose.
"""

import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256

import pytest

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.ports import RefV1
from cognia.domain.anchors import make_anchor
from cognia.retrieval.lexical import LexicalIndex


SOURCE: RefV1 = {"namespace": "oracle", "kind": "source_version", "id": "S1", "revision": 1}
PARSER_FP = sha256(b"oracle-parser").hexdigest()
GENERATION = "oracle"


def _batch(rows: dict[str, str]) -> tuple[SpanBatch, bytes, dict[int, str]]:
    encoded = [(unit_id, text.encode("utf-8")) for unit_id, text in rows.items()]
    raw = b"".join(body for _, body in encoded)
    primary: list[PrimarySpan] = []
    unit_ids: dict[int, str] = {}
    start = 0
    for unit_id, body in encoded:
        end = start + len(body)
        anchor = make_anchor(SOURCE, raw, start, end, PARSER_FP)
        primary.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
        unit_ids[start] = unit_id
        start = end
    return SpanBatch(SOURCE, PARSER_FP, tuple(primary), {}), raw, unit_ids


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


def _index(db: sqlite3.Connection, rows: dict[str, str]) -> LexicalIndex:
    index = LexicalIndex(db)
    batch, raw, unit_ids = _batch(rows)
    index.stage(GENERATION, batch, raw, unit_ids)
    return index


def _ids(index: LexicalIndex, query: str) -> list[str]:
    ids = [hit.unit_id for hit in index.lookup(GENERATION, query)]
    assert len(ids) == len(set(ids))
    return ids


# (case id, query, rows, expected hit set); every row not in the hit set is an expected non-hit.
HIT_SET_CASES = [
    ("particle", "검색", {"k1": "한국어 검색은 빠르다", "o1": "prefix line"}, {"k1"}),  # red
    ("query-particle", "검색은", {"k1": "검색이 느리다"}, {"k1"}),  # red
    ("compound-unspaced-query", "한국어검색", {"k1": "한국어 검색 기능"}, {"k1"}),  # red
    ("compound-spaced-query", "한국어 검색", {"k1": "한국어검색 결과"}, {"k1"}),  # red
    ("inside-compound", "검색", {"k1": "정보검색 시스템"}, {"k1"}),  # red
    # k2 pins the stated limit (R3, DESIGN §7): a word that starts with the syllable matches.
    ("one-syllable", "책", {"k1": "책을 읽었다", "k2": "책임 회의", "n1": "공책을 샀다"}, {"k1", "k2"}),  # red
    ("mixed-particle", "OAuth를", {"k1": "OAuth를 설정", "k2": "OAuth 설정"}, {"k1", "k2"}),  # red
    (
        "mixed-compound", "API서버",
        {"k1": "API서버 재시작", "k2": "API 서버 재시작", "n1": "서버 재시작"}, {"k1", "k2"},
    ),  # red (k2)
    ("hangul-latin", "서버API", {"k1": "서버API 호출", "k2": "서버 API 호출"}, {"k1", "k2"}),  # red (k2)
    ("number", "2024", {"k1": "2024년 계획", "n1": "12024 기록"}, {"k1"}),  # red
    ("number-glued-query", "2024년", {"k1": "2024년 계획"}, {"k1"}),  # guard
    ("identifier", "user_id", {"k1": "user_id 칼럼", "n1": "username 설정"}, {"k1"}),  # guard
    (
        "latin-exact", "api",
        {"k1": "api 문서", "k2": "API서버 재시작", "n1": "apiary 관찰", "n2": "rapid 배포"}, {"k1", "k2"},
    ),  # red (k2)
    ("multi-word", "회의 기록", {"k1": "회의 중에 기록했다", "n1": "회의실 예약"}, {"k1"}),  # red
    ("run-boundary", "검색", {"n1": "검-색"}, set()),  # guard
    ("barrier", "가나다", {"n1": "가나-나다"}, set()),  # guard
    ("nfd", "검색", {"k1": unicodedata.normalize("NFD", "검색은 빠르다")}, {"k1"}),  # red
    # x1 is a false hit that pins the stated limit (DESIGN §7).
    ("cross-word-3", "한국어검색", {"k1": "한국어 검색 기능", "x1": "한국 어검 색인"}, {"k1", "x1"}),  # red
    ("syntax-inert", '검색" OR "x', {"k1": "검색은 빠르다"}, set()),  # guard
]


@pytest.mark.parametrize(
    ("query", "rows", "expected"),
    [case[1:] for case in HIT_SET_CASES],
    ids=[case[0] for case in HIT_SET_CASES],
)
def test_oracle_hit_set(
    db: sqlite3.Connection, query: str, rows: dict[str, str], expected: set[str],
) -> None:
    assert unicodedata.is_normalized("NFC", query)
    index = _index(db, rows)

    assert set(_ids(index, query)) == expected


def test_oracle_rank_word_first_a(db: sqlite3.Connection) -> None:
    index = _index(db, {
        "k1": "정보검색 시스템", "k2": "검색은 빠르다", "k3": "검색 엔진 검색 결과", "k4": "웹검색 도구",
    })

    ids = _ids(index, "검색")

    assert set(ids[:2]) == {"k2", "k3"}
    assert set(ids[2:]) == {"k1", "k4"}


def test_oracle_rank_word_first_b(db: sqlite3.Connection) -> None:
    index = _index(db, {"w1": "한국어검색 기능", "s1": "한국어 검색 기능", "x1": "한국 어검 색인"})

    ids = _ids(index, "한국어검색")

    assert ids[0] == "w1"
    assert set(ids[1:]) == {"s1", "x1"}


def test_oracle_flood(db: sqlite3.Connection) -> None:
    rows = {"t1": "정보 검색 강의", "g1": "개인정보 보호"}
    rows |= {f"f{n:02d}": f"일정 보고 {n:02d}" for n in range(1, 26)}
    index = _index(db, rows)

    assert _ids(index, "정보") == ["t1", "g1"]


def test_oracle_legacy_file(db: sqlite3.Connection) -> None:
    db.execute("CREATE VIRTUAL TABLE lexical_fts USING fts5(body, compact)")
    index = _index(db, {"k1": "한국어 검색", "k2": "검색은 빠르다"})

    assert index.legacy is True
    columns = [name for name, in db.execute("SELECT name FROM pragma_table_info('lexical_fts')")]
    assert columns == ["body", "compact"]
    assert _ids(index, "한국어 검색") == ["k1"]
    assert _ids(index, "검색") == ["k1"]
