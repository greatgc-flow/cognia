import os
import platform
import re
import shutil
import struct
from pathlib import Path, PureWindowsPath

import psutil

from cognia.contracts.lab import (
    ErrorInfo, HostCapabilities, InstalledArtifact, LabError, ModelProfile, check_relative_path,
)


KV_BYTES_PER_TOKEN = 256 << 10
OVERHEAD_BYTES = 512 << 20
PROJECTOR_BUFFER = 512 << 20
ASSUMED_LAYERS = 24


def gpu_fraction(gpu_layers: int | None, gpu: bool, layers: int | None = None) -> float:
    if not gpu:
        return 0.0
    if gpu_layers is None or gpu_layers < 0:
        return 1.0
    return min(1.0, gpu_layers / (layers or ASSUMED_LAYERS))


def gguf_need(weights: int, projector: int, context_tokens: int, gpu_layers: int | None, gpu: bool,
              shape: tuple[int, int] | None = None) -> tuple[int, int]:
    """(ram_bytes, vram_bytes) for one llama.cpp server. shape = kv_shape(...) or None."""
    kv, layers = shape if shape else (KV_BYTES_PER_TOKEN, None)
    fraction = gpu_fraction(gpu_layers, gpu, layers)
    body = weights + context_tokens * kv
    fixed = projector + (PROJECTOR_BUFFER if projector else 0)  # a projector is never split
    vram = int(body * fraction) + OVERHEAD_BYTES + fixed if fraction > 0 else 0
    on_cpu = int(body * (1 - fraction))
    if layers is None and gpu and gpu_layers is not None and gpu_layers >= ASSUMED_LAYERS:
        on_cpu = max(on_cpu, weights // 2)
    return on_cpu + OVERHEAD_BYTES + (fixed if fraction == 0 else 0), vram


_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_INTS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 10: "<Q", 11: "<q"}
_MAX_READ = 64 << 20
_MAX_STRING = 64 << 10


def kv_shape(path: Path) -> tuple[int, int] | None:
    """(f16 KV bytes per token, block_count) from a local GGUF v2/v3 header, or None."""
    try:
        with open(path, "rb") as file:
            return _read_shape(file)
    except (struct.error, OSError, ValueError, UnicodeDecodeError, OverflowError, MemoryError):
        return None


def _read_shape(file) -> tuple[int, int] | None:
    def take(size: int) -> bytes:
        data = file.read(size)
        if len(data) != size:
            raise ValueError("truncated")
        return data

    def unpack(fmt: str):
        return struct.unpack(fmt, take(struct.calcsize(fmt)))[0]

    def text() -> str:
        size = unpack("<Q")
        if size > _MAX_STRING:
            raise ValueError("long string")
        return take(size).decode("utf-8")

    def skip(kind: int) -> None:
        if kind in _FIXED:
            file.seek(_FIXED[kind], 1)
        elif kind == 8:
            size = unpack("<Q")
            if size > _MAX_READ:
                raise ValueError("long string")
            file.seek(size, 1)
        else:
            raise ValueError("unknown type")

    if take(4) != b"GGUF" or unpack("<I") not in (2, 3):
        return None
    unpack("<Q")
    count = unpack("<Q")
    if count > 65536:
        return None
    arch = None
    found: dict[str, object] = {}
    for _ in range(count):
        if file.tell() > _MAX_READ:
            return None
        key = text()
        kind = unpack("<I")
        wanted = key == "general.architecture" or key.endswith((
            ".block_count", ".attention.head_count_kv", ".attention.head_count", ".embedding_length",
            ".attention.key_length", ".attention.value_length"))
        if not wanted:
            if kind == 9:
                inner = unpack("<I")
                length = unpack("<Q")
                if inner in _FIXED:
                    file.seek(_FIXED[inner] * length, 1)
                elif inner == 8:
                    if length > _MAX_READ:
                        return None
                    for _item in range(length):
                        skip(8)
                else:
                    return None
            else:
                skip(kind)
            continue
        if kind == 8:
            found[key] = text()
        elif kind in _INTS:
            found[key] = unpack(_INTS[kind])
        elif kind == 9:
            inner = unpack("<I")
            length = unpack("<Q")
            if inner not in _INTS or length > 65536:
                return None
            found[key] = [unpack(_INTS[inner]) for _item in range(length)]
        else:
            skip(kind)
        arch = found.get("general.architecture")
        if not isinstance(arch, str):
            continue
        blocks = found.get(f"{arch}.block_count")
        heads_kv = found.get(f"{arch}.attention.head_count_kv")
        key_len = found.get(f"{arch}.attention.key_length")
        value_len = found.get(f"{arch}.attention.value_length")
        if isinstance(blocks, int) and heads_kv is not None and isinstance(key_len, int) and isinstance(value_len, int):
            return _shape(blocks, heads_kv, key_len, value_len)
    if not isinstance(arch, str):
        return None
    blocks = found.get(f"{arch}.block_count")
    heads = found.get(f"{arch}.attention.head_count")
    heads_kv = found.get(f"{arch}.attention.head_count_kv", heads)
    width = found.get(f"{arch}.embedding_length")
    if not (isinstance(blocks, int) and isinstance(heads, int) and isinstance(width, int)) or heads <= 0:
        return None
    key_len = found.get(f"{arch}.attention.key_length", width // heads)
    value_len = found.get(f"{arch}.attention.value_length", width // heads)
    if heads_kv is None or not isinstance(key_len, int) or not isinstance(value_len, int):
        return None
    return _shape(blocks, heads_kv, key_len, value_len)


def _shape(blocks: int, heads_kv: object, key_len: int, value_len: int) -> tuple[int, int] | None:
    if isinstance(heads_kv, list):
        if len(heads_kv) != blocks:
            return None
        total = sum(heads_kv)
    elif isinstance(heads_kv, int):
        total = heads_kv * blocks
    else:
        return None
    per_token = total * (key_len + value_len) * 2
    if blocks <= 0 or total <= 0 or key_len <= 0 or value_len <= 0 or per_token <= 0:
        return None
    return per_token, blocks


def requires_projector(card: dict) -> bool:
    return card.get("pipeline_tag") in ("image-text-to-text", "visual-question-answering")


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
