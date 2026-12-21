"""Materialize authorized dense rows and activate verified generations."""

import ctypes
import json
import math
import os
import stat
from array import array
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile

from cognia.contracts.ports import Lease, LeaseGuardPort
from cognia.retrieval.catalog import CatalogVerification, verify_generation
from cognia.retrieval.context import Policy
from cognia.retrieval.view_units import VIEW_NAMES, ViewUnit, ViewUnitMap
from cognia.runtime.profiles import ProfileSpec


@dataclass(frozen=True)
class DensePlacement:
    partition: str
    placement_id: str
    relative_path: str
    profile_id: str
    dimension: int
    unit_ids: tuple[str, ...]
    sha256: str


@dataclass(frozen=True)
class ViewReceipt:
    generation: str
    view: str
    unit_ids: tuple[str, ...]
    digest: str


@dataclass(frozen=True)
class MaterializationResult:
    generation: str
    namespace: str
    revision: int
    policy_epoch: int
    profile_id: str
    dimension: int
    placements: tuple[DensePlacement, ...]
    view_receipts: tuple[ViewReceipt, ...]
    catalog: CatalogVerification
    pointer_path: Path
    swapped: bool


def _plain_path(path: Path, *, directory: bool, error: str) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise ValueError(error) from exc
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(error)


def _validate_root(root: Path) -> None:
    absolute = root.absolute()
    if absolute.anchor.startswith(("\\\\", "//")) or ".." in absolute.parts:
        raise ValueError("INVALID_ROOT")
    if os.name == "nt":
        # A mapped network drive can have a drive-letter anchor.
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(absolute.anchor))
        if drive_type in (0, 1, 4):  # Unknown drive, missing root, or remote drive.
            raise ValueError("INVALID_ROOT")
    for component in (*reversed(absolute.parents), absolute):
        _plain_path(component, directory=True, error="INVALID_ROOT")


