"""Durable publication of verified projection generations."""

import errno
import json
import os
import sqlite3
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from typing import BinaryIO, ContextManager
from uuid import uuid4

from cognia.compiler.spans import SpanBatch
from cognia.contracts.ports import AuthorityContext, Lease, LeaseGuardPort, NotFound, RefV1, StoredResult
from cognia.domain.anchors import InvalidAnchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.registered_roots import RegisteredRoots


_MARKER = ".cognia-root"
_STATE = "publication.sqlite"
_PROJECTIONS = "projections"
_LEXICAL = "lexical.sqlite"
_VIEWS = frozenset({"wiki.md", "dense.bin"})
_PIN_TTL = timedelta(minutes=1)
_LEASE_REJECTIONS = frozenset({"STALE_FENCE", "COMMITTED", "DEADLINE"})
_SQLITE_SIDECARS = ("-journal", "-wal", "-shm")


@dataclass(frozen=True)
class OutboxEvent:
    namespace: str
    canonical_rev: int
    event_type: str
    target: str
    digest: str
    receipt: StoredResult


@dataclass(frozen=True)
class EvidenceReceipt:
    batch: SpanBatch
    raw: bytes
    unit_ids: Mapping[int, str]
    files: Mapping[str, bytes]
    hashes: Mapping[str, str]


@dataclass(frozen=True)
class StagedGeneration:
    generation: str
    lexical_path: Path


@dataclass(frozen=True)
class PublishResult:
    generation: str
    swapped: bool = False
    missing: frozenset[str] = field(default_factory=frozenset)
    orphans: frozenset[str] = field(default_factory=frozenset)
    lexical_schema_valid: bool = True


@dataclass(frozen=True)
class _Pin:
    ctx: AuthorityContext
    generation: str
    expires: datetime


class _InvalidEvidence(ValueError):
    pass


