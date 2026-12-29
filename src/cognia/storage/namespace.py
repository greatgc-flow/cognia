"""PROVISIONAL O-C startup for a service-owned namespace."""

import errno
import os
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from os import fsync
from pathlib import Path
from threading import Lock
from types import MappingProxyType

from cognia.contracts.ports import NotFound
from cognia.storage import capture, publish
from cognia.storage.capture import SQLiteCaptureStore, initialize_capture
from cognia.storage.faults import storage_fault
from cognia.storage.migrations import MIGRATIONS, migrate


_LEGACY = "capture.sqlite"
_TABLES = ("raw_object", "capture_raw_stage", "source", "source_version", "capture_receipt", "outbox")
_UNAVAILABLE = "Namespace storage unavailable"
# PROVISIONAL O-C: provision once under the service identity, outside import roots.
_REGISTRY = Path.home() / ".cognia" / "namespaces"


def _directory(path: Path) -> Path:
    if not path.is_absolute() or ".." in path.parts:
        raise NotFound(_UNAVAILABLE)
    with publish._directory(path):
        return path.resolve(strict=True)


def _planned_directory(path: Path) -> tuple[Path, list[Path]]:
    """Resolve only the existing prefix, without traversing aliases."""
    missing = []
    while True:
        try:
            current = _directory(path)
            break
        except FileNotFoundError:
            if path == path.parent:
                raise
            missing.append(path.name)
            path = path.parent
    pending = []
    for name in reversed(missing):
        current /= name
        pending.append(current)
    return current, pending


def _provision(pending: list[Path]) -> None:
    for child in pending:
        with publish._directory(child.parent):
            publish._qualify_tree(child.parent, root=child)
            try:
                child.mkdir(mode=0o700)
            except FileExistsError:
                # Qualify components created by a concurrent startup below.
                pass
            with publish._directory(child):
                publish._qualify_tree(child)


def prepare_data_root(path: Path) -> Path:
    """Qualify storage before any artifact adapter can create files."""
    root, pending = _planned_directory(path)
    _provision(pending)
    with publish._directory(root):
        publish._qualify_tree(root)
    return root


def _registration(
    namespace: str, authorities: Iterable[tuple[str, Path]],
    imports: Mapping[tuple[str, str], Path], legacy: Path | None,
) -> Path:
    entries = tuple(authorities)
    paths = dict(entries)
    if not namespace or len(paths) != len(entries) or namespace not in paths:
        raise NotFound(_UNAVAILABLE)
    roots = {key: _directory(path) for key, path in imports.items()}
    registry, pending = _planned_directory(_REGISTRY)
    if any(registry.is_relative_to(root) or root.is_relative_to(registry) for root in roots.values()):
        raise NotFound(_UNAVAILABLE)
    registered: dict[str, Path] = {}
    for key, path in paths.items():
        if not key or path.name != publish._STATE:
            raise NotFound(_UNAVAILABLE)
        root = _directory(path.parent)
        if root in registered.values() or any(
            root.is_relative_to(other) or other.is_relative_to(root) for other in roots.values()
        ):
            raise NotFound(_UNAVAILABLE)
        registered[key] = root
    if legacy is not None and not any(
        ns == namespace and legacy == root / _LEGACY for (ns, _), root in roots.items()
    ):
        raise NotFound(_UNAVAILABLE)
    if pending:
        with publish._directory(registered[namespace]):
            publish._qualify_tree(registered[namespace])
            _provision(pending)
    return registered[namespace] / publish._STATE


class NamespaceBusy(NotFound):
    """Another owner holds a nonblocking namespace lock."""


class NamespaceMoved(NotFound):
    """A valid evidence binding selects a different authority location."""


class InconsistentMove(ValueError):
    """The previous location does not match the evidence claim."""


def _lock(stack: ExitStack, root: Path, name: str = ".namespace.lock") -> None:
    stack.enter_context(publish._directory(root))
    publish._qualify_tree(root)
    path = root / name
    if publish._managed_exists(path):
        publish._qualify(path, directory=False)
    stream = stack.enter_context(publish._file(path, create=True))
    publish._qualify(path, directory=False)
    # Nonblocking, process-independent lock released by closing the file.
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
            raise NamespaceBusy(_UNAVAILABLE) from exc
        raise


