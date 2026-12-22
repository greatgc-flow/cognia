import sqlite3
import struct
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from cognia.storage import semantic_store as store
from tests.retrieval.test_lexical import STAGED, span_fixture
from cognia.retrieval import lexical

FP = "ab" * 32
META = {
    "schema": "1",
    "fingerprint": FP,
    "generation_key": "gen-1",
    "lexical_hash": "cd" * 32,
    "dimension": "4",
    "count": "3",
    "complete": "1",
}
EXPECTED = {"fingerprint": FP, "generation_key": "gen-1", "lexical_hash": "cd" * 32}


@contextmanager
def connect(path: Path, *, create: bool = False, root: Path | None = None) -> Iterator[sqlite3.Connection]:
    if not create and not Path(path).exists():
        raise FileNotFoundError(str(path))
    with closing(sqlite3.connect(path)) as connection:
        yield connection


def vec(*values: float) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


ROWS = [("u1", vec(1, 0, 0, 0)), ("u2", vec(0, 1, 0, 0)), ("u3", vec(0.5, 0.5, 0.5, 0.5))]


def test_roundtrip_and_meta(tmp_path: Path) -> None:
    path = tmp_path / "semantic-abc.sqlite"
    store.write_sidecar(connect, path, META, iter(ROWS))

    meta = store.read_meta(connect, path)
    assert meta is not None
    assert {key: meta[key] for key in META} == META
    batches = list(store.read_batches(connect, path))
    assert len(batches) == 1
    assert sorted(batches[0]) == ["u1", "u2", "u3"]
    assert list(batches[0]["u3"]) == [0.5, 0.5, 0.5, 0.5]
    assert list(batches[0]["u1"]) == [1.0, 0.0, 0.0, 0.0]
    assert store.is_valid(meta, EXPECTED, 3) is True


def test_crash_between_rows_leaves_no_final_file(tmp_path: Path) -> None:
    path = tmp_path / "semantic-abc.sqlite"

    def rows() -> Iterator[tuple[str, bytes]]:
        yield ROWS[0]
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        store.write_sidecar(connect, path, META, rows())

    assert not path.exists()
    store.remove_stale_tmp(tmp_path, "abc")
    assert list(tmp_path.glob("*.tmp")) == []


def test_incomplete_or_mismatched_meta_is_invalid(tmp_path: Path) -> None:
    def written(name: str, meta: dict[str, str], rows: list[tuple[str, bytes]]) -> dict[str, str]:
        path = tmp_path / name
        store.write_sidecar(connect, path, meta, iter(rows))
        result = store.read_meta(connect, path)
        assert result is not None
        return result

    good = written("a.sqlite", META, ROWS)
    assert store.is_valid(good, EXPECTED, 3) is True
    assert store.is_valid(written("b.sqlite", {**META, "complete": "0"}, ROWS), EXPECTED, 3) is False
    assert store.is_valid(good, {**EXPECTED, "fingerprint": "ef" * 32}, 3) is False
    assert store.is_valid(good, {**EXPECTED, "lexical_hash": "00" * 32}, 3) is False
    assert store.is_valid(good, EXPECTED, 4) is False
    short = written("c.sqlite", META, [*ROWS[:2], ("u3", vec(1, 2, 3))])
    assert store.is_valid(short, EXPECTED, 3) is False


def test_no_text_in_file(tmp_path: Path) -> None:
    lines = ["냉장고 문을 열어 두면 음식이 빨리 상한다.", "Store the receipts in the blue folder."]
    path = tmp_path / "semantic-abc.sqlite"
    rows = [(f"u{i}", vec(1, 0, 0, 0)) for i, _ in enumerate(lines)]
    store.write_sidecar(connect, path, {**META, "count": "2"}, iter(rows))

    with closing(sqlite3.connect(path)) as db:
        dump = "\n".join(db.iterdump())
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert tables == {"meta", "vectors"}
    assert not any(line in dump for line in lines)
    assert b"receipts" not in path.read_bytes()
    assert "냉장고".encode() not in path.read_bytes()


def test_lines_of_returns_units_in_row_order_with_bodies(tmp_path: Path) -> None:
    with closing(sqlite3.connect(":memory:")) as db:
        index = lexical.LexicalIndex(db)
        batch, raw, unit_ids = span_fixture(("a", "first line\n"), ("b", "\n"), ("c", "third line\n"))
        index.stage(STAGED, batch, raw, unit_ids)

        found = store.lines_of(db, STAGED)

    assert [(unit_id, body) for unit_id, body in found] == [
        ("a", "first line\n"),
        ("b", "\n"),
        ("c", "third line\n"),
    ]


def test_read_batches_chunk_size(tmp_path: Path) -> None:
    path = tmp_path / "semantic-abc.sqlite"
    rows = [(f"u{i}", vec(i, 0, 0, 0)) for i in range(5)]
    store.write_sidecar(connect, path, {**META, "count": "5"}, iter(rows))

    batches = list(store.read_batches(connect, path, chunk=2))

    assert [len(batch) for batch in batches] == [2, 2, 1]
    assert [key for batch in batches for key in batch] == [f"u{i}" for i in range(5)]
