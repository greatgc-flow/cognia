"""SQLite FTS5 lexical retrieval and staged inventory verification."""

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from typing import Literal, cast

from cognia.compiler.spans import SpanBatch
from cognia.domain.anchors import Anchor, resolve_anchor


_KOREAN_SPACING = re.compile(r"(?<=[가-힣])\s+(?=[가-힣])")
ContentCorruption = Literal["body", "compact", "anchor", "missing", "duplicate", "orphan"]
FindingKey = str | tuple[Literal["fts-row"], int]


@dataclass(frozen=True)
class LexicalHit:
    unit_id: str
    anchor: Anchor


def _expected_units(batch: SpanBatch, unit_ids: Mapping[int, str]) -> dict[str, Anchor]:
    """Resolve source-local primary byte offsets to expected lexical units."""
    units: dict[str, Anchor] = {}
    for span in batch.primary:
        if span.disposition == "pending":
            continue
        unit_id = unit_ids[span.start_byte]
        if not isinstance(unit_id, str) or not unit_id or unit_id in units:
            raise ValueError("Lexical unit IDs must be distinct nonempty strings.")
        if span.anchor is None:
            raise ValueError("An indexable span requires a C2 anchor.")
        units[unit_id] = span.anchor
    return units


def _anchor_matches(stored: str, expected: Anchor) -> bool:
    try:
        decoded = json.loads(stored)
        # Sorted JSON distinguishes booleans from offsets while ignoring key order.
        normalized = json.dumps(decoded, sort_keys=True)
    except (ValueError, RecursionError):
        return False
    return normalized == json.dumps(expected, sort_keys=True)


def _match_expression(query: str) -> str | None:
    text = query.replace("\x00", " ").strip().replace('"', '""')
    if not text:
        return None
    compact = _KOREAN_SPACING.sub("", text)
    return f'body : "{text}" OR compact : "{compact}"'


