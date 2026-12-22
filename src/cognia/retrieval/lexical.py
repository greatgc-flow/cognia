"""SQLite FTS5 lexical retrieval and staged inventory verification."""

import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from typing import Literal, cast

from cognia.compiler.spans import SpanBatch
from cognia.domain.anchors import Anchor, resolve_anchor


_KOREAN_SPACING = re.compile(r"(?<=[가-힣])\s+(?=[가-힣])")
_HANGUL = re.compile(r"[가-힣]+")
_WORD = re.compile(r"[^\W_]+")  # maximal runs of str.isalnum() characters
_PART = re.compile(r"[가-힣]+|[^가-힣]+")  # split a word at Hangul / non-Hangul boundaries
_BARRIER = " 0 "  # no query term targets "0": Hangul grams only, non-Hangul parts are "x"-prefixed
_PARTICLES_TWO = ("에서", "으로", "에게", "부터", "까지", "처럼", "보다", "하고", "이나", "이랑")
_PARTICLES_ONE = ("은", "는", "이", "가", "을", "를", "의", "에", "와", "과", "도", "로", "만")
_PARTICLES = frozenset(_PARTICLES_TWO + _PARTICLES_ONE)
_NEW_COLUMNS = ("body", "compact", "grams", "cgrams")
ContentCorruption = Literal["body", "compact", "grams", "anchor", "missing", "duplicate", "orphan"]
FindingKey = str | tuple[Literal["fts-row"], int]


def normalize_compact(body: str) -> str:
    """Remove whitespace between Hangul syllables (the stored `compact` column)."""
    return _KOREAN_SPACING.sub("", body)


def _bigrams(run: str) -> list[str]:
    return [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]


def words(text: str) -> list[str]:
    """NFC, lowercased maximal runs of alphanumeric characters."""
    return _WORD.findall(unicodedata.normalize("NFC", text).lower())


def gram_text(body: str) -> str:
    """Per-word Hangul bigrams plus "x"-prefixed non-Hangul parts of mixed words."""
    out: list[str] = []
    for word in words(body):
        parts = _PART.findall(word)
        if not any(_HANGUL.fullmatch(part) for part in parts):
            continue
        out.append(" ".join(
            token for part in parts
            for token in (_bigrams(part) if _HANGUL.fullmatch(part) else ["x" + part])
        ))
    return _BARRIER.join(out)


def compact_gram_text(body: str) -> str:
    """Bigrams of the compacted Hangul runs."""
    runs = _HANGUL.findall(normalize_compact(unicodedata.normalize("NFC", body)))
    return _BARRIER.join(" ".join(_bigrams(run)) for run in runs)


def legacy_differs(query: str) -> bool:
    """True when a legacy file may match `query` differently from the new schema."""
    found = words(query)
    return len(found) >= 2 or any(_HANGUL.search(word) for word in found)


