"""Evaluate erasure eligibility on caller-supplied disposable inventories."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from cognia.contracts.ports import AuthorityContext
from cognia.storage.deny import DenyEvent


@dataclass(frozen=True)
class PurgePermit:
    permit_id: str
    namespace: str
    event_id: str
    actor_ref: str
    policy_epoch: int
    approved_by: str


@dataclass(frozen=True)
class GovernedInventory:
    target_objects: frozenset[str]
    descendant_objects: frozenset[str]
    retained_references: Mapping[str, frozenset[str]]
    managed_backups: frozenset[str]
    retired_backups: frozenset[str]


@dataclass(frozen=True)
class BackupRetirementReceipt:
    backup_id: str
    event_id: str
    retired_at: str
    digest: str


@dataclass(frozen=True)
class ErasureResult:
    event_id: str
    status: Literal["HELD", "DENIED", "PURGE_PENDING", "PURGED"]
    erasable_objects: frozenset[str]
    retained_shared_objects: frozenset[str]
    pending_backups: frozenset[str]
    retirement_receipts: tuple[BackupRetirementReceipt, ...]


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def evaluate_erasure(
    ctx: AuthorityContext,
    *,
    event: DenyEvent,
    permit: PurgePermit | None,
    inventory: GovernedInventory,
    receipts: Sequence[BackupRetirementReceipt] = (),
) -> ErasureResult:
    """Report erasable objects and backup retirement status without modifying the inventory.

    A result with status="PURGED" means the plan is permitted. Physical deletion is separate.
    """
    if event.hold is True:
        return ErasureResult(event.event_id, "HELD", frozenset(), frozenset(), frozenset(), ())
    if (
        permit is None
        or ctx.role != "owner"
        or not _nonblank(permit.permit_id)
        or not _nonblank(permit.namespace)
        or not _nonblank(permit.event_id)
        or permit.namespace != event.namespace
        or permit.namespace != ctx.namespace
        or permit.event_id != event.event_id
        or type(permit.policy_epoch) is not int
        or permit.policy_epoch != ctx.policy_epoch
        or not _nonblank(permit.actor_ref)
        or permit.actor_ref != ctx.actor_ref
        or not _nonblank(permit.approved_by)
        or permit.approved_by == ctx.actor_ref
    ):
        return ErasureResult(event.event_id, "DENIED", frozenset(), frozenset(), frozenset(), ())

    candidates = inventory.target_objects | inventory.descendant_objects
    retained_union = frozenset().union(*inventory.retained_references.values())
    verified_receipts = tuple(
        receipt
        for receipt in receipts
        if receipt.event_id == event.event_id
        and _nonblank(receipt.backup_id)
        and _nonblank(receipt.retired_at)
        and isinstance(receipt.digest, str)
        and re.fullmatch(r"[0-9a-fA-F]{64}", receipt.digest) is not None
    )
    retired = inventory.retired_backups.union(receipt.backup_id for receipt in verified_receipts)
    pending_backups = inventory.managed_backups - retired
    return ErasureResult(
        event_id=event.event_id,
        status="PURGE_PENDING" if pending_backups else "PURGED",
        erasable_objects=candidates - retained_union,
        retained_shared_objects=candidates & retained_union,
        pending_backups=pending_backups,
        retirement_receipts=verified_receipts,
    )