def _digest(path: Path) -> bytes:
    publish._qualify(path, directory=False)
    with publish._file(path, writable=False) as stream:
        digest = stream.read(33)
    if len(digest) != 32:
        raise NotFound(_UNAVAILABLE)
    return digest


def _binding(path: Path, value: str) -> bool:
    """Check an immutable binding under its OS lock. Fail closed on torn writes."""
    if not publish._managed_exists(path):
        return False
    if _digest(path) != sha256(value.encode()).digest():
        raise NotFound(_UNAVAILABLE)
    return True


def _record(path: Path, value: str) -> None:
    stage = path.with_name(path.name + ".new")
    if publish._managed_exists(stage):
        publish._qualify(stage, directory=False)
    with publish._file(stage, create=True) as stream:
        publish._qualify(stage, directory=False)
        stream.seek(0)
        stream.truncate()
        digest = sha256(value.encode()).digest()
        written = stream.write(digest)
        stream.flush()
        if written != len(digest) or stream.seek(0, os.SEEK_END) != len(digest):
            raise OSError(errno.EIO, "Incomplete namespace binding write")
        fsync(stream.fileno())
    os.replace(stage, path)
    publish._sync_directory(path.parent)


def _check_authority_namespace(db: sqlite3.Connection, namespace: str) -> None:
    """Inspect the installed schema before binding a pre-migration authority."""
    tables = db.execute(
        "SELECT t.name FROM sqlite_master AS t, pragma_table_info(t.name) AS c "
        "WHERE t.type='table' AND c.name='namespace' COLLATE NOCASE"
    )
    for (name,) in tables:
        quoted = name.replace('"', '""')
        if db.execute(
            f'SELECT 1 FROM main."{quoted}" WHERE namespace IS NOT ? LIMIT 1', (namespace,)
        ).fetchone():
            raise NotFound(_UNAVAILABLE)


def _claim(stack: ExitStack, namespace: str, path: Path, import_ledger: Path | None) -> None:
    key = sha256(namespace.encode()).hexdigest()
    _lock(stack, path.parent)
    _lock(stack, _REGISTRY, key + ".lock")
    forward = _REGISTRY / (key + ".binding")
    reverse = path.parent / ".namespace.binding"
    location = os.path.normcase(str(path))
    # The web used to claim the data root itself; any other namespace takes that folder over.
    old = None
    if not namespace.startswith(("lab:", "lab2:")):
        old = sha256(("lab:" + os.path.normcase(str(path.parent))).encode())
    adopting = old is not None and publish._managed_exists(reverse) and _digest(reverse) == old.digest()
    bound = not adopting and _binding(reverse, namespace)
    registered = publish._managed_exists(forward)
    if registered and _digest(forward) != sha256(location.encode()).digest():
        if old is not None:
            raise NamespaceMoved(_UNAVAILABLE)
        raise NotFound(_UNAVAILABLE)
    # Both ledgers are read before the first binding write. The namespace locks stay held for the caller.
    if import_ledger is not None:
        publish.refuse_newer(import_ledger)
    if not registered or not bound:
        if publish._managed_exists(path):
            with publish._inspect(path) as existing:
                _check_authority_namespace(existing, namespace)
        # The forward record alone reserves both names. Serialize new claims
        # while scanning for a prior owner, including interrupted startups.
        with ExitStack() as claims:
            _lock(claims, _REGISTRY, ".claims.lock")
            target = sha256(location.encode()).digest()
            for entry in _REGISTRY.iterdir():
                if old is not None and entry.name == old.hexdigest() + ".binding":
                    continue
                if entry != forward and entry.suffix == ".binding":
                    if _digest(publish._managed(entry)) == target:
                        raise NotFound(_UNAVAILABLE)
            publish.refuse_newer(path)
            if not registered:
                _record(forward, location)
    else:
        publish.refuse_newer(path)  # the migration would refuse too, but merge an existing WAL into the ledger
    if not bound:
        _record(reverse, namespace)


def _existing_digest(path: Path) -> bytes | None:
    return _digest(path) if publish._managed_exists(path) else None


