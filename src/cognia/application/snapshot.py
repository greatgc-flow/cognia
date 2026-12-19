"""Build pinned backup inventories and verify them against policy evidence."""

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from cognia.storage import backup


def build_backup_inventory(
    *,
    schema_version: int,
    config_version: int,
    revocation_watermark: int,
    objects: Mapping[str, bytes],
) -> dict[str, object]:
    """Build the verifier's inventory from caller-pinned metadata and bytes."""
    if not objects:
        raise ValueError("backup inventory requires at least one object")

    return {
        "schema_version": schema_version,
        "config_version": config_version,
        "revocation_watermark": revocation_watermark,
        "object_digests": {
            object_id: sha256(content).hexdigest() for object_id, content in objects.items()
        },
    }


def build_sqlite_backup_inventory(
    *,
    source: sqlite3.Connection,
    destination_path: Path,
    object_id: str,
    schema_version: int,
    config_version: int,
    revocation_watermark: int,
    accompanying_objects: Mapping[str, bytes] | None = None,
) -> dict[str, object]:
    """Inventory a SQLite copy in a caller-qualified isolated directory.

    The caller must commit or roll back any active source write transaction
    before calling. Any active source transaction is rejected. The caller owns
    the source and the completed artifact, and must pin any accompanying bytes
    from the same consistent view. Accompanying object IDs must differ from
    the SQLite object ID.
    """
    if source.in_transaction:
        raise ValueError("commit or roll back the source transaction before backup")

    objects = {} if accompanying_objects is None else dict(accompanying_objects)
    if object_id in objects:
        raise ValueError("SQLite backup object ID duplicates an accompanying object ID")

    destination_path.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(destination_path)) as destination:
            backup.copy_sqlite_snapshot(source, destination)
        sqlite_bytes = destination_path.read_bytes()
    except Exception as error:
        try:
            destination_path.unlink(missing_ok=True)
        except OSError:
            error.add_note("Could not remove the incomplete SQLite backup.")
        raise

    objects[object_id] = sqlite_bytes
    return build_backup_inventory(
        schema_version=schema_version,
        config_version=config_version,
        revocation_watermark=revocation_watermark,
        objects=objects,
    )


def verify_backup(
    *,
    inventory: Mapping[str, object],
    objects: Mapping[str, bytes],
    read_ledger: Callable[[], Mapping[str, object] | None],
    verify_only: bool,
) -> dict[str, bool]:
    """Check referenced bytes and the independent revocation watermark in memory."""
    result = {"verified": False, "quarantined": False, "activated": False}
    if verify_only is not True:
        return result

    try:
        ledger = read_ledger()
    except OSError:
        ledger = None
    if not isinstance(ledger, Mapping) or ledger.get("trusted") is not True:
        return {**result, "quarantined": True}

    ledger_watermark = ledger.get("watermark")
    if type(ledger_watermark) is not int or ledger_watermark < 0:
        return {**result, "quarantined": True}

    backup_watermark = inventory.get("revocation_watermark")
    if type(backup_watermark) is not int or backup_watermark < 0:
        return result
    if ledger_watermark < backup_watermark:
        return {**result, "quarantined": True}

    for field in ("schema_version", "config_version"):
        version = inventory.get(field)
        if type(version) is not int or version < 1:
            return result

    digests = inventory.get("object_digests")
    if (
        not isinstance(digests, Mapping)
        or not digests
        or objects.keys() - digests.keys()
    ):
        return result
    for object_id, digest in digests.items():
        content = objects.get(object_id)
        if not isinstance(content, bytes) or sha256(content).hexdigest() != digest:
            return result

    return {**result, "verified": True}
