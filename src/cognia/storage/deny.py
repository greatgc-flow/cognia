"""Owner-side revocation and the external-ledger visibility gate."""

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import NamedTuple, Protocol

from cognia.contracts.ports import AuthorityContext, RefV1
from cognia.storage.authority import _migration, canonical_writer
from cognia.storage.capture import _scope
from cognia.storage.commit import _append_only, _check_policy, _head, _latest_delta, _reader, _sqlite_errors


@dataclass(frozen=True)
class DenyEvent:
    event_id: str
    namespace: str
    scope_ids: tuple[str, ...]
    checkpoint: int
    target_ref: RefV1
    hold: bool = False


class DenyLedgerView(Protocol):
    """Independent, monotonic heads and immutable entries within a namespace.

    The caller must supply a ledger that reports every intersecting partition,
    including partitions at checkpoint zero. The visibility gate trusts that
    partition set to be complete. An empty mapping is treated as DENIED.

    Ledgers shared with a Publisher must expose its visibility_guard and
    hold it while advancing heads. Standalone ledgers may omit the guard.
    """

    def intersecting_checkpoints(
        self, namespace: str, scope_ids: tuple[str, ...],
    ) -> Mapping[tuple[str, ...], int] | None:
        """Return one complete snapshot of heads for partitions intersecting the scopes."""
        ...

    def current_checkpoint(self, namespace: str, scope_ids: tuple[str, ...]) -> int | None: ...

    def event_at(self, namespace: str, scope_ids: tuple[str, ...], checkpoint: int) -> DenyEvent | None: ...


@dataclass(frozen=True)
class DenyReceipt:
    event_id: str
    checkpoint: int
    policy_epoch: int


_SCHEMA = (
    """CREATE TABLE deny_event (
           namespace TEXT NOT NULL,
           event_id TEXT NOT NULL,
           scope_ids TEXT NOT NULL,
           checkpoint INTEGER NOT NULL CHECK (checkpoint > 0),
           target_kind TEXT NOT NULL,
           target_id TEXT NOT NULL,
           target_rev INTEGER NOT NULL CHECK (target_rev > 0),
           held INTEGER NOT NULL CHECK (held IN (0, 1)),
           policy_epoch INTEGER NOT NULL CHECK (policy_epoch > 0),
           target_matched INTEGER NOT NULL CHECK (target_matched IN (0, 1)),
           PRIMARY KEY (namespace, event_id),
           UNIQUE (namespace, scope_ids, checkpoint),
           FOREIGN KEY (namespace) REFERENCES namespace_policy (namespace)
       )""",
    """CREATE TRIGGER deny_event_insert_requires_new_checkpoint BEFORE INSERT ON deny_event
       WHEN EXISTS (
           SELECT 1 FROM deny_event
           WHERE namespace = NEW.namespace AND scope_ids = NEW.scope_ids AND checkpoint = NEW.checkpoint
       ) BEGIN
           SELECT RAISE(ABORT, 'deny history already exists');
       END""",
    """CREATE TABLE deny_suppression (
           namespace TEXT NOT NULL,
           kind TEXT NOT NULL,
           ref_id TEXT NOT NULL,
           event_id TEXT NOT NULL,
           PRIMARY KEY (namespace, kind, ref_id, event_id),
           FOREIGN KEY (namespace, event_id) REFERENCES deny_event (namespace, event_id)
       )""",
    """CREATE TABLE purge_intent (
           namespace TEXT NOT NULL,
           event_id TEXT NOT NULL,
           state TEXT NOT NULL DEFAULT 'pending' CHECK (state = 'pending'),
           PRIMARY KEY (namespace, event_id),
           FOREIGN KEY (namespace, event_id) REFERENCES deny_event (namespace, event_id)
       )""",
)