@contextmanager
def prepare_rebind(
    name: str, authority: Path, imports: Mapping[tuple[str, str], Path], old_service: Path | None,
) -> Iterator[Callable[[], bool]]:
    """Check both claims under lock and defer binding changes until configuration is ready."""
    with ExitStack() as locks:
        authority = _registration(name, [(name, authority)], imports, None)
        targets = [(name, authority, old_service / authority.name if old_service is not None else None)]
        lab = authority.parent / "lab"
        old_lab_name = None
        if old_service is not None and publish._managed_exists(lab, directory=True):
            lab = _directory(lab)
            if publish._managed_exists(lab / ".namespace.binding"):
                old_lab_name = "lab2:" + os.path.normcase(str(old_service))
                lab_name = "lab2:" + os.path.normcase(str(authority.parent))
                targets.append((lab_name, lab / publish._STATE, old_service / "lab" / publish._STATE))
        for target_name, path, _ in targets:
            _lock(locks, path.parent)
            _lock(locks, _REGISTRY, sha256(target_name.encode()).hexdigest() + ".lock")
        _lock(locks, _REGISTRY, ".claims.lock")
        records = []
        for target_name, path, previous in targets:
            key = sha256(target_name.encode())
            forward = _REGISTRY / (key.hexdigest() + ".binding")
            reverse = path.parent / ".namespace.binding"
            location = os.path.normcase(str(path))
            wanted = sha256(location.encode()).digest()
            current, owner = _existing_digest(forward), _existing_digest(reverse)
            exists = publish._managed_exists(path)
            if exists:
                with publish._connect(path, create=False) as db:
                    _check_authority_namespace(db, target_name)
            if target_name == name:
                if owner not in (None, key.digest()):
                    raise NotFound(_UNAVAILABLE)
                if previous is not None and current != wanted:
                    old_digest = sha256(os.path.normcase(str(previous)).encode()).digest()
                    if current != old_digest and (current is not None or owner is not None or exists):
                        raise InconsistentMove(_UNAVAILABLE)
            else:
                assert old_lab_name is not None and previous is not None
                old_key = sha256(old_lab_name.encode())
                old_forward = _REGISTRY / (old_key.hexdigest() + ".binding")
                old_location = sha256(os.path.normcase(str(previous)).encode()).digest()
                if current not in (None, wanted) or (
                    owner != key.digest() and
                    (owner != old_key.digest() or _existing_digest(old_forward) != old_location)
                ):
                    raise NotFound(_UNAVAILABLE)
            for record in _REGISTRY.iterdir():
                if (record != forward and record.suffix == ".binding"
                        and _digest(publish._managed(record)) == wanted):
                    raise NotFound(_UNAVAILABLE)
            if current != wanted:
                records.append((forward, location))
            if owner != key.digest():
                records.append((reverse, target_name))

        def commit() -> bool:
            for path, value in records:
                _record(path, value)
            return bool(records)

        yield commit


def _check_import_target(db: sqlite3.Connection) -> None:
    # Publication-only authorities may predate the capture schema.
    tables = {row[0].lower() for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in (*_TABLES, "namespace_import"):
        if table in tables and db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise NotFound(_UNAVAILABLE)


def _check_legacy(path: Path) -> None:
    """Only accept an offline, checkpointed, privately controlled legacy file."""
    publish._qualify_tree(path.parent)
    publish._qualify(publish._managed(path), directory=False)
    for suffix in ("-wal", "-shm", "-journal"):
        if publish._managed_exists(path.with_name(path.name + suffix)):
            raise NotFound(_UNAVAILABLE)


@contextmanager
def _legacy_reader(path: Path) -> Iterator[sqlite3.Connection]:
    _check_legacy(path)
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with publish._file(path, writable=False), closing(sqlite3.connect(uri, uri=True)) as old:
        old.execute("PRAGMA trusted_schema=OFF")
        yield old


def _capture_columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in db.execute(f"PRAGMA table_info({table})")]


def _preflight_legacy(path: Path) -> None:
    """Read the projected copy rows before creating an authority or recording intent."""
    with closing(sqlite3.connect(":memory:")) as schema:
        schema.executescript(capture._SCHEMA)
        try:
            with _legacy_reader(path) as old:
                for table in _TABLES:
                    columns = _capture_columns(schema, table)
                    for _ in old.execute(f"SELECT {', '.join(columns)} FROM {table}"):
                        pass
        except sqlite3.DatabaseError as exc:
            raise NotFound(_UNAVAILABLE) from exc


