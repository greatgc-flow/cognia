"""Offline acceptance tests for backup inventory and verify-only eligibility."""

import sqlite3
from contextlib import closing, nullcontext
from hashlib import sha256
from io import BytesIO
from shutil import copyfile
from unittest.mock import Mock

import pytest

from cognia.application import snapshot
from cognia.contracts.ports import CaptureContext, RefV1, SourceOrigin
from cognia.storage import backup
from cognia.storage.capture import SQLiteCaptureStore, initialize_capture


@pytest.fixture
def pinned_backup():
    objects = {
        "A": b"synthetic object A",
        "B": b"synthetic object B",
    }
    inventory = {
        "schema_version": 1,
        "config_version": 2,
        "object_digests": {
            object_id: sha256(content).hexdigest() for object_id, content in objects.items()
        },
        "revocation_watermark": 7,
    }
    return inventory, objects


def _verify(pinned_backup, *, ledger, verify_only=True):
    inventory, objects = pinned_backup
    verify_backup = getattr(snapshot, "verify_backup", None)
    assert callable(verify_backup), "verify-only backup eligibility must be available"
    result = verify_backup(
        inventory=inventory,
        objects=objects,
        read_ledger=lambda: ledger,
        verify_only=verify_only,
    )
    assert result["activated"] is False
    return result


def test_backup_watermark(pinned_backup):
    equal = _verify(pinned_backup, ledger={"watermark": 7, "trusted": True})
    stale = _verify(pinned_backup, ledger={"watermark": 6, "trusted": True})

    assert equal["verified"] is True
    assert stale["verified"] is False


def test_mfx26_absent(pinned_backup):
    absent = _verify(pinned_backup, ledger=None)
    untrusted = _verify(pinned_backup, ledger={"watermark": 7, "trusted": False})

    assert absent["verified"] is False
    assert untrusted["verified"] is False
    assert absent["quarantined"] is True
    assert untrusted["quarantined"] is True


def test_mfx26_ledger_read_failure_quarantines(pinned_backup):
    inventory, objects = pinned_backup

    def read_ledger():
        raise FileNotFoundError("policy ledger is missing")

    result = snapshot.verify_backup(
        inventory=inventory, objects=objects, read_ledger=read_ledger, verify_only=True
    )

    assert result == {"verified": False, "quarantined": True, "activated": False}


def test_at19_corrupt(pinned_backup):
    inventory, objects = pinned_backup
    changed_objects = {**objects, "A": objects["A"][:-1] + b"X"}

    result = _verify((inventory, changed_objects), ledger={"watermark": 7, "trusted": True})

    assert result["verified"] is False


@pytest.mark.parametrize("digest_ids", [("A",), ()], ids=["partial", "empty"])
def test_at19_rejects_incomplete_digest_map(pinned_backup, digest_ids):
    inventory, objects = pinned_backup
    incomplete_inventory = {
        **inventory,
        "object_digests": {
            object_id: inventory["object_digests"][object_id] for object_id in digest_ids
        },
    }

    result = _verify(
        (incomplete_inventory, objects), ledger={"watermark": 7, "trusted": True}
    )

    assert result["verified"] is False


def test_dto08_verify(pinned_backup):
    result = _verify(
        pinned_backup, ledger={"watermark": 7, "trusted": True}, verify_only=False
    )

    assert result["verified"] is False


def _build_inventory(objects):
    return snapshot.build_backup_inventory(
        schema_version=1, config_version=2, revocation_watermark=7, objects=objects
    )


def test_backup_inventory_round_trip(pinned_backup):
    _, objects = pinned_backup
    inventory = _build_inventory(objects)

    assert inventory == {
        "schema_version": 1,
        "config_version": 2,
        "revocation_watermark": 7,
        "object_digests": {
            "A": "018006a79126b882eba76cfe680b4c162c56aa31c24c5d89ef987622967c4f14",
            "B": "9758449e16594ec809e35a87b2d4b33a288722f5850299c2f29eb4a49cc2081b",
        },
    }
    result = _verify((inventory, objects), ledger={"watermark": 7, "trusted": True})
    assert result == {"verified": True, "quarantined": False, "activated": False}


def test_backup_inventory_rejects_changed_payload(pinned_backup):
    _, objects = pinned_backup
    inventory = _build_inventory(objects)
    changed_objects = {**objects, "A": objects["A"][:-1] + b"X"}

    result = _verify((inventory, changed_objects), ledger={"watermark": 7, "trusted": True})
    assert result["verified"] is False


def test_backup_inventory_quarantines_stale_ledger(pinned_backup):
    _, objects = pinned_backup
    inventory = _build_inventory(objects)

    result = _verify((inventory, objects), ledger={"watermark": 6, "trusted": True})
    assert result == {"verified": False, "quarantined": True, "activated": False}


