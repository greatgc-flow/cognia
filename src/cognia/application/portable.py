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
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import uuid4

from cognia.application import snapshot
from cognia.contracts.ports import AuthorityContext
from cognia.storage import backup
from cognia.storage import publish
from cognia.storage.deny import DenyLedgerView, DenyReceipt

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


@dataclass(frozen=True)
class RootDoctorReport:
    root: Path
    healthy: bool
    lock_available: bool
    db_present: bool
    integrity_ok: bool
    policy_epoch: int | None
    pending_purges: int
    issues: tuple[str, ...]


def doctor_root(ctx: AuthorityContext, *, root: Path, db_name: str = publish._STATE) -> RootDoctorReport:
    """Inspect a relocated authority root without activating or modifying it."""
    root = Path(root)
    if (
        not isinstance(db_name, str)
        or db_name in ("", "..")
        or PureWindowsPath(db_name).name != db_name
        or PurePosixPath(db_name).name != db_name
    ):
        return RootDoctorReport(root, False, False, False, False, None, 0, ("ESCAPE_DENIED",))
    db_path = root / db_name
    acquiring_lock = False
    try:
        _check_entry(root)
        _check_entry(db_path)
        if _lstat(root) is None:
            return RootDoctorReport(root, False, False, False, False, None, 0, ("MISSING_DB",))
        acquiring_lock = True
        with RootLock(root, create=False):
            acquiring_lock = False
            if not db_path.is_file():
                return RootDoctorReport(root, False, True, False, False, None, 0, ("MISSING_DB",))
            try:
                # Immutable opens avoid sidecar writes but cannot replay journal data.
                for suffix in ("-journal", "-wal"):
                    sidecar = Path(f"{db_path}{suffix}")
                    _check_entry(sidecar)
                    info = _lstat(sidecar)
                    if info is not None and info.st_size:
                        raise sqlite3.DatabaseError("database requires journal inspection")
                with closing(_open_sqlite(db_path.absolute(), read_only=True, immutable=True)) as conn:
                    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        raise sqlite3.DatabaseError("integrity check failed")
                    row = conn.execute(
                        "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,),
                    ).fetchone()
                    if row is None or len(row) != 1 or not isinstance(row[0], int):
                        raise sqlite3.DatabaseError("namespace policy missing")
                    pending = conn.execute(
                        "SELECT count(*) FROM purge_intent WHERE state = 'pending'",
                    ).fetchone()[0]
            except sqlite3.DatabaseError:
                return RootDoctorReport(root, False, True, True, False, None, 0, ("INTEGRITY_FAILED",))
            return RootDoctorReport(root, True, True, True, True, row[0], pending, ())
    except ValueError as exc:
        if not acquiring_lock or exc.args != ("ROOT_BUSY",):
            issue = "ESCAPE_DENIED" if exc.args == ("ESCAPE_DENIED",) else "UNREADABLE_ROOT"
            return RootDoctorReport(root, False, False, False, False, None, 0, (issue,))
    except OSError:
        return RootDoctorReport(root, False, False, False, False, None, 0, ("UNREADABLE_ROOT",))
    try:
        db_present = db_path.is_file()
    except OSError:
        return RootDoctorReport(root, False, False, False, False, None, 0, ("UNREADABLE_ROOT",))
    return RootDoctorReport(root, False, False, db_present, False, None, 0, ("ROOT_BUSY",))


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
    """Lock root/.portable.lock without blocking, optionally probing only if it exists."""

    def __init__(self, root: Path, *, create: bool = True) -> None:
        self._root = Path(root)
        self._create = create
        self._fd: int | None = None

    def __enter__(self) -> "RootLock":
        _check_entry(self._root)
        path = self._root / _LOCK
        _check_entry(path)
        flags = os.O_RDWR | os.O_CREAT if self._create else os.O_RDWR
        try:
            fd = os.open(path, flags, 0o600)
        except FileNotFoundError:
            if self._create or not self._root.is_dir():
                raise
            # There is no existing lock holder to contend with.
            return self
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


def _open_sqlite(path: str | Path, *, read_only: bool = False, immutable: bool = False) -> sqlite3.Connection:
    # Single reviewed SQLite producer for relocation rehearsal; paths are caller-validated roots.
    query = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    target = Path(path).as_uri() + query if read_only else path
    return sqlite3.connect(target, uri=read_only, isolation_level=None)


def _replay(
    ctx: AuthorityContext,
    ledger: DenyLedgerView,
    connect: Callable[[], sqlite3.Connection],
) -> tuple[DenyReceipt, ...]:
    with closing(connect()) as conn:
        epoch = conn.execute(
            "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,),
        ).fetchone()[0]
    return backup.replay_deny_ledger(replace(ctx, policy_epoch=epoch), ledger=ledger, connect=connect)


def _replayed_source_ids(
    ctx: AuthorityContext, source: sqlite3.Connection, ledger: DenyLedgerView,
) -> dict[str, frozenset]:
    # Keep the private in-memory copy alive across the connections opened by replay.
    uri = f"file:portable-{uuid4().hex}?mode=memory&cache=shared"

    def connect() -> sqlite3.Connection:
        return sqlite3.connect(uri, uri=True, isolation_level=None)

    with closing(connect()) as reference:
        page_size = source.execute("PRAGMA page_size").fetchone()[0]
        reference.execute(f"PRAGMA page_size = {page_size}")
        backup.copy_sqlite_snapshot(source, reference)
        _replay(ctx, ledger, connect)
        return _ids(reference)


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
    if (
        not isinstance(db_name, str)
        or db_name in ("", "..")
        or PureWindowsPath(db_name).name != db_name
        or PurePosixPath(db_name).name != db_name
    ):
        raise ValueError("ESCAPE_DENIED")
    source_root, target_root = Path(source_root), Path(target_root)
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

            receipts = _replay(ctx, deny_ledger, connect)
            with closing(_open_sqlite(source_db, read_only=True)) as source:
                expected_ids = _replayed_source_ids(ctx, source, deny_ledger) if receipts else _ids(source)
            with closing(connect()) as conn:
                if expected_ids != _ids(conn):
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
