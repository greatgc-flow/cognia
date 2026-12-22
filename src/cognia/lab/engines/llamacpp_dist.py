"""Install a pinned official llama.cpp ZIP through a caller-owned HTTP port."""

import hashlib
import json
import os
import re
import shutil
import stat
import tomllib
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, Literal, Protocol
from uuid import uuid4

from cognia.contracts.lab import HostCapabilities, LabError

from ._common import error, relative_path, under_root

Variant = Literal["cpu", "cuda12", "cuda13", "vulkan"]
_VARIANTS = {"cpu", "cuda12", "cuda13", "vulkan"}
_RELEASE_URL = "https://github.com/ggml-org/llama.cpp/releases/download"
_RECEIPT = ".cognia-runtime.json"
_CHUNK_BYTES = 1024 * 1024


class RuntimeHTTP(Protocol):
    def __call__(self, url: str, /) -> BinaryIO:
        """Open the official asset as a binary stream, with redirects subject to the caller's allowlist."""
        ...


@dataclass(frozen=True)
class RuntimeRelease:
    tag: str
    asset: str
    url: str
    size: int | Literal["TODO"]
    sha256: str
    variant: Variant

    def validate_location(self) -> None:
        if (self.variant not in _VARIANTS or not re.fullmatch(r"b[0-9]+", self.tag)
                or not re.fullmatch(r"llama-[A-Za-z0-9_.-]+\.zip", self.asset)
                or self.url != f"{_RELEASE_URL}/{self.tag}/{self.asset}"):
            raise error("UNSAFE_PATH", "runtime_install", "The runtime manifest has an invalid release location.")


def read_manifest(path: Path | None = None) -> dict[Variant, RuntimeRelease]:
    with (path or Path(__file__).with_name("runtimes.toml")).open("rb") as source:
        entries = tomllib.load(source)["release"]
    releases = {}
    for entry in entries:
        release = RuntimeRelease(**entry)
        release.validate_location()
        if release.variant in releases:
            raise error("INTEGRITY_FAILED", "runtime_install", "The runtime manifest repeats a variant.")
        releases[release.variant] = release
    return releases


def select_release(host: HostCapabilities, releases: Mapping[Variant, RuntimeRelease]) -> RuntimeRelease:
    if not host.os.lower().startswith("win"):
        raise error("UNSUPPORTED", "runtime_install", "The runtime manifest targets Windows x64.")
    backends = {gpu.backend for gpu in host.gpus}
    cuda = re.match(r"^([0-9]+)(?:\.|$)", host.engines.get("cuda", ""))
    variant: Variant = "cpu"
    if "cuda" in backends and (cuda is None or int(cuda[1]) >= 12):
        variant = "cuda13" if cuda is not None and int(cuda[1]) >= 13 else "cuda12"
    elif "vulkan" in backends:
        variant = "vulkan"
    if variant not in releases:
        raise error("ENGINE_MISSING", "runtime_install", "The selected runtime variant is missing from the manifest.")
    return releases[variant]


def _installed(destination: Path, release: RuntimeRelease) -> Path | None:
    if not destination.exists():
        return None
    try:
        marker = under_root(destination, destination / _RECEIPT)
        receipt = json.loads(marker.read_text(encoding="utf-8"))
        executable = under_root(destination, destination / relative_path(receipt["executable"]))
        if (not executable.is_file() or receipt["sha256"] != release.sha256
                or receipt["size"] != release.size or receipt["asset"] != release.asset):
            raise ValueError("invalid receipt")
        return executable
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        raise error("INTEGRITY_FAILED", "runtime_install", "The existing runtime has an invalid installation receipt. "
                    "Run the install command (--install-runtime) to repair it.") from None


def _publish(staging: Path, destination: Path) -> None:
    """Move staging into place; a damaged destination is set aside and restored if the move fails."""
    aside = None
    if destination.exists():
        aside = destination.with_name(f".damaged-{uuid4().hex}")
        os.rename(destination, aside)  # fails if files are in use
    try:
        os.rename(staging, destination)
    except OSError:
        if aside is not None:
            os.rename(aside, destination)
        raise
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


_RUNTIME_DIR = re.compile(r"b\d+-[a-z0-9]+")


def prune_runtimes(parent: Path, keep: set[str]) -> None:
    """Remove stale runtime directories and `.damaged-*` leftovers; skip any that cannot be deleted."""
    for child in parent.iterdir():
        name = child.name
        stale = (_RUNTIME_DIR.fullmatch(name) and name not in keep) or name.startswith(".damaged-")
        if not stale or not child.is_dir() or child.is_symlink():
            continue
        try:
            shutil.rmtree(child)
        except OSError:
            continue


