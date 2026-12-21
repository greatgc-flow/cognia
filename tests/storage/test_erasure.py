"""O6 erasure planning and execution oracles using offline disposable fixtures."""

import os
import stat
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import AuthorityContext
from cognia.storage.deny import DenyEvent
from cognia.storage.erasure import (
    BackupRetirementReceipt,
    ErasureResult,
    GovernedInventory,
    PurgePermit,
    evaluate_erasure,
    execute_erasure,
)

NAMESPACE = "ns-erasure"
EVENT_ID = "evt-1"
EPOCH = 7
DIGEST = "a" * 64


def _ctx(role: str = "owner", policy_epoch: int = EPOCH) -> AuthorityContext:
    return AuthorityContext(
        actor_ref="actor-owner",
        namespace=NAMESPACE,
        effective_scope_ids=("scope-a",),
        snapshot=None,
        role=role,
        policy_epoch=policy_epoch,
    )


def _event(hold: bool = False) -> DenyEvent:
    return DenyEvent(
        event_id=EVENT_ID,
        namespace=NAMESPACE,
        scope_ids=("scope-a",),
        checkpoint=1,
        target_ref={"namespace": NAMESPACE, "kind": "source_version", "id": "src-1", "revision": 1},
        hold=hold,
    )


def _permit(**overrides) -> PurgePermit:
    fields = {
        "permit_id": "permit-1",
        "namespace": NAMESPACE,
        "event_id": EVENT_ID,
        "actor_ref": "actor-owner",
        "policy_epoch": EPOCH,
        "approved_by": "actor-approver",
    }
    fields.update(overrides)
    return PurgePermit(**fields)


def _inventory(
    *,
    target: frozenset[str] = frozenset({"obj-t1", "obj-t2"}),
    descendants: frozenset[str] = frozenset({"obj-d1"}),
    retained: dict[str, frozenset[str]] | None = None,
    managed: frozenset[str] = frozenset(),
    retired: frozenset[str] = frozenset(),
) -> GovernedInventory:
    return GovernedInventory(
        target_objects=target,
        descendant_objects=descendants,
        retained_references=retained or {},
        managed_backups=managed,
        retired_backups=retired,
    )


def _receipt(backup_id: str = "bk-1", event_id: str = EVENT_ID, **overrides) -> BackupRetirementReceipt:
    fields = {"backup_id": backup_id, "event_id": event_id, "retired_at": "2026-12-20T00:00:00Z", "digest": DIGEST}
    fields.update(overrides)
    return BackupRetirementReceipt(**fields)


def test_purge_hold() -> None:
    result = evaluate_erasure(_ctx(), event=_event(hold=True), permit=_permit(), inventory=_inventory())

    assert isinstance(result, ErasureResult)
    assert result.status == "HELD"
    assert len(result.erasable_objects) == 0


@pytest.mark.parametrize(
    ("ctx", "permit"),
    [
        pytest.param(_ctx(), None, id="missing-permit"),
        pytest.param(_ctx(), _permit(event_id="evt-other"), id="event-mismatch"),
        pytest.param(_ctx(), _permit(policy_epoch=EPOCH - 1), id="stale-policy-epoch"),
        pytest.param(_ctx(role="editor"), _permit(), id="non-owner"),
        pytest.param(_ctx(), _permit(actor_ref="actor-other"), id="requester-mismatch"),
        pytest.param(_ctx(), _permit(approved_by=""), id="empty-approver"),
        pytest.param(_ctx(), _permit(approved_by="actor-owner"), id="self-approved"),
        pytest.param(replace(_ctx(), namespace="ns-other"), _permit(), id="context-namespace-mismatch"),
    ],
)
def test_mfx37_permit_denies_without_effects(ctx: AuthorityContext, permit: PurgePermit | None) -> None:
    inventory = _inventory(
        retained={"ref-keep": frozenset({"obj-d1"})}, managed=frozenset({"bk-1", "bk-2"}),
    )
    result = evaluate_erasure(ctx, event=_event(), permit=permit, inventory=inventory, receipts=(_receipt(),))

    assert result == ErasureResult(EVENT_ID, "DENIED", frozenset(), frozenset(), frozenset(), ())


