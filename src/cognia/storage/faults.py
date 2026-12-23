"""Classify immediate storage failures by their native error codes."""

import errno
import sqlite3
from typing import Literal


StorageFault = Literal["full", "io", "locked", "damaged"]

_WIN32: dict[int, StorageFault] = {
    39: "full", 112: "full",
    21: "io", 23: "io", 29: "io", 30: "io", 1117: "io",
    32: "locked", 33: "locked",
}
_SQLITE: dict[int, StorageFault] = {
    sqlite3.SQLITE_FULL: "full",
    sqlite3.SQLITE_IOERR: "io",
    sqlite3.SQLITE_BUSY: "locked",
    sqlite3.SQLITE_LOCKED: "locked",
    sqlite3.SQLITE_CORRUPT: "damaged",
    sqlite3.SQLITE_NOTADB: "damaged",
}
_SQLITE_FALLBACK: dict[str, StorageFault] = {
    "database or disk is full": "full",
    "disk I/O error": "io",
}
_SPACE_ERRNOS = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}


class QualifiedCaptureIOError(OSError):
    """An otherwise unclassified OS failure after capture path qualification."""


def storage_fault(exc: BaseException) -> StorageFault | None:
    if isinstance(exc, OSError):
        winerror = getattr(exc, "winerror", None)
        native = _WIN32.get(winerror) if isinstance(winerror, int) else None
        if native is not None:
            return native
        if exc.errno in _SPACE_ERRNOS:
            return "full"
        if exc.errno == errno.EIO:
            return "io"
    elif isinstance(exc, sqlite3.Error):
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int):
            return _SQLITE.get(code & 0xFF)
        if code is None and isinstance(exc, sqlite3.OperationalError):
            return _SQLITE_FALLBACK.get(str(exc))
    return None