class LexicalIndex:
    """Maintain lexical units for one namespace on a caller-owned connection."""

    def __init__(self, db: sqlite3.Connection, *, initialize_schema: bool = True) -> None:
        self._db = db
        if not initialize_schema:
            return
        db.execute("""
            CREATE TABLE IF NOT EXISTS lexical_units (
                row_id INTEGER PRIMARY KEY,
                generation TEXT NOT NULL,
                unit_id TEXT NOT NULL,
                anchor TEXT NOT NULL,
                UNIQUE (generation, unit_id)
            )
        """)
        db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS lexical_fts USING fts5(body, compact)
        """)

    def stage(
        self,
        generation: str,
        batch: SpanBatch,
        raw: bytes,
        unit_ids: Mapping[int, str],
        *,
        only: Set[str] | None = None,
    ) -> None:
        """Upsert original spans, optionally limited to units selected for repair."""
        expected = _expected_units(batch, unit_ids)
        if only is not None and only - expected.keys():
            raise ValueError("Repair unit IDs must belong to the supplied span batch.")

        self._db.execute("SAVEPOINT lexical_stage")
        try:
            for unit_id, anchor in expected.items():
                if only is not None and unit_id not in only:
                    continue
                body = resolve_anchor(anchor, raw, batch.parser_fp).decode("utf-8")
                row_id, = self._db.execute("""
                    INSERT INTO lexical_units (generation, unit_id, anchor) VALUES (?, ?, ?)
                    ON CONFLICT (generation, unit_id) DO UPDATE SET anchor = excluded.anchor
                    RETURNING row_id
                """, (generation, unit_id, json.dumps(anchor, sort_keys=True))).fetchone()
                self._db.execute("DELETE FROM lexical_fts WHERE rowid = ?", (row_id,))
                self._db.execute("""
                    INSERT INTO lexical_fts (rowid, body, compact) VALUES (?, ?, ?)
                """, (row_id, body, _KOREAN_SPACING.sub("", body)))
            self._db.execute("RELEASE lexical_stage")
        except BaseException:
            self._db.execute("ROLLBACK TO lexical_stage")
            self._db.execute("RELEASE lexical_stage")
            raise

    def lookup(self, generation: str, query: str) -> list[LexicalHit]:
        """Return a literal ID hit first, followed by ranked text matches."""
        exact = self._db.execute("""
            SELECT unit_id, anchor FROM lexical_units WHERE generation = ? AND unit_id = ?
        """, (generation, query)).fetchone()
        rows = [] if exact is None else [exact]
        expression = _match_expression(query)
        if expression is not None:
            rows.extend(self._db.execute("""
                SELECT u.unit_id, u.anchor
                FROM lexical_fts JOIN lexical_units AS u ON u.row_id = lexical_fts.rowid
                WHERE lexical_fts MATCH ? AND u.generation = ? AND u.unit_id <> ?
                ORDER BY bm25(lexical_fts), u.unit_id
            """, (expression, generation, query)))
        return [LexicalHit(unit_id, cast(Anchor, json.loads(anchor))) for unit_id, anchor in rows]

    def verify(self, generation: str, batch: SpanBatch, unit_ids: Mapping[int, str]) -> set[str]:
        """Return IDs that lack an FTS row with the expected C2 lineage."""
        expected = _expected_units(batch, unit_ids)
        staged = self._db.execute("""
            SELECT u.unit_id, u.anchor
            FROM lexical_units AS u JOIN lexical_fts ON lexical_fts.rowid = u.row_id
            WHERE u.generation = ?
        """, (generation,))
        matching = {unit_id for unit_id, anchor in staged if json.loads(anchor) == expected.get(unit_id)}
        return expected.keys() - matching

    def verify_content(
        self,
        generation: str,
        batch: SpanBatch,
        raw: bytes,
        unit_ids: Mapping[int, str],
        *,
        normalize: Callable[[str], str],
    ) -> dict[FindingKey, frozenset[ContentCorruption]]:
        """Key findings by unit ID or ("fts-row", rowid) for unlinked rows."""
        expected = _expected_units(batch, unit_ids)
        issues: defaultdict[FindingKey, set[ContentCorruption]] = defaultdict(set)
        seen: set[str] = set()
        staged = self._db.execute("""
            SELECT u.unit_id, u.anchor, f.rowid, f.body, f.compact
            FROM lexical_units AS u LEFT JOIN lexical_fts AS f ON f.rowid = u.row_id
            WHERE u.generation = ?
        """, (generation,))
        for unit_id, stored_anchor, row_id, body, compact in staged:
            if unit_id in seen:
                issues[unit_id].add("duplicate")
            seen.add(unit_id)
            anchor = expected.get(unit_id)
            if anchor is None:
                issues[unit_id].add("orphan")
                continue
            if not _anchor_matches(stored_anchor, anchor):
                issues[unit_id].add("anchor")
            if row_id is None:
                issues[unit_id].add("missing")
                continue
            original = resolve_anchor(anchor, raw, batch.parser_fp).decode("utf-8")
            if body != original:
                issues[unit_id].add("body")
            if compact != normalize(original):
                issues[unit_id].add("compact")

        for unit_id in expected.keys() - seen:
            issues[unit_id].add("missing")
        # Unlinked FTS rows have no generation, so check ownership across all generations.
        for row_id, in self._db.execute("""
            SELECT f.rowid FROM lexical_fts AS f LEFT JOIN lexical_units AS u ON u.row_id = f.rowid
            WHERE u.row_id IS NULL
        """):
            issues[("fts-row", row_id)].add("orphan")
        return {key: frozenset(categories) for key, categories in issues.items()}

    def verify_and_publish(
        self,
        generation: str,
        batch: SpanBatch,
        unit_ids: Mapping[int, str],
        publisher: Callable[[str], None],
    ) -> set[str]:
        """Call the injected publisher after verifying the staged batch."""
        gaps = self.verify(generation, batch, unit_ids)
        if not gaps:
            publisher(generation)
        return gaps