def test_mfx24_shared() -> None:
    shared = "obj-d1"
    inventory = _inventory(retained={"ref-keep": frozenset({shared})})

    result = evaluate_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory)

    assert shared in result.retained_shared_objects
    assert shared not in result.erasable_objects
    assert result.erasable_objects == frozenset({"obj-t1", "obj-t2"})


def test_mfx37_backup() -> None:
    inventory = _inventory(managed=frozenset({"bk-1"}))

    pending = evaluate_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory)
    assert pending.status == "PURGE_PENDING"
    assert len(pending.pending_backups) == 1

    purged = evaluate_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory, receipts=(_receipt("bk-1"),),
    )
    assert purged.status == "PURGED"
    assert len(purged.pending_backups) == 0
    assert purged.retirement_receipts == (_receipt("bk-1"),)


def test_invalid_receipt_does_not_retire_backup() -> None:
    inventory = _inventory(managed=frozenset({"bk-1"}))
    bad_receipts = (
        _receipt("bk-1", digest="not-hex"),
        _receipt("bk-1", event_id="evt-other"),
        _receipt("bk-1", retired_at=""),
    )
    for receipt in bad_receipts:
        result = evaluate_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory, receipts=(receipt,))
        assert result.status == "PURGE_PENDING", receipt
        assert result.pending_backups == frozenset({"bk-1"}), receipt


def test_already_retired_backup_is_not_pending() -> None:
    inventory = _inventory(managed=frozenset({"bk-1"}), retired=frozenset({"bk-1"}))

    result = evaluate_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory)

    assert result.status == "PURGED"
    assert len(result.pending_backups) == 0


@pytest.fixture
def object_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "objects"
    directory.mkdir()
    for name in ("obj-t1", "obj-t2", "obj-d1", "unrelated"):
        (directory / name).write_bytes(name.encode())
    return directory


def _object_contents(directory: Path) -> dict[str, bytes]:
    return {entry.name: entry.read_bytes() for entry in directory.iterdir()}


@pytest.mark.parametrize(
    ("ctx", "permit"),
    [
        pytest.param(_ctx(), None, id="missing-permit"),
        pytest.param(_ctx(), _permit(event_id="evt-other"), id="event-mismatch"),
        pytest.param(_ctx(), _permit(policy_epoch=EPOCH - 1), id="stale-policy-epoch"),
        pytest.param(_ctx(role="editor"), _permit(), id="non-owner"),
        pytest.param(_ctx(), _permit(approved_by="actor-owner"), id="self-approved"),
    ],
)
def test_mfx37_permit_exec_denies_deletion(
    ctx: AuthorityContext, permit: PurgePermit | None, object_dir: Path,
) -> None:
    before = _object_contents(object_dir)

    result = execute_erasure(ctx, event=_event(), permit=permit, inventory=_inventory(), object_dir=object_dir)

    assert result.plan.status == "DENIED"
    assert result.deleted_objects == result.missing_objects == frozenset()
    assert result.preserved_objects == frozenset({"obj-t1", "obj-t2", "obj-d1"})
    assert _object_contents(object_dir) == before


def test_purge_hold_exec_preserves_disk(object_dir: Path) -> None:
    before = _object_contents(object_dir)

    result = execute_erasure(
        _ctx(), event=_event(hold=True), permit=_permit(), inventory=_inventory(), object_dir=object_dir,
    )

    assert result.plan.status == "HELD"
    assert result.deleted_objects == result.missing_objects == frozenset()
    assert result.preserved_objects == frozenset({"obj-t1", "obj-t2", "obj-d1"})
    assert _object_contents(object_dir) == before


def test_mfx24_shared_exec_preserves_retained(object_dir: Path) -> None:
    inventory = _inventory(retained={"ref-keep": frozenset({"obj-d1"})})

    result = execute_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory, object_dir=object_dir)

    assert result.plan.status == "PURGED"
    assert result.deleted_objects == frozenset({"obj-t1", "obj-t2"})
    assert result.preserved_objects == frozenset({"obj-d1"})
    assert result.missing_objects == frozenset()
    assert _object_contents(object_dir) == {"obj-d1": b"obj-d1", "unrelated": b"unrelated"}