def _validate_component(name: str) -> None:
    if (
        not name or name in (".", "..") or name.endswith((".", " "))
        or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise ValueError("INVALID_PATH")


def read_dense_placement(root: Path, placement: DensePlacement) -> dict[str, memoryview]:
    """Read verified float32 rows in the order recorded by the placement."""
    _validate_root(root)
    relative = Path(placement.relative_path)
    if relative.anchor or not relative.parts:
        raise ValueError("INVALID_PATH")
    path = root
    for index, component in enumerate(relative.parts):
        _validate_component(component)
        path /= component
        _plain_path(path, directory=index < len(relative.parts) - 1, error="INVALID_PATH")

    dimension = placement.dimension
    size = len(placement.unit_ids) * dimension * 4
    with path.open("rb") as stream:
        if dimension < 1 or os.fstat(stream.fileno()).st_size != size:
            raise ValueError("INVALID_PLACEMENT")
        data = stream.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != placement.sha256:
        raise ValueError("INVALID_PLACEMENT")
    values = memoryview(data).cast("f")
    return {
        unit_id: values[index * dimension:(index + 1) * dimension]
        for index, unit_id in enumerate(placement.unit_ids)
    }


def _check_epoch(policy: Policy, epoch: int) -> None:
    if policy.epoch != epoch:
        raise ValueError("STALE_POLICY")


def _authorized_units(
    unit_map: ViewUnitMap, policy: Policy,
) -> tuple[list[ViewUnit], tuple[ViewReceipt, ...]]:
    units: list[ViewUnit] = []
    receipts: list[ViewReceipt] = []
    for view in VIEW_NAMES:
        authorized = sorted(
            (
                unit for unit in unit_map.units_by_view.get(view, ())
                if unit.source_ref.get("namespace") == unit_map.namespace
                and policy.allows(unit.unit_id)
                and policy.allows(unit.leaf_id)
            ),
            key=lambda unit: unit.unit_id,
        )
        units.extend(authorized)
        payload = json.dumps([(unit.unit_id, unit.text) for unit in authorized], separators=(",", ":"))
        receipts.append(ViewReceipt(
            unit_map.generation, view, tuple(unit.unit_id for unit in authorized),
            sha256(payload.encode("utf-8")).hexdigest(),
        ))
    units.sort(key=lambda unit: (unit.partition, unit.leaf_id, unit.unit_id))
    return units, tuple(receipts)


def _normalize(vectors: Sequence[Sequence[float]], count: int, dimension: int) -> bytes:
    if len(vectors) != count:
        raise ValueError("INVALID_VECTOR")
    rows = array("f")
    for vector in vectors:
        if len(vector) != dimension:
            raise ValueError("DIMENSION_MISMATCH")
        if any(not isinstance(value, float) or not math.isfinite(value) for value in vector):
            raise ValueError("INVALID_VECTOR")
        scale = max(map(abs, vector))
        if scale == 0:
            raise ValueError("INVALID_VECTOR")
        scaled = [value / scale for value in vector]
        norm = math.hypot(*scaled)
        rows.extend(value / norm for value in scaled)
    return rows.tobytes()


def _read_pointer(pointer: Path) -> bytes | None:
    try:
        pointer.lstat()
    except FileNotFoundError:
        return None
    _plain_path(pointer, directory=False, error="INVALID_PATH")
    return pointer.read_bytes()


def _clear_stale_target(target: Path, previous: bytes | None, filenames: set[str]) -> None:
    _plain_path(target, directory=True, error="INVALID_PATH")
    if previous is not None:
        try:
            active = json.loads(previous)["generation"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("STALE_GENERATION") from exc
        if not isinstance(active, str):
            raise ValueError("STALE_GENERATION")
        _validate_component(active)
        if (target.parent / active).resolve() == target.resolve():
            raise ValueError("STALE_GENERATION")

    files = list(target.iterdir())
    for path in files:
        if path.name not in filenames:
            raise ValueError("INVALID_PATH")
        _plain_path(path, directory=False, error="INVALID_PATH")
    for path in files:
        path.unlink()


def _swap_pointer(
    pointer: Path, payload: bytes, previous: bytes | None, policy: Policy, epoch: int,
) -> None:
    stream = NamedTemporaryFile(dir=pointer.parent, prefix=".active-", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if _read_pointer(pointer) != previous:
            raise ValueError("STALE_GENERATION")
        _check_epoch(policy, epoch)
        os.replace(temporary, pointer)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def materialize_generation(
    *,
    root: Path,
    unit_map: ViewUnitMap,
    catalog: CatalogVerification,
    profile: ProfileSpec,
    policy: Policy,
    lease: Lease,
    lease_guard: LeaseGuardPort,
    embed: Callable[[Sequence[str]], Sequence[Sequence[float]]],
    required_placements: Iterable[tuple[str, str]],
    before_swap: Callable[[str], None] | None = None,
) -> MaterializationResult:
    """Stage a complete generation and compare-and-swap the active pointer."""
    generation = unit_map.generation
    epoch = unit_map.policy_epoch
    if catalog.generation != generation:
        raise ValueError("GENERATION_MISMATCH")
    dimension = profile.dimensions
    if type(dimension) is not int or dimension < 1:
        raise ValueError("INVALID_PROFILE")
    _check_epoch(policy, epoch)
    _validate_root(root)
    _validate_component(generation)

    required = sorted(set(required_placements))
    placement_ids: dict[str, str] = {}
    for partition, placement_id in required:
        _validate_component(partition)
        _validate_component(placement_id)
        if partition in placement_ids:
            raise ValueError("INCOMPLETE_BUILD")
        placement_ids[partition] = placement_id

    pointer = root / "ACTIVE_GENERATION.json"
    previous = _read_pointer(pointer)

    units, view_receipts = _authorized_units(unit_map, policy)
    groups: dict[str, list[ViewUnit]] = {}
    for unit in units:
        if unit.partition not in placement_ids or catalog.owners_by_leaf.get(unit.leaf_id) != unit.partition:
            raise ValueError("INCOMPLETE_BUILD")
        groups.setdefault(unit.partition, []).append(unit)
    if groups.keys() != placement_ids.keys():
        raise ValueError("INCOMPLETE_BUILD")

    owners: dict[str, set[str]] = {}
    for leaf, partition in catalog.owners_by_leaf.items():
        owners.setdefault(partition, set()).add(leaf)

    filenames = {partition: f"{partition}__{placement_id}.f32" for partition, placement_id in required}
    staging = root / "staging"
    try:
        staging.mkdir()
    except FileExistsError:
        _plain_path(staging, directory=True, error="INVALID_PATH")
    target = staging / generation
    try:
        target.mkdir()
    except FileExistsError:
        with lease_guard.guard(lease):
            _check_epoch(policy, epoch)
            if _read_pointer(pointer) != previous:
                raise ValueError("STALE_GENERATION")
            _clear_stale_target(target, previous, set(filenames.values()))
    files: list[Path] = []
    placements: list[DensePlacement] = []
    swapped = False
    try:
        for partition, group in groups.items():
            placement_id = placement_ids[partition]
            path = target / filenames[partition]
            _check_epoch(policy, epoch)
            vectors = embed([f"{profile.passage_prefix or ''}{unit.text}" for unit in group])
            _check_epoch(policy, epoch)
            data = _normalize(vectors, len(group), dimension)
            with path.open("xb") as stream:
                files.append(path)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            placements.append(DensePlacement(
                partition, placement_id, path.relative_to(root).as_posix(), profile.profile_id,
                dimension, tuple(unit.unit_id for unit in group), sha256(data).hexdigest(),
            ))

        verified = verify_generation(
            generation,
            ((partition, frozenset(leaves)) for partition, leaves in owners.items()),
            required,
            ((generation, item.partition, item.placement_id) for item in placements),
        )
        if not verified.complete:
            raise ValueError("INCOMPLETE_BUILD")

        payload = json.dumps({"generation": generation}, separators=(",", ":")).encode("utf-8")
        _check_epoch(policy, epoch)
        with lease_guard.guard(lease):
            _check_epoch(policy, epoch)
            if before_swap is not None:
                before_swap(generation)
            _swap_pointer(pointer, payload, previous, policy, epoch)
            swapped = True
    finally:
        if not swapped:
            for path in files:
                path.unlink(missing_ok=True)
            target.rmdir()

    return MaterializationResult(
        generation, unit_map.namespace, unit_map.revision, epoch, profile.profile_id,
        dimension, tuple(placements), view_receipts, verified, pointer, swapped,
    )
