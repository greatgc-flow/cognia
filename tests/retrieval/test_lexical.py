import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import pytest

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.ports import RefV1
from cognia.domain.anchors import make_anchor, resolve_anchor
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


def test_mfx02_lexical_hits_resolve_original_bytes(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    first = "한국어 검색\r\n"
    second = "한국어검색 A\n"
    batch, raw, unit_ids = span_fixture((None, "가\r\n"), ("spaced", first), ("compact", second))
    index.stage(STAGED, batch, raw, unit_ids)

    hits = index.lookup(STAGED, "한국어검색")

    assert len(hits) == 2
    assert {hit.unit_id: resolve_anchor(hit.anchor, raw, PARSER_FP) for hit in hits} == {
        "spaced": first.encode("utf-8"),
        "compact": second.encode("utf-8"),
    }


def test_lexical_escape(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("decoy", "beacon"))
    index.stage(STAGED, batch, raw, unit_ids)

    assert not list(index.lookup(STAGED, '"absent" OR "beacon"'))


def normalize_fixture(body: str) -> str:
    return body.replace("한국어 검색", "한국어검색")


@dataclass(frozen=True)
class StagedContent:
    index: lexical.LexicalIndex
    batch: SpanBatch
    raw: bytes
    unit_ids: dict[int, str]
    target_row: int
    control_row: int

    def verify(
        self, normalize: Callable[[str], str] = normalize_fixture,
    ) -> dict[lexical.FindingKey, frozenset[lexical.ContentCorruption]]:
        return self.index.verify_content(
            STAGED, self.batch, self.raw, self.unit_ids, normalize=normalize,
        )


@pytest.fixture
def staged_content(db: sqlite3.Connection) -> StagedContent:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("target", "한국어 검색"), (None, "\n"), ("control", "alpha beta"))
    index.stage(STAGED, batch, raw, unit_ids)
    other_batch, other_raw, other_ids = span_fixture(("other-only", "elsewhere"))
    index.stage(OTHER, other_batch, other_raw, other_ids)
    index.stage(OTHER, batch, raw, unit_ids, only={"target"})
    rows = dict(db.execute("SELECT unit_id, row_id FROM lexical_units WHERE generation = ?", (STAGED,)))
    return StagedContent(index, batch, raw, unit_ids, rows["target"], rows["control"])


def test_mfx23_accepts_valid_lexical_content(staged_content: StagedContent) -> None:
    assert staged_content.verify() == {}


