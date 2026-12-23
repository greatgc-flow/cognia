"""SQLite raw object staging, source versions, capture receipts and outbox."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256 as hash_bytes
from pathlib import Path
from typing import BinaryIO, Callable, ContextManager, Iterator
from uuid import uuid4

from cognia.contracts.ports import (
    CaptureContext,
    CaptureEvent,
    IdempotencyConflict,
    NotFound,
    RefV1,
    SourceOrigin,
    SourceVersion,
    StoredResult,
)
_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS raw_object (
    namespace TEXT NOT NULL,
    scope_ids TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL CHECK (size = length(content)),
    content BLOB NOT NULL,
    PRIMARY KEY (namespace, scope_ids, sha256)
);
CREATE TABLE IF NOT EXISTS capture_raw_stage (
    namespace TEXT NOT NULL,
    scope_ids TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    active_attempts INTEGER NOT NULL CHECK (active_attempts >= 0),
    PRIMARY KEY (namespace, scope_ids, sha256),
    FOREIGN KEY (namespace, scope_ids, sha256) REFERENCES raw_object(namespace, scope_ids, sha256)
);
CREATE TABLE IF NOT EXISTS source (
    source_id TEXT PRIMARY KEY NOT NULL,
    namespace TEXT NOT NULL,
    scope_ids TEXT NOT NULL,
    origin_kind TEXT NOT NULL,
    root_id TEXT NOT NULL,
    origin_key TEXT NOT NULL,
    UNIQUE (namespace, scope_ids, origin_kind, root_id, origin_key),
    UNIQUE (source_id, namespace, scope_ids)
);
CREATE TABLE IF NOT EXISTS source_version (
    source_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    namespace TEXT NOT NULL,
    scope_ids TEXT NOT NULL,
    raw_hash TEXT NOT NULL,
    captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (source_id, revision),
    FOREIGN KEY (source_id, namespace, scope_ids) REFERENCES source(source_id, namespace, scope_ids),
    FOREIGN KEY (namespace, scope_ids, raw_hash) REFERENCES raw_object(namespace, scope_ids, sha256)
);
CREATE INDEX IF NOT EXISTS source_version_raw ON source_version(namespace, scope_ids, raw_hash);
CREATE TABLE IF NOT EXISTS capture_receipt (
    receipt_id TEXT PRIMARY KEY NOT NULL,
    namespace TEXT NOT NULL,
    actor TEXT NOT NULL,
    operation TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_revision INTEGER NOT NULL,
    result_json TEXT NOT NULL,
    FOREIGN KEY (source_id, source_revision) REFERENCES source_version(source_id, revision),
    UNIQUE (actor, namespace, operation, idempotency_key)
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id INTEGER PRIMARY KEY,
    event_type TEXT NOT NULL,
    job_id TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    source_revision INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (source_id, source_revision) REFERENCES source_version(source_id, revision),
    UNIQUE (event_type, source_id, source_revision)
);
COMMIT;
"""
_INSERT_RAW = (
    "INSERT INTO raw_object VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT(namespace, scope_ids, sha256) DO NOTHING"
)
_STAGE_KEY = "namespace = ? AND scope_ids = ? AND sha256 = ?"


def _read_raw(sha256: str, stream: BinaryIO, size: int) -> bytes:
    if size < 0:
        raise ValueError("Invalid raw object size.")
    raw = stream.read(size + 1)
    if len(raw) != size or hash_bytes(raw).hexdigest() != sha256:
        raise ValueError("Raw object size or digest mismatch.")
    return raw


# Refs per resolve_sources statement: 2 + 2 * 400 parameters stays below SQLite's oldest limit of 999.
_RESOLVE_CHUNK = 400


def _scope(ctx: CaptureContext) -> tuple[str, str]:
    return ctx.namespace, json.dumps(sorted(set(ctx.effective_scope_ids)), separators=(",", ":"))


def _ref(namespace: str, kind: str, key: str, revision: int = 1) -> RefV1:
    return {"namespace": namespace, "kind": kind, "id": key, "revision": revision}


