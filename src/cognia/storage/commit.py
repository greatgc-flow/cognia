"""Owner-side T3 commits, scoped replay and unpublished overlay reads."""

import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from hashlib import sha256
from typing import NamedTuple, cast
from uuid import uuid4

from cognia.contracts.ports import (
    ApprovalVerifier, AuthorityContext, Lease, LeaseGuardPort, RefV1, StoredResult,
)
from cognia.domain.review import validate_review
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.storage.authority import _migration, canonical_writer, lookup_receipt
from cognia.storage.capture import _scope


_OPERATION = "apply_commit"
_COMPENSATION_KEY = "canonical_revision:compensates"
_COMMITTABLE_STATES = frozenset({"PENDING_REVIEW", "COMMIT_READY"})
_PATCH_FIELDS = {"set_title": "title", "set_text": "text", "reorder_items": "items"}
_LEASE_CODES = {"STALE_FENCE": "CANCELLED", "COMMITTED": "CONFLICT", "DEADLINE": "TIMEOUT"}
_RELATIONS = {
    "parsed_from": ("span", {"source_version"}),
    "chunk_of": ("chunk", {"span"}),
    "extracted_from": ("atom", {"span"}),
    "represents": ("knowledge_rev", {"atom"}),
    "derived_from": ("knowledge_rev", {"knowledge_rev"}),
    "renders": ("wiki_section", {"knowledge_rev"}),
    "indexes": ("index_unit", {"span", "chunk", "atom", "knowledge_rev", "wiki_section"}),
}

_SCHEMA = (
    """ALTER TABLE approval ADD COLUMN signature BLOB
       CHECK (signature IS NULL OR (typeof(signature) = 'blob' AND length(signature) > 0))""",
    """CREATE TRIGGER approval_signature_required BEFORE INSERT ON approval
       WHEN NEW.signature IS NULL BEGIN
           SELECT RAISE(ABORT, 'new approval requires a signature');
       END""",
    """CREATE TRIGGER approval_signature_immutable BEFORE UPDATE OF signature ON approval
       WHEN NEW.signature IS NOT OLD.signature BEGIN
           SELECT RAISE(ABORT, 'approval signature is immutable');
       END""",
    """CREATE TABLE namespace_policy (
           namespace TEXT PRIMARY KEY NOT NULL,
           policy_epoch INTEGER NOT NULL CHECK (typeof(policy_epoch) = 'integer' AND policy_epoch >= 0)
       )""",
    """CREATE TRIGGER namespace_policy_no_decrease BEFORE UPDATE ON namespace_policy
       WHEN NEW.namespace <> OLD.namespace OR NEW.policy_epoch < OLD.policy_epoch
       BEGIN SELECT RAISE(ABORT, 'policy identity and epoch cannot regress'); END""",
    """CREATE TRIGGER namespace_policy_no_delete BEFORE DELETE ON namespace_policy
       BEGIN SELECT RAISE(ABORT, 'policy history cannot be deleted'); END""",
    """CREATE TRIGGER namespace_policy_no_stale_replace BEFORE INSERT ON namespace_policy
       WHEN EXISTS (SELECT 1 FROM namespace_policy WHERE namespace = NEW.namespace AND policy_epoch > NEW.policy_epoch)
       BEGIN SELECT RAISE(ABORT, 'policy epoch cannot regress'); END""",
    """CREATE TABLE commit_audit (
           namespace TEXT NOT NULL,
           canonical_rev INTEGER NOT NULL,
           proposal_id TEXT NOT NULL,
           proposal_digest TEXT NOT NULL,
           approval_id TEXT NOT NULL,
           approval_rev INTEGER NOT NULL,
           actor TEXT NOT NULL,
           policy_epoch INTEGER NOT NULL CHECK (policy_epoch >= 0),
           receipt_id TEXT NOT NULL,
           disposition TEXT NOT NULL,
           compensates_rev INTEGER,
           created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
           PRIMARY KEY (namespace, canonical_rev),
           FOREIGN KEY (namespace, canonical_rev) REFERENCES canonical_revision (namespace, revision),
           FOREIGN KEY (namespace, proposal_id, proposal_digest)
               REFERENCES proposal (namespace, proposal_id, digest),
           FOREIGN KEY (namespace, approval_id, approval_rev) REFERENCES approval (namespace, approval_id, revision),
           FOREIGN KEY (namespace, receipt_id) REFERENCES receipt (namespace, receipt_id),
           FOREIGN KEY (namespace, compensates_rev) REFERENCES canonical_revision (namespace, revision),
           CHECK ((disposition = 'apply' AND compensates_rev IS NULL) OR
                  (disposition = 'compensate' AND compensates_rev IS NOT NULL AND compensates_rev < canonical_rev))
       )""",
    """CREATE TABLE commit_overlay (
           namespace TEXT NOT NULL,
           canonical_rev INTEGER NOT NULL,
           kind TEXT NOT NULL,
           ref_id TEXT NOT NULL,
           ref_rev INTEGER NOT NULL CHECK (ref_rev >= 1),
           effect TEXT NOT NULL CHECK (effect IN ('upsert', 'remove')),
           scope_id TEXT NOT NULL,
           PRIMARY KEY (namespace, canonical_rev, kind, ref_id),
           FOREIGN KEY (namespace, canonical_rev) REFERENCES canonical_revision (namespace, revision)
       )""",
    """CREATE INDEX commit_overlay_latest ON commit_overlay (namespace, kind, ref_id, canonical_rev DESC)""",
)