def _download(release: RuntimeRelease, size: int, http: RuntimeHTTP, archive: Path) -> None:
    digest = hashlib.sha256()
    count = 0
    try:
        with http(release.url) as source, archive.open("xb") as target:
            while chunk := source.read(_CHUNK_BYTES):
                count += len(chunk)
                if count > size:
                    break
                digest.update(chunk)
                target.write(chunk)
    except OSError:
        raise error("UPSTREAM_ERROR", "runtime_install", "The runtime archive could not be transferred.", retryable=True) from None
    if count != size or digest.hexdigest() != release.sha256:
        raise error("INTEGRITY_FAILED", "runtime_install", "The runtime archive size or SHA-256 does not match the pin.")


def _extract(archive: zipfile.ZipFile, staging: Path, free_bytes: int) -> Path:
    files = []
    names = set()
    executables = []
    expanded_size = 0
    for item in archive.infolist():
        name = item.orig_filename
        try:
            relative_path(name[:-1] if item.is_dir() else name)
        except ValueError:
            raise error("UNSAFE_PATH", "runtime_install", "The runtime ZIP contains an unsafe member path.") from None
        path = staging / name
        mode = stat.S_IFMT(item.external_attr >> 16)
        key = name.rstrip("/").casefold()
        expected_modes = (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
        if key in names or key == _RECEIPT or mode not in expected_modes or item.external_attr & 0x400:
            raise error("UNSAFE_PATH", "runtime_install", "The runtime ZIP contains a link, special file or conflicting member.")
        names.add(key)
        files.append((item, path))
        expanded_size += item.file_size
        if not item.is_dir() and path.name.lower() in {"llama-server.exe", "llama-server"}:
            executables.append(path)
    if len(executables) != 1:
        raise error("INTEGRITY_FAILED", "runtime_install", "The runtime ZIP must contain exactly one llama-server executable.")
    if expanded_size > free_bytes:
        raise error("INSUFFICIENT_DISK", "runtime_install", "There is insufficient disk space to unpack the runtime.", retryable=True)

    for item, path in files:
        if item.is_dir():
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, path.open("xb") as target:
                while chunk := source.read(_CHUNK_BYTES):
                    free_bytes -= len(chunk)
                    if free_bytes < 0:
                        raise error("INSUFFICIENT_DISK", "runtime_install",
                                    "There is insufficient disk space to unpack the runtime.", retryable=True)
                    target.write(chunk)
    executable = executables[0]
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return executable


def install_runtime(data_root: Path, release: RuntimeRelease, http: RuntimeHTTP, host: HostCapabilities) -> Path:
    """Return the executable path after atomic publication of a verified runtime."""
    release.validate_location()
    size = release.size
    if type(size) is not int or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", release.sha256):
        raise error("INTEGRITY_FAILED", "runtime_install", "The runtime size and SHA-256 have not been verified and pinned.")
    try:
        root = data_root.resolve(strict=True)
        parent = under_root(root, root / "runtimes" / "llama.cpp")
        destination = under_root(root, parent / f"{release.tag}-{release.variant}")
    except (OSError, RuntimeError, ValueError):
        raise error("UNSAFE_PATH", "runtime_install", "The runtime destination is outside the registered root or linked.") from None
    try:
        existing = _installed(destination, release)
    except LabError as exc:
        if exc.info.code != "INTEGRITY_FAILED":
            raise
        existing = None  # damaged: reinstall into staging and replace it
    if existing:
        return existing
    if size > min(host.disk_free_bytes, shutil.disk_usage(root).free):
        raise error("INSUFFICIENT_DISK", "runtime_install", "There is insufficient disk space for the runtime ZIP.", retryable=True)

    try:
        parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".install-", dir=parent) as scratch:
            archive = Path(scratch) / "asset.zip"
            staging = Path(scratch) / "runtime"
            staging.mkdir()
            _download(release, size, http, archive)
            with zipfile.ZipFile(archive) as zipped:
                executable = _extract(zipped, staging, min(host.disk_free_bytes - size, shutil.disk_usage(root).free))
            name = executable.relative_to(staging).as_posix()
            (staging / _RECEIPT).write_text(
                json.dumps({"executable": name, "sha256": release.sha256, "size": size, "asset": release.asset}),
                encoding="utf-8",
            )
            try:
                _publish(staging, destination)
            except OSError as failure:
                # A concurrent installer may have published the same verified release.
                under_root(root, destination)
                try:
                    existing = _installed(destination, release)
                except LabError as exc:
                    if exc.info.code != "INTEGRITY_FAILED":
                        raise
                    existing = None  # still damaged
                if existing:
                    return existing
                raise failure
            return destination / name
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, NotImplementedError):
        raise error("INTEGRITY_FAILED", "runtime_install", "The runtime ZIP could not be safely installed. "
                    "Close any running model and run the install command again.") from None