def initialize_capture(connection: sqlite3.Connection) -> None:
    """Install the version-zero baseline on an idle startup connection."""
    if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        raise RuntimeError("Capture authority requires SQLite WAL mode.")
    connection.executescript(_SCHEMA)


class SQLiteCaptureStore:
    def __init__(
        self, path: Path | Callable[[], ContextManager[sqlite3.Connection]], *,
        namespace: str | None = None,
    ):
        self._namespace = namespace
        if callable(path):
            self._connect = path
            return
        # Standalone compatibility for legacy databases.
        self.path = path.resolve()
        self._connect = self._standalone
        with self._connect() as connection:
            initialize_capture(connection)

    @contextmanager
    def _standalone(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection

    def _check_namespace(self, ctx: CaptureContext) -> None:
        if self._namespace is not None and ctx.namespace != self._namespace:
            raise NotFound("Capture unavailable.")

    @contextmanager
    def unit_of_work(self, ctx: CaptureContext) -> Iterator["SQLiteCaptureUnitOfWork"]:
        self._check_namespace(ctx)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            unit = SQLiteCaptureUnitOfWork(connection, ctx)
            try:
                yield unit
            finally:
                unit.rollback()

    def put(self, ctx: CaptureContext, sha256: str, stream: BinaryIO, size: int) -> RefV1:
        self._check_namespace(ctx)
        raw = _read_raw(sha256, stream, size)
        key = (*_scope(ctx), sha256)
        with self._raw_transaction() as connection:
            connection.execute(_INSERT_RAW, (*key, size, raw))
            connection.execute(f"DELETE FROM capture_raw_stage WHERE {_STAGE_KEY}", key)
        return _ref(ctx.namespace, "raw", sha256)

    @contextmanager
    def _raw_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    @contextmanager
    def stage_capture(self, ctx: CaptureContext, sha256: str, stream: BinaryIO, size: int) -> Iterator[RefV1]:
        self._check_namespace(ctx)
        raw = _read_raw(sha256, stream, size)
        key = (*_scope(ctx), sha256)
        # Track only objects newly inserted by capture. Durable existing objects are retained.
        with self._raw_transaction() as connection:
            if connection.execute(_INSERT_RAW, (*key, size, raw)).rowcount:
                connection.execute("INSERT INTO capture_raw_stage VALUES (?, ?, ?, 1)", key)
            else:
                connection.execute(
                    f"UPDATE capture_raw_stage SET active_attempts = active_attempts + 1 WHERE {_STAGE_KEY}", key,
                )
        try:
            yield _ref(ctx.namespace, "raw", sha256)
        except IdempotencyConflict:
            self._release_unused_stage(key)
            raise
        except BaseException:
            # Retain bytes for retry after an authority failure.
            with self._raw_transaction() as connection:
                connection.execute(f"DELETE FROM capture_raw_stage WHERE {_STAGE_KEY}", key)
            raise
        else:
            self._release_unused_stage(key)

    def _release_unused_stage(self, key: tuple[str, str, str]) -> None:
        with self._raw_transaction() as connection:
            remaining = connection.execute(
                f"UPDATE capture_raw_stage SET active_attempts = active_attempts - 1 WHERE {_STAGE_KEY} "
                "RETURNING active_attempts", key,
            ).fetchone()
            if remaining == (0,):
                connection.execute(f"DELETE FROM capture_raw_stage WHERE {_STAGE_KEY}", key)
                connection.execute(
                    f"DELETE FROM raw_object WHERE {_STAGE_KEY} AND NOT EXISTS ("
                    "SELECT 1 FROM source_version WHERE namespace = ? AND scope_ids = ? AND raw_hash = ?)",
                    (*key, *key),
                )

    def get(self, ctx: CaptureContext, ref: RefV1, byte_range: tuple[int, int] | None) -> bytes:
        if ref["namespace"] != ctx.namespace or ref["kind"] != "raw" or ref["revision"] != 1:
            raise NotFound("Raw object not found.")
        self._check_namespace(ctx)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT content FROM raw_object WHERE namespace = ? AND scope_ids = ? AND sha256 = ?",
                (*_scope(ctx), ref["id"]),
            ).fetchone()
        if row is None:
            raise NotFound("Raw object not found.")
        raw = row[0]
        if byte_range is None:
            return raw
        start, end = byte_range
        if not 0 <= start <= end <= len(raw):
            raise ValueError("Invalid raw object byte range.")
        return raw[start:end]

    def verify(self, ctx: CaptureContext, ref: RefV1) -> str:
        digest = hash_bytes(self.get(ctx, ref, None)).hexdigest()
        if digest != ref["id"]:
            raise ValueError("Stored raw object digest mismatch.")
        return digest

    def resolve_source(self, ctx: CaptureContext, ref: RefV1) -> SourceVersion:
        if ref["namespace"] != ctx.namespace or ref["kind"] != "source_version":
            raise NotFound("Source version not found.")
        self._check_namespace(ctx)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT s.origin_kind, s.root_id, s.origin_key, v.raw_hash FROM source_version AS v "
                "JOIN source AS s USING (source_id) WHERE v.namespace = ? AND v.scope_ids = ? "
                "AND v.source_id = ? AND v.revision = ?",
                (*_scope(ctx), ref["id"], ref["revision"]),
            ).fetchone()
        if row is None:
            raise NotFound("Source version not found.")
        kind, root_id, key, digest = row
        return SourceVersion(ref.copy(), SourceOrigin(kind, root_id, key), _ref(ctx.namespace, "raw", digest))

    def resolve_sources(self, ctx: CaptureContext, refs: tuple[RefV1, ...]) -> dict[tuple, SourceVersion]:
        """Resolve many refs in one connection; equals `resolve_source` per ref, leaving out the refs it refuses.

        The result is keyed by (namespace, kind, id, revision).
        """
        wanted: dict[tuple, RefV1] = {}
        for ref in refs:
            if ref["namespace"] == ctx.namespace and ref["kind"] == "source_version":
                wanted.setdefault((ref["namespace"], ref["kind"], ref["id"], ref["revision"]), ref)
        if not wanted:
            return {}
        self._check_namespace(ctx)
        found: dict[tuple, SourceVersion] = {}
        keys = list(wanted)
        with self._connect() as connection:
            for start in range(0, len(keys), _RESOLVE_CHUNK):
                chunk = keys[start:start + _RESOLVE_CHUNK]
                rows = connection.execute(
                    "SELECT v.source_id, v.revision, s.origin_kind, s.root_id, s.origin_key, v.raw_hash "
                    "FROM source_version AS v JOIN source AS s USING (source_id) "
                    "WHERE v.namespace = ? AND v.scope_ids = ? AND (v.source_id, v.revision) IN (VALUES "
                    + ",".join("(?,?)" for _ in chunk) + ")",
                    (*_scope(ctx), *(value for key in chunk for value in (key[2], key[3]))),
                ).fetchall()
                for source_id, revision, kind, root_id, key, digest in rows:
                    ref = wanted.get((ctx.namespace, "source_version", source_id, revision))
                    if ref is not None:
                        found[(ctx.namespace, "source_version", source_id, revision)] = SourceVersion(
                            ref.copy(), SourceOrigin(kind, root_id, key), _ref(ctx.namespace, "raw", digest))
        return found