class _Proposal(NamedTuple):
    base_rev: int
    policy_epoch: int
    read_set_json: str
    ops_json: str
    digest: str
    author: str
    scope: str
    state: str


def _append_only(table: str, key: tuple[str, ...]) -> tuple[str, ...]:
    match = " AND ".join(f"{column} = NEW.{column}" for column in key)
    return (
        f"""CREATE TRIGGER {table}_insert_requires_new_key BEFORE INSERT ON {table}
            WHEN EXISTS (SELECT 1 FROM {table} WHERE {match}) BEGIN
                SELECT RAISE(ABORT, 'commit history already exists');
            END""",
        *(f"""CREATE TRIGGER {table}_{action}_denied BEFORE {action} ON {table} BEGIN
                   SELECT RAISE(ABORT, 'commit history is immutable');
               END""" for action in ("update", "delete")),
    )


def commit_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    # Migration 3 SQL is frozen, including the generated trigger text and its order.
    return _migration(version, (
        *_SCHEMA,
        *_append_only("commit_audit", ("namespace", "canonical_rev")),
        *_append_only("commit_overlay", ("namespace", "canonical_rev", "kind", "ref_id")),
    ))


def _bind_owner_task(ctx: AuthorityContext, proposal_id: str, request_digest: str, lease: Lease) -> None:
    if ctx.role != "owner" or not ctx.actor_ref:
        raise ValueError("DENIED")
    try:
        expected = execution_task_id(ctx.namespace, "commit", proposal_id, input_digest=request_digest)
    except ValueError:
        raise ValueError("DENIED") from None
    if lease.task != expected:
        raise ValueError("DENIED")


def _check_policy(conn: sqlite3.Connection, ctx: AuthorityContext) -> None:
    epoch = conn.execute(
        "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,),
    ).fetchone()
    if not ctx.actor_ref or not ctx.effective_scope_ids or epoch is None or epoch[0] != ctx.policy_epoch:
        raise ValueError("DENIED")


def _authorized_proposal(conn: sqlite3.Connection, ctx: AuthorityContext, proposal_id: str) -> _Proposal:
    _check_policy(conn, ctx)
    row = conn.execute(
        "SELECT base_rev, policy_epoch, read_set_json, ops_json, digest, author, review_scope, state FROM proposal "
        "WHERE namespace = ? AND proposal_id = ?", (ctx.namespace, proposal_id),
    ).fetchone()
    if row is None:
        raise ValueError("NOT_FOUND")
    proposal = _Proposal(*row)
    if proposal.scope not in ctx.effective_scope_ids:
        raise ValueError("NOT_FOUND")
    if proposal.author != ctx.actor_ref:
        raise ValueError("DENIED")
    return proposal


