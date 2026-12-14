"""Flat snapshot of immutable source artifacts for a single publication view."""

import json
import sqlite3
from hashlib import sha256
from typing import NotRequired, TypedDict

from cognia.contracts.ports import RefV1
from cognia.storage.deny import _HAS_SUPPRESSION


class Artifact(TypedDict):
    source: RefV1
    lexical_hash: str
    verified_lexical_hash: NotRequired[str]
    files: dict[str, tuple[str, int]]


def suppressed(conn: sqlite3.Connection, namespace: str, ref: RefV1) -> bool:
    """Use the applied namespace ledger, independent of the publisher's scopes."""
    target = ref["kind"], ref["id"], ref["revision"]
    return conn.execute(_HAS_SUPPRESSION, (*target, namespace, namespace)).fetchone() is not None


def has_capture(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_schema WHERE name='source_version'").fetchone() is not None


def captured_raw(conn: sqlite3.Connection, ref: RefV1) -> bytes | None:
    """Resolve the exact source revision within its stored capture partition."""
    row = conn.execute("""
        SELECT v.raw_hash, r.content FROM source_version v
        JOIN raw_object r ON r.namespace=v.namespace AND r.scope_ids=v.scope_ids AND r.sha256=v.raw_hash
        WHERE v.namespace=? AND v.source_id=? AND v.revision=?
    """, (ref["namespace"], ref["id"], ref["revision"])).fetchone()
    if row is None or sha256(row[1]).hexdigest() != row[0]:
        return None
    return row[1]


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
    artifacts[generation] = current
    return artifacts
