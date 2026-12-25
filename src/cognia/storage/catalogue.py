"""The lexical routing catalogue: which per-source lexical files can hold a hit for a query.

It copies the units of published sources into one database and only chooses the files a search
opens; `LexicalIndex.lookup` on each chosen file stays the one ranker. A source without a matching
`catalogue_member` row is not routed, so its file is opened.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence, Set
from typing import cast

from cognia.contracts.ports import RefV1
from cognia.domain.anchors import Anchor
from cognia.retrieval.lexical import LexicalHit, LexicalIndex, QueryPlan, UnitFacts, plan_query, ranked_facts_from_row


NAME = "lexical-catalogue.sqlite"
_CHUNK = 400  # sources named by one statement
_ROW_BATCH = 400  # rows fetched per batch for bounded memory and pin renewal
_ANCHOR_DIGEST = re.compile(r"[0-9a-f]{64}")  # rev5_base#Anchor
_ANCHOR_KEYS = frozenset({"source", "start_byte", "end_byte", "quote_hash", "parser_fp"})


class CatalogueReadError(Exception):
    """A catalogue ranked read encountered malformed, duplicate or inconsistent data."""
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
    if not catalogued:
        return {}
    routed: set[str] = set()
    if expression is not None:
        routed.update(gen for gen, in db.execute("""
            SELECT DISTINCT u.gen FROM catalogue_fts
            CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
            WHERE catalogue_fts MATCH ?
        """, (expression,)) if gen in catalogued)
    for chunk, marks in _chunks(list(catalogued)):
        routed.update(gen for gen, in db.execute(
            f"SELECT gen FROM catalogue_units WHERE unit_id = ? AND gen IN ({marks})", (query, *chunk)))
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


def _check_anchor(decoded: object, expected_source: RefV1) -> Anchor:
    if not isinstance(decoded, dict) or decoded.keys() != _ANCHOR_KEYS:
        raise CatalogueReadError("inconsistent catalogue anchor")
    start = decoded.get("start_byte")
    end = decoded.get("end_byte")
    source = decoded.get("source")
    quote_hash = decoded.get("quote_hash")
    parser_fp = decoded.get("parser_fp")
    if (type(start) is not int or type(end) is not int or not 0 <= start < end
            or source != expected_source or type(source["revision"]) is not int
            or type(quote_hash) is not str or not _ANCHOR_DIGEST.fullmatch(quote_hash)
            or type(parser_fp) is not str or not _ANCHOR_DIGEST.fullmatch(parser_fp)):
        raise CatalogueReadError("inconsistent catalogue anchor")
    return cast(Anchor, decoded)


def _decode_anchor(raw: object, expected_source: RefV1) -> Anchor:
    if type(raw) is not str:
        raise CatalogueReadError("non-string catalogue anchor")
    try:
        decoded = json.loads(raw)
    except (ValueError, TypeError, RecursionError) as exc:
        raise CatalogueReadError("malformed catalogue anchor JSON") from exc
    return _check_anchor(decoded, expected_source)


def _facts_from_catalogue_row(
    unit_id: object, anchor: object, body: object, parts: Sequence[str], expected_source: RefV1,
) -> UnitFacts:
    if type(unit_id) is not str or type(anchor) is not str or type(body) is not str:
        raise CatalogueReadError("malformed catalogue row types")
    if not unit_id:
        raise CatalogueReadError("empty catalogue unit ID")
    try:
        facts = ranked_facts_from_row((unit_id, anchor, body), parts)
    except (ValueError, TypeError, RecursionError) as exc:
        raise CatalogueReadError("malformed catalogue row") from exc
    _check_anchor(facts.anchor, expected_source)
    return facts


def partial_part_counts(
    db: sqlite3.Connection,
    eligible: Mapping[str, int],
    clauses: Sequence[str],
    on_batch: Callable[[], None] | None = None,
) -> tuple[int, tuple[int, ...], dict[str, tuple[int, ...]]]:
    """Return (total units, per-clause document frequencies, per-generation match counts) for `eligible`.

    Distinct from structural eligibility counts; called only when the full tier leaves slots free.
    Counts matches before excluding literal/full IDs.
    """
    if not eligible:
        return 0, (0,) * len(clauses), {}
    total_n = sum(eligible.values())
    dfs = [0] * len(clauses)
    per_gen: dict[str, list[int]] = {}
    for index, clause in enumerate(clauses):
        for gen, count in db.execute("""
            SELECT u.gen, COUNT(*)
            FROM catalogue_fts
            CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
            WHERE catalogue_fts MATCH ?
            GROUP BY u.gen
        """, (clause,)):
            if gen not in eligible:
                continue
            if type(count) is not int or count < 0:
                raise CatalogueReadError("invalid catalogue count")
            dfs[index] += count
            row = per_gen.get(gen)
            if row is None:
                row = [0] * len(clauses)
                per_gen[gen] = row
            row[index] = count
        if on_batch is not None:
            on_batch()
    return total_n, tuple(dfs), {gen: tuple(counts) for gen, counts in per_gen.items()}


class RankedCatalogue:
    """One read-transaction snapshot over the lexical catalogue for ranked page lookup."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db

    def eligible(
        self, hashes: Mapping[str, str], on_batch: Callable[[], None] | None = None,
    ) -> dict[str, int]:
        """Return {gen: row_count} for current non-legacy members that pass structural validation."""
        if not hashes:
            return {}
        held = members(self.db, list(hashes))
        candidates: dict[str, int] = {}
        for gen, (digest, rows, legacy) in held.items():
            if (digest == hashes.get(gen) and type(legacy) is int and legacy == 0
                    and type(rows) is int and rows >= 0):
                candidates[gen] = rows
        if not candidates:
            return {}
        member_sum, invalid_count = self.db.execute("""
            SELECT COALESCE(SUM(rows), 0),
                   COALESCE(SUM(CASE WHEN typeof(rows) != 'integer' OR rows < 0 THEN 1 ELSE 0 END), 0)
            FROM catalogue_member
        """).fetchone()
        unit_count, = self.db.execute("SELECT COUNT(*) FROM catalogue_units").fetchone()
        fts_count, = self.db.execute("SELECT COUNT(*) FROM catalogue_fts_docsize").fetchone()
        if on_batch is not None:
            on_batch()
        if invalid_count == 0 and member_sum == unit_count == fts_count:
            return candidates
        # Slow path: isolate affected generations in chunks of _CHUNK (400).
        isolated: dict[str, tuple[int, int, int]] = {}
        for chunk, marks in _chunks(list(candidates)):
            for gen, u_count, f_count, docsize_count in self.db.execute(f"""
                SELECT u.gen, COUNT(*), COUNT(f.rowid), COUNT(d.id)
                FROM catalogue_units AS u
                LEFT JOIN catalogue_fts AS f ON f.rowid = u.row_id
                LEFT JOIN catalogue_fts_docsize AS d ON d.id = u.row_id
                WHERE u.gen IN ({marks})
                GROUP BY u.gen
            """, chunk):
                isolated[gen] = (u_count, f_count, docsize_count)
            if on_batch is not None:
                on_batch()
        return {
            gen: expected for gen, expected in candidates.items()
            if isolated.get(gen, (0, 0, 0)) == (expected, expected, expected)
        }

    def literal_hits(
        self,
        eligible: Sequence[str],
        query: str,
        sources: Mapping[str, RefV1],
        on_batch: Callable[[], None] | None = None,
    ) -> list[tuple[str, LexicalHit]]:
        """Return literal-ID hits across `eligible` generations."""
        hits: list[tuple[str, LexicalHit]] = []
        seen: set[tuple[str, str]] = set()
        for chunk, marks in _chunks(eligible):
            for gen, unit_id, anchor in self.db.execute(
                f"SELECT gen, unit_id, anchor FROM catalogue_units WHERE unit_id = ? AND gen IN ({marks})",
                (query, *chunk),
            ):
                if type(gen) is not str or type(unit_id) is not str or gen not in sources:
                    raise CatalogueReadError("malformed catalogue literal row")
                key = (gen, unit_id)
                if key in seen:
                    raise CatalogueReadError("duplicate logical ID in catalogue literal hits")
                seen.add(key)
                hits.append((gen, LexicalHit(unit_id, _decode_anchor(anchor, sources[gen]))))
            if on_batch is not None:
                on_batch()
        return hits

    def full_facts(
        self,
        eligible: Set[str],
        query: str,
        plan: QueryPlan,
        sources: Mapping[str, RefV1],
        on_batch: Callable[[], None] | None = None,
    ) -> list[tuple[str, UnitFacts]]:
        """Return full-tier ranking facts across `eligible` generations (excluding literal ID)."""
        if not eligible:
            return []
        out: list[tuple[str, UnitFacts]] = []
        seen: set[tuple[str, str]] = set()
        cursor = self.db.execute("""
            SELECT u.gen, u.unit_id, u.anchor, catalogue_fts.body
            FROM catalogue_fts
            CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
            WHERE catalogue_fts MATCH ? AND u.unit_id <> ?
        """, (plan.full, query))
        while batch := cursor.fetchmany(_ROW_BATCH):
            for gen, unit_id, anchor, body in batch:
                if gen not in eligible:
                    continue
                facts = _facts_from_catalogue_row(unit_id, anchor, body, plan.parts, sources[gen])
                key = (gen, facts.unit_id)
                if key in seen:
                    raise CatalogueReadError("duplicate logical ID in catalogue full hits")
                seen.add(key)
                out.append((gen, facts))
            if on_batch is not None:
                on_batch()
        return out

    def part_masks(
        self,
        eligible: Set[str],
        clauses: Sequence[str],
        informative: Sequence[int],
        query: str,
        on_batch: Callable[[], None] | None = None,
    ) -> dict[str, dict[int, int]]:
        """Return {gen: {rowid: bitmask}} for informative clauses across `eligible` generations."""
        masks: dict[str, dict[int, int]] = {}
        for index in informative:
            bit = 1 << index
            cursor = self.db.execute("""
                SELECT u.gen, catalogue_fts.rowid
                FROM catalogue_fts
                CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
                WHERE catalogue_fts MATCH ? AND u.unit_id <> ?
            """, (clauses[index], query))
            while batch := cursor.fetchmany(_ROW_BATCH):
                for gen, rowid in batch:
                    if gen not in eligible:
                        continue
                    if type(rowid) is not int:
                        raise CatalogueReadError("malformed catalogue rowid")
                    gen_masks = masks.setdefault(gen, {})
                    gen_masks[rowid] = gen_masks.get(rowid, 0) | bit
                if on_batch is not None:
                    on_batch()
        return masks

    def facts_for_rowids(
        self,
        gen: str,
        rowids: Sequence[int],
        parts: Sequence[str],
        expected_source: RefV1,
        on_batch: Callable[[], None] | None = None,
    ) -> list[tuple[int, UnitFacts]]:
        """Fetch and validate ranking facts for `rowids` of `gen`, preserving `rowids` order.

        Treats any requested rowid missing from the returned rows as a `CatalogueReadError`.
        """
        out: list[tuple[int, UnitFacts]] = []
        seen_ids: set[str] = set()
        for start in range(0, len(rowids), _CHUNK):
            chunk = rowids[start:start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            fetched: dict[int, tuple[object, object, object, object]] = {}
            for row_id, row_gen, unit_id, anchor, body in self.db.execute(f"""
                SELECT u.row_id, u.gen, u.unit_id, u.anchor, f.body
                FROM catalogue_units AS u
                JOIN catalogue_fts AS f ON f.rowid = u.row_id
                WHERE u.row_id IN ({marks})
            """, chunk):
                fetched[row_id] = (row_gen, unit_id, anchor, body)
            for row_id in chunk:
                row = fetched.get(row_id)
                if row is None or row[0] != gen:
                    raise CatalogueReadError("missing or mismatched candidate rowid in catalogue body retrieval")
                facts = _facts_from_catalogue_row(row[1], row[2], row[3], parts, expected_source)
                if facts.unit_id in seen_ids:
                    raise CatalogueReadError("duplicate logical ID in catalogue partial hits")
                seen_ids.add(facts.unit_id)
                out.append((row_id, facts))
            if on_batch is not None:
                on_batch()
        return out