@contextmanager
def _sqlite_errors() -> Iterator[None]:
    try:
        yield
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ValueError("TIMEOUT") from exc
        if isinstance(exc, sqlite3.IntegrityError) or code == sqlite3.SQLITE_CONSTRAINT:
            raise ValueError("CONFLICT") from exc
        raise


@contextmanager
def _reader(connect: Callable[[], sqlite3.Connection]) -> Iterator[sqlite3.Connection]:
    with _sqlite_errors(), closing(connect()) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        yield conn


def _recover_receipt(ctx, proposal_id, key, request_digest, connect):
    with _reader(connect) as conn:
        _authorized_proposal(conn, ctx, proposal_id)
        return lookup_receipt(conn, ctx, _OPERATION, key, request_digest)


def _review_payload(ctx, read_set_json, ops_json):
    """Decode the provisional A2b staging representation for A3."""
    try:
        changes = json.loads(ops_json)
        expected = json.loads(read_set_json)
    except (ValueError, TypeError):
        raise ValueError("APPROVAL_MISMATCH") from None
    if not isinstance(changes, list) or not changes or not isinstance(expected, dict):
        raise ValueError("APPROVAL_MISMATCH")
    return dict(author_id=ctx.actor_ref, namespace=ctx.namespace, changes=changes, expected_revisions=expected)


def _check_signed_approval(conn, ctx, proposal_id, approval_id, approval_rev, proposal_digest,
                           proposal_epoch, payload, verify, canonicalize, now, *,
                           max_approval_ttl_seconds: int | None):
    row = conn.execute(
        "SELECT a.reviewer, a.policy_epoch, a.decision, a.expires_at, a.revoked_at, a.signature, a.issued_at "
        "FROM approval AS a "
        "WHERE a.namespace = ? AND a.approval_id = ? AND a.revision = ? AND a.proposal_id = ? AND a.proposal_digest = ? "
        "AND NOT EXISTS (SELECT 1 FROM approval AS newer WHERE newer.namespace = a.namespace "
        "AND newer.revision > a.revision AND (newer.approval_id = a.approval_id OR "
        "(newer.proposal_digest = a.proposal_digest AND newer.reviewer = a.reviewer)))",
        (ctx.namespace, approval_id, approval_rev, proposal_id, proposal_digest),
    ).fetchone()
    if row is None or proposal_epoch != ctx.policy_epoch or row[1] != ctx.policy_epoch:
        raise ValueError("APPROVAL_MISMATCH")
    approval = dict(zip(
        ("reviewer_id", "policy_epoch", "decision", "expires_at", "revoked_at", "signature", "issued_at"), row,
    ))
    approval["proposal_digest"] = proposal_digest

    def verify_signer(reviewer: str, digest: bytes, signature: bytes) -> bool:
        try:
            return verify(reviewer, digest, signature)
        except Exception:
            return False

    try:
        # New lineage endpoints are checked against the pre-existing head in
        # _checked_effects. Edges from the new revision can only point backward.
        validate_review(payload, approval, {}, now=now(),
                        canonicalize=canonicalize, verify=verify_signer,
                        max_approval_ttl_seconds=max_approval_ttl_seconds)
    except ValueError:
        raise ValueError("APPROVAL_MISMATCH") from None


def _head(conn: sqlite3.Connection, namespace: str) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(revision), 0) FROM canonical_revision WHERE namespace = ?", (namespace,),
    ).fetchone()[0]


def _latest_delta(conn, namespace, kind, ref_id, head):
    return conn.execute(
        "SELECT ref_rev, effect, scope_id FROM commit_overlay "
        "WHERE namespace = ? AND kind = ? AND ref_id = ? AND canonical_rev <= ? "
        "ORDER BY canonical_rev DESC LIMIT 1", (namespace, kind, ref_id, head),
    ).fetchone()