# Follow every known revision of the revoked identity, then follow exact
# lineage endpoints recursively from those direct dependents.
_SUPPRESS = """
WITH RECURSIVE affected(kind, ref_id, revision) AS (
    VALUES (?, ?, ?)
    UNION
    SELECT from_kind, from_id, from_rev
    FROM lineage_edge
    WHERE namespace = ? AND to_kind = ? AND to_id = ?
    UNION
    SELECT e.from_kind, e.from_id, e.from_rev
    FROM lineage_edge AS e JOIN affected AS a
      ON (e.to_kind, e.to_id, e.to_rev) = (a.kind, a.ref_id, a.revision)
    WHERE e.namespace = ?
)
INSERT INTO deny_suppression (namespace, kind, ref_id, event_id)
SELECT DISTINCT ?, kind, ref_id, ? FROM affected
"""

# Also follow dependencies added after the deny transaction. An affected
# identity stays suppressed across revisions until a revalidation protocol exists.
_HAS_SUPPRESSION = """
WITH RECURSIVE support(kind, ref_id, revision) AS (
    VALUES (?, ?, ?)
    UNION
    SELECT e.to_kind, e.to_id, e.to_rev
    FROM lineage_edge AS e JOIN support AS s
      ON (e.from_kind, e.from_id, e.from_rev) = (s.kind, s.ref_id, s.revision)
    WHERE e.namespace = ?
)
SELECT 1 FROM support AS s JOIN deny_suppression AS d
  ON (s.kind, s.ref_id) = (d.kind, d.ref_id)
WHERE d.namespace = ? LIMIT 1
"""

_REF_KINDS = frozenset({"source_version", "span", "chunk", "atom", "knowledge_rev", "wiki_section", "index_unit"})
_MAX_INTEGER = (1 << 63) - 1


class _Target(NamedTuple):
    kind: str
    ref_id: str
    revision: int


class _Event(NamedTuple):
    event_id: str
    checkpoint: int
    kind: str
    ref_id: str
    revision: int
    held: int


def deny_migration(version: int) -> tuple[int, str, tuple[str, ...]]:
    # Migration 4 SQL and its statement order are frozen, including the generated trigger text.
    return _migration(version, (
        *_SCHEMA,
        *_append_only("deny_event", ("namespace", "event_id")),
        *_append_only("deny_suppression", ("namespace", "kind", "ref_id", "event_id")),
        *_append_only("purge_intent", ("namespace", "event_id")),
    ))


def _integer(value: object, minimum: int) -> bool:
    return type(value) is int and minimum <= value <= _MAX_INTEGER


def _opaque_id(value: object) -> bool:
    return isinstance(value, str) and bool(value) and not any(char in value for char in "/\r\n\0")


def _target(ref: RefV1, namespace: str) -> _Target:
    if (
        not isinstance(ref, dict)
        or ref.keys() != {"namespace", "kind", "id", "revision"}
        or ref["namespace"] != namespace
    ):
        raise ValueError("INVALID_REQUEST")
    kind, ref_id, revision = ref["kind"], ref["id"], ref["revision"]
    if not isinstance(kind, str) or kind not in _REF_KINDS or not _opaque_id(ref_id) or not _integer(revision, 1):
        raise ValueError("INVALID_REQUEST")
    return _Target(kind, ref_id, revision)


def _event(entry: DenyEvent | None, namespace: str, scopes: tuple[str, ...]) -> _Event:
    if (
        not isinstance(entry, DenyEvent)
        or entry.namespace != namespace
        or entry.scope_ids != scopes
        or not _opaque_id(entry.event_id)
        or not _integer(entry.checkpoint, 1)
        or type(entry.hold) is not bool
    ):
        raise ValueError("INVALID_REQUEST")
    return _Event(entry.event_id, entry.checkpoint, *_target(entry.target_ref, namespace), int(entry.hold))


def _ledger_checkpoint(ledger: DenyLedgerView, namespace: str, scopes: tuple[str, ...]) -> int:
    try:
        checkpoint = ledger.current_checkpoint(namespace, scopes)
    except Exception:
        raise ValueError("DENIED") from None
    if not _integer(checkpoint, 0):
        raise ValueError("DENIED")
    return checkpoint


def _ledger_event(ledger: DenyLedgerView, namespace: str, scopes: tuple[str, ...], checkpoint: int) -> _Event:
    try:
        entry = _event(ledger.event_at(namespace, scopes, checkpoint), namespace, scopes)
    except Exception:
        raise ValueError("DENIED") from None
    if entry.checkpoint != checkpoint:
        raise ValueError("DENIED")
    return entry