def _upgrade(db: sqlite3.Connection, namespace: str, path: Path) -> None:
    with _legacy_reader(path) as old, db:
        db.execute("BEGIN IMMEDIATE")
        _check_import_target(db)
        for table in _TABLES:
            columns = _capture_columns(db, table)
            rows = old.execute(f"SELECT {', '.join(columns)} FROM {table}")
            params = ", ".join("?" for _ in columns)
            db.executemany(f"INSERT INTO {table} VALUES ({params})", rows)
            if "namespace" in columns and db.execute(
                f"SELECT 1 FROM {table} WHERE namespace != ? LIMIT 1", (namespace,)
            ).fetchone():
                raise NotFound(_UNAVAILABLE)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise NotFound(_UNAVAILABLE)
        db.execute("INSERT INTO namespace_import VALUES (1, ?)", (str(path),))


class _Namespace:
    purposes = MappingProxyType({
        publish._STATE: "authority", publish._LEXICAL: "projection", _LEGACY: "legacy_capture",
        "SQLiteJobStore": "jobs", "LeaseStore": "leases",
        "jobs.sqlite3": "jobs", "lease.sqlite3": "leases",
        "artifacts.sqlite3": "artifacts", ":memory:": "ranking",
    })

    def __init__(self, namespace: str, path: Path, stack: ExitStack):
        self._path = path
        self._stack = stack
        self._guard = Lock()
        self._active = True
        self._users = 0
        self.capture = SQLiteCaptureStore(lambda: self.connect("authority"), namespace=namespace)

    def _close(self) -> None:
        with self._guard:
            self._active = False
            if not self._users:
                self._stack.close()

    @contextmanager
    def connect(self, purpose: str) -> Iterator[sqlite3.Connection]:
        with self._guard:
            if not self._active or purpose != self.purposes[self._path.name]:
                raise NotFound(_UNAVAILABLE)
            self._users += 1
        try:
            with publish._connect(self._path, create=False) as db:
                yield db
        finally:
            # Retain the OS lock until even an overlapping operation has closed.
            with self._guard:
                self._users -= 1
                if not self._active and not self._users:
                    self._stack.close()


@contextmanager
def open_namespace(
    namespace: str, *, authorities: Iterable[tuple[str, Path]],
    import_roots: Mapping[tuple[str, str], Path], legacy_capture: Path | None = None,
    import_ledger: Path | None = None,
) -> Iterator[_Namespace]:
    """Own the namespace until exit. A newer authority or `import_ledger` is refused before any write."""
    with ExitStack() as stack:
        try:
            path = _registration(namespace, authorities, import_roots, legacy_capture)
            _claim(stack, namespace, path, import_ledger)
            # Record intent before even creating the database. Completion belongs
            # to the copy transaction, so no post-commit cleanup is required.
            intent = path.parent / ".capture-import"
            if legacy_capture is not None and not _binding(intent, str(legacy_capture)):
                _preflight_legacy(legacy_capture)
                publish.refuse_newer(path)
                if publish._managed_exists(path):
                    with publish._connect(path, create=False) as existing:
                        _check_import_target(existing)
                _record(intent, str(legacy_capture))
            with publish._connect(path) as db:
                migrate(db, MIGRATIONS)
                initialize_capture(db)
                db.execute(
                    "CREATE TABLE IF NOT EXISTS namespace_import ("
                    "id INTEGER PRIMARY KEY CHECK(id=1), source TEXT NOT NULL)"
                )
                completed = db.execute("SELECT source FROM namespace_import WHERE id=1").fetchone()
                if completed:
                    if not _binding(intent, completed[0]):
                        raise NotFound(_UNAVAILABLE)
                elif legacy_capture is not None:
                    _upgrade(db, namespace, legacy_capture)
                elif publish._managed_exists(intent):
                    raise NotFound(_UNAVAILABLE)
        except OSError as exc:
            if storage_fault(exc):
                raise
            raise NotFound(_UNAVAILABLE) from exc
        owner = _Namespace(namespace, path, stack.pop_all())
    try:
        yield owner
    finally:
        owner._close()
