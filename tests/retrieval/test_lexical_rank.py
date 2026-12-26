import json
import math
import sqlite3

import pytest

from cognia.retrieval import lexical
from tests.retrieval.test_lexical import STAGED, db, span_fixture  # noqa: F401


LINES = (
    ("A0", "오늘 배포 후 서버 점검 결과 정상"),
    ("A1", "API서버 점검 일정 공유"),
    ("A2", "디스크 용량 경고 disk alert"),
    ("B0", "서버 점검"),
    ("B1", "서버 점검 체크리스트: 디스크, 메모리, 네트워크"),
    ("B2", "서버점검 미완료"),
    ("C0", "회의록 정리"),
    ("C1", "디스크 교체 완료"),
    ("C2", "메모리 증설 요청"),
)
SOURCES = {"A": ("r", "path", "ops/a-log.txt"), "B": ("r", "path", "ops/b-server.txt"), "C": ("r", "path", "ops/c-misc.txt")}
EXPECTED_FACTS = {"A0": (2, 7), "A1": (1, 4), "B0": (2, 2), "B1": (2, 6), "B2": (1, 2)}


def staged_index(db: sqlite3.Connection) -> lexical.LexicalIndex:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(*((uid, text + "\n") for uid, text in LINES))
    index.stage(STAGED, batch, raw, unit_ids)
    return index


def test_weights_and_floor() -> None:
    from cognia.retrieval import ranking

    ws = ranking.weights(9, [3, 1, 1, 0, 5])
    assert ws == pytest.approx((1.0498, 1.8971, 1.8971, 0, 0), abs=1e-4)
    assert ranking.floor(ws) == pytest.approx(1.8971, abs=1e-4)
    assert ranking.floor([0, 0]) is None
    assert ranking.weights(4, [2]) == (0,)
    assert ranking.coverage(0b011, ws) == pytest.approx(1.0498 + 1.8971, abs=1e-4)


def test_floor_ignores_common_parts() -> None:
    """Lead note 1: a part is informative for the floor only when df <= N/4 (floor takes n and dfs)."""
    from cognia.retrieval import ranking

    ws = ranking.weights(100, [25])
    assert ranking.floor(ws, n=100, dfs=[25]) == pytest.approx(math.log(1 + 75.5 / 25.5), abs=1e-4)
    ws = ranking.weights(100, [26])
    assert ranking.floor(ws, n=100, dfs=[26]) is None
    ws = ranking.weights(10, [4, 0])  # 40% of the units, the only part with hits
    assert ranking.floor(ws, n=10, dfs=[4, 0]) is None


def test_unit_facts_exact_vs_gram() -> None:
    parts = ("서버", "점검")
    got = {
        text: lexical.unit_facts(text, parts)
        for text in ("서버 점검", "API서버 점검 일정 공유", "서버점검 미완료", "오늘 배포 후 서버 점검 결과 정상")
    }
    assert got == {
        "서버 점검": (2, 2),
        "API서버 점검 일정 공유": (1, 4),
        "서버점검 미완료": (1, 2),
        "오늘 배포 후 서버 점검 결과 정상": (2, 7),
    }


def test_ranked_facts_from_row() -> None:
    body = "API서버 점검 일정 공유"
    batch, _, _ = span_fixture(("A1", body + "\n"))
    anchor = batch.primary[0].anchor
    assert anchor is not None
    row = ("A1", json.dumps(anchor), body)

    assert lexical.ranked_facts_from_row(row, ("서버", "점검")) == lexical.UnitFacts("A1", anchor, 1, 4)


def test_full_facts_matches_compile(db: sqlite3.Connection) -> None:
    from cognia.retrieval import ranking

    index = staged_index(db)
    plan = lexical.plan_query("서버 점검")
    facts = index.full_facts(STAGED, "서버 점검", plan)
    assert {f.unit_id for f in facts} == {hit.unit_id for hit in index.lookup(STAGED, "서버 점검")}
    assert {f.unit_id: (f.exact, f.length) for f in facts} == EXPECTED_FACTS
    ordered = sorted(facts, key=lambda f: ranking.full_key(f, SOURCES[f.unit_id[0]]))
    assert [f.unit_id for f in ordered] == ["B0", "B1", "A0", "B2", "A1"]


def test_part_counts_and_rowids(db: sqlite3.Connection) -> None:
    """One generation holds one source here, so the generation filter is also the source filter."""
    index = staged_index(db)
    plan = lexical.plan_query("디스크 교체 일정")
    assert plan is not None
    assert index.part_counts(STAGED, plan.parts) == (9, (3, 1, 1))
    c1, = db.execute("SELECT row_id FROM lexical_units WHERE unit_id = 'C1'").fetchone()
    assert index.part_rowids(STAGED, "교체", "디스크 교체 일정") == [c1]
    assert [(f.unit_id, f.exact, f.length) for f in index.facts_for([c1], plan.parts)] == [("C1", 2, 3)]
    assert index.literal_hit(STAGED, "C1") is not None
    assert index.literal_hit(STAGED, "nope") is None


def test_compile_strings_unchanged() -> None:
    assert lexical._compile("watermark") == (
        '(body : "watermark" OR grams : "xwatermark")',
        'body : "watermark"',
    )
    assert lexical._compile("서버 점검") == (
        '(grams : "서버" OR body : "서버"*) AND (grams : "점검" OR body : "점검"*)',
        'body : "서버"* AND body : "점검"*',
    )
    assert lexical._compile("API서버") == (
        '(body : "api" OR grams : "xapi") AND (grams : "서버" OR body : "서버"*)',
        'body : "api" AND body : "서버"*',
    )
    assert lexical._compile("가") == ('(body : "가"* OR grams : "가")', 'body : "가"*')


def test_ranked_reads_execute_no_schema_statements(db: sqlite3.Connection) -> None:
    staged_index(db)
    index = lexical.LexicalIndex(db, initialize_schema=False)
    plan = lexical.plan_query("디스크 교체 일정")
    assert plan is not None
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    try:
        index.literal_hit(STAGED, "C1")
        index.full_facts(STAGED, "디스크 교체 일정", plan)
        index.part_counts(STAGED, plan.parts)
        rowids = index.part_rowids(STAGED, "디스크", "디스크 교체 일정")
        index.facts_for(rowids, plan.parts)
    finally:
        db.set_trace_callback(None)
    ours = [sql for sql in seen if not sql.startswith("--")]  # SQLite marks the statements FTS5 runs itself with "--"
    assert ours
    assert [sql for sql in ours if not sql.lstrip().upper().startswith("SELECT")] == []
