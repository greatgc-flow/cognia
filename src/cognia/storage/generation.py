"""Flat snapshot of immutable source artifacts for a single publication view."""

import json
import sqlite3
from typing import TypedDict

from cognia.contracts.ports import RefV1


class Artifact(TypedDict):
    source: RefV1
    lexical_hash: str
    files: dict[str, tuple[str, int]]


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
