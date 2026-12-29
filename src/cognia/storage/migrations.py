"""Apply ordered SQLite schema migrations and verify their checksum ledger."""

import json
import sqlite3
from collections.abc import Sequence
from hashlib import sha256

from cognia.storage.authority import (
    approval_issuance_migration, authority_migration, authority_proposal_guards_migration,
)
from cognia.storage.commit import commit_migration
from cognia.storage.deny import deny_migration
from cognia.storage.publication_intent import publication_intent_migration


_Step = tuple[int, str, tuple[str, ...]]
_TRANSACTION_CONTROL = frozenset({sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT})

_PUBLICATION_SCHEMA = (
    """CREATE TABLE publication_generation (
           namespace TEXT NOT NULL,
           generation TEXT NOT NULL,
           canonical_rev INTEGER NOT NULL CHECK (canonical_rev > 0),
           policy_epoch INTEGER NOT NULL CHECK (policy_epoch >= 0),
           scheduler_epoch INTEGER NOT NULL CHECK (scheduler_epoch > 0),
           fence INTEGER NOT NULL CHECK (fence > 0),
           manifest TEXT NOT NULL,
           PRIMARY KEY (namespace, generation),
           UNIQUE (namespace, canonical_rev)
       )""",
    """CREATE TABLE publication_pointer (
           namespace TEXT PRIMARY KEY NOT NULL,
           generation TEXT NOT NULL,
           FOREIGN KEY (namespace, generation) REFERENCES publication_generation (namespace, generation)
       )""",
    """CREATE TABLE publication_quarantine (
           namespace TEXT NOT NULL,
           event_key TEXT NOT NULL,
           canonical_rev INTEGER NOT NULL,
           PRIMARY KEY (namespace, event_key)
       )""",
)
_PUBLICATION_STEP: _Step = (
    5,
    sha256(json.dumps(_PUBLICATION_SCHEMA, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest(),
    _PUBLICATION_SCHEMA,
)

# The W1-A inline schema is the version-zero baseline.
MIGRATIONS: tuple[_Step, ...] = (
    authority_migration(1),
    authority_proposal_guards_migration(2),
    commit_migration(3),
    deny_migration(4),
    _PUBLICATION_STEP,
    publication_intent_migration(6),
    approval_issuance_migration(7),
)


class SchemaNewer(ValueError):
    """A later release wrote this ledger. `saved` says that the refused command may already have committed changes."""

    def __init__(self, *, saved: bool = False) -> None:
        super().__init__("SCHEMA_NEWER")
        self.saved = saved


def _read_ledger(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return conn.execute("SELECT version, digest FROM main.schema_migration ORDER BY version").fetchall()


def _validated_version(applied: Sequence[tuple[int, str]], steps: Sequence[_Step]) -> int:
    if any(version != index for index, (version, _) in enumerate(applied, 1)):
        raise ValueError("SCHEMA_GAP")
    if any(version != index for index, (version, _, _) in enumerate(steps, 1)):
        raise ValueError("SCHEMA_GAP")
    if len(applied) > len(steps):
        raise SchemaNewer

    for (_, recorded), (_, declared, _) in zip(applied, steps):
        if recorded != declared:
            raise ValueError("SCHEMA_DRIFT")
    for _, digest, statements in steps:
        encoded = json.dumps(statements, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if sha256(encoded).hexdigest() != digest:
            raise ValueError("SCHEMA_DRIFT")
    return len(applied)


def inspect_migrations(
    conn: sqlite3.Connection, steps: Sequence[_Step],
) -> tuple[int, tuple[int, ...]]:
    """Return the applied version and ordered pending versions using only reads."""
    try:
        applied = _read_ledger(conn)
    except sqlite3.OperationalError as exc:
        if exc.args != ("no such table: main.schema_migration",):
            raise
        applied = []
    version = _validated_version(applied, steps)
    return version, tuple(step_version for step_version, _, _ in steps[version:])


def _execute_step_statement(conn: sqlite3.Connection, statement: str) -> None:
    """Run one registered statement; SQLite denies transaction control at prepare time."""
    denied: list[int] = []

    def authorize(action: int, *_: object) -> int:
        if action in _TRANSACTION_CONTROL:
            denied.append(action)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(authorize)
    try:
        conn.execute(statement)
    except sqlite3.DatabaseError:
        if denied:
            raise ValueError("NON_ATOMIC") from None
        raise
    finally:
        conn.set_authorizer(None)
    if not conn.in_transaction:
        raise ValueError("NON_ATOMIC")


def migrate(conn: sqlite3.Connection, steps: Sequence[_Step]) -> int:
    """Apply pending steps atomically on an idle connection and return the version.

    All pending steps share one transaction. The runner acquires the write lock
    even when no steps are pending, so startup may encounter SQLITE_BUSY.
    Foreign key enforcement stays enabled on the caller's connection, including
    on error. Rebuild steps must start with PRAGMA defer_foreign_keys = ON.

    Each digest hashes the compact UTF-8 JSON array of ordered SQL statements.
    The runner owns the transaction boundaries for the registered SQL.
    Run it on a dedicated startup connection: it installs a temporary SQLite
    authorizer per statement and clears any authorizer the caller installed.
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
        applied_version = _validated_version(_read_ledger(conn), steps)
        for version, digest, statements in steps[applied_version:]:
            for statement in statements:
                _execute_step_statement(conn, statement)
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
