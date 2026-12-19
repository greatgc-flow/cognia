from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from sqlite3 import Connection

from cognia.contracts.ports import AuthorityContext
from cognia.storage.capture import _scope
from cognia.storage.deny import (
    DenyEvent,
    DenyLedgerView,
    DenyReceipt,
    _event,
    _ledger_checkpoint,
    apply_revocation,
)


def replay_deny_ledger(
    ctx: AuthorityContext, *, ledger: DenyLedgerView, connect: Callable[[], Connection],
) -> tuple[DenyReceipt, ...]:
    """Apply ledger events missing from a restored copy, for the caller's own partition only."""
    namespace = ctx.namespace
    scopes = tuple(sorted(set(ctx.effective_scope_ids)))
    partition = _scope(ctx)
    head = _ledger_checkpoint(ledger, namespace, scopes)
    with closing(connect()) as conn:
        applied = conn.execute(
            "SELECT COALESCE(MAX(checkpoint), 0) FROM deny_event WHERE namespace = ? AND scope_ids = ?",
            partition,
        ).fetchone()[0]
    if applied > head:
        raise ValueError("CONFLICT")

    # Validate every missing entry before the first write.
    entries: list[DenyEvent] = []
    for checkpoint in range(applied + 1, head + 1):
        try:
            entry = ledger.event_at(namespace, scopes, checkpoint)
            if _event(entry, namespace, scopes).checkpoint != checkpoint:
                raise ValueError("DENIED")
        except Exception:
            raise ValueError("DENIED") from None
        entries.append(entry)

    receipts: list[DenyReceipt] = []
    step = ctx
    for entry in entries:
        receipt = apply_revocation(step, entry, ledger=ledger, connect=connect)
        receipts.append(receipt)
        step = replace(step, policy_epoch=receipt.policy_epoch)
    return tuple(receipts)


def copy_sqlite_snapshot(source: Connection, destination: Connection) -> None:
    """Copy the source into a distinct, fresh destination.

    The caller opens and closes both connections.
    """
    source.backup(destination)
