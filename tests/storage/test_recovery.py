import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.storage import recovery
from cognia.storage.recovery import repair_missing_objects, scan_startup_consistency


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


def test_recovery_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    object_dir = tmp_path / "objects"
    backup_dir = tmp_path / "backup"
    object_dir.mkdir()
    backup_dir.mkdir()
    payloads = {"obj-a": b"first", "obj-b": b"second", "obj-c": b"third"}
    expected_inventory = {key: sha256(payload).hexdigest() for key, payload in payloads.items()}
    for object_id, payload in payloads.items():
        (backup_dir / object_id).write_bytes(payload)

    intact_paths = (object_dir / "obj-a", object_dir / "obj-c")
    old_timestamp_ns = 1_600_000_000_000_000_000
    for path in intact_paths:
        path.write_bytes(payloads[path.name])
        os.utime(path, ns=(old_timestamp_ns, old_timestamp_ns))

    def snapshot(path: Path) -> tuple[int, int, str]:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, sha256(path.read_bytes()).hexdigest()

    before = [snapshot(path) for path in intact_paths]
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
    assert [snapshot(path) for path in intact_paths] == before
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
