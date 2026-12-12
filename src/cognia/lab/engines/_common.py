import os
import platform
import re
import shutil
from pathlib import Path, PureWindowsPath

import psutil

from cognia.contracts.lab import (
    ErrorInfo, HostCapabilities, InstalledArtifact, LabError, ModelProfile, check_relative_path,
)


def error(code: str, stage: str, message: str, *, retryable: bool = False) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, message=message, retryable=retryable))


def relative_path(name: str) -> str:
    check_relative_path(name)
    for part in name.split("/"):
        if (part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                or any(ord(char) < 32 or char in '<>:"|?*' for char in part)):
            raise ValueError("unsafe path component")
    return name


def under_root(root: Path, path: Path) -> Path:
    """Require an absolute child path with regular directory components."""
    if not path.is_absolute():
        raise ValueError("path must be absolute")
    path = Path(os.path.abspath(path))
    parts = path.relative_to(root).parts
    current = root
    for part in parts:
        relative_path(part)
        current /= part
        if current.is_symlink() or current.is_junction():
            raise ValueError("linked path")
    if current.resolve() != path:
        raise ValueError("path escapes registered root")
    return path


def artifact_path(root: Path, artifact: InstalledArtifact, profile: ModelProfile) -> Path:
    if profile.artifact_id != artifact.artifact_id:
        raise error("MISSING_ARTIFACT", "load", "The artifact does not match the model profile.")
    try:
        path = under_root(root, Path(artifact.local_dir))
    except (ValueError, OSError, RuntimeError):
        raise error("UNSAFE_PATH", "load", "The artifact directory is outside the registered root or linked.") from None
    if path == root or not path.is_dir():
        raise error("MISSING_ARTIFACT", "load", "The installed artifact directory is missing.")
    return path


def installed_file(root: Path, name: str) -> Path:
    try:
        path = under_root(root, root / relative_path(name))
    except (ValueError, OSError, RuntimeError):
        raise error("UNSAFE_PATH", "load", "An artifact file path is unsafe.") from None
    if not path.is_file():
        raise error("MISSING_ARTIFACT", "load", "A registered artifact file is missing.")
    return path


def local_host(data_root: Path) -> HostCapabilities:
    memory = psutil.virtual_memory()
    return HostCapabilities(os=platform.system(), python=platform.python_version(),
                            cpu_logical=os.cpu_count() or 1, ram_total_bytes=memory.total,
                            ram_free_bytes=memory.available, disk_free_bytes=shutil.disk_usage(data_root).free)


def require_ram(required: int, host: HostCapabilities) -> None:
    if required > host.ram_free_bytes:
        raise error("INSUFFICIENT_MEMORY", "load", "The model estimate exceeds available RAM.", retryable=True)


def shard_groups(paths: set[str], extension: str) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """Each complete unsharded file or sharded family is keyed by its entry file."""
    pattern = re.compile(rf"(.+)-(\d{{5}})-of-(\d{{5}})\.{extension}", re.IGNORECASE)
    groups = {}
    split = {}
    reasons = []
    for path in sorted(paths):
        match = pattern.fullmatch(path)
        if match is None:
            groups[path] = (path,)
            continue
        base, index, total = match.groups()
        if not 1 <= int(index) <= int(total):
            reasons.append(f"Invalid {extension} shard numbering.")
            continue
        by_index = split.setdefault((base, total), {})
        if int(index) in by_index:
            reasons.append(f"Duplicate {extension} shard number.")
        by_index[int(index)] = path
    for (base, total), by_index in split.items():
        if len(by_index) != int(total):
            reasons.append(f"Missing {extension} shards for {base} ({len(by_index)} of {int(total)} present).")
            continue
        ending = Path(by_index[1]).suffix
        members = tuple(f"{base}-{index:05d}-of-{total}{ending}" for index in sorted(by_index))
        if not paths.issuperset(members):
            reasons.append(f"Inconsistent {extension} shard filenames for {base}.")
            continue
        groups[members[0]] = members
    return groups, reasons
