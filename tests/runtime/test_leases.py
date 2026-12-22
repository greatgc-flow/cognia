import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from typing import TextIO

import pytest


TASK = "task-1"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEADLINE = START + timedelta(minutes=5)
SRC = Path(__file__).resolve().parents[2] / "src"


class Clock:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def advance(self, seconds: float) -> None:
        self.elapsed += seconds

    def utc(self) -> datetime:
        return START + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed


def _open_store(db: Path, clock: Clock, committed: Callable[[str], bool] = lambda _: False):
    from cognia.runtime.leases import LeaseStore

    return LeaseStore(db, clock.utc, clock.monotonic, committed, lambda: 0.0)


def test_mfx13_late(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    old = store.claim(TASK, DEADLINE)
    clock.advance(60)
    store.recover()
    current = store.claim(TASK, DEADLINE)
    # Use the current timing and epoch so only the previous fence can cause rejection.
    late = replace(current, fence=old.fence)
    with store.guard(current):
        pass

    with pytest.raises(ValueError) as exc:
        with store.guard(late):
            pass

    assert exc.value.args[0] == "STALE_FENCE"


def test_lease_heartbeat(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    lease = store.claim(TASK, DEADLINE)
    clock.advance(15)

    renewed = store.heartbeat(lease)

    assert (renewed.fence, renewed.expires_utc) == (lease.fence, START + timedelta(seconds=75))


def test_lease_expiry(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    lease = store.claim(TASK, DEADLINE)
    clock.advance(59)
    with store.guard(lease):
        pass
    clock.advance(1)

    with pytest.raises(ValueError) as exc:
        with store.guard(lease):
            pass

    assert exc.value.args[0] == "STALE_FENCE"


def test_lease_retry(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    lease = store.claim(TASK, DEADLINE)
    for _ in range(2):
        clock.advance(store.retry(lease))
        lease = store.claim(TASK, DEADLINE)

    with pytest.raises(ValueError) as exc:
        store.retry(lease)

    assert exc.value.args[0] == "RETRY_EXHAUSTED"


def test_lease_backoff(tmp_path):
    store = _open_store(tmp_path / "tasks.db", Clock())
    lease = store.claim(TASK, DEADLINE)

    assert store.retry(lease) == 1.0


def test_lease_cancel(tmp_path):
    store = _open_store(tmp_path / "tasks.db", Clock())
    lease = store.claim(TASK, DEADLINE)
    store.cancel(TASK)

    with pytest.raises(ValueError) as exc:
        with store.guard(lease):
            pass

    assert exc.value.args[0] == "STALE_FENCE"


def test_lease_restart(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    old_store = _open_store(db, clock)
    old_lease = old_store.claim(TASK, DEADLINE)
    restarted = _open_store(db, clock)
    with pytest.raises(ValueError) as stale_store:
        with old_store.guard(old_lease):
            pass

    restarted.recover()
    current = restarted.claim(TASK, DEADLINE)
    # Keep the new fence and change only the epoch to isolate epoch validation.
    old_epoch = replace(current, epoch=old_lease.epoch)

    with pytest.raises(ValueError) as stale_epoch:
        with restarted.guard(old_epoch):
            pass

    assert (stale_epoch.value.args[0], stale_store.value.args[0]) == ("STALE_FENCE", "STALE_FENCE")


def test_lease_receipt(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    receipts: set[str] = set()
    store = _open_store(db, clock, receipts.__contains__)
    lease = store.claim(TASK, DEADLINE)
    with store.guard(lease):
        receipts.add(TASK)

    restarted = _open_store(db, clock, receipts.__contains__)

    assert restarted.recover() == ()


def _attempts(db: Path) -> list[int]:
    with sqlite3.connect(db) as conn:
        return [a for (a,) in conn.execute("SELECT attempts FROM tasks")]


def _exhaust(store, clock: Clock, task: str, deadline: datetime) -> None:
    lease = store.claim(task, deadline)
    for _ in range(2):
        clock.advance(store.retry(lease))
        lease = store.claim(task, deadline)
    with pytest.raises(ValueError) as exc:
        store.retry(lease)
    assert exc.value.args[0] == "RETRY_EXHAUSTED"


@pytest.mark.parametrize("state", ("leased", "deadline"))
def test_fu1_late_retry_after_deadline_gets_fresh_round(tmp_path, state):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    store1.claim(TASK, START + timedelta(seconds=30))
    clock.advance(31)
    if state == "deadline":
        store1.recover()
    store2 = _open_store(db, clock)

    assert store2.recover() == ()
    wanted = clock.utc() + timedelta(seconds=30)
    lease = store2.claim(TASK, wanted)

    assert lease.deadline_utc == wanted
    assert _attempts(db) == [1]


def test_fu1_fourth_attempt_after_exhausted_gets_fresh_round(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    _exhaust(store1, clock, TASK, DEADLINE)
    store2 = _open_store(db, clock)

    assert store2.recover() == ()
    lease = store2.claim(TASK, DEADLINE)
    assert _attempts(db) == [1]
    for _ in range(2):
        clock.advance(store2.retry(lease))
        lease = store2.claim(TASK, DEADLINE)
    with pytest.raises(ValueError) as exc:
        store2.retry(lease)

    assert exc.value.args[0] == "RETRY_EXHAUSTED"


def test_fu1_fresh_round_keeps_two_writer_fence(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    old = store1.claim(TASK, START + timedelta(seconds=30))
    clock.advance(31)
    store2 = _open_store(db, clock)
    store2.recover()
    new = store2.claim(TASK, clock.utc() + timedelta(seconds=30))

    assert new.fence > old.fence
    for store, lease in ((store1, old), (store2, replace(new, fence=old.fence))):
        with pytest.raises(ValueError) as exc:
            with store.guard(lease):
                pass
        assert exc.value.args[0] == "STALE_FENCE"
    with store2.guard(new):
        pass


def test_fu1_adopted_row_survives_second_recover(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    store1.claim(TASK, START + timedelta(seconds=30))
    clock.advance(10)
    store2 = _open_store(db, clock)

    assert store2.recover() == (TASK,)
    clock.advance(25)
    assert store2.recover() == ()
    wanted = clock.utc() + timedelta(seconds=30)
    lease = store2.claim(TASK, wanted)

    assert lease.deadline_utc == wanted
    assert _attempts(db) == [1]


def test_fu1_recover_leaves_history_and_claim_rewrites_one_row(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    for i in range(100):
        store1.claim(f"d-{i:03d}", START + timedelta(seconds=30))
    clock.advance(31)
    store1.recover()
    far = clock.utc() + timedelta(days=1)
    for i in range(100):
        _exhaust(store1, clock, f"x-{i:03d}", far)
    store2 = _open_store(db, clock)

    def snap() -> list:
        with sqlite3.connect(db) as conn:
            return conn.execute("SELECT * FROM tasks ORDER BY task").fetchall()

    before = snap()
    assert store2.recover() == ()
    assert snap() == before

    store2.claim("d-000", clock.utc() + timedelta(seconds=30))
    after = snap()
    changed = [b for b, a in zip(before, after) if a != b]

    assert len(after) == len(before)
    assert [row[0] for row in changed] == ["d-000"]


def test_fu1_same_owner_deadline_and_exhaustion_unchanged(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    store.claim("a", START + timedelta(seconds=30))
    clock.advance(31)
    store.recover()
    with pytest.raises(ValueError) as late:
        store.claim("a", DEADLINE)
    _exhaust(store, clock, "b", START + timedelta(days=1))
    with pytest.raises(ValueError) as fourth:
        store.claim("b", START + timedelta(days=1))

    assert (late.value.args[0], fourth.value.args[0]) == ("DEADLINE", "RETRY_EXHAUSTED")


def test_fu1_cancelled_task_not_adopted(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    store1 = _open_store(db, clock)
    store1.claim(TASK, DEADLINE)
    store1.cancel(TASK)
    store2 = _open_store(db, clock)

    assert store2.recover() == ()
    with pytest.raises(ValueError) as exc:
        store2.claim(TASK, DEADLINE)

    assert exc.value.args[0] == "STALE_FENCE"


_WORKER = r"""
import cognia
from pathlib import Path
import sys

assert Path(cognia.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
print("import-ok", flush=True)

from datetime import datetime, timedelta
from cognia.runtime.leases import LeaseStore

db, task, start_text, deadline_text = sys.argv[2:]
start = datetime.fromisoformat(start_text)
elapsed = 0.0
store = LeaseStore(
    Path(db), lambda: start + timedelta(seconds=elapsed), lambda: elapsed,
    lambda _: False, lambda: 0.0,
)
lease = store.claim(task, datetime.fromisoformat(deadline_text))
elapsed = 15.0
lease = store.heartbeat(lease)
with store.guard(lease):
    print(f"guard-ok {lease.fence}", file=sys.stderr, flush=True)
    sys.stdin.read()
"""


def _worker_line(stream: TextIO) -> str:
    lines: Queue[str] = Queue()
    Thread(target=lambda: lines.put(stream.readline().strip()), daemon=True).start()
    try:
        return lines.get(timeout=15)
    except Empty as exc:
        raise RuntimeError("Timed out waiting for the lease worker") from exc


@pytest.mark.live
@pytest.mark.skipif(sys.platform != "win32", reason="Exercises Windows process termination")
def test_lease_windows_kill(tmp_path):
    db = tmp_path / "tasks.db"
    clock = Clock()
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP")
        if key in os.environ
    }
    env["PYTHONPATH"] = SRC.as_posix()
    with subprocess.Popen(
        [sys.executable, "-c", _WORKER, str(SRC), str(db), TASK, START.isoformat(), DEADLINE.isoformat()],
        cwd=SRC.parent,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as worker:
        try:
            if worker.stdout is None or worker.stderr is None:
                raise RuntimeError("Lease worker pipes unavailable")
            if _worker_line(worker.stdout) != "import-ok":
                _, error = worker.communicate(timeout=15)
                pytest.fail(f"Lease worker did not acknowledge the worktree import: {error}")
            message = _worker_line(worker.stderr)
            status, _, fence_text = message.partition(" ")
            if status != "guard-ok":
                _, error = worker.communicate(timeout=15)
                pytest.fail(f"Lease worker did not acknowledge entry into the guard: {message}\n{error}")
            old_fence = int(fence_text)
        finally:
            if worker.poll() is None:
                worker.kill()
            worker.wait(timeout=15)

    clock.advance(15)
    restarted = _open_store(db, clock)
    recovered = (restarted.recover(), restarted.recover())
    reclaimed = restarted.claim(TASK, DEADLINE)

    assert recovered == ((TASK,), ()) and reclaimed.fence > old_fence


def test_lease_deadline(tmp_path):
    clock = Clock()
    store = _open_store(tmp_path / "tasks.db", clock)
    lease = store.claim(TASK, START + timedelta(seconds=30))
    clock.advance(31)

    with pytest.raises(ValueError) as exc:
        store.heartbeat(lease)

    assert exc.value.args[0] == "DEADLINE"


def test_lease_guard(tmp_path):
    receipts: set[str] = set()
    store = _open_store(tmp_path / "tasks.db", Clock(), receipts.__contains__)
    lease = store.claim(TASK, DEADLINE)
    cancelling = Event()
    cancelled = Event()

    def cancel() -> None:
        cancelling.set()
        try:
            store.cancel(TASK)
        finally:
            cancelled.set()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with store.guard(lease):
            cancellation = executor.submit(cancel)
            if not cancelling.wait(timeout=5):
                pytest.fail("Cancellation thread did not start")
            finished_under_guard = cancelled.wait(timeout=0.2)
            receipts.add(TASK)

        with pytest.raises(ValueError) as exc:
            cancellation.result(timeout=5)

    assert (finished_under_guard, exc.value.args[0]) == (False, "COMMITTED")


@pytest.mark.parametrize("operation", ("heartbeat", "retry", "cancel", "guard"))
def test_lease_guard_reentry(tmp_path, operation):
    store = _open_store(tmp_path / "tasks.db", Clock())
    lease = store.claim(TASK, DEADLINE)
    outcome: Future[None] = Future()

    def reenter() -> None:
        try:
            with store.guard(lease):
                if operation == "guard":
                    with store.guard(lease):
                        pass
                elif operation == "cancel":
                    store.cancel(TASK)
                else:
                    getattr(store, operation)(lease)
        except BaseException as exc:
            outcome.set_exception(exc)
        else:
            outcome.set_result(None)

    # Bound the test even when a regression deadlocks the owner thread.
    Thread(target=reenter, daemon=True).start()
    with pytest.raises(ValueError) as exc:
        outcome.result(timeout=2)

    assert exc.value.args[0] == "REENTRANT"


def test_lease_naive_clock(tmp_path):
    from cognia.runtime.leases import LeaseStore

    store = LeaseStore(
        tmp_path / "tasks.db", lambda: START.replace(tzinfo=None), Clock().monotonic,
        lambda _: False, lambda: 0.0,
    )

    with pytest.raises(ValueError) as exc:
        store.claim(TASK, DEADLINE)

    assert exc.value.args[0] == "NAIVE_CLOCK"
