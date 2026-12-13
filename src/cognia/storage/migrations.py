"""Apply ordered SQLite schema migrations and verify their checksum ledger."""

import json
import sqlite3
from collections.abc import Sequence
from hashlib import sha256


_Step = tuple[int, str, tuple[str, ...]]
_TRANSACTION_CONTROL = frozenset({"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"})

# The W1-A inline schema is the version-zero baseline.
MIGRATIONS: tuple[_Step, ...] = ()


def _pending_steps(conn: sqlite3.Connection, steps: Sequence[_Step]) -> Sequence[_Step]:
    applied = conn.execute(
        "SELECT version, digest FROM schema_migration ORDER BY version"
    ).fetchall()
    if any(version != index for index, (version, _) in enumerate(applied, 1)):
        raise ValueError("SCHEMA_GAP")
    if any(version != index for index, (version, _, _) in enumerate(steps, 1)):
        raise ValueError("SCHEMA_GAP")
    if len(applied) > len(steps):
        raise ValueError("SCHEMA_NEWER")

    for (_, recorded), (_, declared, _) in zip(applied, steps):
        if recorded != declared:
            raise ValueError("SCHEMA_DRIFT")
    for _, digest, statements in steps:
        encoded = json.dumps(statements, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if sha256(encoded).hexdigest() != digest:
            raise ValueError("SCHEMA_DRIFT")
    return steps[len(applied):]


def migrate(conn: sqlite3.Connection, steps: Sequence[_Step]) -> int:
    """Apply pending steps atomically on an idle connection and return the version.

    All pending steps share one transaction. The runner acquires the write lock
    even when no steps are pending, so startup may encounter SQLITE_BUSY.
    Foreign key enforcement stays enabled on the caller's connection, including
    on error. Rebuild steps must start with PRAGMA defer_foreign_keys = ON.

    Each digest hashes the compact UTF-8 JSON array of ordered SQL statements.
    The runner owns the transaction boundaries for the registered SQL.
    """
    if conn.in_transaction:
        raise ValueError("IN_TRANSACTION")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration "
            "(version INTEGER PRIMARY KEY, digest TEXT NOT NULL)"
        )
        pending = _pending_steps(conn, steps)
        if any(
            statement.split(None, 1)[0].upper().rstrip(";") in _TRANSACTION_CONTROL
            for _, _, statements in pending
            for statement in statements
            if statement.strip()
        ):
            raise ValueError("NON_ATOMIC")
        for version, digest, statements in pending:
            for statement in statements:
                conn.execute(statement)
                if not conn.in_transaction:
                    raise ValueError("NON_ATOMIC")
            conn.execute(
                "INSERT INTO schema_migration (version, digest) VALUES (?, ?)",
                (version, digest),
            )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return len(steps)
