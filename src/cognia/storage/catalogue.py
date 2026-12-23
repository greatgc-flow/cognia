"""The lexical routing catalogue: which per-source lexical files can hold a hit for a query.

It copies the units of published sources into one database and only chooses the files a search
opens; `LexicalIndex.lookup` on each chosen file stays the one ranker. A source without a matching
`catalogue_member` row is not routed, so its file is opened.
"""

import sqlite3
from collections.abc import Iterator, Mapping, Sequence

from cognia.retrieval.lexical import LexicalIndex, plan_query


NAME = "lexical-catalogue.sqlite"
_CHUNK = 400  # sources named by one statement
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS catalogue_units (
        row_id INTEGER PRIMARY KEY, gen TEXT NOT NULL, unit_id TEXT NOT NULL, anchor TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS catalogue_units_gen ON catalogue_units (gen, unit_id)",
    # The columns and options of `lexical_fts`, so one MATCH expression selects the same units.
    "CREATE VIRTUAL TABLE IF NOT EXISTS catalogue_fts USING fts5(body, compact, grams, cgrams)",
    """CREATE TABLE IF NOT EXISTS catalogue_member (
        gen TEXT PRIMARY KEY, lexical_hash TEXT NOT NULL, rows INTEGER NOT NULL, legacy INTEGER NOT NULL)""",
)


def _chunks(keys: Sequence[str]) -> Iterator[tuple[Sequence[str], str]]:
    for start in range(0, len(keys), _CHUNK):
        chunk = keys[start:start + _CHUNK]
        yield chunk, ",".join("?" * len(chunk))


def initialize(db: sqlite3.Connection) -> None:
    for statement in _SCHEMA:
        db.execute(statement)


def members(db: sqlite3.Connection, keys: Sequence[str]) -> dict[str, tuple[str, int, int]]:
    """Return (lexical hash, rows, legacy) of each of `keys` that has a member row."""
    found: dict[str, tuple[str, int, int]] = {}
    for chunk, marks in _chunks(keys):
        for gen, digest, rows, legacy in db.execute(
                f"SELECT gen, lexical_hash, rows, legacy FROM catalogue_member WHERE gen IN ({marks})", chunk):
            found[gen] = (digest, rows, legacy)
    return found


def add(db: sqlite3.Connection, gen: str, lexical_hash: str, source: sqlite3.Connection) -> None:
    """Replace the rows of `gen` with the units of its lexical file, open on `source`.

    A legacy file gets a member row without units: it is always searched from its own file.
    """
    legacy = LexicalIndex(source, initialize_schema=False).legacy
    units = [] if legacy else source.execute("""
        SELECT u.unit_id, u.anchor, f.body, f.compact, f.grams, f.cgrams
        FROM lexical_units AS u LEFT JOIN lexical_fts AS f ON f.rowid = u.row_id
        WHERE u.generation = ? ORDER BY u.row_id
    """, (gen,)).fetchall()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM catalogue_fts WHERE rowid IN (SELECT row_id FROM catalogue_units WHERE gen = ?)",
                   (gen,))
        db.execute("DELETE FROM catalogue_units WHERE gen = ?", (gen,))
        for unit_id, anchor, *columns in units:
            row_id = db.execute("INSERT INTO catalogue_units (gen, unit_id, anchor) VALUES (?, ?, ?)",
                                (gen, unit_id, anchor)).lastrowid
            # A row whose unit was lost outside this module can still hold this rowid.
            db.execute("DELETE FROM catalogue_fts WHERE rowid = ?", (row_id,))
            db.execute("INSERT INTO catalogue_fts (rowid, body, compact, grams, cgrams) VALUES (?, ?, ?, ?, ?)",
                       (row_id, *columns))
        db.execute("INSERT OR REPLACE INTO catalogue_member VALUES (?, ?, ?, ?)",
                   (gen, lexical_hash, len(units), int(legacy)))


def unrouted(db: sqlite3.Connection, hashes: Mapping[str, str], query: str) -> set[str]:
    """Return the keys of `hashes` (key to lexical hash) whose rows show that `query` cannot hit them.

    The word match reads the whole catalogue, then the named sources are kept. No statistic is
    computed across sources.
    """
    plan = plan_query(query)
    return set(nonmatches(db, hashes, query, None if plan is None else plan.full))


def nonmatches(db: sqlite3.Connection, hashes: Mapping[str, str], query: str,
               expression: str | None) -> dict[str, int]:
    """Return unit counts for current nonlegacy members with neither a literal nor a MATCH hit."""
    catalogued = {gen: rows for gen, (digest, rows, legacy) in members(db, list(hashes)).items()
                  if digest == hashes[gen] and not legacy}
    routed: set[str] = set()
    for chunk, marks in _chunks(list(catalogued)):
        sql = f"SELECT gen FROM catalogue_units WHERE unit_id = ? AND gen IN ({marks})"
        values = [query, *chunk]
        if expression is not None:
            sql = f"""
                SELECT u.gen FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
                WHERE catalogue_fts MATCH ? AND u.gen IN ({marks})
                UNION {sql}
            """
            values = [expression, *chunk, *values]
        routed.update(gen for gen, in db.execute(sql, values))
    return {gen: rows for gen, rows in catalogued.items() if gen not in routed}


def incomplete(db: sqlite3.Connection, hashes: Mapping[str, str]) -> set[str]:
    """Return the keys of `hashes` (key to lexical hash) lacking a member row of that hash or some of its rows.

    The one rule for `kb doctor` and for the refill at a publication. It opens no source file: `add`
    writes the member row and all units of a file of that hash in one transaction.
    """
    held = members(db, list(hashes))
    counts: dict[str, int] = {}
    for chunk, marks in _chunks(list(hashes)):
        counts.update(db.execute(
            f"SELECT gen, count(*) FROM catalogue_units WHERE gen IN ({marks}) GROUP BY gen", chunk))
    return {gen for gen, digest in hashes.items()
            if gen not in held or held[gen][:2] != (digest, counts.get(gen, 0))}
