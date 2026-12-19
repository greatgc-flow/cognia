"""Offline acceptance tests for verify-only backup eligibility."""

from hashlib import sha256

import pytest

from cognia.application import snapshot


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
