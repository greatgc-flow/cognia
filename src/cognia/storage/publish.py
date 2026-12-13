"""Durable publication of verified projection generations."""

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


def _expected_units(ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt) -> frozenset[str]:
    result = event.receipt.result
    data = result.get("data")
    ref = data.get("receipt_ref") if isinstance(data, dict) else None
    if (event.namespace != ctx.namespace or event.event_type != "CANONICAL_COMMITTED" or not event.target
            or type(event.canonical_rev) is not int or event.canonical_rev <= 0 or not _digest(event.digest)
            or not _digest(event.receipt.request_digest) or result.get("status") != "OK"
            or not isinstance(ref, dict) or ref.get("namespace") != ctx.namespace
            or ref.get("kind") != "receipt" or not ref.get("id") or ref.get("revision") != 1
            or data.get("canonical_rev") != event.canonical_rev or evidence.batch.source["namespace"] != ctx.namespace):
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


def _connect(path: Path, *, create: bool = True) -> sqlite3.Connection:
    for suffix in ("", "-wal", "-shm", "-journal"):
        _managed(path.with_name(path.name + suffix))
    target = path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
    conn = sqlite3.connect(target, uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _hash_file(path: Path) -> str:
    with _managed(path).open("r+b") as stream:
        os.fsync(stream.fileno())
        return file_digest(stream, "sha256").hexdigest()


def _sync_stage(root: Path, staged: StagedGeneration) -> None:
    directory = staged.lexical_path.parent
    for path in (directory, directory.parent, root):
        _sync_directory(path)


def _inventory(
    db: sqlite3.Connection, generation: str, evidence: EvidenceReceipt, units: frozenset[str],
) -> PublishResult:
    tables = db.execute("""
        SELECT count(*) FROM sqlite_schema WHERE name IN ('lexical_units', 'lexical_fts') AND type = 'table'
    """).fetchone()[0]
    if tables != 2:
        return PublishResult(generation, missing=units)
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
    """Stage a synthetic projection and publish its pointer under the scheduler guard."""

    def __init__(
        self, *, registered_roots: Mapping[tuple[str, str], Path], root_id: str,
        lease_guard: LeaseGuardPort, current_epoch: Callable[[], int],
        visible_refs: Callable[[AuthorityContext, tuple[RefV1, ...]], tuple[RefV1, ...]],
        now: Callable[[], datetime],
    ) -> None:
        self._roots = dict(registered_roots)
        self._root_id = root_id
        self._guard = lease_guard
        self._epoch = current_epoch
        self._visible = visible_refs
        self._now = now
        self._pins: dict[str, _Pin] = {}

    def _root(self, ctx: AuthorityContext, *, writer: bool = False) -> Path:
        if not ctx.actor_ref or not ctx.effective_scope_ids or (writer and ctx.role != "owner"):
            raise NotFound("Publication unavailable")
        configured = self._roots.get((ctx.namespace, self._root_id))
        if configured is None:
            raise NotFound("Publication unavailable")
        root = _managed(configured, directory=True).resolve(strict=True)
        marker = RegisteredRoots({(ctx.namespace, self._root_id): root}).read(ctx, self._root_id, _MARKER, 4097)
        if not marker or len(marker) > 4096:
            raise NotFound("Publication unavailable")
        return root

    @staticmethod
    def _initialize(root: Path) -> None:
        with closing(_connect(root / _STATE)) as conn:
            migrate(conn, MIGRATIONS)
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Publication requires SQLite WAL mode")

    def _allowed(self, ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> bool:
        return ctx.policy_epoch == self._epoch() and self._visible(ctx, refs) == refs

    @staticmethod
    def _staged(root: Path, generation: str, *, create: bool = False) -> StagedGeneration:
        projections = _managed(root / _PROJECTIONS, directory=True)
        if create:
            projections.mkdir(exist_ok=True)
        directory = _managed(projections / generation, directory=True)
        if create:
            directory.mkdir(exist_ok=True)
        return StagedGeneration(generation, directory / _LEXICAL)

    @staticmethod
    def _published(root: Path, namespace: str, generation: str) -> bool:
        with closing(_connect(root / _STATE, create=False)) as conn:
            return conn.execute("""
                SELECT 1 FROM publication_generation WHERE namespace = ? AND generation = ?
            """, (namespace, generation)).fetchone() is not None

    def current(self, ctx: AuthorityContext) -> str | None:
        root = self._root(ctx)
        if ctx.policy_epoch != self._epoch() or not _managed(root / _STATE).is_file():
            return None
        with closing(_connect(root / _STATE, create=False)) as conn:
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
        with closing(_connect(staged.lexical_path)) as db, db:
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
                with _managed(staged.lexical_path.with_name(name)).open("wb") as stream:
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
        with closing(_connect(staged.lexical_path, create=False)) as db, db:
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
        # A SQLite writer reservation keeps stage and repair off this generation until CAS completes.
        with closing(_connect(staged.lexical_path, create=False)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._published(root, ctx.namespace, generation):
                return result
            inventory = _inventory(db, generation, evidence, units)
            if inventory.missing or inventory.orphans:
                return inventory
            manifest = _manifest(root, staged, evidence)
            if manifest is None or not self._allowed(ctx, (evidence.batch.source,)):
                return result
            if before_cas is not None:
                before_cas()
            swapped = self._swap(root, ctx, event, generation, manifest, expected, lease)
        return PublishResult(generation, swapped=swapped)

    def _swap(
        self, root: Path, ctx: AuthorityContext, event: OutboxEvent, generation: str, manifest: str,
        expected: str | None, lease: Lease,
    ) -> bool:
        with ExitStack() as stack:
            try:
                stack.enter_context(self._guard.guard(lease))
            except ValueError as exc:
                if str(exc) in _LEASE_REJECTIONS:
                    return False
                raise
            with closing(_connect(root / _STATE, create=False)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                active = _active(conn, ctx.namespace)
                pointer, revision = active if active is not None else (None, 0)
                if pointer != expected or event.canonical_rev <= revision or ctx.policy_epoch != self._epoch():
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
        with closing(_connect(root / _STATE, create=False)) as conn:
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
            with closing(_connect(root / _STATE, create=False)) as conn:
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
                with closing(_connect(root / _STATE, create=False)) as conn:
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
        with closing(_connect(root / _STATE, create=False)) as conn:
            return tuple(row[0] for row in conn.execute("""
                SELECT canonical_rev FROM publication_quarantine WHERE namespace = ? ORDER BY canonical_rev
            """, (ctx.namespace,)))