def test_backup_inventory_rejects_empty_objects():
    with pytest.raises(ValueError):
        _build_inventory({})


@pytest.fixture
def wal_source(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(source_path)) as source:
        source.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)")
        source.commit()
        assert source.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        assert source.execute("PRAGMA wal_autocheckpoint = 0").fetchone() == (0,)
        source.execute("INSERT INTO records VALUES (?, ?)", (1, "committed to WAL"))
        source.commit()
        yield source, source_path


@pytest.fixture
def isolated_destination(tmp_path):
    directory = tmp_path / "isolated"
    directory.mkdir()
    return directory / "snapshot.sqlite3"


def _build_sqlite_inventory(source, destination_path):
    return snapshot.build_sqlite_backup_inventory(
        source=source,
        destination_path=destination_path,
        object_id="sqlite-backup",
        schema_version=1,
        config_version=2,
        revocation_watermark=7,
    )


def test_at19_inventories_isolated_wal_copy(wal_source, isolated_destination):
    source, source_path = wal_source
    main_only_path = source_path.with_name("main-only.sqlite3")
    copyfile(source_path, main_only_path)
    with closing(sqlite3.connect(main_only_path)) as main_only:
        assert main_only.execute("SELECT COUNT(*) FROM records").fetchone() == (0,)

    inventory = _build_sqlite_inventory(source, isolated_destination)

    rows = "SELECT id, value FROM records"
    with closing(sqlite3.connect(isolated_destination)) as destination:
        assert destination.execute(rows).fetchall() == [(1, "committed to WAL")]
        assert destination.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

    assert inventory == {
        "schema_version": 1,
        "config_version": 2,
        "revocation_watermark": 7,
        "object_digests": {
            "sqlite-backup": sha256(isolated_destination.read_bytes()).hexdigest(),
        },
    }

    def read_trusted_ledger():
        return {"watermark": 7, "trusted": True}

    verified = snapshot.verify_backup(
        inventory=inventory,
        objects={"sqlite-backup": isolated_destination.read_bytes()},
        read_ledger=read_trusted_ledger,
        verify_only=True,
    )
    assert verified == {"verified": True, "quarantined": False, "activated": False}

    absent = snapshot.verify_backup(
        inventory=inventory,
        objects={"sqlite-backup": isolated_destination.read_bytes()},
        read_ledger=lambda: None,
        verify_only=True,
    )
    assert absent == {"verified": False, "quarantined": True, "activated": False}

    with closing(sqlite3.connect(isolated_destination)) as destination:
        changed = destination.execute(
            "UPDATE records SET value = ? WHERE id = 1", ("changed",)
        )
        assert changed.rowcount == 1
        destination.commit()

    corrupted = snapshot.verify_backup(
        inventory=inventory,
        objects={"sqlite-backup": isolated_destination.read_bytes()},
        read_ledger=read_trusted_ledger,
        verify_only=True,
    )
    assert corrupted == {"verified": False, "quarantined": False, "activated": False}
    assert source.execute(rows).fetchall() == [(1, "committed to WAL")]


def test_at19_inventories_sqlite_and_pinned_objects(wal_source, isolated_destination):
    source, _ = wal_source
    pinned_bytes = b"synthetic accompanying object"
    inventory = snapshot.build_sqlite_backup_inventory(
        source=source,
        destination_path=isolated_destination,
        object_id="sqlite-backup",
        schema_version=1,
        config_version=2,
        revocation_watermark=7,
        accompanying_objects={"raw-object": pinned_bytes},
    )

    with closing(sqlite3.connect(isolated_destination)) as destination:
        assert destination.execute("SELECT id, value FROM records").fetchall() == [
            (1, "committed to WAL")
        ]

    sqlite_bytes = isolated_destination.read_bytes()
    assert inventory["object_digests"] == {
        "sqlite-backup": sha256(sqlite_bytes).hexdigest(),
        "raw-object": sha256(pinned_bytes).hexdigest(),
    }

    ledger = {"watermark": 7, "trusted": True}
    sqlite_only = {"sqlite-backup": sqlite_bytes}
    intact = {**sqlite_only, "raw-object": pinned_bytes}
    flipped_bytes = pinned_bytes[:-1] + bytes([pinned_bytes[-1] ^ 1])
    corrupted = {**sqlite_only, "raw-object": flipped_bytes}

    assert _verify((inventory, intact), ledger=ledger)["verified"] is True
    assert _verify((inventory, corrupted), ledger=ledger)["verified"] is False
    assert _verify((inventory, sqlite_only), ledger=ledger)["verified"] is False


