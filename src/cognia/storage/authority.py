"""Additive canonical authority schema and owner-side storage access."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from hashlib import sha256

from cognia.contracts.ports import CaptureContext, StoredResult


# The exact SQL text forms part of the migration checksum.
_STATEMENTS = (
    """
    CREATE TABLE proposal (
        namespace TEXT NOT NULL,
        proposal_id TEXT NOT NULL,
        base_rev INTEGER NOT NULL CHECK (base_rev >= 0),
        policy_epoch INTEGER NOT NULL CHECK (policy_epoch >= 0),
        read_set_json TEXT NOT NULL,
        ops_json TEXT NOT NULL,
        digest TEXT NOT NULL,
        state TEXT NOT NULL,
        author TEXT NOT NULL,
        review_scope TEXT NOT NULL,
        PRIMARY KEY (namespace, proposal_id),
        UNIQUE (namespace, digest),
        UNIQUE (namespace, proposal_id, digest)
    )
    """,
    # Check both unique keys before SQLite can resolve a duplicate with REPLACE.
    """
    CREATE TRIGGER proposal_insert_requires_new_key
    BEFORE INSERT ON proposal
    WHEN EXISTS (
        SELECT 1 FROM proposal
        WHERE namespace = NEW.namespace AND (proposal_id = NEW.proposal_id OR digest = NEW.digest)
    )
    BEGIN
        SELECT RAISE(ABORT, 'proposal already exists');
    END
    """,
    """
    CREATE TRIGGER proposal_identity_immutable
    BEFORE UPDATE OF namespace, proposal_id ON proposal
    WHEN NEW.namespace <> OLD.namespace OR NEW.proposal_id <> OLD.proposal_id
    BEGIN
        SELECT RAISE(ABORT, 'proposal identity is immutable');
    END
    """,
    """
    CREATE TRIGGER proposal_body_requires_new_digest
    BEFORE UPDATE OF base_rev, policy_epoch, read_set_json, ops_json, author, review_scope ON proposal
    WHEN NEW.digest = OLD.digest
    BEGIN
        SELECT RAISE(ABORT, 'proposal body requires a new digest');
    END
    """,
    """
    CREATE TABLE approval (
        namespace TEXT NOT NULL,
        approval_id TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
        proposal_id TEXT NOT NULL,
        proposal_digest TEXT NOT NULL,
        reviewer TEXT NOT NULL,
        policy_epoch INTEGER NOT NULL CHECK (policy_epoch >= 0),
        decision TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        PRIMARY KEY (namespace, approval_id, revision),
        UNIQUE (namespace, proposal_digest, reviewer, revision),
        FOREIGN KEY (namespace, proposal_id, proposal_digest)
            REFERENCES proposal (namespace, proposal_id, digest)
    )
    """,
    """
    CREATE INDEX approval_proposal ON approval (namespace, proposal_id, proposal_digest)
    """,
    """
    CREATE TRIGGER approval_insert_requires_new_key
    BEFORE INSERT ON approval
    WHEN EXISTS (
        SELECT 1 FROM approval
        WHERE namespace = NEW.namespace AND revision = NEW.revision AND (
            approval_id = NEW.approval_id
            OR (proposal_digest = NEW.proposal_digest AND reviewer = NEW.reviewer)
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'approval already exists');
    END
    """,
    """
    CREATE TRIGGER approval_binding_immutable
    BEFORE UPDATE OF namespace, approval_id, revision, proposal_id, proposal_digest, reviewer,
        policy_epoch, decision, expires_at ON approval
    BEGIN
        SELECT RAISE(ABORT, 'approval binding is immutable');
    END
    """,
    """
    CREATE TRIGGER approval_revocation_immutable
    BEFORE UPDATE OF revoked_at ON approval
    WHEN OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS NOT OLD.revoked_at
    BEGIN
        SELECT RAISE(ABORT, 'approval revocation is immutable');
    END
    """,
    """
    CREATE TRIGGER approval_delete_denied
    BEFORE DELETE ON approval
    BEGIN
        SELECT RAISE(ABORT, 'approval history is immutable');
    END
    """,
    """
    CREATE TABLE canonical_revision (
        namespace TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        proposal_id TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (namespace, revision),
        FOREIGN KEY (namespace, proposal_id) REFERENCES proposal (namespace, proposal_id)
    )
    """,
    # Endpoint existence is checked by the owner transaction's polymorphic resolver.
    """
    CREATE TABLE lineage_edge (
        namespace TEXT NOT NULL,
        edge_id TEXT NOT NULL,
        from_kind TEXT NOT NULL,
        from_id TEXT NOT NULL,
        from_rev INTEGER NOT NULL CHECK (from_rev >= 1),
        to_kind TEXT NOT NULL,
        to_id TEXT NOT NULL,
        to_rev INTEGER NOT NULL CHECK (to_rev >= 1),
        relation TEXT NOT NULL,
        origin_id TEXT,
        state TEXT NOT NULL,
        PRIMARY KEY (namespace, edge_id),
        UNIQUE (namespace, from_kind, from_id, from_rev, to_kind, to_id, to_rev, relation),
        CHECK (
            (relation = 'parsed_from' AND from_kind = 'span' AND to_kind = 'source_version')
            OR (relation = 'chunk_of' AND from_kind = 'chunk' AND to_kind = 'span')
            OR (relation = 'extracted_from' AND from_kind = 'atom' AND to_kind = 'span')
            OR (relation = 'represents' AND from_kind = 'knowledge_rev' AND to_kind = 'atom')
            OR (relation = 'derived_from' AND from_kind = 'knowledge_rev' AND to_kind = 'knowledge_rev')
            OR (relation = 'renders' AND from_kind = 'wiki_section' AND to_kind = 'knowledge_rev')
            OR (
                relation = 'indexes' AND from_kind = 'index_unit'
                AND to_kind IN ('span', 'chunk', 'atom', 'knowledge_rev', 'wiki_section')
            )
        )
    )
    """,
    """
    CREATE INDEX lineage_edge_reverse ON lineage_edge (namespace, to_kind, to_id, to_rev)
    """,
    """
    CREATE TABLE receipt (
        namespace TEXT NOT NULL,
        receipt_id TEXT NOT NULL,
        actor TEXT NOT NULL,
        operation TEXT NOT NULL CHECK (operation <> 'capture'),
        idempotency_key TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        result_json TEXT NOT NULL,
        PRIMARY KEY (namespace, receipt_id),
        UNIQUE (namespace, actor, operation, idempotency_key)
    )
    """,
    """
    CREATE TRIGGER receipt_insert_requires_new_key
    BEFORE INSERT ON receipt
    WHEN EXISTS (
        SELECT 1 FROM receipt
        WHERE namespace = NEW.namespace AND (
            receipt_id = NEW.receipt_id
            OR (actor = NEW.actor AND operation = NEW.operation AND idempotency_key = NEW.idempotency_key)
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'receipt already exists');
    END
    """,
    """
    CREATE TRIGGER receipt_update_denied
    BEFORE UPDATE ON receipt
    BEGIN
        SELECT RAISE(ABORT, 'receipt history is immutable');
    END
    """,
    """
    CREATE TRIGGER receipt_delete_denied
    BEFORE DELETE ON receipt
    BEGIN
        SELECT RAISE(ABORT, 'receipt history is immutable');
    END
    """,
    """
    CREATE TABLE canonical_outbox (
        event_id INTEGER PRIMARY KEY,
        namespace TEXT NOT NULL,
        canonical_rev INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        target TEXT NOT NULL,
        digest TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        FOREIGN KEY (namespace, canonical_rev) REFERENCES canonical_revision (namespace, revision),
        UNIQUE (namespace, canonical_rev, event_type, target)
    )
    """,
)


_PROPOSAL_GUARD_STATEMENTS = (
    """
    CREATE INDEX canonical_revision_proposal ON canonical_revision (namespace, proposal_id)
    """,
    """
    CREATE TRIGGER proposal_referenced_delete_denied
    BEFORE DELETE ON proposal
    WHEN EXISTS (
        SELECT 1 FROM approval WHERE namespace = OLD.namespace AND proposal_id = OLD.proposal_id
    ) OR EXISTS (
        SELECT 1 FROM canonical_revision WHERE namespace = OLD.namespace AND proposal_id = OLD.proposal_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'proposal is referenced by authority history');
    END
    """,
    """
    CREATE TRIGGER proposal_digest_collision_denied
    BEFORE UPDATE OF digest ON proposal
    WHEN EXISTS (
        SELECT 1 FROM proposal
        WHERE namespace = NEW.namespace AND digest = NEW.digest AND proposal_id <> OLD.proposal_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'proposal digest already exists');
    END
    """,
)


def _migration(version: int, statements: tuple[str, ...]) -> tuple[int, str, tuple[str, ...]]:
    encoded = json.dumps(statements, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return version, sha256(encoded).hexdigest(), statements


def authority_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    """Return the additive schema step for use on the dedicated startup connection."""
    return _migration(version, _STATEMENTS)


def authority_proposal_guards_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    """Return the follow-up step that protects existing proposal references and digests."""
    return _migration(version, _PROPOSAL_GUARD_STATEMENTS)


def approval_issuance_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    """Add the optional signed timestamp without changing existing approval rows."""
    return _migration(version, (
        "ALTER TABLE approval ADD COLUMN issued_at TEXT",
        "DROP TRIGGER approval_binding_immutable",
        """
        CREATE TRIGGER approval_binding_immutable
        BEFORE UPDATE OF namespace, approval_id, revision, proposal_id, proposal_digest, reviewer,
            policy_epoch, decision, expires_at, issued_at ON approval
        BEGIN
            SELECT RAISE(ABORT, 'approval binding is immutable');
        END
        """,
    ))


def lookup_receipt(
    conn: sqlite3.Connection,
    ctx: CaptureContext,
    operation: str,
    key: str,
    request_digest: str,
) -> StoredResult | None:
    """Read the scoped receipt, rejecting a reused key bound to different input.

    A4 must look up the receipt before inserting within the same owner write
    transaction. Duplicate canonical receipt inserts raise SQLITE_CONSTRAINT_TRIGGER
    even with INSERT OR IGNORE or ON CONFLICT DO NOTHING.
    """
    table = "capture_receipt" if operation == "capture" else "receipt"
    row = conn.execute(
        f"SELECT request_digest, result_json FROM {table} "
        "WHERE namespace = ? AND actor = ? AND operation = ? AND idempotency_key = ?",
        (ctx.namespace, ctx.actor_ref, operation, key),
    ).fetchone()
    if row is None:
        return None
    stored_digest, result_json = row
    if stored_digest != request_digest:
        raise ValueError("CONFLICT")
    return StoredResult(stored_digest, json.loads(result_json))


@contextmanager
def canonical_writer(
    *, role: str, connect: Callable[[], sqlite3.Connection],
) -> Iterator[sqlite3.Connection]:
    """Open an idle owner connection and require the caller to end its transaction.

    The owner service supplies the authenticated role from trusted context. Worker
    input cannot choose it. The owner retains the factory, path and connection and
    gives workers only staging inputs. Closing rolls back any pending transaction.
    """
    if role != "owner":
        raise ValueError("DENIED")
    with closing(connect()) as conn:
        if conn.in_transaction:
            raise RuntimeError("Canonical authority requires an idle connection.")
        conn.execute("PRAGMA foreign_keys = ON")
        enabled = conn.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or enabled[0] != 1:
            raise RuntimeError("Canonical authority requires SQLite foreign keys.")
        conn.execute("PRAGMA synchronous = FULL")
        yield conn
        if conn.in_transaction:
            raise RuntimeError("Canonical writer exited with an unfinished transaction.")