def test_mfx37_backup_exec_pending_and_retired(tmp_path: Path, object_dir: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "bk-1"
    backup.write_bytes(b"backup copy")
    inventory = _inventory(managed=frozenset({"bk-1"}))
    receipt = _receipt()
    candidates = inventory.target_objects | inventory.descendant_objects

    pending = execute_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory,
        object_dir=object_dir, backup_dir=backup_dir, receipts=(receipt,),
    )

    assert pending.plan.status == "PURGE_PENDING"
    assert pending.plan.pending_backups == frozenset({"bk-1"})
    assert pending.plan.retirement_receipts == ()
    assert pending.deleted_objects == candidates
    assert backup.read_bytes() == b"backup copy"
    assert _object_contents(object_dir) == {"unrelated": b"unrelated"}

    backup.unlink()
    purged = execute_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory,
        object_dir=object_dir, backup_dir=backup_dir, receipts=(receipt,),
    )

    assert purged.plan.status == "PURGED"
    assert purged.plan.pending_backups == frozenset()
    assert purged.plan.retirement_receipts == (receipt,)
    assert purged.deleted_objects == frozenset()
    assert purged.missing_objects == candidates
    assert _object_contents(object_dir) == {"unrelated": b"unrelated"}


def test_mfx37_exec_keeps_existing_retired_backup_pending(tmp_path: Path, object_dir: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "bk-1"
    backup.write_bytes(b"restored backup")
    inventory = _inventory(managed=frozenset({"bk-1"}), retired=frozenset({"bk-1"}))

    pending = execute_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory,
        object_dir=object_dir, backup_dir=backup_dir,
    )

    assert pending.plan.status == "PURGE_PENDING"
    assert pending.plan.pending_backups == frozenset({"bk-1"})
    assert backup.read_bytes() == b"restored backup"

    backup.unlink()
    purged = execute_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory,
        object_dir=object_dir, backup_dir=backup_dir,
    )

    assert purged.plan.status == "PURGED"
    assert purged.plan.pending_backups == frozenset()


def test_mfx37_exec_rejects_same_object_and_backup_directory(object_dir: Path) -> None:
    before = _object_contents(object_dir)
    inventory = _inventory(managed=frozenset({"obj-t1"}))

    with pytest.raises(ValueError, match=r"^INVALID_PATH$"):
        execute_erasure(
            _ctx(), event=_event(), permit=_permit(), inventory=inventory,
            object_dir=object_dir, backup_dir=object_dir,
        )

    assert _object_contents(object_dir) == before