def _check_read_set(conn, ctx, expected, head):
    for key, version in expected.items():
        if key == _COMPENSATION_KEY:
            scope = conn.execute(
                "SELECT p.review_scope FROM commit_audit AS a JOIN proposal AS p USING (namespace, proposal_id) "
                "WHERE a.namespace = ? AND a.canonical_rev = ?", (ctx.namespace, version),
            ).fetchone()
            if scope is None or scope[0] not in ctx.effective_scope_ids:
                raise ValueError("NOT_FOUND")
            continue
        kind, separator, ref_id = key.partition(":")
        if not separator or not ref_id:
            raise ValueError("APPROVAL_MISMATCH")
        if kind == "source_version":
            row = conn.execute(
                "SELECT MAX(revision) FROM source_version WHERE namespace = ? AND scope_ids = ? AND source_id = ?",
                (*_scope(ctx), ref_id),
            ).fetchone()
            if row[0] is None:
                raise ValueError("NOT_FOUND")
            if row[0] != version:
                raise ValueError("CONFLICT")
        else:
            delta = _latest_delta(conn, ctx.namespace, kind, ref_id, head)
            if delta is None or delta[1] != "upsert" or delta[2] not in ctx.effective_scope_ids:
                raise ValueError("NOT_FOUND")
            if delta[0] != version:
                raise ValueError("REBASE_REQUIRED")


def _ref(value, namespace) -> RefV1:
    if not isinstance(value, dict) or value.get("namespace") != namespace:
        raise ValueError("APPROVAL_MISMATCH")
    if any(not isinstance(value.get(field), str) or not value[field] for field in ("id", "kind")):
        raise ValueError("APPROVAL_MISMATCH")
    if any(char in value["id"] for char in ("/", "\n", "\r")):
        raise ValueError("APPROVAL_MISMATCH")
    if type(value.get("revision")) is not int or value["revision"] < 1:
        raise ValueError("APPROVAL_MISMATCH")
    return cast(RefV1, value)


def _ref_key(ref):
    return f"{ref['kind']}:{ref['id']}"


def _edge(conn, ctx, edge, target, expected, head):
    if not isinstance(edge, dict) or not isinstance(edge.get("relation"), str):
        raise ValueError("APPROVAL_MISMATCH")
    start = _ref(edge.get("from_ref"), ctx.namespace)
    end = _ref(edge.get("to_ref"), ctx.namespace)
    relation = edge["relation"]
    allowed = _RELATIONS.get(relation)
    if start != target or allowed is None or start["kind"] != allowed[0] or end["kind"] not in allowed[1]:
        raise ValueError("APPROVAL_MISMATCH")
    if end["kind"] == "source_version":
        visible = expected.get(_ref_key(end)) == end["revision"]
    else:
        delta = _latest_delta(conn, ctx.namespace, end["kind"], end["id"], head)
        visible = delta is not None and delta[0:2] == (end["revision"], "upsert") and delta[2] in ctx.effective_scope_ids
    if not visible:
        raise ValueError("NOT_FOUND")
    origin = edge.get("origin_id")
    if origin is not None and (not isinstance(origin, str) or f"source_version:{origin}" not in expected):
        raise ValueError("APPROVAL_MISMATCH")
    return start["kind"], start["id"], start["revision"], end["kind"], end["id"], end["revision"], relation, origin


def _checked_effects(conn, ctx, payload, head):
    expected = payload["expected_revisions"]
    _check_read_set(conn, ctx, expected, head)
    refs = set()
    edges = set()
    for change in payload["changes"]:
        if not isinstance(change, dict) or not isinstance(change.get("op"), str):
            raise ValueError("APPROVAL_MISMATCH")
        field = _PATCH_FIELDS.get(change["op"])
        if field is None or not isinstance(change.get(field), list if field == "items" else str):
            raise ValueError("APPROVAL_MISMATCH")
        target = _ref(change.get("target"), ctx.namespace)
        kind, ref_id, ref_rev = target["kind"], target["id"], target["revision"]
        if kind not in {"knowledge_rev", "wiki_section"}:
            raise ValueError("APPROVAL_MISMATCH")
        prior = _latest_delta(conn, ctx.namespace, kind, ref_id, head)
        if prior is not None and prior[2] not in ctx.effective_scope_ids:
            raise ValueError("NOT_FOUND")
        if prior is None or prior[1] == "remove":
            if ref_rev != head + 1:
                raise ValueError("REBASE_REQUIRED")
        elif prior[0] != ref_rev or expected.get(_ref_key(target)) != ref_rev:
            raise ValueError("REBASE_REQUIRED")
        refs.add((kind, ref_id))
        lineage = change.get("lineage", [])
        if not isinstance(lineage, list):
            raise ValueError("APPROVAL_MISMATCH")
        new_target = {**target, "revision": head + 1}
        edges.update(_edge(conn, ctx, edge, new_target, expected, head) for edge in lineage)
    return refs, edges, expected.get(_COMPENSATION_KEY)