def test_at19_rejects_duplicate_backup_object_id(
    wal_source, isolated_destination, monkeypatch
):
    source, _ = wal_source
    copy = Mock(side_effect=AssertionError("backup called with a duplicate object ID"))
    monkeypatch.setattr(backup, "copy_sqlite_snapshot", copy)
    reserve = Mock(side_effect=AssertionError("destination reserved for a duplicate object ID"))

    with monkeypatch.context() as patch:
        patch.setattr(type(isolated_destination), "touch", reserve)
        with pytest.raises(ValueError):
            snapshot.build_sqlite_backup_inventory(
                source=source,
                destination_path=isolated_destination,
                object_id="sqlite-backup",
                schema_version=1,
                config_version=2,
                revocation_watermark=7,
                accompanying_objects={"sqlite-backup": b"duplicate object"},
            )

    reserve.assert_not_called()
    copy.assert_not_called()
    assert list(isolated_destination.parent.iterdir()) == []


def test_at19_requires_caller_to_finish_write(wal_source, isolated_destination, monkeypatch):
    source, _ = wal_source
    source.execute("UPDATE records SET value = ? WHERE id = 1", ("uncommitted",))
    assert source.in_transaction
    copy = Mock(side_effect=AssertionError("backup called during a source write transaction"))
    monkeypatch.setattr(backup, "copy_sqlite_snapshot", copy)

    with pytest.raises(ValueError):
        _build_sqlite_inventory(source, isolated_destination)

    copy.assert_not_called()
    assert list(isolated_destination.parent.iterdir()) == []
    assert source.in_transaction
    assert source.execute("SELECT value FROM records").fetchall() == [("uncommitted",)]
    source.rollback()
    assert not source.in_transaction
    assert source.execute("SELECT value FROM records").fetchall() == [("committed to WAL",)]


def test_at19_preserves_existing_destination(wal_source, isolated_destination, monkeypatch):
    source, _ = wal_source
    existing_bytes = b"existing destination"
    isolated_destination.write_bytes(existing_bytes)
    copy = Mock(side_effect=AssertionError("backup called with an existing destination"))
    monkeypatch.setattr(backup, "copy_sqlite_snapshot", copy)

    with pytest.raises(FileExistsError):
        _build_sqlite_inventory(source, isolated_destination)

    copy.assert_not_called()
    assert isolated_destination.read_bytes() == existing_bytes

    fresh_destination = isolated_destination.with_name("failed-copy.sqlite3")
    copy_error = OSError("injected copy failure")
    failed_copy = Mock(side_effect=copy_error)
    monkeypatch.setattr(backup, "copy_sqlite_snapshot", failed_copy)

    with pytest.raises(OSError) as raised:
        _build_sqlite_inventory(source, fresh_destination)

    assert raised.value is copy_error
    failed_copy.assert_called_once()
    assert list(isolated_destination.parent.iterdir()) == [isolated_destination]


@pytest.fixture
def capture_source(tmp_path):
    source_path = tmp_path / "capture.sqlite3"
    with closing(sqlite3.connect(source_path)) as source:
        source.execute("PRAGMA foreign_keys = ON")
        initialize_capture(source)
        assert source.execute("PRAGMA wal_autocheckpoint = 0").fetchone() == (0,)
        assert source.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
        store = SQLiteCaptureStore(lambda: nullcontext(source))
        context = CaptureContext("operator", "synthetic", ("scope-a",), None)
        origin = SourceOrigin("file", "test-root", "evidence.txt")
        yield source, source_path, store, context, origin


def _commit_capture(store, context, origin, content):
    with store.unit_of_work(context) as unit:
        plan = unit.plan_capture(origin, sha256(content).hexdigest())
        unit.persist_capture(plan, raw=content)
        unit.commit()
    return plan.source_ref


