-- W1-A schema at 9d5eecd with synthetic captures. Load into a new disposable database.
-- clip-1 received phase-1\n, then phase-2\n. A third key captured unchanged phase-2\n.
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;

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

BEGIN IMMEDIATE;
INSERT INTO raw_object (namespace, scope_ids, sha256, size, content) VALUES
    ('fixture', '["engineering"]', 'c86646a63e8a5dda5996e4f63f454977744d26ec07164da4aa59caf569ac2348', 8, X'70686173652D310A'),
    ('fixture', '["engineering"]', '5408e47c5da32f08a34be9d7f3f68892daf663f3927d4712600d67b9c124390a', 8, X'70686173652D320A');

INSERT INTO source (source_id, namespace, scope_ids, origin_kind, root_id, origin_key)
VALUES ('source-fixture', 'fixture', '["engineering"]', 'inline', '', 'clip-1');

INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash, captured_at)
VALUES
    ('source-fixture', 1, 'fixture', '["engineering"]', 'c86646a63e8a5dda5996e4f63f454977744d26ec07164da4aa59caf569ac2348', '2026-01-01 00:00:00'),
    ('source-fixture', 2, 'fixture', '["engineering"]', '5408e47c5da32f08a34be9d7f3f68892daf663f3927d4712600d67b9c124390a', '2026-01-01 00:00:01');

WITH receipts(receipt_id, idempotency_key, request_id, request_digest, revision) AS (
    VALUES
        ('receipt-1', 'idem-1', 'request-1', 'df246dc21214a66bd6e52d9b2ea04b14562ff95c9139f391bbcf74736b48efd6', 1),
        ('receipt-2', 'idem-2', 'request-2', '9b6cbfab85186f44141eca04b881b30ebb4fa0dbac3a92df67f4319311d2b253', 2),
        ('receipt-3', 'idem-3', 'request-3', '9b6cbfab85186f44141eca04b881b30ebb4fa0dbac3a92df67f4319311d2b253', 2)
)
INSERT INTO capture_receipt (
    receipt_id, namespace, actor, operation, idempotency_key, request_digest,
    source_id, source_revision, result_json
)
SELECT receipt_id, 'fixture', 'actor-1', 'capture', idempotency_key, request_digest,
       'source-fixture', revision,
       json_object(
           'version', '1.1', 'request_id', request_id, 'status', 'ACCEPTED', 'snapshot', 'M1',
           'data', json_object(
               'source_ref', json_object(
                   'namespace', 'fixture', 'kind', 'source_version', 'id', 'source-fixture', 'revision', revision
               ),
               'capture_receipt_ref', json_object(
                   'namespace', 'fixture', 'kind', 'receipt', 'id', receipt_id, 'revision', 1
               ),
               'job_id', 'capture-source-fixture-' || revision
           ),
           'warnings', json_array(),
           'usage', json_object('wall_ms', 0, 'tokens_measured', NULL),
           'error', NULL
       )
FROM receipts;

INSERT INTO outbox (event_id, event_type, job_id, source_id, source_revision, created_at)
VALUES
    (1, 'SOURCE_CAPTURED', 'capture-source-fixture-1', 'source-fixture', 1, '2026-01-01 00:00:00'),
    (2, 'SOURCE_CAPTURED', 'capture-source-fixture-2', 'source-fixture', 2, '2026-01-01 00:00:01');
COMMIT;
