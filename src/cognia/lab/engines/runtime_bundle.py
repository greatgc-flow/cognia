"""Install a verified llama.cpp release and its optional CUDA DLL archive."""

import json
import re
import shutil
import stat
import tomllib
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, cast
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from cognia.contracts.lab import HostCapabilities, LabError

from ._common import error, relative_path, under_root
from .llamacpp_dist import (
    RuntimeHTTP, RuntimeRelease, Variant, _download, _installed, _publish, install_runtime, prune_runtimes,
    read_manifest, select_release,
)

_DLL_RECEIPT = ".cognia-cuda.json"
_MANIFEST = Path(__file__).with_name("runtimes.toml")
_REDIRECT_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def _dll_name(name: str) -> str:
    if "/" in name or not name.lower().endswith(".dll"):
        raise ValueError("expected a DLL basename")
    return relative_path(name)


@dataclass(frozen=True)
class RuntimeBundle:
    release: RuntimeRelease
    dll_asset: str | None = None
    dll_size: int = 0
    dll_sha256: str = ""

    def __post_init__(self) -> None:
        self.release.validate_location()
        if self.dll_asset is not None and (
            self.release.variant != "cuda13"
            or not re.fullmatch(r"cudart-llama-[A-Za-z0-9_.-]+\.zip", self.dll_asset)
            or type(self.dll_size) is not int or self.dll_size <= 0
            or not re.fullmatch(r"[0-9a-f]{64}", self.dll_sha256)
        ):
            raise error("INTEGRITY_FAILED", "runtime_install", "The CUDA companion archive pin is invalid.")

    def _destination(self, root: Path) -> Path:
        return root / "runtimes" / "llama.cpp" / f"{self.release.tag}-{self.release.variant}"

    def installed(self, root: Path) -> Path | None:
        try:
            destination = under_root(root, self._destination(root))
            executable = _installed(destination, self.release)
            if executable is not None and self.dll_asset is not None:
                marker = under_root(destination, destination / _DLL_RECEIPT)
                receipt = json.loads(marker.read_text(encoding="utf-8"))
                if receipt["sha256"] != self.dll_sha256 or not receipt["files"]:
                    raise ValueError("invalid CUDA receipt")
                for name in receipt["files"]:
                    if not under_root(destination, executable.parent / _dll_name(name)).is_file():
                        raise ValueError("missing CUDA DLL")
            return executable
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            raise error("INTEGRITY_FAILED", "runtime_install", "The runtime installation is invalid. "
                        "Run the install command (--install-runtime) to repair it.") from None

    def _install_dlls(self, source: RuntimeHTTP, archive: Path, target: Path, free: int) -> list[str]:
        assert self.dll_asset is not None
        companion = replace(self.release, asset=self.dll_asset,
                            url=self.release.url.rsplit("/", 1)[0] + "/" + self.dll_asset,
                            size=self.dll_size, sha256=self.dll_sha256)
        _download(companion, self.dll_size, source, archive)
        with zipfile.ZipFile(archive) as zipped:
            files = zipped.infolist()
            if not files:
                raise ValueError("empty CUDA archive")
            if sum(item.file_size for item in files) > min(free, shutil.disk_usage(target).free):
                raise error("INSUFFICIENT_DISK", "runtime_install", "Insufficient space for the CUDA DLLs.")
            names = []
            seen = set()
            for item in files:
                name = _dll_name(item.orig_filename)
                if (name.casefold() in seen or item.external_attr & 0x400
                        or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)):
                    raise ValueError("invalid CUDA archive member")
                seen.add(name.casefold())
                with zipped.open(item) as reader, (target / name).open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
                names.append(name)
            return names

    def _installed_or_none(self, root: Path) -> Path | None:
        try:
            return self.installed(root)
        except LabError as exc:
            if exc.info.code != "INTEGRITY_FAILED":
                raise
            return None  # damaged: treat as absent and repair

    def _prune(self, root: Path) -> None:
        keep = {f"{b.release.tag}-{b.release.variant}" for b in read_bundles().values()}
        keep.add(self._destination(root).name)
        try:
            prune_runtimes(self._destination(root).parent, keep)
        except (OSError, RuntimeError, ValueError):
            pass

    def install(self, root: Path, source: RuntimeHTTP, host: HostCapabilities) -> Path:
        result = self._install(root, source, host)
        self._prune(root)
        return result

    def _install(self, root: Path, source: RuntimeHTTP, host: HostCapabilities) -> Path:
        if existing := self._installed_or_none(root):
            return existing
        if self.dll_asset is None:
            return install_runtime(root, self.release, source, host)
        destination = self._destination(root)
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".bundle-", dir=destination.parent) as temporary:
                scratch = Path(temporary)
                executable = install_runtime(scratch, self.release, source, host)
                staging = self._destination(scratch)
                free = min(shutil.disk_usage(scratch).free, host.disk_free_bytes)
                if self.dll_size > free:
                    raise error("INSUFFICIENT_DISK", "runtime_install", "Insufficient space for the CUDA ZIP.")
                files = self._install_dlls(source, scratch / "cuda.zip", executable.parent, free - self.dll_size)
                (staging / _DLL_RECEIPT).write_text(json.dumps({"sha256": self.dll_sha256, "files": files}),
                                                   encoding="utf-8")
                try:
                    _publish(staging, destination)
                except OSError as failure:
                    if existing := self._installed_or_none(root):
                        return existing
                    raise failure
                return destination / executable.relative_to(staging)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, NotImplementedError):
            raise error("INTEGRITY_FAILED", "runtime_install", "The CUDA runtime could not be safely installed. "
                        "Close any running model and run the install command again.") from None