def _quote(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _query_parts(query: str) -> list[str]:
    parts: list[str] = []
    for word in words(query):
        split = _PART.findall(word)
        if len(split) == 1 and _HANGUL.fullmatch(word) and len(word) >= 3:
            for particle in _PARTICLES_TWO + _PARTICLES_ONE:
                if word.endswith(particle) and len(word) - len(particle) >= 2:
                    word = word[:-len(particle)]
                    break
            parts.append(word)
            continue
        for index, part in enumerate(split):
            follows_latin = index > 0 and not _HANGUL.fullmatch(split[index - 1])
            if follows_latin and _HANGUL.fullmatch(part) and part in _PARTICLES:
                continue
            parts.append(part)
    return parts


def _compile(query: str) -> tuple[str, str] | None:
    """Return the AND of match clauses and the AND of their body alternatives."""
    clauses: list[str] = []
    bodies: list[str] = []
    for part in _query_parts(query.replace("\x00", " ")):
        quoted = _quote(part)
        if not _HANGUL.fullmatch(part):
            clauses.append(f"(body : {quoted} OR grams : {_quote('x' + part)})")
            bodies.append(f"body : {quoted}")
            continue
        bodies.append(f"body : {quoted}*")
        if len(part) == 1:
            clauses.append(f"(body : {quoted}* OR grams : {quoted})")
        elif len(part) == 2:
            clauses.append(f"(grams : {quoted} OR body : {quoted}*)")
        else:
            phrase = _quote(" ".join(_bigrams(part)))
            clauses.append(f"(grams : {phrase} OR cgrams : {phrase} OR body : {quoted}*)")
    if not clauses:
        return None
    return " AND ".join(clauses), " AND ".join(bodies)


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


def _legacy_match_expression(query: str) -> str | None:
    text = query.replace("\x00", " ").strip().replace('"', '""')
    if not text:
        return None
    compact = _KOREAN_SPACING.sub("", text)
    return f'body : "{text}" OR compact : "{compact}"'


class LexicalIndex:
    """Maintain lexical units for one namespace on a caller-owned connection."""

    def __init__(self, db: sqlite3.Connection, *, initialize_schema: bool = True) -> None:
        self._db = db
        self._legacy: bool | None = None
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
            CREATE VIRTUAL TABLE IF NOT EXISTS lexical_fts USING fts5(body, compact, grams, cgrams)
        """)

    @property
    def legacy(self) -> bool:
        """True when `lexical_fts` exists without the `grams` column."""
        if self._legacy is None:
            columns = {name for name, in self._db.execute(
                "SELECT name FROM pragma_table_info('lexical_fts')"
            )}
            if not columns:
                return False  # no table yet: do not cache
            self._legacy = "grams" not in columns
        return self._legacy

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

        legacy = self.legacy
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
                if legacy:
                    self._db.execute("""
                        INSERT INTO lexical_fts (rowid, body, compact) VALUES (?, ?, ?)
                    """, (row_id, body, normalize_compact(body)))
                else:
                    self._db.execute("""
                        INSERT INTO lexical_fts (rowid, body, compact, grams, cgrams)
                        VALUES (?, ?, ?, ?, ?)
                    """, (row_id, body, normalize_compact(body), gram_text(body), compact_gram_text(body)))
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
        rows: list[tuple[str, str]] = [] if exact is None else [exact]
        if self.legacy:
            expression = _legacy_match_expression(query)
            if expression is not None:
                rows.extend(self._db.execute("""
                    SELECT u.unit_id, u.anchor
                    FROM lexical_fts JOIN lexical_units AS u ON u.row_id = lexical_fts.rowid
                    WHERE lexical_fts MATCH ? AND u.generation = ? AND u.unit_id <> ?
                    ORDER BY bm25(lexical_fts), u.unit_id
                """, (expression, generation, query)))
        elif (compiled := _compile(query)) is not None:
            expression, word_expression = compiled
            ranked = self._db.execute("""
                SELECT lexical_fts.rowid, u.unit_id, u.anchor
                FROM lexical_fts JOIN lexical_units AS u ON u.row_id = lexical_fts.rowid
                WHERE lexical_fts MATCH ? AND u.generation = ? AND u.unit_id <> ?
                ORDER BY bm25(lexical_fts, 4.0, 0.0, 1.0, 1.0), u.unit_id
            """, (expression, generation, query)).fetchall()
            word_hits = {rowid for rowid, in self._db.execute(
                "SELECT rowid FROM lexical_fts WHERE lexical_fts MATCH ?", (word_expression,)
            )}
            ranked.sort(key=lambda row: row[0] not in word_hits)
            rows.extend((unit_id, anchor) for _, unit_id, anchor in ranked)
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
        legacy = self.legacy
        derived = "NULL, NULL" if legacy else "f.grams, f.cgrams"
        staged = self._db.execute(f"""
            SELECT u.unit_id, u.anchor, f.rowid, f.body, f.compact, {derived}
            FROM lexical_units AS u LEFT JOIN lexical_fts AS f ON f.rowid = u.row_id
            WHERE u.generation = ?
            ORDER BY u.row_id
        """, (generation,))
        for unit_id, stored_anchor, row_id, body, compact, grams, cgrams in staged:
            if unit_id in seen:
                issues[unit_id].add("duplicate")
                continue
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
            if not legacy and (grams != gram_text(original) or cgrams != compact_gram_text(original)):
                issues[unit_id].add("grams")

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
