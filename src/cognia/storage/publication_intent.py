"""Independent publication authority recorded at the canonical commit boundary."""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from cognia.contracts.ports import AuthorityContext, NotFound, StoredResult
from cognia.storage.authority import _migration
from cognia.storage.commit import _append_only, _reader


def publication_intent_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    return _migration(version, (
        """CREATE TABLE publication_baseline (
            namespace TEXT NOT NULL, canonical_rev INTEGER NOT NULL,
            PRIMARY KEY (namespace, canonical_rev),
            FOREIGN KEY (namespace, canonical_rev) REFERENCES canonical_revision(namespace, revision)
        )""",
        """INSERT INTO publication_baseline SELECT namespace, revision FROM canonical_revision""",
        *(f"""CREATE TRIGGER publication_baseline_{action}_denied BEFORE {action} ON publication_baseline
              BEGIN SELECT RAISE(ABORT, 'publication baseline is immutable'); END"""
          for action in ("insert", "update", "delete")),
        """CREATE TABLE publication_intent (
            namespace TEXT NOT NULL, canonical_rev INTEGER NOT NULL,
            receipt_id TEXT NOT NULL, request_digest TEXT NOT NULL, binding_json TEXT NOT NULL,
            PRIMARY KEY (namespace, canonical_rev),
            FOREIGN KEY (namespace, canonical_rev) REFERENCES commit_audit(namespace, canonical_rev),
            FOREIGN KEY (namespace, receipt_id) REFERENCES receipt(namespace, receipt_id)
        )""",
        *_append_only("publication_intent", ("namespace", "canonical_rev")),
        """CREATE TABLE evidence_generation (
            namespace TEXT NOT NULL, generation TEXT NOT NULL, event_id INTEGER NOT NULL,
            policy_epoch INTEGER NOT NULL, scheduler_epoch INTEGER NOT NULL, fence INTEGER NOT NULL,
            manifest TEXT NOT NULL, PRIMARY KEY (namespace, generation), UNIQUE(namespace, event_id)
        )""",
        """CREATE TABLE evidence_pointer (
            namespace TEXT PRIMARY KEY NOT NULL, generation TEXT NOT NULL,
            FOREIGN KEY (namespace, generation) REFERENCES evidence_generation(namespace, generation)
        )""",
    ))


class HistoricalRevision(NotFound):
    """Covered by the migration baseline only. Never authorizes a publication."""


@dataclass(frozen=True)
class OutboxEvent:
    namespace: str
    canonical_rev: int
    event_type: str
    target: str
    digest: str
    receipt: StoredResult


@dataclass(frozen=True)
class CanonicalPublication:
    event: OutboxEvent
    binding: dict | None


def load_canonical_publication(
    ctx: AuthorityContext, canonical_rev: int, *, connect: Callable[[], sqlite3.Connection],
) -> CanonicalPublication:
    """Read the outbox, audit, independent expectation and original reply in one snapshot."""
    if ctx.role != "owner" or not ctx.actor_ref or type(canonical_rev) is not int:
        raise NotFound("Publication unavailable")
    with _reader(connect) as db:
        # A capture-only store has no canonical authority yet.
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='publication_intent'").fetchone():
            raise NotFound("Publication unavailable")
        row = db.execute("""
            SELECT o.event_type, o.target, o.digest, i.receipt_id, i.request_digest,
                   i.binding_json, r.result_json, p.review_scope
            FROM publication_intent i
            JOIN commit_audit a USING(namespace, canonical_rev, receipt_id)
            JOIN canonical_outbox o USING(namespace, canonical_rev)
            JOIN receipt r USING(namespace, receipt_id, request_digest)
            JOIN proposal p ON p.namespace=i.namespace AND p.proposal_id=a.proposal_id
            JOIN namespace_policy n ON n.namespace=i.namespace
            WHERE i.namespace=? AND i.canonical_rev=? AND n.policy_epoch=?
              AND a.proposal_id=o.target AND a.proposal_digest=o.digest
              AND r.actor=a.actor AND r.operation='apply_commit'
        """, (ctx.namespace, canonical_rev, ctx.policy_epoch)).fetchone()
        if row is None and ctx.effective_scope_ids:
            historical = db.execute("""
                SELECT c.proposal_id, p.review_scope FROM publication_baseline b
                JOIN canonical_revision c ON c.namespace=b.namespace AND c.revision=b.canonical_rev
                JOIN namespace_policy n ON n.namespace=b.namespace
                LEFT JOIN proposal p ON p.namespace=c.namespace AND p.proposal_id=c.proposal_id
                WHERE b.namespace=? AND b.canonical_rev=? AND n.policy_epoch=?
            """, (ctx.namespace, canonical_rev, ctx.policy_epoch)).fetchone()
            if historical and (historical[0] is None or historical[1] in ctx.effective_scope_ids):
                raise HistoricalRevision("Publication unavailable")
    if row is None or row[7] not in ctx.effective_scope_ids:
        raise NotFound("Publication unavailable")
    kind, target, digest, receipt_id, request, binding_json, result_json, _ = row
    binding = json.loads(binding_json)
    result = json.loads(result_json)
    expected = {"status": "OK", "data": {
        "canonical_rev": canonical_rev,
        "receipt_ref": {"namespace": ctx.namespace, "kind": "receipt", "id": receipt_id, "revision": 1},
    }}
    if binding is not None:
        if (not isinstance(binding, dict) or binding.get("target") != target
                or binding.get("proposal_digest") != digest):
            raise NotFound("Publication unavailable")
        expected["data"]["publication"] = binding
    if kind != "CANONICAL_COMMITTED" or result != expected:
        raise NotFound("Publication unavailable")
    event = OutboxEvent(ctx.namespace, canonical_rev, kind, target, digest, StoredResult(request, result))
    return CanonicalPublication(event, binding)