class _AssetRedirect(HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # Check the raw Location before urllib can normalize it or follow the redirect.
        location = headers.get("Location") or headers.get("URI")
        if location:
            try:
                parts = urlsplit(location)
                allowed = parts.scheme == "https" and parts.netloc in _REDIRECT_HOSTS and not parts.fragment
            except ValueError:
                allowed = False
            if not allowed:
                fp.close()
                raise error("UPSTREAM_ERROR", "runtime_install", "The runtime host returned an unapproved redirect.")
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class RuntimeSource:
    """Read the selected official URLs or their pinned basenames in an operator-supplied directory."""

    def __init__(self, bundle: RuntimeBundle, archive_dir: Path | None = None):
        release = bundle.release
        self._assets = {release.url: release.asset}
        if bundle.dll_asset:
            self._assets[release.url.rsplit("/", 1)[0] + "/" + bundle.dll_asset] = bundle.dll_asset
        try:
            self._root = archive_dir.resolve(strict=True) if archive_dir is not None else None
        except (OSError, RuntimeError, ValueError):
            raise error("ENGINE_MISSING", "runtime_install", "The local archive directory is unavailable.") from None
        if self._root is not None and not self._root.is_dir():
            raise error("ENGINE_MISSING", "runtime_install", "The local archive directory is unavailable.")
        self._opener = build_opener(_AssetRedirect())

    def __call__(self, url: str) -> BinaryIO:
        asset = self._assets.get(url)
        if asset is None:
            raise error("UNSAFE_PATH", "runtime_install", "The runtime asset is outside the selected release.")
        if self._root is not None:
            path = under_root(self._root, self._root / asset)
            if not path.is_file():
                raise error("ENGINE_MISSING", "runtime_install", "A pinned archive is missing from the local source.")
            return path.open("rb")
        return cast(BinaryIO, self._opener.open(url, timeout=30))


def read_bundles() -> dict[Variant, RuntimeBundle]:
    with _MANIFEST.open("rb") as source:
        cuda = tomllib.load(source)["cuda13_dll"]
    return {
        variant: RuntimeBundle(release, cuda["asset"], cuda["size"], cuda["sha256"])
        if variant == "cuda13" else RuntimeBundle(release)
        for variant, release in read_manifest(_MANIFEST).items()
    }


def select_bundle(host: HostCapabilities, bundles: dict[Variant, RuntimeBundle]) -> RuntimeBundle:
    version = host.engines.get("cuda", "0.0")
    match = re.fullmatch(r"(\d+)\.(\d+)", version)
    # CUDA minor-version compatibility: the cuda-13.5 build runs on any 13.x driver.
    if match is None or int(match[1]) < 13:
        host = host.model_copy(update={"gpus": tuple(gpu for gpu in host.gpus if gpu.backend != "cuda")})
    release = select_release(host, {variant: bundle.release for variant, bundle in bundles.items()})
    return bundles[release.variant]
