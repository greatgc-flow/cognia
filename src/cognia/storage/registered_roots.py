"""Read regular files from service-configured local roots."""

import os
import stat
from pathlib import Path
from typing import Mapping

from cognia.contracts.ports import CaptureContext, NotFound
from cognia.storage.faults import storage_fault


class RegisteredRoots:
    def __init__(self, roots: Mapping[tuple[str, str], Path]):
        self._roots = {key: root.resolve(strict=True) for key, root in roots.items()}

    def read(self, ctx: CaptureContext, root_id: str, relative_path: str, limit: int) -> bytes:
        root = self._roots.get((ctx.namespace, root_id))
        parts = relative_path.split("/")
        if root is None or any(
            not part or part in {".", ".."} or any(ch in '\\:*?"<>|' or ord(ch) < 32 for ch in part)
            for part in parts
        ):
            raise NotFound("Source not found.")
        try:
            if os.name == "nt":
                path = root.joinpath(*parts)
                if _reserved_windows_parts(parts):
                    raise NotFound("Source not found.")
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or not stat.S_ISREG(resolved.stat().st_mode):
                    raise NotFound("Source not found.")
                with resolved.open("rb") as stream:
                    if not _windows_handle_path(stream.fileno()).is_relative_to(root):
                        raise NotFound("Source not found.")
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise NotFound("Source not found.")
                    return stream.read(limit)

            return _read_posix(root, parts, limit)
        except (OSError, RuntimeError, ValueError) as exc:
            if storage_fault(exc):
                raise
            raise NotFound("Source not found.") from None


def _reserved_windows_parts(parts: list[str]) -> bool:
    if hasattr(os.path, "isreserved"):
        return any(os.path.isreserved(part) for part in parts)

    from pathlib import PureWindowsPath
    return any(part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() for part in parts)


def _windows_handle_path(fd: int) -> Path:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    final_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    final_path.restype = wintypes.DWORD
    handle = msvcrt.get_osfhandle(fd)
    size = final_path(handle, None, 0, 0)
    if not size:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_unicode_buffer(size)
    length = final_path(handle, buffer, size, 0)
    if not length:
        raise ctypes.WinError(ctypes.get_last_error())
    if length >= size:
        raise OSError("Unable to resolve opened file.")
    if buffer.value.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + buffer.value[8:])
    return Path(buffer.value.removeprefix("\\\\?\\"))


def _read_posix(root: Path, parts: list[str], limit: int) -> bytes:
    # Walk from the filesystem root using directory descriptors to prevent symlink swaps.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root.anchor, flags)
    try:
        for part in (*root.parts[1:], *parts[:-1]):
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise NotFound("Source not found.")
            return stream.read(limit)
    finally:
        os.close(directory)
