"""Offline root relocation rehearsal (NM2 O4 slice 1).

Copies a verified SQLite authority into another root without activating it.
Every failure fails closed: lock contention, path escapes, unverified or
quarantined backups, and copy/replay/check errors leave no target DB behind.
"""

import os
import sqlite3
import stat
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from cognia.application import snapshot
from cognia.contracts.ports import AuthorityContext
from cognia.storage import backup
from cognia.storage import publish
from cognia.storage.deny import DenyLedgerView

_LOCK = ".portable.lock"
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_SIDECARS = ("", "-journal", "-wal", "-shm")


@dataclass(frozen=True)
class RelocationResult:
    relocated_path: Path
    activated: bool
    policy_epoch: int
    replayed_count: int
    preserved_ids: tuple[str, ...]
    pending_purges: int


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _check_entry(path: Path) -> None:
    """Reject a path with '..' or a symlink/reparse point at any existing component."""
    if ".." in path.parts:
        raise ValueError("ESCAPE_DENIED")
    for candidate in (path, *path.parents):
        info = _lstat(candidate)
        if info is None:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
            raise ValueError("ESCAPE_DENIED")


class RootLock:
    """Exclusive non-blocking lock on root/.portable.lock, released on exit."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._fd: int | None = None

    def __enter__(self) -> "RootLock":
        _check_entry(self._root)
        path = self._root / _LOCK
        _check_entry(path)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise ValueError("ROOT_BUSY") from None
        self._fd = fd
        return self

    def __exit__(self, *exc_info: object) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)


def _ids(conn: sqlite3.Connection) -> dict[str, frozenset]:
    return {
        "source_version": frozenset(conn.execute("SELECT source_id, revision FROM source_version").fetchall()),
        "deny_event": frozenset(conn.execute("SELECT event_id FROM deny_event").fetchall()),
        "ref_id": frozenset(conn.execute("SELECT ref_id FROM deny_suppression").fetchall()),
        "purge_intent": frozenset(
            conn.execute("SELECT event_id FROM purge_intent WHERE state = 'pending'").fetchall()
        ),
    }


def _remove_staged(path: Path) -> None:
    for suffix in _SIDECARS:
        try:
            os.unlink(str(path) + suffix)
        except FileNotFoundError:
            pass


def _open_sqlite(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    # Single reviewed SQLite producer for relocation rehearsal; paths are caller-validated roots.
    target = Path(path).as_uri() + "?mode=ro" if read_only else path
    return sqlite3.connect(target, uri=read_only, isolation_level=None)


def rehearse_relocation(
    ctx: AuthorityContext,
    *,
    source_root: Path,
    target_root: Path,
    db_name: str = publish._STATE,
    inventory: Mapping[str, object],
    objects: Mapping[str, bytes],
    read_ledger: Callable[[], Mapping[str, object] | None],
    deny_ledger: DenyLedgerView,
) -> RelocationResult:
    source_root, target_root = Path(source_root), Path(target_root)
    if (
        not isinstance(db_name, str)
        or db_name in ("", ".", "..")
        or "/" in db_name
        or "\\" in db_name
        or ".." in db_name.split(".")
    ):
        raise ValueError("ESCAPE_DENIED")
    _check_entry(source_root)
    _check_entry(target_root)
    if os.path.normcase(os.path.abspath(source_root)) == os.path.normcase(os.path.abspath(target_root)):
        raise ValueError("ESCAPE_DENIED")
    source_db = source_root / db_name
    target_db = target_root / db_name
    _check_entry(source_db)
    _check_entry(target_db)

    with RootLock(target_root):
        if not source_db.is_file():
            raise ValueError("UNVERIFIED")
        if target_db.exists() or any(os.path.lexists(str(target_db) + s) for s in _SIDECARS[1:]):
            raise ValueError("CONFLICT")

        verdict = snapshot.verify_backup(
            inventory=inventory, objects=objects, read_ledger=read_ledger, verify_only=True,
        )
        if verdict["quarantined"]:
            raise ValueError("QUARANTINED")
        if not verdict["verified"]:
            raise ValueError("UNVERIFIED")

        try:
            with closing(_open_sqlite(source_db, read_only=True)) as source:
                with closing(_open_sqlite(target_db)) as destination:
                    destination.execute("PRAGMA foreign_keys = ON")
                    backup.copy_sqlite_snapshot(source, destination)

            def connect() -> sqlite3.Connection:
                conn = _open_sqlite(target_db)
                conn.execute("PRAGMA foreign_keys = ON")
                return conn

            with closing(connect()) as conn:
                epoch = conn.execute(
                    "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,),
                ).fetchone()[0]
            receipts = backup.replay_deny_ledger(
                replace(ctx, policy_epoch=epoch), ledger=deny_ledger, connect=connect,
            )
            with closing(connect()) as conn, closing(_open_sqlite(source_db, read_only=True)) as src:
                if _ids(src) != _ids(conn):
                    raise ValueError("CONFLICT")
                preserved = sorted(str(row[0]) for row in conn.execute("SELECT event_id FROM deny_event"))
                pending = conn.execute("SELECT count(*) FROM purge_intent WHERE state = 'pending'").fetchone()[0]
                final_epoch = conn.execute(
                    "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,),
                ).fetchone()[0]
        except BaseException:
            _remove_staged(target_db)
            raise

    return RelocationResult(
        relocated_path=target_db,
        activated=False,
        policy_epoch=final_epoch,
        replayed_count=len(receipts),
        preserved_ids=tuple(preserved),
        pending_purges=pending,
    )
