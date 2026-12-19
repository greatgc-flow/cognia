"""Build pinned backup inventories and verify them against policy evidence."""

from collections.abc import Callable, Mapping
from hashlib import sha256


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