def _intersecting_checkpoints(
    ledger: DenyLedgerView, namespace: str, scopes: tuple[str, ...],
) -> dict[tuple[str, ...], int]:
    try:
        heads = ledger.intersecting_checkpoints(namespace, scopes)
        if not isinstance(heads, Mapping) or not heads:
            raise ValueError("DENIED")
        snapshot = dict(heads)
    except Exception:
        raise ValueError("DENIED") from None
    for partition, checkpoint in snapshot.items():
        if (
            not isinstance(partition, tuple)
            or not all(_opaque_id(scope) for scope in partition)
            or partition != tuple(sorted(set(partition)))
            or not set(scopes).intersection(partition)
            or not _integer(checkpoint, 0)
            or _ledger_checkpoint(ledger, namespace, partition) != checkpoint
        ):
            raise ValueError("DENIED")
    return snapshot


def _applied_events(
    conn: sqlite3.Connection, namespace: str, scopes: tuple[str, ...],
) -> dict[tuple[str, ...], _Event]:
    rows = conn.execute(
        "SELECT e.scope_ids, e.event_id, e.checkpoint, e.target_kind, e.target_id, e.target_rev, e.held "
        "FROM deny_event AS e JOIN ("
        "  SELECT scope_ids, MAX(checkpoint) AS checkpoint FROM deny_event "
        "  WHERE namespace = ? GROUP BY scope_ids"
        ") AS latest USING (scope_ids, checkpoint) WHERE e.namespace = ?",
        (namespace, namespace),
    )
    applied = {}
    for encoded_scopes, *event in rows:
        partition = tuple(json.loads(encoded_scopes))
        if set(scopes).intersection(partition):
            applied[partition] = _Event(*event)
    return applied


def _bump_policy(conn: sqlite3.Connection, ctx: AuthorityContext) -> int:
    epoch = ctx.policy_epoch + 1
    conn.execute("UPDATE namespace_policy SET policy_epoch = ? WHERE namespace = ?", (epoch, ctx.namespace))
    return epoch


def _latest_event(conn: sqlite3.Connection, partition: tuple[str, str]) -> _Event | None:
    row = conn.execute(
        "SELECT event_id, checkpoint, target_kind, target_id, target_rev, held FROM deny_event "
        "WHERE namespace = ? AND scope_ids = ? ORDER BY checkpoint DESC LIMIT 1",
        partition,
    ).fetchone()
    return None if row is None else _Event(*row)


def _scoped_target(
    conn: sqlite3.Connection, ctx: AuthorityContext, partition: tuple[str, str], target: _Target, head: int,
) -> bool:
    if target.kind == "source_version":
        return conn.execute(
            "SELECT 1 FROM source_version WHERE namespace = ? AND scope_ids = ? AND source_id = ? AND revision = ?",
            (*partition, target.ref_id, target.revision),
        ).fetchone() is not None
    delta = _latest_delta(conn, ctx.namespace, target.kind, target.ref_id, head)
    return delta is not None and delta[:2] == (target.revision, "upsert") and delta[2] in ctx.effective_scope_ids


