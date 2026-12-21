import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.storage import recovery
from cognia.storage.recovery import (
    recover_startup,
    repair_missing_objects,
    scan_startup_consistency,
)


def _snapshot(path: Path) -> tuple[int, int, str]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def recovery_dirs(tmp_path: Path) -> tuple[Path, Path]:
    object_dir = tmp_path / "objects"
    backup_dir = tmp_path / "backup"
    object_dir.mkdir()
    backup_dir.mkdir()
    return object_dir, backup_dir


def test_mfx14_reboot(tmp_path: Path) -> None:
    committed_receipts = {"event-1": "receipt-1"}
    pending_outbox = ["event-1", "event-1", "event-2"]

    reports = [
        scan_startup_consistency(
            tmp_path,
            {},
            committed_receipts=committed_receipts,
            pending_outbox=pending_outbox,
            active_generation="gen-1",
            staged_generations={},
        )
        for _ in range(2)
    ]

    first, second = reports
    assert len(first.reconciled_receipts) == len(second.reconciled_receipts) == 1
    assert first.reconciled_receipts == second.reconciled_receipts
    assert tuple(first.remaining_outbox) == tuple(second.remaining_outbox) == ("event-2",)
    assert committed_receipts == {"event-1": "receipt-1"}
    assert pending_outbox == ["event-1", "event-1", "event-2"]


def test_mfx38_orphan(tmp_path: Path) -> None:
    report = scan_startup_consistency(
        tmp_path,
        {},
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={"gen-2": False, "gen-3": True},
    )

    assert report.active_generation == "gen-1"
    assert report.pointer_swaps == 0
    assert report.orphan_generations == ("gen-2",)


@pytest.mark.parametrize("corrupt", [False, True], ids=["missing", "corrupt"])
def test_mfx26_loss(tmp_path: Path, corrupt: bool) -> None:
    (tmp_path / "obj-a").write_bytes(b"intact")
    if corrupt:
        (tmp_path / "obj-b").write_bytes(b"corrupt")
    expected_inventory = {
        "obj-a": sha256(b"intact").hexdigest(),
        "obj-b": sha256(b"original").hexdigest(),
    }

    report = scan_startup_consistency(
        tmp_path,
        expected_inventory,
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )

    assert report.serve_allowed is False
    assert tuple(report.missing_objects) == (() if corrupt else ("obj-b",))
    assert tuple(report.corrupt_objects) == (("obj-b",) if corrupt else ())


def test_repair_rejects_casefold_collisions_before_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    object_dir = tmp_path / "objects"
    backup_dir = tmp_path / "backup"
    object_dir.mkdir()
    backup_dir.mkdir()
    (backup_dir / "obj-A").write_bytes(b"backup")
    digest = sha256(b"backup").hexdigest()
    open_temporary = Mock(wraps=recovery.NamedTemporaryFile)

    monkeypatch.setattr(recovery, "NamedTemporaryFile", open_temporary)
    with pytest.raises(ValueError, match="object ID must be a portable filename"):
        repair_missing_objects(
            object_dir, {"obj-A": digest, "obj-a": digest}, backup_dir=backup_dir
        )

    open_temporary.assert_not_called()
    assert list(object_dir.iterdir()) == []


def test_scan_reports_unreadable_object_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "obj-a").write_bytes(b"intact")
    digest = sha256(b"intact").hexdigest()
    file_digest = recovery.file_digest

    def fail_first_read(source, algorithm):
        if Path(source.name).name == "obj-a":
            raise OSError("simulated inventory read failure")
        return file_digest(source, algorithm)

    monkeypatch.setattr(recovery, "file_digest", fail_first_read)
    report = scan_startup_consistency(
        tmp_path,
        {"obj-a": digest, "obj-b": digest},
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )

    assert report.corrupt_objects == ("obj-a",)
    assert report.missing_objects == ("obj-b",)
    assert report.serve_allowed is False


