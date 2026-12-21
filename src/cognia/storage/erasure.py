"""Plan and execute erasure on caller-supplied disposable fixtures."""

import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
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


@dataclass(frozen=True)
class ErasureExecutionResult:
    plan: ErasureResult
    deleted_objects: frozenset[str]
    preserved_objects: frozenset[str]
    missing_objects: frozenset[str]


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


def _is_link(entry: os.stat_result) -> bool:
    return stat.S_ISLNK(entry.st_mode) or bool(
        getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _validate_directory(directory: Path) -> os.stat_result:
    try:
        entry = directory.lstat()
        if _is_link(entry) or not stat.S_ISDIR(entry.st_mode):
            raise ValueError("INVALID_PATH")
        absolute = os.path.abspath(directory)
        resolved = os.path.realpath(directory, strict=True)
    except (OSError, ValueError) as exc:
        raise ValueError("INVALID_PATH") from exc
    if os.path.normcase(resolved) != os.path.normcase(absolute):
        raise ValueError("INVALID_PATH")
    return entry


def _validate_filename(name: str) -> None:
    if (
        not isinstance(name, str)
        or not name
        or name in {".", ".."}
        or name.endswith((".", " "))
        or any(char in '/\\:<>"|?*' or ord(char) < 32 or 127 <= ord(char) <= 159 for char in name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise ValueError("INVALID_PATH")


def _entry_stat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def execute_erasure(
    ctx: AuthorityContext,
    *,
    event: DenyEvent,
    permit: PurgePermit | None,
    inventory: GovernedInventory,
    object_dir: Path,
    backup_dir: Path | None = None,
    receipts: Sequence[BackupRetirementReceipt] = (),
) -> ErasureExecutionResult:
    """Execute an erasure plan against disposable fixture directories.

    Per the NE2 execution contract (w8-NE2.block.txt, line 20), PURGE_PENDING
    deletes erasable primary objects while backups remain in pending_backups
    until retirement. Backup copies are left untouched.
    """
    object_entry = _validate_directory(object_dir)
    if backup_dir is not None:
        backup_entry = _validate_directory(backup_dir)
        if os.path.samestat(object_entry, backup_entry):
            raise ValueError("INVALID_PATH")
    elif inventory.managed_backups or receipts:
        raise ValueError("INVALID_PATH")

    candidates = inventory.target_objects | inventory.descendant_objects
    for name in candidates:
        _validate_filename(name)
    if len({name.casefold() for name in candidates}) != len(candidates):
        raise ValueError("INVALID_PATH")
    for receipt in receipts:
        _validate_filename(receipt.backup_id)
    retired_managed = inventory.retired_backups & inventory.managed_backups
    for name in retired_managed:
        _validate_filename(name)

    # Match directory entry names exactly, including on case-insensitive filesystems.
    present_names = candidates.intersection(path.name for path in object_dir.iterdir())
    existing: set[str] = set()
    for name in present_names:
        entry = _entry_stat(object_dir / name)
        if entry is not None:
            if _is_link(entry) or not stat.S_ISREG(entry.st_mode):
                raise ValueError("INVALID_PATH")
            existing.add(name)

    effective_receipts = receipts
    if backup_dir is not None:
        effective_receipts = tuple(
            receipt for receipt in receipts if _entry_stat(backup_dir / receipt.backup_id) is None
        )
        restored_backups = frozenset(
            name for name in retired_managed if _entry_stat(backup_dir / name) is not None
        )
        inventory = replace(inventory, retired_backups=inventory.retired_backups - restored_backups)
    plan = evaluate_erasure(ctx, event=event, permit=permit, inventory=inventory, receipts=effective_receipts)
    if plan.status in ("HELD", "DENIED"):
        return ErasureExecutionResult(plan, frozenset(), frozenset(existing), frozenset())

    deleted: set[str] = set()
    for name in sorted(plan.erasable_objects & existing):
        (object_dir / name).unlink()
        deleted.add(name)
    return ErasureExecutionResult(
        plan=plan,
        deleted_objects=frozenset(deleted),
        preserved_objects=plan.retained_shared_objects.intersection(existing),
        missing_objects=plan.erasable_objects.difference(existing),
    )