def apply_revocation(
    ctx: AuthorityContext, entry: DenyEvent, *, ledger: DenyLedgerView, connect: Callable[[], sqlite3.Connection],
) -> DenyReceipt:
    if ctx.role != "owner" or not ctx.actor_ref or not ctx.effective_scope_ids or not _integer(ctx.policy_epoch, 0):
        raise ValueError("DENIED")
    namespace = ctx.namespace
    scopes = tuple(sorted(set(ctx.effective_scope_ids)))
    partition = _scope(ctx)
    event = _event(entry, namespace, scopes)
    target = _Target(event.kind, event.ref_id, event.revision)

    # Snapshot immutable entries before taking the writer lock. Compare them
    # with the live local checkpoint inside the transaction.
    attested = predecessor = None
    try:
        if _ledger_checkpoint(ledger, namespace, scopes) >= event.checkpoint:
            attested = _ledger_event(ledger, namespace, scopes, event.checkpoint)
            if event.checkpoint > 1:
                predecessor = _ledger_event(ledger, namespace, scopes, event.checkpoint - 1)
    except ValueError:
        pass

    visibility_guard = getattr(ledger, "visibility_guard", nullcontext)
    with (
        visibility_guard(),
        _sqlite_errors(),
        canonical_writer(role=ctx.role, connect=connect) as conn,
    ):
        conn.execute("BEGIN IMMEDIATE")
        prior = conn.execute(
            "SELECT scope_ids, checkpoint, target_kind, target_id, target_rev, held, policy_epoch FROM deny_event "
            "WHERE namespace = ? AND event_id = ?", (namespace, event.event_id),
        ).fetchone()
        if prior is not None and prior[:-1] != (partition[1], *event[1:]):
            raise ValueError("CONFLICT")
        if attested != event:
            raise ValueError("DENIED")
        if prior is not None:
            conn.execute("COMMIT")
            return DenyReceipt(event.event_id, event.checkpoint, prior[-1])

        _check_policy(conn, ctx)
        if ctx.policy_epoch >= _MAX_INTEGER:
            raise ValueError("DENIED")
        latest = _latest_event(conn, partition)
        if event.checkpoint != (0 if latest is None else latest.checkpoint) + 1:
            raise ValueError("CONFLICT")
        if latest != predecessor:
            raise ValueError("DENIED")

        # A zero match records an applied event without a current target. Its
        # identity remains suppressed even if that identity is ingested later.
        target_matched = _scoped_target(conn, ctx, partition, target, _head(conn, namespace))
        epoch = _bump_policy(conn, ctx)
        conn.execute(
            "INSERT INTO deny_event (namespace, scope_ids, event_id, checkpoint, target_kind, target_id, "
            "target_rev, held, policy_epoch, target_matched) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*partition, *event, epoch, int(target_matched)),
        )
        conn.execute(
            _SUPPRESS, (*target, namespace, target.kind, target.ref_id, namespace, namespace, event.event_id),
        )
        conn.execute("INSERT INTO purge_intent (namespace, event_id) VALUES (?, ?)", (namespace, event.event_id))
        conn.execute("COMMIT")
        return DenyReceipt(event.event_id, event.checkpoint, epoch)


def filter_visible(
    ctx: AuthorityContext, refs: Iterable[RefV1], *, ledger: DenyLedgerView | None,
    connect: Callable[[], sqlite3.Connection],
) -> tuple[RefV1, ...]:
    """Return visible refs, raising TIMEOUT or CONFLICT for SQLite lock or constraint errors."""
    if ledger is None or not ctx.actor_ref or not ctx.effective_scope_ids or not _integer(ctx.policy_epoch, 0):
        return ()
    namespace = ctx.namespace
    scopes = tuple(sorted(set(ctx.effective_scope_ids)))
    partition = _scope(ctx)
    try:
        checkpoints = _intersecting_checkpoints(ledger, namespace, scopes)
        with _reader(connect) as conn:
            _check_policy(conn, ctx)
            applied = _applied_events(conn, namespace, scopes)
            if {key: head for key, head in checkpoints.items() if head} != {
                key: event.checkpoint for key, event in applied.items()
            }:
                return ()
            if any(
                _ledger_event(ledger, namespace, key, event.checkpoint) != event for key, event in applied.items()
            ):
                return ()
            head = _head(conn, namespace)
            visible: list[RefV1] = []
            for ref in refs:
                try:
                    target = _target(ref, namespace)
                except ValueError:
                    continue
                if not _scoped_target(conn, ctx, partition, target, head):
                    continue
                if conn.execute(_HAS_SUPPRESSION, (*target, namespace, namespace)).fetchone() is None:
                    visible.append({
                        "namespace": namespace, "kind": target.kind, "id": target.ref_id, "revision": target.revision,
                    })
        if _intersecting_checkpoints(ledger, namespace, scopes) == checkpoints:
            return tuple(visible)
    except ValueError as exc:
        if str(exc) != "DENIED":
            raise
    return ()
