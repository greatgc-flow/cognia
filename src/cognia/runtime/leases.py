"""Durable scheduler leases and the guard for short authority writes."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from cognia.contracts.ports import Lease


_APPLICATION_ID = 0x434F544B  # COTK
_SCHEMA_VERSION = 1
_TTL = 60.0
_MAX_ATTEMPTS = 3
_BACKOFF_CAP = 4.0


def _adopted(row: sqlite3.Row, epoch: int) -> bool:
    """True for a row that recover() adopted in this epoch and nobody has claimed yet."""
    return row["epoch"] == epoch and row["state"] == "ready" and row["attempts"] == 0


class LeaseStore:
    def __init__(
        self,
        db: Path,
        utc: Callable[[], datetime],
        monotonic: Callable[[], float],
        committed: Callable[[str], bool],
        jitter: Callable[[], float],
    ) -> None:
        self._db = db
        self._utc = utc
        self._monotonic = monotonic
        self._committed = committed
        self._jitter = jitter
        self._owner = RLock()
        self._transaction_active = False

        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                app = conn.execute("PRAGMA application_id").fetchone()[0]
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if app == 0 and version == 0 and conn.execute(
                    "SELECT 1 FROM sqlite_schema LIMIT 1"
                ).fetchone() is None:
                    self._initialize(conn)
                elif (app, version) != (_APPLICATION_ID, _SCHEMA_VERSION):
                    raise ValueError("Not a supported Cognia task database")
                self._epoch = conn.execute(
                    "UPDATE owner SET epoch = epoch + 1 RETURNING epoch"
                ).fetchall()[0][0]
            conn.execute("PRAGMA journal_mode=WAL")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db, isolation_level=None, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @staticmethod
    def _initialize(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE owner (epoch INTEGER NOT NULL)")
        conn.execute("INSERT INTO owner (epoch) VALUES (0)")
        # The until columns hold the lease expiry or the retry release time.
        conn.execute("""
            CREATE TABLE tasks (
                task TEXT PRIMARY KEY NOT NULL,
                epoch INTEGER NOT NULL,
                state TEXT NOT NULL,
                fence INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                deadline_utc REAL,
                deadline_mono REAL,
                until_utc REAL,
                until_mono REAL
            )
        """)
        conn.execute(f"PRAGMA application_id={_APPLICATION_ID}")
        conn.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        # Keep the owner lock through the caller's commit. The SQLite lock also
        # prevents a different process from changing the epoch during a guard.
        with self._owner:
            if self._transaction_active:
                raise ValueError("REENTRANT")
            self._transaction_active = True
            try:
                with closing(self._connect()) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if conn.execute("SELECT epoch FROM owner").fetchone()[0] != self._epoch:
                        raise ValueError("STALE_FENCE")
                    yield conn
            finally:
                self._transaction_active = False

    def _now(self) -> tuple[float, float]:
        utc = self._utc()
        if utc.utcoffset() is None:
            raise ValueError("NAIVE_CLOCK")
        return utc.timestamp(), self._monotonic()

    def _passed(self, row: sqlite3.Row, field: str, utc: float, mono: float) -> bool:
        # Monotonic readings are meaningful only in the epoch that wrote them.
        return utc >= row[f"{field}_utc"] or (
            row["epoch"] == self._epoch and mono >= row[f"{field}_mono"]
        )

    def _retry_due(self, row: sqlite3.Row, utc: float, mono: float) -> bool:
        # A wall clock jump must not shorten a backoff in the current epoch.
        if row["epoch"] == self._epoch:
            return mono >= row["until_mono"]
        return utc >= row["until_utc"]

    @staticmethod
    def _row(conn: sqlite3.Connection, task: str) -> sqlite3.Row | None:
        return conn.execute("SELECT * FROM tasks WHERE task = ?", (task,)).fetchone()

    def _check_lease(
        self, conn: sqlite3.Connection, lease: Lease, utc: float, mono: float
    ) -> sqlite3.Row:
        row = self._row(conn, lease.task)
        if (
            row is None
            or row["state"] != "leased"
            or lease.epoch != self._epoch
            or row["epoch"] != self._epoch
            or row["fence"] != lease.fence
        ):
            raise ValueError("STALE_FENCE")
        if self._passed(row, "deadline", utc, mono):
            raise ValueError("DEADLINE")
        if self._passed(row, "until", utc, mono):
            raise ValueError("STALE_FENCE")
        if self._committed(lease.task):
            raise ValueError("COMMITTED")
        return row

    def claim(self, task: str, deadline: datetime) -> Lease:
        if deadline.utcoffset() is None:
            raise ValueError("DEADLINE")
        deadline_utc = deadline.timestamp()
        with self._transaction() as conn:
            utc, mono = self._now()
            row = self._row(conn, task)
            if self._committed(task):
                raise ValueError("COMMITTED")
            # An earlier request's finished round restarts; a row adopted by
            # recover() in this request starts its round at this claim.
            restart = (
                row is not None
                and row["epoch"] != self._epoch
                and row["state"] in ("deadline", "exhausted")
            )
            adopted = row is not None and _adopted(row, self._epoch)
            if row is not None and not restart:
                self._check_available(row, utc, mono)
            if row is not None and not (restart or adopted):
                deadline_utc = min(deadline_utc, row["deadline_utc"])

            deadline_mono = mono + (deadline_utc - utc)
            if row is not None and row["epoch"] == self._epoch and not (restart or adopted):
                deadline_mono = min(deadline_mono, row["deadline_mono"])
            if mono >= deadline_mono:
                raise ValueError("DEADLINE")

            until_utc = min(utc + _TTL, deadline_utc)
            until_mono = min(mono + _TTL, deadline_mono)
            fence = conn.execute(
                """INSERT INTO tasks (task, epoch, state, fence, attempts, deadline_utc,
                                      deadline_mono, until_utc, until_mono)
                   VALUES (?, ?, 'leased', 1, ?, ?, ?, ?, ?)
                   ON CONFLICT(task) DO UPDATE SET epoch = excluded.epoch, state = 'leased',
                       fence = tasks.fence + 1, attempts = excluded.attempts,
                       deadline_utc = excluded.deadline_utc, deadline_mono = excluded.deadline_mono,
                       until_utc = excluded.until_utc, until_mono = excluded.until_mono
                   RETURNING fence""",
                (
                    task,
                    self._epoch,
                    1 if row is None or restart or adopted else row["attempts"] + 1,
                    deadline_utc,
                    deadline_mono,
                    until_utc,
                    until_mono,
                ),
            ).fetchall()[0][0]
            return self._lease(task, fence, until_utc, deadline_utc)

    def _check_available(self, row: sqlite3.Row, utc: float, mono: float) -> None:
        state = row["state"]
        if state == "committed":
            raise ValueError("COMMITTED")
        if state == "deadline":
            raise ValueError("DEADLINE")
        if state == "exhausted":
            raise ValueError("RETRY_EXHAUSTED")
        if state == "retry" and self._retry_due(row, utc, mono):
            return
        if state != "ready":
            raise ValueError("STALE_FENCE")

    def _lease(self, task: str, fence: int, expires: float, deadline: float) -> Lease:
        return Lease(
            task=task,
            epoch=self._epoch,
            fence=fence,
            expires_utc=datetime.fromtimestamp(expires, timezone.utc),
            deadline_utc=datetime.fromtimestamp(deadline, timezone.utc),
        )

    def heartbeat(self, lease: Lease) -> Lease:
        with self._transaction() as conn:
            utc, mono = self._now()
            row = self._check_lease(conn, lease, utc, mono)
            until_utc = min(utc + _TTL, row["deadline_utc"])
            until_mono = min(mono + _TTL, row["deadline_mono"])
            conn.execute(
                "UPDATE tasks SET until_utc = ?, until_mono = ? WHERE task = ?",
                (until_utc, until_mono, lease.task),
            )
            return self._lease(lease.task, lease.fence, until_utc, row["deadline_utc"])

    @contextmanager
    def guard(self, lease: Lease) -> Iterator[None]:
        """Hold the lease fence through a short writer commit.

        A competing process blocked for the 30-second SQLite busy timeout
        raises sqlite3.OperationalError. Store calls from the guard's thread
        raise ValueError("REENTRANT").
        """
        with self._transaction() as conn:
            self._check_lease(conn, lease, *self._now())
            yield

    def cancel(self, task: str) -> None:
        """Revoke the task and persist a tombstone even if it was never claimed."""
        with self._transaction() as conn:
            row = self._row(conn, task)
            if self._committed(task) or (row is not None and row["state"] == "committed"):
                raise ValueError("COMMITTED")
            conn.execute(
                """INSERT INTO tasks (task, epoch, state) VALUES (?, ?, 'cancelled')
                   ON CONFLICT(task) DO UPDATE SET state = 'cancelled', fence = fence + 1
                   WHERE state != 'cancelled'""",
                (task, self._epoch),
            )

    @staticmethod
    def _revoke(conn: sqlite3.Connection, task: str, state: str) -> None:
        conn.execute(
            "UPDATE tasks SET state = ?, fence = fence + 1 WHERE task = ?", (state, task)
        )

    def recover(self) -> tuple[str, ...]:
        """Return newly ready tasks after checking durable receipts.

        The scheduler must call this at startup and periodically for expired
        leases and retries whose backoff has elapsed.
        """
        with self._transaction() as conn:
            utc, mono = self._now()
            rows = conn.execute(
                "SELECT * FROM tasks WHERE state IN ('leased', 'ready', 'retry') ORDER BY task"
            ).fetchall()
            ready: list[str] = []
            for row in rows:
                task = row["task"]
                if self._committed(task):
                    self._revoke(conn, task, "committed")
                    continue
                if _adopted(row, self._epoch):
                    continue  # adopted earlier in this request; the claim takes it
                if self._passed(row, "deadline", utc, mono):
                    self._revoke(conn, task, "deadline")
                    continue
                if row["epoch"] != self._epoch:
                    # Adopt a row of an earlier request: a fresh round with a
                    # monotonic deadline recomputed for this epoch.
                    conn.execute(
                        """UPDATE tasks SET state = 'ready', epoch = ?, fence = fence + 1,
                               attempts = 0, deadline_mono = ? WHERE task = ?""",
                        (self._epoch, mono + (row["deadline_utc"] - utc), task),
                    )
                    ready.append(task)
                    continue
                if row["state"] == "retry":
                    available = self._retry_due(row, utc, mono)
                else:
                    available = row["state"] == "leased" and self._passed(
                        row, "until", utc, mono
                    )
                if not available:
                    continue
                if row["attempts"] >= _MAX_ATTEMPTS:
                    self._revoke(conn, task, "exhausted")
                    continue
                conn.execute(
                    "UPDATE tasks SET state = 'ready', fence = fence + 1 WHERE task = ?",
                    (task,),
                )
                ready.append(task)
            return tuple(ready)

    def retry(self, lease: Lease) -> float:
        with self._transaction() as conn:
            utc, mono = self._now()
            row = self._check_lease(conn, lease, utc, mono)
            if row["attempts"] < _MAX_ATTEMPTS:
                delay = min(_BACKOFF_CAP, 2.0 ** (row["attempts"] - 1) + max(0.0, self._jitter()))
                if utc + delay >= row["deadline_utc"] or mono + delay >= row["deadline_mono"]:
                    raise ValueError("DEADLINE")
                conn.execute(
                    """UPDATE tasks SET state = 'retry', fence = fence + 1,
                           until_utc = ?, until_mono = ? WHERE task = ?""",
                    (utc + delay, mono + delay, lease.task),
                )
                return delay
            self._revoke(conn, lease.task, "exhausted")
        raise ValueError("RETRY_EXHAUSTED")