def test_mfx23_rejects_wrong_fts_body(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    db.execute("UPDATE lexical_fts SET body = ? WHERE rowid = ?", ("한국어 색인", staged_content.target_row))

    assert staged_content.verify() == {"target": frozenset({"body"})}


def test_mfx23_rejects_wrong_compact_text(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    db.execute("UPDATE lexical_fts SET compact = body WHERE rowid = ?", (staged_content.target_row,))

    assert (staged_content.verify(), staged_content.verify(normalize=lambda body: body)) == (
        {"target": frozenset({"compact"})}, {},
    )


def test_mfx23_rejects_wrong_anchor(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    db.execute("""
        UPDATE lexical_units
        SET anchor = (SELECT anchor FROM lexical_units WHERE row_id = ?)
        WHERE row_id = ?
    """, (staged_content.control_row, staged_content.target_row))

    assert staged_content.verify() == {"target": frozenset({"anchor"})}


@pytest.mark.parametrize("damage", ["deep", "oversized", "boolean", "malformed"])
def test_mfx23_reports_anchor_corruption(damage: str) -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        index = lexical.LexicalIndex(connection)
        batch, raw, ids = span_fixture(("target", "a"), ("control", "b"))
        index.stage(STAGED, batch, raw, ids)
        if damage == "boolean":
            connection.execute("""
                UPDATE lexical_units SET anchor = replace(anchor, ': 0', ': false')
                WHERE unit_id = 'target'
            """)
            stored_anchor, = connection.execute(
                "SELECT anchor FROM lexical_units WHERE unit_id = 'target'"
            ).fetchone()
            assert ": false" in stored_anchor
        else:
            stored = {
                "deep": "[" * 10000 + "]" * 10000,
                "oversized": "9" * 10000,
                "malformed": "{",
            }[damage]
            connection.execute("UPDATE lexical_units SET anchor = ? WHERE unit_id = 'target'", (stored,))

        assert index.verify_content(STAGED, batch, raw, ids, normalize=str) == {
            "target": frozenset({"anchor"}),
        }


def test_mfx23_separates_unlinked_row_from_literal_unit_id() -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        index = lexical.LexicalIndex(connection)
        batch, raw, ids = span_fixture(("fts-row:9001", "a"))
        index.stage(STAGED, batch, raw, ids)
        connection.execute("UPDATE lexical_fts SET body = 'wrong'")
        connection.execute("INSERT INTO lexical_fts (rowid, body, compact) VALUES (9001, 'b', 'b')")

        assert index.verify_content(STAGED, batch, raw, ids, normalize=str) == {
            "fts-row:9001": frozenset({"body"}),
            ("fts-row", 9001): frozenset({"orphan"}),
        }


def test_mfx23_reports_absent_inventory_despite_other_generation() -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        index = lexical.LexicalIndex(connection)
        batch, raw, ids = span_fixture(("target", "a"), ("control", "b"))
        index.stage(STAGED, batch, raw, ids, only={"control"})
        index.stage(OTHER, batch, raw, ids, only={"target"})

        assert index.verify_content(STAGED, batch, raw, ids, normalize=str) == {
            "target": frozenset({"missing"}),
        }


def test_mfx23_rejects_missing_fts_row(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    db.execute("DELETE FROM lexical_fts WHERE rowid = ?", (staged_content.target_row,))

    assert staged_content.verify() == {"target": frozenset({"missing"})}


def test_mfx23_rejects_duplicate_placement(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    # Simulate a damaged inventory without its unique generation/unit constraint.
    db.execute("ALTER TABLE lexical_units RENAME TO original_inventory")
    db.execute("""
        CREATE TABLE lexical_units (
            row_id INTEGER PRIMARY KEY, generation TEXT NOT NULL, unit_id TEXT NOT NULL, anchor TEXT NOT NULL
        )
    """)
    db.execute("""
        INSERT INTO lexical_units (row_id, generation, unit_id, anchor)
        SELECT row_id, generation, unit_id, anchor FROM original_inventory
    """)
    db.execute("DROP TABLE original_inventory")
    db.execute("""
        INSERT INTO lexical_units (row_id, generation, unit_id, anchor)
        SELECT 9001, generation, unit_id, anchor FROM lexical_units WHERE row_id = ?
    """, (staged_content.target_row,))
    db.execute("""
        INSERT INTO lexical_fts (rowid, body, compact)
        SELECT 9001, body, compact FROM lexical_fts WHERE rowid = ?
    """, (staged_content.target_row,))

    assert staged_content.verify() == {"target": frozenset({"duplicate"})}


def test_mfx23_rejects_orphan_rows(db: sqlite3.Connection, staged_content: StagedContent) -> None:
    staged_content.index.stage(
        STAGED, staged_content.batch, staged_content.raw,
        staged_content.unit_ids | {0: "orphan"}, only={"orphan"},
    )
    db.execute("INSERT INTO lexical_fts (rowid, body, compact) VALUES (9001, 'unlinked', 'unlinked')")

    assert staged_content.verify() == {
        "orphan": frozenset({"orphan"}),
        ("fts-row", 9001): frozenset({"orphan"}),
    }


def test_verify_preserves_missing_id_set_contract(
    db: sqlite3.Connection, staged_content: StagedContent,
) -> None:
    db.execute("UPDATE lexical_fts SET body = ? WHERE rowid = ?", ("unrelated", staged_content.control_row))
    db.execute("DELETE FROM lexical_fts WHERE rowid = ?", (staged_content.target_row,))

    index = staged_content.index
    before = index.verify(STAGED, staged_content.batch, staged_content.unit_ids)
    index.stage(STAGED, staged_content.batch, staged_content.raw, staged_content.unit_ids, only=before)
    after = index.verify(STAGED, staged_content.batch, staged_content.unit_ids)

    assert (type(before), before, type(after), after) == (set, {"target"}, set, set())


@pytest.mark.parametrize("column", ["grams", "cgrams"])
def test_verify_content_flags_grams(column: str) -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        index = lexical.LexicalIndex(connection)
        batch, raw, ids = span_fixture(("k1", "한국어 검색"))
        index.stage(STAGED, batch, raw, ids)
        assert index.verify_content(STAGED, batch, raw, ids, normalize=lexical.normalize_compact) == {}

        connection.execute(f"UPDATE lexical_fts SET {column} = 'x'")

        assert index.verify_content(STAGED, batch, raw, ids, normalize=lexical.normalize_compact) == {
            "k1": frozenset({"grams"}),
        }


def test_new_schema_file_readable_by_legacy_statements(db: sqlite3.Connection) -> None:
    index = lexical.LexicalIndex(db)
    batch, raw, unit_ids = span_fixture(("korean", "한국어 검색"))
    index.stage(STAGED, batch, raw, unit_ids)
    assert index.legacy is False
    assert [name for name, in db.execute("SELECT name FROM pragma_table_info('lexical_fts')")] == [
        "body", "compact", "grams", "cgrams",
    ]

    # The pre-wave statements name their columns, so a revert keeps reading this file.
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS lexical_fts USING fts5(body, compact)")
    db.execute("INSERT INTO lexical_fts (rowid, body, compact) VALUES (?, ?, ?)", (9001, "beacon", "beacon"))
    row_id, = db.execute("SELECT row_id FROM lexical_units WHERE unit_id = 'korean'").fetchone()
    stored = db.execute("SELECT f.body, f.compact FROM lexical_fts AS f WHERE f.rowid = ?", (row_id,)).fetchone()
    matched = [
        rowid for rowid, in db.execute(
            "SELECT rowid FROM lexical_fts WHERE lexical_fts MATCH ?",
            ('body : "한국어 검색" OR compact : "한국어검색"',),
        )
    ]

    assert stored == ("한국어 검색", "한국어검색")
    assert matched == [row_id]


@pytest.mark.parametrize(("query", "differs"), [
    ("api", True), ("2024", True), ("user_id", True), ("검색", True), ("rules unit leaf", True),
    ("", False), ("   ", False), ("!!!", False),
])
def test_legacy_differs_for_any_word(query: str, differs: bool) -> None:
    assert lexical.legacy_differs(query) is differs


@pytest.mark.parametrize("query", ["api", "2024"])
def test_single_word_finds_glued_token_only_in_new_schema(query: str) -> None:
    batch, raw, unit_ids = span_fixture(("glued", "API서버 2024년 재시작"))
    found: dict[bool, list[str]] = {}
    for legacy in (False, True):
        with closing(sqlite3.connect(":memory:")) as db:
            if legacy:
                db.execute("CREATE VIRTUAL TABLE lexical_fts USING fts5(body, compact)")
            index = lexical.LexicalIndex(db)
            index.stage(STAGED, batch, raw, unit_ids)
            found[legacy] = [hit.unit_id for hit in index.lookup(STAGED, query)]

    assert found == {False: ["glued"], True: []}