def test_at19_inventories_raw_from_completed_copy(capture_source, isolated_destination):
    source, source_path, store, context, origin = capture_source
    selected = b"captured evidence\x00revision one"
    unselected = b"captured evidence\x00revision two"
    staged = b"unrelated staged evidence\x00"
    selected_ref = _commit_capture(store, context, origin, selected)
    other_ref = _commit_capture(store, context, origin, unselected)
    assert selected_ref["revision"] == 1
    assert other_ref == {**selected_ref, "revision": 2}

    main_only_path = source_path.with_name("capture-main-only.sqlite3")
    copyfile(source_path, main_only_path)
    with closing(sqlite3.connect(main_only_path)) as main_only:
        assert main_only.execute("SELECT COUNT(*) FROM source_version").fetchone() == (0,)

    staged_digest = sha256(staged).hexdigest()
    with store.stage_capture(context, staged_digest, BytesIO(staged), len(staged)):
        inventory = snapshot.build_sqlite_backup_inventory(
            source=source,
            destination_path=isolated_destination,
            object_id="sqlite-backup",
            schema_version=1,
            config_version=2,
            revocation_watermark=7,
            raw_source_versions={"selected-evidence": selected_ref},
        )

    with closing(sqlite3.connect(isolated_destination)) as destination:
        copied_store = SQLiteCaptureStore(lambda: nullcontext(destination))
        copied_version = copied_store.resolve_source(context, selected_ref)
        copied_bytes = copied_store.get(context, copied_version.raw_ref, None)
        assert copied_bytes == selected
        revisions = destination.execute("SELECT revision FROM source_version ORDER BY revision")
        assert revisions.fetchall() == [(1,), (2,)]
        assert destination.execute("SELECT sha256 FROM capture_raw_stage").fetchall() == [
            (staged_digest,),
        ]

    sqlite_bytes = isolated_destination.read_bytes()
    assert inventory == {
        "schema_version": 1,
        "config_version": 2,
        "revocation_watermark": 7,
        "object_digests": {
            "sqlite-backup": sha256(sqlite_bytes).hexdigest(),
            "selected-evidence": sha256(selected).hexdigest(),
        },
    }

    ledger = {"watermark": 7, "trusted": True}
    sqlite_only = {"sqlite-backup": sqlite_bytes}
    intact = {**sqlite_only, "selected-evidence": copied_bytes}
    changed = copied_bytes[:-1] + bytes([copied_bytes[-1] ^ 1])
    corrupted = {**sqlite_only, "selected-evidence": changed}
    assert _verify((inventory, intact), ledger=ledger)["verified"] is True
    assert _verify((inventory, corrupted), ledger=ledger)["verified"] is False
    assert _verify((inventory, sqlite_only), ledger=ledger)["verified"] is False


def test_at19_refuses_raw_version_absent_from_copy(
    capture_source, isolated_destination, monkeypatch
):
    source, _, store, context, origin = capture_source
    first_ref = _commit_capture(store, context, origin, b"first captured revision")
    second_ref: RefV1 = {**first_ref, "revision": 2}
    assert first_ref["revision"] == 1
    read_revisions = "SELECT revision FROM source_version ORDER BY revision"
    real_copy = backup.copy_sqlite_snapshot

    def copy_then_commit(copy_source, destination):
        real_copy(copy_source, destination)
        assert destination.execute(read_revisions).fetchall() == [(1,)]
        committed = _commit_capture(store, context, origin, b"second captured revision")
        assert committed == second_ref

    with monkeypatch.context() as patch:
        patch.setattr(backup, "copy_sqlite_snapshot", copy_then_commit)
        with pytest.raises((LookupError, ValueError)):
            snapshot.build_sqlite_backup_inventory(
                source=source,
                destination_path=isolated_destination,
                object_id="sqlite-backup",
                schema_version=1,
                config_version=2,
                revocation_watermark=7,
                raw_source_versions={"late-evidence": second_ref},
            )

    assert list(isolated_destination.parent.iterdir()) == []
    assert not source.in_transaction
    assert source.execute(read_revisions).fetchall() == [(1,), (2,)]

    inventory = _build_sqlite_inventory(source, isolated_destination)
    assert inventory["object_digests"] == {
        "sqlite-backup": sha256(isolated_destination.read_bytes()).hexdigest(),
    }
    with closing(sqlite3.connect(isolated_destination)) as destination:
        assert destination.execute(read_revisions).fetchall() == [(1,), (2,)]


@pytest.mark.parametrize("duplicate_id", ["sqlite-backup", "accompanying-evidence"])
def test_at19_rejects_duplicate_raw_object_id_before_reservation(
    wal_source, isolated_destination, monkeypatch, duplicate_id
):
    source, _ = wal_source
    reserve = Mock(side_effect=AssertionError("destination reserved for a duplicate object ID"))
    monkeypatch.setattr(type(isolated_destination), "touch", reserve)
    selected_ref: RefV1 = {
        "namespace": "synthetic",
        "kind": "source_version",
        "id": "source-id",
        "revision": 1,
    }

    with pytest.raises(ValueError):
        snapshot.build_sqlite_backup_inventory(
            source=source,
            destination_path=isolated_destination,
            object_id="sqlite-backup",
            schema_version=1,
            config_version=2,
            revocation_watermark=7,
            accompanying_objects={"accompanying-evidence": b"caller-pinned bytes"},
            raw_source_versions={duplicate_id: selected_ref},
        )

    reserve.assert_not_called()
    assert list(isolated_destination.parent.iterdir()) == []
