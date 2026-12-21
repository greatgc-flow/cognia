"""Check and repair caller-supplied object inventories at startup."""

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import NamedTemporaryFile


@dataclass(frozen=True)
class RecoveryReport:
    reconciled_receipts: tuple[str, ...]
    remaining_outbox: tuple[str, ...]
    active_generation: str
    pointer_swaps: int
    orphan_generations: tuple[str, ...]
    missing_objects: tuple[str, ...]
    corrupt_objects: tuple[str, ...]
    serve_allowed: bool


@dataclass(frozen=True)
class RepairResult:
    repaired_objects: tuple[str, ...]
    untouched_objects: tuple[str, ...]
    unrecoverable_objects: tuple[str, ...]


@dataclass(frozen=True)
class StartupRecoveryResult:
    initial_scan: RecoveryReport
    repair: RepairResult | None
    final_scan: RecoveryReport
    serve_allowed: bool


def _validated_object_ids(expected_inventory: Mapping[str, str]) -> list[str]:
    object_ids = sorted(expected_inventory)
    seen: set[str] = set()
    for object_id in object_ids:
        folded_id = object_id.casefold()
        if (
            not object_id
            or folded_id in seen
            or object_id.endswith((".", " "))
            or any(char in object_id for char in '/\\:<>"|?*')
            or any(ord(char) < 32 for char in object_id)
            or PureWindowsPath(object_id).is_reserved()
        ):
            raise ValueError("object ID must be a portable filename")
        seen.add(folded_id)
    return object_ids


def _object_path(root: Path, object_id: str) -> Path:
    path = root / object_id
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("object path must refer directly to an entry in its directory")
    return path


def _object_digest(path: Path) -> str | None:
    try:
        with path.open("rb") as source:
            return file_digest(source, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def scan_startup_consistency(
    object_dir: Path,
    expected_inventory: Mapping[str, str],
    *,
    committed_receipts: Mapping[str, str],
    pending_outbox: Sequence[str],
    active_generation: str,
    staged_generations: Mapping[str, bool],
) -> RecoveryReport:
    """Report startup state and preserve first-seen outbox order when deduplicating."""
    object_ids = _validated_object_ids(expected_inventory)
    root = object_dir.resolve()
    missing_objects: list[str] = []
    corrupt_objects: list[str] = []
    for object_id in object_ids:
        try:
            path = _object_path(root, object_id)
            digest = _object_digest(path)
        except OSError:
            corrupt_objects.append(object_id)
            continue
        if digest is None:
            missing_objects.append(object_id)
        elif digest != expected_inventory[object_id].lower():
            corrupt_objects.append(object_id)

    reconciled_receipts: dict[str, None] = {}
    remaining_outbox: dict[str, None] = {}
    for event_key in pending_outbox:
        if event_key in committed_receipts:
            reconciled_receipts[committed_receipts[event_key]] = None
        else:
            remaining_outbox[event_key] = None

    orphan_generations = sorted(
        generation_id for generation_id, verified in staged_generations.items() if not verified
    )
    return RecoveryReport(
        reconciled_receipts=tuple(reconciled_receipts),
        remaining_outbox=tuple(remaining_outbox),
        active_generation=active_generation,
        pointer_swaps=0,
        orphan_generations=tuple(orphan_generations),
        missing_objects=tuple(missing_objects),
        corrupt_objects=tuple(corrupt_objects),
        serve_allowed=not missing_objects and not corrupt_objects,
    )


def _restore_verified_backup(
    backup: Path,
    target: Path,
    expected_digest: str,
    before_replace: Callable[[str, Path], None] | None,
) -> bool:
    try:
        source = backup.open("rb")
    except FileNotFoundError:
        return False

    temp_path: Path | None = None
    try:
        with source, NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
            temp_path = Path(temporary.name)
            copyfileobj(source, temporary)
            temporary.seek(0)
            if file_digest(temporary, "sha256").hexdigest() != expected_digest:
                return False
            temporary.flush()
            os.fsync(temporary.fileno())
        if before_replace is not None:
            before_replace(target.name, target)
        os.replace(temp_path, target)
        return True
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def repair_missing_objects(
    object_dir: Path,
    expected_inventory: Mapping[str, str],
    *,
    backup_dir: Path,
    before_replace: Callable[[str, Path], None] | None = None,
) -> RepairResult:
    """Restore damaged entries from verified backups, with an optional pre-replace hook."""
    object_ids = _validated_object_ids(expected_inventory)
    object_root = object_dir.resolve()
    backup_root = backup_dir.resolve()
    repaired_objects: list[str] = []
    untouched_objects: list[str] = []
    unrecoverable_objects: list[str] = []
    for object_id in object_ids:
        target = _object_path(object_root, object_id)
        expected_digest = expected_inventory[object_id].lower()
        if _object_digest(target) == expected_digest:
            untouched_objects.append(object_id)
        elif _restore_verified_backup(
            _object_path(backup_root, object_id), target, expected_digest, before_replace
        ):
            repaired_objects.append(object_id)
        else:
            unrecoverable_objects.append(object_id)

    return RepairResult(
        repaired_objects=tuple(repaired_objects),
        untouched_objects=tuple(untouched_objects),
        unrecoverable_objects=tuple(unrecoverable_objects),
    )


def recover_startup(
    object_dir: Path,
    expected_inventory: Mapping[str, str],
    *,
    backup_dir: Path,
    committed_receipts: Mapping[str, str],
    pending_outbox: Sequence[str],
    active_generation: str,
    staged_generations: Mapping[str, bool],
    before_replace: Callable[[str, Path], None] | None = None,
) -> StartupRecoveryResult:
    """Repair a damaged inventory and determine whether startup can serve."""

    def scan() -> RecoveryReport:
        return scan_startup_consistency(
            object_dir,
            expected_inventory,
            committed_receipts=committed_receipts,
            pending_outbox=pending_outbox,
            active_generation=active_generation,
            staged_generations=staged_generations,
        )

    initial_scan = scan()
    if initial_scan.serve_allowed:
        return StartupRecoveryResult(initial_scan, None, initial_scan, True)

    repair = repair_missing_objects(
        object_dir, expected_inventory, backup_dir=backup_dir, before_replace=before_replace
    )
    final_scan = scan()
    return StartupRecoveryResult(initial_scan, repair, final_scan, final_scan.serve_allowed)
