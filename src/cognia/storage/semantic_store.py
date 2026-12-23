"""Sidecar vector file: one SQLite file of float32 vectors per source and profile."""

import os
import sqlite3
import sys
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, suppress
from pathlib import Path

from cognia.retrieval.semantic import SemanticSettings, chunks, fingerprint  # noqa: F401

Connect = Callable[..., AbstractContextManager[sqlite3.Connection]]

_SCHEMA = (
    "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE vectors(unit_id TEXT PRIMARY KEY, vec BLOB NOT NULL) WITHOUT ROWID",
)
_EXPECTED_KEYS = ("fingerprint", "generation_key", "lexical_hash")


def write_sidecar(
    connect: Connect,
    path: Path,
    meta: Mapping[str, str],
    rows: Iterable[tuple[str, bytes]],
    *,
    root: Path | None = None,
) -> None:
    """Write ``meta`` and ``rows`` to a temporary file, then replace ``path`` atomically."""
    final = Path(path)
    temporary = final.with_name(f"{final.stem}.{uuid.uuid4().hex}.tmp")
    try:
        with connect(temporary, create=True, root=root) as db:
            db.execute("BEGIN")
            for statement in _SCHEMA:
                db.execute(statement)
            db.executemany("INSERT INTO meta(k, v) VALUES (?, ?)", list(meta.items()))
            db.executemany("INSERT INTO vectors(unit_id, vec) VALUES (?, ?)", rows)
            db.execute("COMMIT")
        os.replace(temporary, final)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise


def read_meta(connect: Connect, path: Path, *, root: Path | None = None) -> dict[str, str] | None:
    """Return the stored meta plus derived ``stored`` and ``bad_blobs``; None when absent or damaged."""
    if not Path(path).exists():
        return None
    try:
        with connect(path, create=False, root=root) as db:
            meta = {key: value for key, value in db.execute("SELECT k, v FROM meta")}
            (stored,) = db.execute("SELECT COUNT(*) FROM vectors").fetchone()
            try:
                width = 4 * int(meta["dimension"])
            except (KeyError, ValueError):
                bad = stored
            else:
                (bad,) = db.execute("SELECT COUNT(*) FROM vectors WHERE length(vec) != ?", (width,)).fetchone()
    except sqlite3.DatabaseError:
        return None
    return {**meta, "stored": str(stored), "bad_blobs": str(bad)}


def is_valid(meta: Mapping[str, str] | None, expected: Mapping[str, str], count: int) -> bool:
    """True only for a complete file that matches ``expected`` and ``count``."""
    if meta is None or meta.get("complete") != "1":
        return False
    if any(key not in meta or meta[key] != expected.get(key) for key in _EXPECTED_KEYS):
        return False
    return meta.get("count") == str(count) == meta.get("stored") and meta.get("bad_blobs") == "0"


def read_batches(
    connect: Connect, path: Path, chunk: int = 16384, *, root: Path | None = None
) -> Iterator[dict[str, memoryview]]:
    """Yield ``{unit_id: memoryview(float32)}`` for at most ``chunk`` rows at a time."""
    if sys.byteorder != "little":
        raise ValueError("UNSUPPORTED")
    with connect(path, create=False, root=root) as db:
        cursor = db.execute("SELECT unit_id, vec FROM vectors ORDER BY unit_id")
        for batch in chunks(cursor, chunk):
            buffer = memoryview(b"".join(blob for _, blob in batch))
            views: dict[str, memoryview] = {}
            start = 0
            for unit_id, blob in batch:
                views[unit_id] = buffer[start : start + len(blob)].cast("f")
                start += len(blob)
            yield views


def lines_of(db: sqlite3.Connection, generation: str) -> list[tuple[str, str]]:
    """Return ``(unit_id, body)`` of a generation in row order."""
    rows = db.execute(
        "SELECT u.unit_id, f.body FROM lexical_units AS u JOIN lexical_fts AS f ON f.rowid = u.row_id "
        "WHERE u.generation = ? ORDER BY u.row_id",
        (generation,),
    )
    return [(unit_id, body) for unit_id, body in rows]


def remove_stale_tmp(directory: Path, fp16: str) -> None:
    """Delete leftover ``semantic-<fp16>.*.tmp`` files and their SQLite companions; skip open ones."""
    for suffix in ("", "-journal", "-wal", "-shm"):
        for stale in Path(directory).glob(f"semantic-{fp16}.*.tmp{suffix}"):
            with suppress(OSError):
                stale.unlink()