def test_scan_reports_unresolvable_object_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked_path = tmp_path.resolve() / "obj-a"
    blocked_path.write_bytes(b"intact")
    digest = sha256(b"intact").hexdigest()
    resolve = Path.resolve

    def resolve_with_permission_error(path: Path, *, strict: bool = False) -> Path:
        if path == blocked_path:
            raise PermissionError("simulated object path resolution failure")
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_with_permission_error)
    report = scan_startup_consistency(
        tmp_path,
        {"obj-a": digest, "obj-b": digest},
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )

    assert report.corrupt_objects == ("obj-a",)
    assert report.missing_objects == ("obj-b",)
    assert report.serve_allowed is False


def test_recovery_scope(
    recovery_dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    object_dir, backup_dir = recovery_dirs
    payloads = {"obj-a": b"first", "obj-b": b"second", "obj-c": b"third"}
    expected_inventory = {key: sha256(payload).hexdigest() for key, payload in payloads.items()}
    for object_id, payload in payloads.items():
        (backup_dir / object_id).write_bytes(payload)

    intact_paths = (object_dir / "obj-a", object_dir / "obj-c")
    old_timestamp_ns = 1_600_000_000_000_000_000
    for path in intact_paths:
        path.write_bytes(payloads[path.name])
        os.utime(path, ns=(old_timestamp_ns, old_timestamp_ns))

    before = [_snapshot(path) for path in intact_paths]
    replaced_paths: list[Path] = []
    replace = os.replace

    def record_replace(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        replace(source, target)
        replaced_paths.append(Path(target))

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", record_replace)
        result = repair_missing_objects(object_dir, expected_inventory, backup_dir=backup_dir)

    assert result.repaired_objects == ("obj-b",)
    assert result.untouched_objects == ("obj-a", "obj-c")
    assert not result.unrecoverable_objects
    assert replaced_paths == [object_dir / "obj-b"]
    assert [_snapshot(path) for path in intact_paths] == before
    assert (object_dir / "obj-b").read_bytes() == payloads["obj-b"]

    report = scan_startup_consistency(
        object_dir,
        expected_inventory,
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )
    assert report.serve_allowed is True


def test_o8_failpoint_leaves_no_partial_or_temp_files(
    recovery_dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    object_dir, backup_dir = recovery_dirs
    intact = object_dir / "obj-a"
    missing = object_dir / "obj-b"
    intact.write_bytes(b"intact")
    old_timestamp_ns = 1_600_000_000_000_000_000
    os.utime(intact, ns=(old_timestamp_ns, old_timestamp_ns))
    before = _snapshot(intact)
    (backup_dir / "obj-b").write_bytes(b"original")
    expected_inventory = {
        "obj-a": sha256(b"intact").hexdigest(),
        "obj-b": sha256(b"original").hexdigest(),
    }
    replace = Mock(wraps=os.replace)
    fsync = Mock(wraps=os.fsync)

    def fail_before_replace(object_id: str, target: Path) -> None:
        assert object_id == "obj-b"
        assert target == missing.resolve()
        assert not target.exists()
        fsync.assert_called_once()
        temporary_paths = [path for path in object_dir.iterdir() if path != intact]
        assert len(temporary_paths) == 1
        assert temporary_paths[0].read_bytes() == b"original"
        raise RuntimeError("FAILPOINT")

    with monkeypatch.context() as patch:
        patch.setattr(recovery.os, "replace", replace)
        patch.setattr(recovery.os, "fsync", fsync)
        with pytest.raises(RuntimeError, match="^FAILPOINT$"):
            recover_startup(
                object_dir,
                expected_inventory,
                backup_dir=backup_dir,
                committed_receipts={},
                pending_outbox=(),
                active_generation="gen-1",
                staged_generations={},
                before_replace=fail_before_replace,
            )

    replace.assert_not_called()
    assert not missing.exists()
    assert list(object_dir.iterdir()) == [intact]
    assert _snapshot(intact) == before
    assert intact.read_bytes() == b"intact"

    report = scan_startup_consistency(
        object_dir,
        expected_inventory,
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )
    assert report.serve_allowed is False

    retried = recover_startup(
        object_dir,
        expected_inventory,
        backup_dir=backup_dir,
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )
    assert retried.serve_allowed is True
    assert missing.read_bytes() == b"original"


def test_o8_recover_startup_heals_loss_without_swapping_orphans(
    recovery_dirs: tuple[Path, Path],
) -> None:
    object_dir, backup_dir = recovery_dirs
    payloads = {"obj-a": b"intact", "obj-b": b"missing", "obj-c": b"original"}
    (object_dir / "obj-a").write_bytes(payloads["obj-a"])
    (object_dir / "obj-c").write_bytes(b"corrupt")
    for object_id in ("obj-b", "obj-c"):
        (backup_dir / object_id).write_bytes(payloads[object_id])
    expected_inventory = {
        object_id: sha256(payload).hexdigest() for object_id, payload in payloads.items()
    }

    result = recover_startup(
        object_dir,
        expected_inventory,
        backup_dir=backup_dir,
        committed_receipts={"event-1": "receipt-1"},
        pending_outbox=("event-1", "event-1"),
        active_generation="gen-1",
        staged_generations={"gen-orphan": False},
    )

    assert result.initial_scan.serve_allowed is False
    assert result.initial_scan.missing_objects == ("obj-b",)
    assert result.initial_scan.corrupt_objects == ("obj-c",)
    assert result.repair is not None
    assert result.repair.repaired_objects == ("obj-b", "obj-c")
    assert result.repair.untouched_objects == ("obj-a",)
    assert result.final_scan.serve_allowed is True
    assert result.serve_allowed is True
    assert result.final_scan.active_generation == "gen-1"
    assert result.final_scan.pointer_swaps == 0
    assert result.final_scan.orphan_generations == ("gen-orphan",)
    assert result.final_scan.reconciled_receipts == ("receipt-1",)
    assert (object_dir / "obj-b").read_bytes() == payloads["obj-b"]
    assert (object_dir / "obj-c").read_bytes() == payloads["obj-c"]


def test_o8_recover_startup_healthy_skips_repair(
    recovery_dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    object_dir, backup_dir = recovery_dirs
    (object_dir / "obj-a").write_bytes(b"intact")
    expected_inventory = {"obj-a": sha256(b"intact").hexdigest()}
    replace = Mock(wraps=os.replace)
    repair = Mock(wraps=repair_missing_objects)

    with monkeypatch.context() as patch:
        patch.setattr(recovery.os, "replace", replace)
        patch.setattr(recovery, "repair_missing_objects", repair)
        result = recover_startup(
            object_dir,
            expected_inventory,
            backup_dir=backup_dir,
            committed_receipts={},
            pending_outbox=(),
            active_generation="gen-1",
            staged_generations={},
        )

    assert result.repair is None
    assert result.final_scan is result.initial_scan
    assert result.serve_allowed is True
    repair.assert_not_called()
    replace.assert_not_called()


@pytest.mark.parametrize("backup_payload", [None, b"corrupt"], ids=["absent", "corrupt"])
def test_o8_recover_startup_unrecoverable_blocks_serve(
    recovery_dirs: tuple[Path, Path], backup_payload: bytes | None
) -> None:
    object_dir, backup_dir = recovery_dirs
    if backup_payload is not None:
        (backup_dir / "obj-b").write_bytes(backup_payload)
    expected_inventory = {"obj-b": sha256(b"original").hexdigest()}

    result = recover_startup(
        object_dir,
        expected_inventory,
        backup_dir=backup_dir,
        committed_receipts={},
        pending_outbox=(),
        active_generation="gen-1",
        staged_generations={},
    )

    assert result.repair is not None
    assert result.repair.unrecoverable_objects == ("obj-b",)
    assert result.final_scan.missing_objects == ("obj-b",)
    assert result.final_scan.serve_allowed is False
    assert result.serve_allowed is False
    assert list(object_dir.iterdir()) == []