def _digest(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _event_key(event: OutboxEvent) -> str:
    identity = (event.namespace, event.canonical_rev, event.event_type, event.target,
                event.digest, event.receipt.request_digest, event.receipt.result)
    return sha256(_json(identity).encode()).hexdigest()


def _lexical_receipt(evidence: EvidenceReceipt) -> str:
    batch = evidence.batch
    inventory = {
        "raw_hash": sha256(evidence.raw).hexdigest(), "parser_fp": batch.parser_fp,
        "units": sorted(evidence.unit_ids.items()),
        "spans": [[s.start_byte, s.end_byte, s.quote_hash, s.disposition, s.anchor] for s in batch.primary],
    }
    return sha256(_json(inventory).encode()).hexdigest()


def _expected_units(ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt) -> frozenset[str]:
    result = event.receipt.result
    data = result.get("data")
    ref = data.get("receipt_ref") if isinstance(data, dict) else None
    if (event.namespace != ctx.namespace or event.event_type != "CANONICAL_COMMITTED" or not event.target
            or type(event.canonical_rev) is not int or event.canonical_rev <= 0 or not _digest(event.digest)
            or not _digest(event.receipt.request_digest) or result.get("status") != "OK"
            or not isinstance(ref, dict) or ref.get("namespace") != ctx.namespace
            or ref.get("kind") != "receipt" or not ref.get("id") or ref.get("revision") != 1
            or type(data.get("canonical_rev")) is not int or data["canonical_rev"] != event.canonical_rev
            or evidence.batch.source["namespace"] != ctx.namespace):
        raise _InvalidEvidence("Invalid T3 publication input")
    if (evidence.files.keys() != _VIEWS or evidence.hashes.keys() != _VIEWS
            or any(sha256(body).hexdigest() != evidence.hashes[name] for name, body in evidence.files.items())):
        raise _InvalidEvidence("Invalid projection receipt")
    indexed = [span for span in evidence.batch.primary if span.disposition != "pending"]
    offsets = {span.start_byte for span in indexed}
    units = frozenset(evidence.unit_ids.values())
    if (evidence.unit_ids.keys() != offsets or len(units) != len(indexed)
            or any(not isinstance(unit, str) or not unit for unit in units)):
        raise _InvalidEvidence("Invalid lexical inventory")
    for span in indexed:
        anchor = span.anchor
        if (anchor is None or anchor["source"] != evidence.batch.source or anchor["start_byte"] != span.start_byte
                or anchor["end_byte"] != span.end_byte or anchor["quote_hash"] != span.quote_hash):
            raise _InvalidEvidence("Invalid lexical lineage")
    # The trusted T3 adapter supplies this synthetic binding independently of the projection worker.
    if data.get("publication") != {
        "target": event.target, "proposal_digest": event.digest, "source": evidence.batch.source,
        "hashes": {**evidence.hashes, "lexical": _lexical_receipt(evidence)},
    }:
        raise _InvalidEvidence("Evidence does not match T3 publication binding")
    return units


def _managed(path: Path, *, directory: bool = False) -> Path:
    """Reject aliases at service-managed components before opening them."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    is_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not is_type(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not directory and info.st_nlink != 1):
        raise NotFound("Publication path unavailable")
    return path


@contextmanager
def _windows_handle(
    path: Path, *, directory: bool = False, access: int = 0, create: bool = False, exclusive: bool = False,
) -> Iterator[int]:
    import ctypes
    from ctypes import wintypes
    from _winapi import CloseHandle, CreateFile, DuplicateHandle, GetCurrentProcess

    create_new, open_existing, open_always = 1, 3, 4
    open_reparse_point, backup_semantics = 0x00200000, 0x02000000
    share_read, share_write = 1, 2
    flags = open_reparse_point | (backup_semantics if directory else 0)
    share = share_read if directory else share_read | share_write
    # Omitting FILE_SHARE_DELETE keeps every opened pathname component in place.
    disposition = create_new if exclusive else open_always if create else open_existing
    handle = CreateFile(str(path), access, share, 0, disposition, flags, 0)
    try:
        attributes = (wintypes.DWORD * 2)()
        query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
        query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        query.restype = wintypes.BOOL
        file_attribute_tag_info = 9
        if not query(handle, file_attribute_tag_info, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (attributes[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(attributes[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory):
            raise NotFound("Publication path unavailable")
        if access:
            process = GetCurrentProcess()
            duplicate_same_access = 2
            yield DuplicateHandle(process, handle, process, 0, False, duplicate_same_access)
        else:
            yield handle
    finally:
        CloseHandle(handle)


@contextmanager
def _directory(path: Path) -> Iterator[int | None]:
    """Keep each component open without traversing links or reparse points."""
    with ExitStack() as stack:
        if os.name == "nt":
            current = Path(path.anchor)
            stack.enter_context(_windows_handle(current, directory=True))
            for part in path.parts[1:]:
                current /= part
                stack.enter_context(_windows_handle(current, directory=True))
            yield None
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(path.anchor, flags)
            stack.callback(os.close, fd)
            for part in path.parts[1:]:
                try:
                    fd = os.open(part, flags, dir_fd=fd)
                except NotADirectoryError as exc:
                    raise NotFound("Publication path unavailable") from exc
                stack.callback(os.close, fd)
            yield fd


@contextmanager
def _file_at(
    path: Path, parent: int | None, *, writable: bool = True, create: bool = False, exclusive: bool = False,
) -> Iterator[BinaryIO]:
    mode = os.O_RDWR if writable else os.O_RDONLY
    if parent is None:
        from msvcrt import open_osfhandle
        from _winapi import CloseHandle

        generic_read, generic_write, delete = 0x80000000, 0x40000000, 0x00010000
        access = generic_read | (generic_write if writable else 0) | (delete if exclusive else 0)
        with _windows_handle(path, access=access, create=create, exclusive=exclusive) as handle:
            try:
                fd = open_osfhandle(handle, mode | os.O_BINARY)
            except OSError:
                CloseHandle(handle)
                raise
    else:
        flags = mode | os.O_NOFOLLOW | os.O_NONBLOCK
        if create or exclusive:
            flags |= os.O_CREAT
        if exclusive:
            flags |= os.O_EXCL
        try:
            fd = os.open(path.name, flags, 0o600, dir_fd=parent)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise NotFound("Publication path unavailable") from exc
            raise
    with os.fdopen(fd, "r+b" if writable else "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise NotFound("Publication path unavailable")
        yield stream


@contextmanager
def _file(path: Path, *, writable: bool = True, create: bool = False) -> Iterator[BinaryIO]:
    with _directory(path.parent) as parent, _file_at(path, parent, writable=writable, create=create) as stream:
        yield stream


@contextmanager
def _database_lock(path: Path, parent: int | None) -> Iterator[None]:
    lock = path.with_name(path.name + ".lock")
    with _file_at(lock, parent, create=True) as stream:
        if parent is None:
            from msvcrt import LK_LOCK, LK_UNLCK, locking

            locking(stream.fileno(), LK_LOCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_UN, flock

            flock(stream.fileno(), LOCK_EX)
        try:
            yield
        finally:
            if parent is None:
                locking(stream.fileno(), LK_UNLCK, 1)
            else:
                flock(stream.fileno(), LOCK_UN)


def _reject_sidecars(path: Path, parent: int | None) -> None:
    for suffix in _SQLITE_SIDECARS:
        sidecar = path.with_name(path.name + suffix)
        try:
            with _file_at(sidecar, parent, writable=False):
                raise NotFound("Publication SQLite sidecars require recovery before opening")
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise NotFound("Publication SQLite sidecar unavailable") from exc


def _replace_open_file(stream: BinaryIO, destination: Path) -> None:
    import ctypes
    from ctypes import wintypes
    from msvcrt import get_osfhandle

    class RenameInfo(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
                    ("name_length", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]

    name = str(destination).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(max(ctypes.sizeof(RenameInfo), RenameInfo.name.offset + len(name) + 2))
    info = RenameInfo.from_buffer(buffer)
    info.flags = 1  # ReplaceIfExists
    info.name_length = len(name)
    ctypes.memmove(ctypes.addressof(buffer) + RenameInfo.name.offset, name, len(name))
    rename = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    rename.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    rename.restype = wintypes.BOOL
    if not rename(get_osfhandle(stream.fileno()), 3, buffer, ctypes.sizeof(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())


def _save_database(path: Path, parent: int | None, image: bytes) -> None:
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    created = False
    try:
        with _file_at(temporary, parent, exclusive=True) as stream:
            created = True
            stream.write(image)
            stream.flush()
            os.fsync(stream.fileno())
            if parent is None:
                _replace_open_file(stream, path)
            else:
                os.replace(temporary.name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            created = False
            if parent is not None:
                os.fsync(parent)
    finally:
        if created:
            try:
                if parent is None:
                    temporary.unlink()
                else:
                    os.unlink(temporary.name, dir_fd=parent)
            except FileNotFoundError:
                pass


@contextmanager
def _connect(path: Path, *, create: bool = True, writable: bool = False) -> Iterator[sqlite3.Connection]:
    """Open an anchored standalone image without letting SQLite resolve filesystem paths."""
    with _directory(path.parent) as parent, _database_lock(path, parent):
        _reject_sidecars(path, parent)
        with ExitStack() as files:
            try:
                main = files.enter_context(_file_at(path, parent, writable=False))
            except FileNotFoundError:
                if not create:
                    raise
                original = b""
            else:
                original = main.read()
            with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
                _reject_sidecars(path, parent)
                image = original
                # A clean, checkpointed legacy WAL image can be opened in rollback mode.
                if image.startswith(b"SQLite format 3\x00") and image[18:20] == b"\x02\x02":
                    image = image[:18] + b"\x01\x01" + image[20:]
                if image:
                    conn.deserialize(image)
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA temp_store=MEMORY")
                conn.execute("PRAGMA journal_mode=MEMORY")
                if not writable:
                    conn.execute("PRAGMA query_only=ON")
                yield conn
                if writable:
                    _reject_sidecars(path, parent)
                    committed = conn.serialize()
                    if committed != original:
                        files.close()  # Windows needs the destination handle closed for replacement.
                        _save_database(path, parent, committed)


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        with _directory(path) as fd:
            os.fsync(fd)


def _hash_file(path: Path) -> str:
    with _file(path) as stream:
        os.fsync(stream.fileno())
        return file_digest(stream, "sha256").hexdigest()


def _sync_stage(root: Path, staged: StagedGeneration) -> None:
    directory = staged.lexical_path.parent
    for path in (directory, directory.parent, root):
        _sync_directory(path)


def _inventory(
    db: sqlite3.Connection, generation: str, evidence: EvidenceReceipt, units: frozenset[str],
) -> PublishResult:
    tables = dict(db.execute("""
        SELECT name, type FROM pragma_table_list
        WHERE schema = 'main' AND name IN ('lexical_units', 'lexical_fts')
    """))
    if tables != {"lexical_units": "table", "lexical_fts": "virtual"}:
        return PublishResult(generation, missing=units, lexical_schema_valid=False)
    missing = LexicalIndex(db).verify(generation, evidence.batch, evidence.unit_ids)
    staged_units = {row[0] for row in db.execute(
        "SELECT unit_id FROM lexical_units WHERE generation = ?", (generation,),
    )}
    unlinked = {f"fts-row:{rowid}" for rowid, in db.execute("""
        SELECT f.rowid FROM lexical_fts AS f LEFT JOIN lexical_units AS u ON f.rowid = u.row_id
        WHERE u.row_id IS NULL
    """)}
    return PublishResult(generation, missing=frozenset(missing), orphans=frozenset((staged_units - units) | unlinked))


def _manifest(root: Path, staged: StagedGeneration, evidence: EvidenceReceipt) -> str | None:
    try:
        for name, digest in evidence.hashes.items():
            if _hash_file(staged.lexical_path.with_name(name)) != digest:
                return None
        lexical_hash = _hash_file(staged.lexical_path)
    except FileNotFoundError:
        return None
    _sync_stage(root, staged)
    files = {name: [digest, len(evidence.files[name])] for name, digest in evidence.hashes.items()}
    return _json({"source": evidence.batch.source, "lexical_hash": lexical_hash, "files": files})


def _active(conn: sqlite3.Connection, namespace: str) -> tuple[str, int] | None:
    return conn.execute("""
        SELECT p.generation, g.canonical_rev FROM publication_pointer AS p
        JOIN publication_generation AS g USING (namespace, generation) WHERE p.namespace = ?
    """, (namespace,)).fetchone()


class Publisher:
    """Stage a synthetic projection and publish its pointer under the scheduler guard.

    Visibility and policy writers must take visibility_guard before changing the
    state observed by visible_refs or current_epoch. Acquire it after the lease
    guard and before the publication writer transaction when locks are combined.
    """

    def __init__(
        self, *, registered_roots: Mapping[tuple[str, str], Path], root_id: str,
        lease_guard: LeaseGuardPort, current_epoch: Callable[[], int],
        visible_refs: Callable[[AuthorityContext, tuple[RefV1, ...]], tuple[RefV1, ...]],
        visibility_guard: Callable[[], ContextManager[None]],
        now: Callable[[], datetime],
    ) -> None:
        self._roots = dict(registered_roots)
        self._root_id = root_id
        self._guard = lease_guard
        self._epoch = current_epoch
        self._visible = visible_refs
        self._visibility_guard = visibility_guard
        self._now = now
        self._pins: dict[str, _Pin] = {}

    def _root(self, ctx: AuthorityContext, *, writer: bool = False) -> Path:
        if not ctx.actor_ref or not ctx.effective_scope_ids or (writer and ctx.role != "owner"):
            raise NotFound("Publication unavailable")
        configured = self._roots.get((ctx.namespace, self._root_id))
        if configured is None:
            raise NotFound("Publication unavailable")
        root = Path(os.path.abspath(configured))
        try:
            with _file(root / _MARKER, writable=False) as marker_file:
                marker = marker_file.read(4097)
        except OSError as exc:
            raise NotFound("Publication unavailable") from exc
        if not marker or len(marker) > 4096:
            raise NotFound("Publication unavailable")
        return root

    @staticmethod
    def _initialize(root: Path) -> None:
        with _connect(root / _STATE, writable=True) as conn:
            migrate(conn, MIGRATIONS)

    def _allowed(self, ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> bool:
        return ctx.policy_epoch == self._epoch() and self._visible(ctx, refs) == refs

    @staticmethod
    def _staged(root: Path, generation: str, *, create: bool = False) -> StagedGeneration:
        directory = root / _PROJECTIONS / generation
        for path in (directory.parent, directory):
            with _directory(path.parent) as parent:
                _managed(path, directory=True)
                if create:
                    try:
                        if parent is None:
                            path.mkdir()
                        else:
                            os.mkdir(path.name, dir_fd=parent)
                    except FileExistsError:
                        pass
                # Verify the opened directory even when another writer just created it.
                try:
                    with _directory(path):
                        pass
                except FileNotFoundError:
                    if create:
                        raise
                    break
        return StagedGeneration(generation, directory / _LEXICAL)

    @staticmethod
    def _published(root: Path, namespace: str, generation: str) -> bool:
        with _connect(root / _STATE, create=False) as conn:
            return conn.execute("""
                SELECT 1 FROM publication_generation WHERE namespace = ? AND generation = ?
            """, (namespace, generation)).fetchone() is not None

    def current(self, ctx: AuthorityContext) -> str | None:
        root = self._root(ctx)
        if ctx.policy_epoch != self._epoch() or not _managed(root / _STATE).is_file():
            return None
        with _connect(root / _STATE, create=False) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_schema WHERE name = 'publication_pointer'").fetchone():
                return None
            pointer = _active(conn, ctx.namespace)
        return None if pointer is None else pointer[0]

    def stage(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
        *, after_lexical_stage: Callable[[], None] | None = None,
    ) -> StagedGeneration:
        root = self._root(ctx, writer=True)
        _expected_units(ctx, event, evidence)
        if not self._allowed(ctx, (evidence.batch.source,)):
            raise NotFound("Publication unavailable")
        self._initialize(root)
        staged = self._staged(root, _event_key(event), create=True)
        with _connect(staged.lexical_path, writable=True) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._published(root, ctx.namespace, staged.generation):
                return staged
            try:
                LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, evidence.unit_ids)
            except InvalidAnchor as exc:
                raise _InvalidEvidence("Invalid lexical evidence") from exc
            if after_lexical_stage is not None:
                after_lexical_stage()
            for name, body in evidence.files.items():
                with _file(staged.lexical_path.with_name(name), create=True) as stream:
                    stream.truncate()
                    stream.write(body)
                    stream.flush()
                    os.fsync(stream.fileno())
        _sync_stage(root, staged)
        return staged

    def repair(self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt, *, only: Set[str]) -> None:
        root = self._root(ctx, writer=True)
        _expected_units(ctx, event, evidence)
        if not self._allowed(ctx, (evidence.batch.source,)):
            raise NotFound("Publication unavailable")
        staged = self._staged(root, _event_key(event))
        with _connect(staged.lexical_path, create=False, writable=True) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._published(root, ctx.namespace, staged.generation):
                raise ValueError("Published generation is immutable")
            LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, evidence.unit_ids, only=only)

    def publish(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
        *, expected: str | None, lease: Lease, before_cas: Callable[[], None] | None = None,
    ) -> PublishResult:
        root = self._root(ctx, writer=True)
        units = _expected_units(ctx, event, evidence)
        generation = _event_key(event)
        result = PublishResult(generation)
        if lease.task != event.target or ctx.policy_epoch != self._epoch():
            return result
        staged = self._staged(root, generation)
        if not _managed(staged.lexical_path).is_file() or self._published(root, ctx.namespace, generation):
            return result
        # Keep the image lock through CAS so stage and repair cannot change the verified generation.
        with _connect(staged.lexical_path, create=False) as db:
            if self._published(root, ctx.namespace, generation):
                return result
            inventory = _inventory(db, generation, evidence, units)
            if not inventory.lexical_schema_valid or inventory.missing or inventory.orphans:
                return inventory
            manifest = _manifest(root, staged, evidence)
            if manifest is None:
                return result
            if before_cas is not None:
                before_cas()
            swapped = self._swap(root, ctx, event, (evidence.batch.source,), generation, manifest, expected, lease)
        return PublishResult(generation, swapped=swapped)

    @contextmanager
    def _fenced_writer(self, root: Path, lease: Lease) -> Iterator[sqlite3.Connection | None]:
        with ExitStack() as stack:
            try:
                stack.enter_context(self._guard.guard(lease))
            except ValueError as exc:
                if str(exc) in _LEASE_REJECTIONS:
                    yield None
                    return
                raise
            # Ledger publishers use the same guard. Hold it through the authority commit.
            stack.enter_context(self._visibility_guard())
            with _connect(root / _STATE, create=False, writable=True) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn

    def _swap(
        self, root: Path, ctx: AuthorityContext, event: OutboxEvent, refs: tuple[RefV1, ...],
        generation: str, manifest: str, expected: str | None, lease: Lease,
    ) -> bool:
        with self._fenced_writer(root, lease) as conn:
            if conn is None:
                return False
            active = _active(conn, ctx.namespace)
            pointer, revision = active if active is not None else (None, 0)
            if pointer != expected or event.canonical_rev <= revision or not self._allowed(ctx, refs):
                return False
            conn.execute("INSERT INTO publication_generation VALUES (?, ?, ?, ?, ?, ?, ?)", (
                ctx.namespace, generation, event.canonical_rev, ctx.policy_epoch, lease.epoch, lease.fence, manifest,
            ))
            conn.execute("""
                INSERT INTO publication_pointer (namespace, generation) VALUES (?, ?)
                ON CONFLICT (namespace) DO UPDATE SET generation = excluded.generation
            """, (ctx.namespace, generation))
        return True

    @contextmanager
    def pin(self, ctx: AuthorityContext, generation: str | None) -> Iterator[str]:
        if generation is None or self.current(ctx) != generation:
            raise NotFound("Publication unavailable")
        token = uuid4().hex
        self._pins[token] = _Pin(ctx, generation, self._now() + _PIN_TTL)
        try:
            yield token
        finally:
            self._pins.pop(token, None)

    def read_pinned(self, ctx: AuthorityContext, token: str, name: str) -> bytes | None:
        pin = self._pins.get(token)
        if (pin is None or pin.ctx != ctx or self._now() >= pin.expires
                or ctx.policy_epoch != self._epoch() or name not in _VIEWS):
            return None
        root = self._root(ctx)
        with _connect(root / _STATE, create=False) as conn:
            manifest, = conn.execute("""
                SELECT manifest FROM publication_generation WHERE namespace = ? AND generation = ?
            """, (ctx.namespace, pin.generation)).fetchone()
        verified = json.loads(manifest)
        refs = (verified["source"],)
        if not self._allowed(ctx, refs):
            return None
        digest, size = verified["files"][name]
        roots = RegisteredRoots({(ctx.namespace, self._root_id): root})
        try:
            body = roots.read(ctx, self._root_id, f"{_PROJECTIONS}/{pin.generation}/{name}", size + 1)
        except NotFound:
            return None
        if (len(body) != size or sha256(body).hexdigest() != digest or not self._allowed(ctx, refs)
                or self._now() >= pin.expires or token not in self._pins):
            return None
        return body

    def process(
        self, ctx: AuthorityContext, batch: Iterable[tuple[OutboxEvent, EvidenceReceipt, Lease]],
    ) -> list[PublishResult]:
        root = self._root(ctx, writer=True)
        if ctx.policy_epoch != self._epoch():
            raise NotFound("Publication unavailable")
        self._initialize(root)
        results = []
        for event, evidence, lease in batch:
            if event.namespace != ctx.namespace or ctx.policy_epoch != self._epoch():
                raise NotFound("Publication unavailable")
            generation = _event_key(event)
            if lease.task != event.target:
                results.append(PublishResult(generation))
                continue
            with _connect(root / _STATE, create=False) as conn:
                quarantined = conn.execute("""
                    SELECT 1 FROM publication_quarantine WHERE namespace = ? AND event_key = ?
                """, (ctx.namespace, generation)).fetchone()
            if quarantined:
                results.append(PublishResult(generation))
                continue
            expected = self.current(ctx)
            try:
                self.stage(ctx, event, evidence)
            except _InvalidEvidence:
                with self._fenced_writer(root, lease) as conn:
                    if conn is not None and ctx.policy_epoch == self._epoch():
                        conn.execute("INSERT OR IGNORE INTO publication_quarantine VALUES (?, ?, ?)", (
                            ctx.namespace, generation, event.canonical_rev,
                        ))
                results.append(PublishResult(generation))
                continue
            results.append(self.publish(ctx, event, evidence, expected=expected, lease=lease))
        return results

    def quarantined(self, ctx: AuthorityContext) -> tuple[int, ...]:
        root = self._root(ctx, writer=True)
        if ctx.policy_epoch != self._epoch() or not _managed(root / _STATE).is_file():
            return ()
        with _connect(root / _STATE, create=False) as conn:
            return tuple(row[0] for row in conn.execute("""
                SELECT canonical_rev FROM publication_quarantine WHERE namespace = ? ORDER BY canonical_rev
            """, (ctx.namespace,)))
