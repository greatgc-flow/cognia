"""Flat snapshot of immutable source artifacts for a single publication view."""

import json
import sqlite3
from collections.abc import Sequence
from typing import NotRequired, TypedDict

from cognia.contracts.ports import RefV1
from cognia.storage.deny import _HAS_SUPPRESSION


class Artifact(TypedDict):
    source: RefV1
    lexical_hash: str
    verified_lexical_hash: NotRequired[str]
    files: dict[str, tuple[str, int]]
    lexical_stat: NotRequired[list[int]]


# The _HAS_SUPPRESSION walk, seeded with many refs; each row keeps the seed it came from.
_SUPPRESSED_MANY = """
WITH RECURSIVE seed(kind, ref_id, revision) AS (VALUES {seeds}),
support(seed_kind, seed_id, seed_rev, kind, ref_id, revision) AS (
    SELECT kind, ref_id, revision, kind, ref_id, revision FROM seed
    UNION
    SELECT s.seed_kind, s.seed_id, s.seed_rev, e.to_kind, e.to_id, e.to_rev
    FROM lineage_edge AS e JOIN support AS s
      ON (e.from_kind, e.from_id, e.from_rev) = (s.kind, s.ref_id, s.revision)
    WHERE e.namespace = ?
)
SELECT DISTINCT s.seed_kind, s.seed_id, s.seed_rev FROM support AS s JOIN deny_suppression AS d
  ON (s.kind, s.ref_id) = (d.kind, d.ref_id)
WHERE d.namespace = ?
"""
_SEEDS_PER_STATEMENT = 200  # 3 parameters each + 2, below SQLite's oldest 999 limit


def suppressed(conn: sqlite3.Connection, namespace: str, ref: RefV1) -> bool:
    """Use the applied namespace ledger, independent of the publisher's scopes."""
    target = ref["kind"], ref["id"], ref["revision"]
    return conn.execute(_HAS_SUPPRESSION, (*target, namespace, namespace)).fetchone() is not None


def suppressed_many(conn: sqlite3.Connection, namespace: str, refs: Sequence[RefV1]) -> set[tuple[str, str, int]]:
    """Return the (kind, id, revision) of every ref that `suppressed` reports, in ceil(len/200) statements."""
    targets = list(dict.fromkeys((ref["kind"], ref["id"], ref["revision"]) for ref in refs))
    found: set[tuple[str, str, int]] = set()
    for start in range(0, len(targets), _SEEDS_PER_STATEMENT):
        chunk = targets[start:start + _SEEDS_PER_STATEMENT]
        sql = _SUPPRESSED_MANY.format(seeds=", ".join(["(?, ?, ?)"] * len(chunk)))
        params = [value for target in chunk for value in target]
        found.update(tuple(row) for row in conn.execute(sql, (*params, namespace, namespace)))
    return found


def snapshot(
    conn: sqlite3.Connection, namespace: str, generation: str, *, evidence_view: bool,
) -> dict[str, Artifact] | None:
    table = "evidence_generation" if evidence_view else "publication_generation"
    row = conn.execute(
        f"SELECT manifest FROM {table} WHERE namespace = ? AND generation = ?",
        (namespace, generation),
    ).fetchone()
    if row is None:
        return None
    # The top-level entry remains the event's own artifact for legacy file
    # readers. Strip the inherited inventory so it never nests on republication.
    current = json.loads(row[0])
    artifacts = current.pop("carried", {})
    current.pop("removed", None)
    if "source" in current:  # a removal generation has no artifact of its own
        artifacts[generation] = current
    return artifacts
