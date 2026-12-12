"""SQLite raw object staging, source versions, capture receipts and outbox."""

import json
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256 as hash_bytes
from pathlib import Path
from typing import BinaryIO, Iterator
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


def _scope(ctx: CaptureContext) -> tuple[str, str]:
    return ctx.namespace, json.dumps(sorted(set(ctx.effective_scope_ids)), separators=(",", ":"))


def _ref(namespace: str, kind: str, key: str, revision: int = 1) -> RefV1:
    return {"namespace": namespace, "kind": kind, "id": key, "revision": revision}


class SQLiteCaptureStore:
    def __init__(self, path: Path):
        self.path = path.resolve()
        with closing(self._connect()) as connection:
            if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Capture authority requires SQLite WAL mode.")
            connection.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, isolation_level=None)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
        except sqlite3.Error:
            connection.close()
            raise
        return connection

    @contextmanager
    def unit_of_work(self, ctx: CaptureContext) -> Iterator["SQLiteCaptureUnitOfWork"]:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            unit = SQLiteCaptureUnitOfWork(connection, ctx)
            try:
                yield unit
            finally:
                unit.rollback()

    def put(self, ctx: CaptureContext, sha256: str, stream: BinaryIO, size: int) -> RefV1:
        if size < 0:
            raise ValueError("Invalid raw object size.")
        raw = stream.read(size + 1)
        if len(raw) != size or hash_bytes(raw).hexdigest() != sha256:
            raise ValueError("Raw object size or digest mismatch.")
        # This write autocommits before the source/version transaction starts.
        with closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO raw_object VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(namespace, scope_ids, sha256) DO NOTHING",
                (*_scope(ctx), sha256, size, raw),
            )
        return _ref(ctx.namespace, "raw", sha256)

    def get(self, ctx: CaptureContext, ref: RefV1, byte_range: tuple[int, int] | None) -> bytes:
        if ref["namespace"] != ctx.namespace or ref["kind"] != "raw" or ref["revision"] != 1:
            raise NotFound("Raw object not found.")
        with closing(self._connect()) as connection:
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
        with closing(self._connect()) as connection:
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

    def record_capture(self, origin: SourceOrigin, raw_ref: RefV1) -> tuple[RefV1, bool]:
        partition = _scope(self.ctx)
        identity = (*partition, origin.kind, origin.root_id, origin.key)
        if raw_ref["namespace"] != self.ctx.namespace or raw_ref["kind"] != "raw" or raw_ref["revision"] != 1:
            raise NotFound("Raw object not found.")
        row = self.connection.execute(
            "SELECT source_id FROM source WHERE namespace = ? AND scope_ids = ? "
            "AND origin_kind = ? AND root_id = ? AND origin_key = ?",
            identity,
        ).fetchone()
        if row is None:
            source_id = uuid4().hex
            self.connection.execute("INSERT INTO source VALUES (?, ?, ?, ?, ?, ?)", (source_id, *identity))
            revision = 1
        else:
            source_id = row[0]
            latest, raw_hash = self.connection.execute(
                "SELECT revision, raw_hash FROM source_version WHERE source_id = ? ORDER BY revision DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            if raw_hash == raw_ref["id"]:
                return _ref(self.ctx.namespace, "source_version", source_id, latest), False
            revision = latest + 1
        self.connection.execute(
            "INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) VALUES (?, ?, ?, ?, ?)",
            (source_id, revision, *partition, raw_ref["id"]),
        )
        return _ref(self.ctx.namespace, "source_version", source_id, revision), True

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