def _publication_binding(payload, proposal_id, proposal_digest):
    """Bind one reviewed projection to the source revision verified by _check_read_set."""
    projections = [change["projection"] for change in payload["changes"] if "projection" in change]
    if not projections:
        return None
    if len(projections) != 1 or not isinstance(projections[0], dict):
        raise ValueError("APPROVAL_MISMATCH")
    source_id = projections[0].get("source_id")
    hashes = projections[0].get("hashes")
    if (not isinstance(source_id, str) or not source_id
            or not isinstance(hashes, dict) or hashes.keys() != {"wiki.md", "dense.bin", "lexical"}
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                   for value in hashes.values())):
        raise ValueError("APPROVAL_MISMATCH")
    revision = payload["expected_revisions"].get(f"source_version:{source_id}")
    if revision is None:
        raise ValueError("APPROVAL_MISMATCH")
    source = RefV1(namespace=payload["namespace"], kind="source_version", id=source_id, revision=revision)
    return {"target": proposal_id, "proposal_digest": proposal_digest, "source": source, "hashes": hashes}


def _record_commit(conn, ctx, proposal_id, proposal_digest, approval_id, approval_rev, key,
                   request_digest, revision, scope, effects, publication):
    refs, edges, compensates = effects
    namespace = ctx.namespace
    conn.execute(
        "INSERT INTO canonical_revision (namespace, revision, proposal_id) VALUES (?, ?, ?)",
        (namespace, revision, proposal_id),
    )
    conn.executemany(
        "INSERT INTO lineage_edge (namespace, edge_id, from_kind, from_id, from_rev, to_kind, to_id, to_rev, "
        "relation, origin_id, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')",
        ((namespace, uuid4().hex, *edge) for edge in edges),
    )
    conn.executemany(
        "INSERT INTO commit_overlay (namespace, canonical_rev, kind, ref_id, ref_rev, effect, scope_id) "
        "VALUES (?, ?, ?, ?, ?, 'upsert', ?)",
        ((namespace, revision, kind, ref_id, revision, scope) for kind, ref_id in sorted(refs)),
    )
    receipt_id = uuid4().hex
    result = {"status": "OK", "data": {"canonical_rev": revision, "receipt_ref": {
        "namespace": namespace, "kind": "receipt", "id": receipt_id, "revision": 1,
    }}}
    if publication is not None:
        result["data"]["publication"] = publication
    conn.execute(
        "INSERT INTO receipt (namespace, receipt_id, actor, operation, idempotency_key, request_digest, result_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (namespace, receipt_id, ctx.actor_ref, _OPERATION, key, request_digest, json.dumps(result)),
    )
    conn.execute(
        "INSERT INTO commit_audit (namespace, canonical_rev, proposal_id, proposal_digest, approval_id, approval_rev, "
        "actor, policy_epoch, receipt_id, disposition, compensates_rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (namespace, revision, proposal_id, proposal_digest, approval_id, approval_rev, ctx.actor_ref,
         ctx.policy_epoch, receipt_id, "apply" if compensates is None else "compensate", compensates),
    )
    conn.execute(
        "INSERT INTO canonical_outbox (namespace, canonical_rev, event_type, target, digest) VALUES (?, ?, ?, ?, ?)",
        (namespace, revision, "CANONICAL_COMMITTED", proposal_id, proposal_digest),
    )
    conn.execute(
        "INSERT INTO publication_intent (namespace, canonical_rev, receipt_id, request_digest, binding_json) "
        "VALUES (?, ?, ?, ?, ?)",
        (namespace, revision, receipt_id, request_digest, json.dumps(publication)),
    )
    conn.execute("UPDATE proposal SET state = 'COMMITTED' WHERE namespace = ? AND proposal_id = ?",
                 (namespace, proposal_id))
    return StoredResult(request_digest, result)


