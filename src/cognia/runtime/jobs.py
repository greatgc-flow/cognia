"""SQLite-backed durable job authority implementing the ``JobStore`` port (Plan Rev.3 §4.8)."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cognia.contracts.lab import (
    ErrorInfo, JobKind, JobReceipt, JobState, LabError, ResourceRequest, StaleFenceError,
    canonical_digest, transition_allowed,
)

APPLICATION_ID = 0x434F4A42  # "COJB"
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  job_id TEXT PRIMARY KEY,
  attempt INTEGER NOT NULL CHECK(attempt >= 1),
  retry_of TEXT REFERENCES jobs(job_id),
  kind TEXT NOT NULL,
  state TEXT NOT NULL,
  fence INTEGER NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  request_json TEXT NOT NULL,
  request_digest TEXT NOT NULL,
  resources_json TEXT NOT NULL,
  stage TEXT NOT NULL DEFAULT '',
  progress_bytes INTEGER,
  total_bytes INTEGER,
  seq INTEGER NOT NULL,
  error_json TEXT,
  result_ref TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_events(
  job_id TEXT NOT NULL REFERENCES jobs(job_id),
  seq INTEGER NOT NULL,
  state TEXT NOT NULL,
  stage TEXT NOT NULL,
  ts TEXT NOT NULL,
  PRIMARY KEY(job_id, seq)
);
CREATE TRIGGER IF NOT EXISTS job_events_no_update BEFORE UPDATE ON job_events
BEGIN SELECT RAISE(ABORT, 'job_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS job_events_no_delete BEFORE DELETE ON job_events
BEGIN SELECT RAISE(ABORT, 'job_events is append-only'); END;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _fail(code: str, message: str, *, retryable: bool = False, stage: str = "jobs", cls=LabError):
    return cls(ErrorInfo(code=code, stage=stage, retryable=retryable, message=message))


def _submission_digest(kind: JobKind, request: dict, resources: ResourceRequest) -> str:
    return canonical_digest({"kind": kind.value, "request": request, "resources": resources.model_dump(mode="json")})


class SQLiteJobStore:
    def __init__(self, path: str | Path):
        self._path = str(path)
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._guard = threading.Lock()
        try:
            self._init_schema()
        except BaseException:
            SQLiteJobStore.close(self)
            raise

    # -- connections ---------------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self._path, timeout=30, isolation_level=None, check_same_thread=False)
            try:
                c.execute("PRAGMA trusted_schema=OFF")
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    c.close()
                raise
            c.row_factory = sqlite3.Row
            self._local.conn = c
            with self._guard:
                self._all.append(c)
        return c

    def close(self) -> None:
        with self._guard:
            conns, self._all = self._all, []
        for c in conns:
            with contextlib.suppress(sqlite3.Error):
                c.close()
        self._local = threading.local()

    @contextlib.contextmanager
    def _tx(self):
        c = self._conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")  # a refused COMMIT can keep the transaction open
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise

    def _init_schema(self) -> None:
        with self._tx() as c:
            app = c.execute("PRAGMA application_id").fetchone()[0]
            ver = c.execute("PRAGMA user_version").fetchone()[0]
            has_tables = c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
            if app not in (0, APPLICATION_ID) or (app == 0 and has_tables):
                raise _fail("INTERNAL", "database is not a Cognia job store")
            if ver > SCHEMA_VERSION:
                raise _fail("INTERNAL", f"job store schema {ver} is newer than supported {SCHEMA_VERSION}")
            if ver < SCHEMA_VERSION:
                self._create(c)
                c.execute(f"PRAGMA application_id={APPLICATION_ID}")
                c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @staticmethod
    def _create(c: sqlite3.Connection) -> None:
        for stmt in _statements(_SCHEMA):
            c.execute(stmt)

    # -- helpers -------------------------------------------------------------------------
    @staticmethod
    def _receipt(r: sqlite3.Row) -> JobReceipt:
        return JobReceipt(
            job_id=r["job_id"], attempt=r["attempt"], retry_of=r["retry_of"], kind=JobKind(r["kind"]),
            state=JobState(r["state"]), fence=r["fence"], idempotency_key=r["idempotency_key"],
            stage=r["stage"], progress_bytes=r["progress_bytes"], total_bytes=r["total_bytes"], seq=r["seq"],
            error=ErrorInfo.model_validate(json.loads(r["error_json"])) if r["error_json"] else None,
            result_ref=r["result_ref"], created_at=r["created_at"], updated_at=r["updated_at"],
        )

    @staticmethod
    def _row(c: sqlite3.Connection, job_id: str) -> sqlite3.Row:
        r = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if r is None:
            raise _fail("NOT_FOUND", "job not found")
        return r

    @staticmethod
    def _row_by_key(c: sqlite3.Connection, idempotency_key: str) -> sqlite3.Row | None:
        return c.execute("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()

    @staticmethod
    def _apply(c: sqlite3.Connection, job_id: str, **cols) -> None:
        """Update columns, bump seq, stamp updated_at and append the event (same transaction)."""
        now = _now()
        cols["updated_at"] = now
        sets = ", ".join(f"{k}=?" for k in cols)
        c.execute(f"UPDATE jobs SET {sets}, seq=seq+1 WHERE job_id=?", (*cols.values(), job_id))
        c.execute(
            "INSERT INTO job_events(job_id, seq, state, stage, ts) SELECT job_id, seq, state, stage, ? FROM jobs WHERE job_id=?",
            (now, job_id),
        )

    def _insert(self, c, *, kind, key, request, resources, digest, attempt=1, retry_of=None) -> str:
        job_id = uuid.uuid4().hex
        now = _now()
        c.execute(
            "INSERT INTO jobs(job_id,attempt,retry_of,kind,state,fence,idempotency_key,request_json,request_digest,"
            "resources_json,seq,created_at,updated_at) VALUES(?,?,?,?,?,0,?,?,?,?,0,?,?)",
            (job_id, attempt, retry_of, kind.value, JobState.QUEUED.value, key,
             json.dumps(request, sort_keys=True), digest, resources.model_dump_json(), now, now),
        )
        self._apply(c, job_id)
        return job_id

    def _fenced(self, c, job_id: str, fence: int) -> sqlite3.Row:
        r = self._row(c, job_id)
        if r["fence"] != fence:
            raise _fail("STALE_FENCE", "fence is not current for this job", cls=StaleFenceError)
        return r

    # -- JobStore port -------------------------------------------------------------------
    def submit(self, kind: JobKind, idempotency_key: str, request: dict, resources: ResourceRequest) -> JobReceipt:
        digest = _submission_digest(kind, request, resources)
        with self._tx() as c:
            r = self._row_by_key(c, idempotency_key)
            if r is not None:
                if r["request_digest"] != digest or r["retry_of"] is not None:
                    raise _fail("CONFLICT", "idempotency key already used with a different request")
                return self._receipt(r)
            job_id = self._insert(c, kind=kind, key=idempotency_key, request=request, resources=resources, digest=digest)
            return self._receipt(self._row(c, job_id))

    def find_by_key(self, idempotency_key: str) -> JobReceipt | None:
        row = self._row_by_key(self._conn(), idempotency_key)
        return self._receipt(row) if row is not None else None

    def submit_download(self, idempotency_key: str, request: dict, *,
                        disk_bytes: int, disk_budget: int) -> JobReceipt:
        kind = JobKind.DOWNLOAD
        with self._tx() as c:
            row = self._row_by_key(c, idempotency_key)
            if row is not None:
                stored_request = json.loads(row["request_json"])
                if row["kind"] != kind.value or stored_request != json.loads(json.dumps(request)):
                    raise LabError(ErrorInfo(code="CONFLICT", stage="submit", retryable=False,
                                             message="Idempotency key reused with a different request.",
                                             action="Use a new idempotency key."))
                return self._receipt(row)

            # Persisted resources reserve space until the same row becomes terminal or interrupted.
            active = c.execute(
                "SELECT resources_json FROM jobs WHERE state IN ('PLANNED','QUEUED','RUNNING','CANCEL_REQUESTED')"
            )
            reserved = sum(ResourceRequest.model_validate_json(row["resources_json"]).disk_bytes for row in active)
            if reserved + disk_bytes > disk_budget:
                raise LabError(ErrorInfo(code="INSUFFICIENT_DISK", stage="install", retryable=False,
                                         message="Not enough unreserved disk space.",
                                         action="Free disk space or choose a smaller variant."))
            resources = ResourceRequest(disk_bytes=disk_bytes, network=True)
            job_id = self._insert(c, kind=kind, key=idempotency_key, request=request, resources=resources,
                                  digest=_submission_digest(kind, request, resources))
            return self._receipt(self._row(c, job_id))

    def get(self, job_id: str) -> JobReceipt:
        return self._receipt(self._row(self._conn(), job_id))

    def list(self, *, active_only: bool = False, limit: int = 100) -> list[JobReceipt]:
        q = "SELECT * FROM jobs"
        if active_only:
            q += " WHERE state NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
        q += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        return [self._receipt(r) for r in self._conn().execute(q, (max(0, limit),))]

    def request(self, job_id: str) -> dict:
        return json.loads(self._row(self._conn(), job_id)["request_json"])

    def resources(self, job_id: str) -> ResourceRequest:
        return ResourceRequest.model_validate_json(self._row(self._conn(), job_id)["resources_json"])

    def events(self, job_id: str, since_seq: int = 0) -> list[dict]:
        c = self._conn()
        self._row(c, job_id)
        rows = c.execute(
            "SELECT seq, state, stage, ts FROM job_events WHERE job_id=? AND seq>? ORDER BY seq", (job_id, since_seq)
        )
        return [dict(r) for r in rows]

    def claim(self, job_id: str) -> JobReceipt:
        with self._tx() as c:
            r = self._row(c, job_id)
            if r["state"] == JobState.PLANNED.value:
                self._apply(c, job_id, state=JobState.QUEUED.value)
                r = self._row(c, job_id)
            if r["state"] != JobState.QUEUED.value:
                raise _fail("INVALID_TRANSITION", f"cannot claim a job in state {r['state']}")
            self._apply(c, job_id, state=JobState.RUNNING.value, fence=r["fence"] + 1)
            return self._receipt(self._row(c, job_id))

    def update(self, job_id: str, fence: int, *, stage: str | None = None,
               progress_bytes: int | None = None, total_bytes: int | None = None) -> JobReceipt:
        with self._tx() as c:
            r = self._fenced(c, job_id, fence)
            if r["state"] not in (JobState.RUNNING.value, JobState.CANCEL_REQUESTED.value):
                raise _fail("INVALID_TRANSITION", f"cannot update a job in state {r['state']}")
            cols = {}
            if stage is not None:
                cols["stage"] = stage
            if progress_bytes is not None:
                cols["progress_bytes"] = progress_bytes
            if total_bytes is not None:
                cols["total_bytes"] = total_bytes
            self._apply(c, job_id, **cols)
            return self._receipt(self._row(c, job_id))

    def transition(self, job_id: str, fence: int, dst: JobState, *, error: ErrorInfo | None = None,
                   result_ref: str | None = None) -> JobReceipt:
        with self._tx() as c:
            r = self._fenced(c, job_id, fence)
            src = JobState(r["state"])
            if not transition_allowed(src, dst):
                raise _fail("INVALID_TRANSITION", f"{src.value} -> {dst.value} is not allowed")
            cols: dict = {"state": dst.value}
            if error is not None:
                cols["error_json"] = error.model_dump_json()
            if result_ref is not None:
                cols["result_ref"] = result_ref
            self._apply(c, job_id, **cols)
            return self._receipt(self._row(c, job_id))

    def request_cancel(self, job_id: str) -> JobReceipt:
        with self._tx() as c:
            r = self._row(c, job_id)
            st = JobState(r["state"])
            if st in (JobState.CANCELLED, JobState.CANCEL_REQUESTED):
                return self._receipt(r)
            if st in (JobState.PLANNED, JobState.QUEUED):
                # revoke the attempt: bump fence so no stale claimant can resurrect it
                self._apply(c, job_id, state=JobState.CANCELLED.value, fence=r["fence"] + 1)
            elif st == JobState.RUNNING:
                self._apply(c, job_id, state=JobState.CANCEL_REQUESTED.value)
            else:
                raise _fail("INVALID_TRANSITION", f"cannot cancel a job in state {st.value}")
            return self._receipt(self._row(c, job_id))

    def reconcile_startup(self) -> list[JobReceipt]:
        info = ErrorInfo(code="INTERRUPTED", stage="startup", retryable=True,
                         message="The worker stopped before the job finished; retry to run it again.")
        out = []
        with self._tx() as c:
            rows = c.execute("SELECT job_id, fence FROM jobs WHERE state IN ('RUNNING','CANCEL_REQUESTED') ORDER BY rowid").fetchall()
            for r in rows:
                # new fence revokes the dead worker's authority (late completion => STALE_FENCE)
                self._apply(c, r["job_id"], state=JobState.INTERRUPTED.value, fence=r["fence"] + 1,
                            error_json=info.model_dump_json())
                out.append(self._receipt(self._row(c, r["job_id"])))
        return out

    def retry(self, job_id: str, idempotency_key: str) -> JobReceipt:
        with self._tx() as c:
            r = self._row(c, job_id)
            existing = self._row_by_key(c, idempotency_key)
            if existing is not None:
                if existing["retry_of"] != job_id:
                    raise _fail("CONFLICT", "idempotency key already used by another request")
                return self._receipt(existing)
            if r["state"] not in (JobState.INTERRUPTED.value, JobState.FAILED.value):
                raise _fail("INVALID_TRANSITION", f"cannot retry a job in state {r['state']}")
            new_id = self._insert(
                c, kind=JobKind(r["kind"]), key=idempotency_key, request=json.loads(r["request_json"]),
                resources=ResourceRequest.model_validate_json(r["resources_json"]), digest=r["request_digest"],
                attempt=r["attempt"] + 1, retry_of=job_id,
            )
            return self._receipt(self._row(c, new_id))


def _statements(script: str) -> list[str]:
    """Split the schema script; trigger bodies end with 'END;' and contain inner ';'."""
    out, buf = [], []
    for line in script.strip().splitlines():
        buf.append(line)
        joined = "\n".join(buf).strip()
        if joined.endswith(";") and (not joined.upper().startswith("CREATE TRIGGER") or joined.upper().endswith("END;")):
            out.append(joined.rstrip(";"))
            buf = []
    return out