@pytest.mark.parametrize("redirected_directory", ["objects", "backups"])
def test_erasure_rejects_redirected_ancestor_before_deletion(
    tmp_path: Path, object_dir: Path, monkeypatch: pytest.MonkeyPatch, redirected_directory: str,
) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / "bk-1").write_bytes(b"backup copy")
    before_objects = _object_contents(object_dir)
    before_backups = _object_contents(backup_dir)
    redirected = tmp_path / redirected_directory
    realpath = os.path.realpath

    def resolve_redirected(path, *args, **kwargs):
        if Path(path) == redirected:
            return str(tmp_path / "other-parent" / redirected_directory)
        return realpath(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", resolve_redirected)
    with pytest.raises(ValueError, match=r"^INVALID_PATH$"):
        execute_erasure(
            _ctx(), event=_event(), permit=_permit(), inventory=_inventory(managed=frozenset({"bk-1"})),
            object_dir=object_dir, backup_dir=backup_dir,
        )

    assert _object_contents(object_dir) == before_objects
    assert _object_contents(backup_dir) == before_backups


def test_mfx37_pending_exec_deletes_primary_objects_and_preserves_backup(
    tmp_path: Path, object_dir: Path,
) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "bk-1"
    backup.write_bytes(b"backup copy")
    inventory = _inventory(managed=frozenset({"bk-1"}))

    result = execute_erasure(
        _ctx(), event=_event(), permit=_permit(), inventory=inventory,
        object_dir=object_dir, backup_dir=backup_dir,
    )

    assert result.plan.status == "PURGE_PENDING"
    assert result.plan.pending_backups == frozenset({"bk-1"})
    assert result.deleted_objects == frozenset({"obj-d1", "obj-t1", "obj-t2"})
    assert _object_contents(object_dir) == {"unrelated": b"unrelated"}
    assert backup.read_bytes() == b"backup copy"


@pytest.mark.parametrize(
    ("managed", "receipts"),
    [
        pytest.param(frozenset({"bk-1"}), (_receipt(),), id="managed-with-receipt"),
        pytest.param(frozenset({"bk-1"}), (), id="managed-only"),
        pytest.param(frozenset(), (_receipt(),), id="receipt-only"),
    ],
)
def test_mfx37_exec_requires_backup_directory_before_deletion(
    managed: frozenset[str], receipts: tuple[BackupRetirementReceipt, ...], object_dir: Path,
) -> None:
    before = _object_contents(object_dir)

    with pytest.raises(ValueError, match=r"^INVALID_PATH$"):
        execute_erasure(
            _ctx(), event=_event(), permit=_permit(), inventory=_inventory(managed=managed),
            object_dir=object_dir, backup_dir=None, receipts=receipts,
        )

    assert _object_contents(object_dir) == before


def test_erasure_unlinks_in_sorted_order_until_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = [f"obj-{index}" for index in range(10)]
    for name in names:
        (tmp_path / name).write_bytes(name.encode())
    attempts: list[str] = []
    real_unlink = Path.unlink

    def fail_last_unlink(path: Path) -> None:
        attempts.append(path.name)
        if path.name == names[-1]:
            raise PermissionError("simulated unlink failure")
        real_unlink(path)

    monkeypatch.setattr(Path, "unlink", fail_last_unlink)
    with pytest.raises(PermissionError, match="simulated unlink failure"):
        execute_erasure(
            _ctx(), event=_event(), permit=_permit(), object_dir=tmp_path,
            inventory=_inventory(target=frozenset(names), descendants=frozenset()),
        )

    assert attempts == names
    assert _object_contents(tmp_path) == {names[-1]: names[-1].encode()}


@pytest.mark.parametrize("invalid", ["traversal", "directory", "symlink", "reparse-point", "fifo"])
def test_erasure_rejects_escape_before_deletion(
    invalid: str, object_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside = object_dir.parent / "escape"
    outside.write_bytes(b"outside object store")
    target = "../escape" if invalid == "traversal" else "invalid-entry"
    inventory = _inventory(target=frozenset({"obj-t1", "obj-t2", target}))
    entry = object_dir / "invalid-entry"
    if invalid == "directory":
        entry.mkdir()
    elif invalid in {"symlink", "reparse-point", "fifo"}:
        entry.write_bytes(b"invalid entry")
        real_lstat = os.lstat
        entry_stat = real_lstat(entry)
        invalid_stat = Mock(
            spec=entry_stat,
            st_mode={"symlink": stat.S_IFLNK, "fifo": stat.S_IFIFO}.get(invalid, entry_stat.st_mode),
            st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT if invalid == "reparse-point" else 0,
        )

        def fake_lstat(path, *args, **kwargs):
            if Path(path) == entry:
                return invalid_stat
            return real_lstat(path, *args, **kwargs)

        monkeypatch.setattr(os, "lstat", fake_lstat)
        monkeypatch.setattr(Path, "lstat", fake_lstat)

    before = {path.name: path.read_bytes() for path in object_dir.iterdir() if path != entry}
    before_names = {path.name for path in object_dir.iterdir()}

    with pytest.raises(ValueError, match=r"^INVALID_PATH$"):
        execute_erasure(_ctx(), event=_event(), permit=_permit(), inventory=inventory, object_dir=object_dir)

    assert {path.name for path in object_dir.iterdir()} == before_names
    assert {name: (object_dir / name).read_bytes() for name in before} == before
    assert outside.read_bytes() == b"outside object store"
