from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from sqlite3 import Connection

from cognia.contracts.ports import AuthorityContext
from cognia.storage.capture import _scope
from cognia.storage.deny import (
    DenyEvent,
    DenyLedgerView,
    DenyReceipt,
    _event,
    _ledger_checkpoint,
    _target,
    apply_revocation,
    filter_visible,
)
from cognia.storage.rebuild import CatchUpResult, catch_up
from cognia.storage.dependencies import DirtyPlan
from cognia.storage.reference import StageBuilder, StageOutput, build_reference


@dataclass(frozen=True)
class RestoreRebuildResult:
    activated: bool
    policy_epoch: int
    receipts: tuple[DenyReceipt, ...]
    visible_inventory: tuple[dict[str, object], ...]
    catch_up: CatchUpResult


def request_restore_rebuild(
    ctx: AuthorityContext,
    *,
    verification: Mapping[str, object],
    ledger: DenyLedgerView,
    connect: Callable[[], Connection],
    after_revision: int,
    target_revision: int,
    deltas: Mapping[int, Sequence[dict[str, object]]],
    prior_outputs: Iterable[StageOutput],
    inventory: Iterable[dict[str, object]],
    build_stage: StageBuilder,
) -> RestoreRebuildResult:
    """Replay revocations and rebuild only verified, currently visible refs."""
    if (
        not isinstance(verification, Mapping)
        or verification.get("verified") is not True
        or verification.get("quarantined") is not False
        or verification.get("activated") is not False
    ):
        raise ValueError("DENIED")

    receipts = replay_deny_ledger(ctx, ledger=ledger, connect=connect)
    fresh_ctx = replace(ctx, policy_epoch=receipts[-1].policy_epoch if receipts else ctx.policy_epoch)
    requested_inventory = tuple(inventory)
    visible_inventory = filter_visible(fresh_ctx, requested_inventory, ledger=ledger, connect=connect)
    if requested_inventory and not visible_inventory:
        raise ValueError("DENIED")
    visible_keys = {(ref["namespace"], ref["kind"], ref["id"], ref["revision"]) for ref in visible_inventory}
    visible_deltas: dict[int, tuple[dict[str, object], ...]] = {}
    for revision, refs in deltas.items():
        selected = []
        for ref in refs:
            try:
                _target(ref, fresh_ctx.namespace)
                key = (ref["namespace"], ref["kind"], ref["id"], ref["revision"])
            except (KeyError, TypeError, ValueError):
                raise ValueError("DENIED") from None
            if key in visible_keys:
                selected.append(ref)
        visible_deltas[revision] = tuple(selected)
    if receipts:
        # Replay changed visibility: discard prior outputs and rebuild every visible ref.
        if target_revision < after_revision:
            raise ValueError("target revision precedes the checkpoint")
        result = CatchUpResult(
            target_revision,
            build_reference(DirtyPlan((), None), inventory=visible_inventory, build_stage=build_stage),
        )
    else:
        result = catch_up(
            after_revision=after_revision,
            target_revision=target_revision,
            deltas=visible_deltas,
            prior_outputs=prior_outputs,
            inventory=visible_inventory,
            build_stage=build_stage,
        )
    return RestoreRebuildResult(False, fresh_ctx.policy_epoch, receipts, visible_inventory, result)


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