def apply_commit(
    ctx: AuthorityContext, proposal_id: str, approval_id: str, approval_rev: int,
    key: str, request_digest: str, lease: Lease, *, guard: LeaseGuardPort,
    connect: Callable[[], sqlite3.Connection], verify: ApprovalVerifier,
    canonicalize: Callable[[object], bytes], now: Callable[[], datetime],
    max_approval_ttl_seconds: int | None = None,
) -> StoredResult:
    """Apply the exact signed proposal under the scheduler guard and owner CAS."""
    _bind_owner_task(ctx, proposal_id, request_digest, lease)
    if not key or type(approval_rev) is not int or approval_rev < 1:
        raise ValueError("APPROVAL_MISMATCH")
    request = {"proposal_id": proposal_id, "approval_id": approval_id, "approval_rev": approval_rev}
    owner_digest = sha256(canonicalize(request)).hexdigest()
    if owner_digest != request_digest:
        raise ValueError("CONFLICT")
    stored = _recover_receipt(ctx, proposal_id, key, owner_digest, connect)
    if stored is not None:
        return stored

    with _sqlite_errors(), ExitStack() as stack:
        try:
            stack.enter_context(guard.guard(lease))
        except ValueError as exc:
            stored = _recover_receipt(ctx, proposal_id, key, owner_digest, connect)
            if stored is not None:
                return stored
            raise ValueError(_LEASE_CODES.get(str(exc), "DENIED")) from None
        conn = stack.enter_context(canonical_writer(role=ctx.role, connect=connect))
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            proposal = _authorized_proposal(conn, ctx, proposal_id)
            stored = lookup_receipt(conn, ctx, _OPERATION, key, owner_digest)
            if stored is not None:
                return stored
            if proposal.state not in _COMMITTABLE_STATES:
                raise ValueError("CONFLICT")
            if _head(conn, ctx.namespace) != proposal.base_rev:
                raise ValueError("REBASE_REQUIRED")
            payload = _review_payload(ctx, proposal.read_set_json, proposal.ops_json)
            _check_signed_approval(conn, ctx, proposal_id, approval_id, approval_rev, proposal.digest,
                                   proposal.policy_epoch, payload, verify, canonicalize, now,
                                   max_approval_ttl_seconds=max_approval_ttl_seconds)
            effects = _checked_effects(conn, ctx, payload, proposal.base_rev)
            publication = _publication_binding(payload, proposal_id, proposal.digest)
            return _record_commit(conn, ctx, proposal_id, proposal.digest, approval_id, approval_rev, key,
                                  owner_digest, proposal.base_rev + 1, proposal.scope, effects, publication)


def _publication_window(published_rev: int, head: int) -> tuple[int, int]:
    # The service supplies the trusted watermark for this namespace and view.
    if type(published_rev) is not int or not 0 <= published_rev <= head:
        raise ValueError("CONFLICT")
    return published_rev, head


def read_overlay(
    ctx: AuthorityContext, published_rev: int, *, connect: Callable[[], sqlite3.Connection],
) -> tuple[RefV1, ...]:
    """Read the currently visible latest refs above the trusted watermark."""
    with _reader(connect) as conn:
        _check_policy(conn, ctx)
        window = _publication_window(published_rev, _head(conn, ctx.namespace))
        rows = conn.execute(
            "WITH latest AS (SELECT kind, ref_id, ref_rev, effect, scope_id, "
            "ROW_NUMBER() OVER (PARTITION BY kind, ref_id ORDER BY canonical_rev DESC) AS rank "
            "FROM commit_overlay WHERE namespace = ? AND canonical_rev > ? AND canonical_rev <= ?) "
            "SELECT kind, ref_id, ref_rev, scope_id FROM latest "
            "WHERE rank = 1 AND effect = 'upsert' ORDER BY kind, ref_id",
            (ctx.namespace, *window),
        )
        return tuple(
            RefV1(namespace=ctx.namespace, kind=kind, id=ref_id, revision=revision)
            for kind, ref_id, revision, scope in rows if scope in ctx.effective_scope_ids
        )