@dataclass(frozen=True)
class _CapturePlan:
    source_ref: RefV1
    origin: SourceOrigin
    raw_hash: str
    new_source: bool
    new_revision: bool


class SQLiteCaptureUnitOfWork:
    def __init__(self, connection: sqlite3.Connection, ctx: CaptureContext):
        self.connection = connection
        self.ctx = ctx

    def lookup_idempotency(self, scope: tuple[str, str, str], key: str) -> StoredResult | None:
        row = self.connection.execute(
            "SELECT request_digest, result_json FROM capture_receipt "
            "WHERE actor = ? AND namespace = ? AND operation = ? AND idempotency_key = ?",
            (*scope, key),
        ).fetchone()
        return None if row is None else StoredResult(row[0], json.loads(row[1]))

    def record_idempotency(self, scope: tuple[str, str, str], key: str, request_digest: str, result: dict) -> None:
        stored = self.lookup_idempotency(scope, key)
        if stored is not None:
            if stored.request_digest != request_digest:
                raise IdempotencyConflict
            return
        source_ref = result["data"]["source_ref"]
        self.connection.execute(
            "INSERT INTO capture_receipt (receipt_id, actor, namespace, operation, idempotency_key, request_digest, "
            "source_id, source_revision, result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (result["data"]["capture_receipt_ref"]["id"], *scope, key, request_digest,
             source_ref["id"], source_ref["revision"], json.dumps(result)),
        )

    def plan_capture(self, origin: SourceOrigin, raw_hash: str) -> _CapturePlan:
        """Resolve the source revision under this unit's write transaction."""
        identity = (*_scope(self.ctx), origin.kind, origin.root_id, origin.key)
        row = self.connection.execute(
            "SELECT source_id FROM source WHERE namespace = ? AND scope_ids = ? "
            "AND origin_kind = ? AND root_id = ? AND origin_key = ?",
            identity,
        ).fetchone()
        if row is None:
            source = _ref(self.ctx.namespace, "source_version", uuid4().hex)
            return _CapturePlan(source, origin, raw_hash, new_source=True, new_revision=True)
        source_id = row[0]
        latest, latest_hash = self.connection.execute(
            "SELECT revision, raw_hash FROM source_version WHERE source_id = ? ORDER BY revision DESC LIMIT 1",
            (source_id,),
        ).fetchone()
        changed = latest_hash != raw_hash
        source = _ref(self.ctx.namespace, "source_version", source_id, latest + 1 if changed else latest)
        return _CapturePlan(source, origin, raw_hash, new_source=False, new_revision=changed)

    def persist_capture(self, plan: _CapturePlan, *, raw: bytes | None = None) -> None:
        """Apply a plan from this unit, staging supplied bytes in the same transaction."""
        if not plan.new_revision:
            return
        partition = _scope(self.ctx)
        raw_key = (*partition, plan.raw_hash)
        if raw is not None:
            if hash_bytes(raw).hexdigest() != plan.raw_hash:
                raise ValueError("Raw object size or digest mismatch.")
            self.connection.execute(_INSERT_RAW, (*raw_key, len(raw), raw))
        source_id = plan.source_ref["id"]
        if plan.new_source:
            origin = plan.origin
            self.connection.execute(
                "INSERT INTO source VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, *partition, origin.kind, origin.root_id, origin.key),
            )
        self.connection.execute(
            "INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) VALUES (?, ?, ?, ?, ?)",
            (source_id, plan.source_ref["revision"], *raw_key),
        )
        self.connection.execute(f"DELETE FROM capture_raw_stage WHERE {_STAGE_KEY}", raw_key)

    def record_capture(self, origin: SourceOrigin, raw_ref: RefV1) -> tuple[RefV1, bool]:
        if raw_ref["namespace"] != self.ctx.namespace or raw_ref["kind"] != "raw" or raw_ref["revision"] != 1:
            raise NotFound("Raw object not found.")
        plan = self.plan_capture(origin, raw_ref["id"])
        self.persist_capture(plan)
        return plan.source_ref, plan.new_revision

    def append_outbox(self, event: CaptureEvent) -> int:
        source = event.source_ref
        row = self.connection.execute(
            "INSERT INTO outbox (event_type, job_id, source_id, source_revision) "
            "VALUES ('SOURCE_CAPTURED', ?, ?, ?) RETURNING event_id",
            (event.job_id, source["id"], source["revision"]),
        ).fetchone()
        return row[0]

    def commit(self) -> None:
        self.connection.commit()

    def rollback(self) -> None:
        self.connection.rollback()
