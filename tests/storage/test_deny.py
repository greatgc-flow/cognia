import ctypes
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from queue import Empty, Queue

import pytest

from cognia.contracts.ports import AuthorityContext, RefV1
from cognia.storage import deny
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.commit import read_overlay
from cognia.storage.migrations import MIGRATIONS, migrate


_SRC = Path(__file__).resolve().parents[2] / "src"
_PYTHON = Path("D:/Engram2/workspace/cognia/.venv/Scripts/python.exe")
_CTX = AuthorityContext("owner-a", "synthetic", ("scope-a",), None, "owner", 7)
_SOURCE = RefV1(namespace=_CTX.namespace, kind="source_version", id="source-a", revision=1)
_CONTROL = RefV1(namespace=_CTX.namespace, kind="span", id="span-b", revision=1)
_RAW = b"synthetic source under retention"


class FakeLedger:
    """The external head advances separately from application to SQLite."""

    def __init__(self, ctx=_CTX, *, partitions=()):
        self._events = {}
        self._heads = {(ctx.namespace, scopes): 0 for scopes in (ctx.effective_scope_ids, *partitions)}

    def append(self, entry):
        key = (entry.namespace, entry.scope_ids)
        if key not in self._heads or entry.checkpoint != self._heads[key] + 1:
            raise ValueError("Nonconsecutive fake ledger checkpoint")
        self._events[(*key, entry.checkpoint)] = entry
        self._heads[key] = entry.checkpoint

    def current_checkpoint(self, namespace, scope_ids):
        return self._heads.get((namespace, scope_ids))

    def event_at(self, namespace, scope_ids, checkpoint):
        return self._events.get((namespace, scope_ids, checkpoint))

    def intersecting_checkpoints(self, namespace, scope_ids):
        if not any(ns == namespace for ns, _ in self._heads):
            return None
        return {
            scopes: head for (ns, scopes), head in self._heads.items()
            if ns == namespace and set(scopes).intersection(scope_ids)
        }


def _connect(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def _seed(path, *, raw=_RAW):
    SQLiteCaptureStore(path)
    with closing(_connect(path)) as conn:
        migrate(conn, MIGRATIONS)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO namespace_policy VALUES (?, ?)", (_CTX.namespace, _CTX.policy_epoch))
        partition = (_CTX.namespace, '["scope-a"]')
        for source_id, content in ((_SOURCE["id"], raw), ("source-b", b"independent synthetic source")):
            digest = sha256(content).hexdigest()
            conn.execute("INSERT INTO raw_object VALUES (?, ?, ?, ?, ?)", (
                *partition, digest, len(content), content,
            ))
            conn.execute("INSERT INTO source VALUES (?, ?, ?, ?, ?, ?)", (
                source_id, *partition, "file", "synthetic-root", source_id,
            ))
            conn.execute(
                "INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) "
                "VALUES (?, 1, ?, ?, ?)",
                (source_id, *partition, digest),
            )
        conn.execute("INSERT INTO canonical_revision (namespace, revision) VALUES (?, 1)", (_CTX.namespace,))
        edges = (
            ("span", "span-a", "source_version", "source-a", "parsed_from"),
            ("span", "span-b", "source_version", "source-b", "parsed_from"),
            ("atom", "atom-a", "span", "span-a", "extracted_from"),
            ("knowledge_rev", "knowledge-a", "atom", "atom-a", "represents"),
            ("wiki_section", "wiki-a", "knowledge_rev", "knowledge-a", "renders"),
            ("index_unit", "index-a", "knowledge_rev", "knowledge-a", "indexes"),
        )
        for kind, ref_id, parent_kind, parent_id, relation in edges:
            conn.execute(
                "INSERT INTO commit_overlay VALUES (?, 1, ?, ?, 1, 'upsert', ?)",
                (_CTX.namespace, kind, ref_id, _CTX.effective_scope_ids[0]),
            )
            conn.execute(
                "INSERT INTO lineage_edge VALUES (?, ?, ?, ?, 1, ?, ?, 1, ?, NULL, 'active')",
                (_CTX.namespace, ref_id, kind, ref_id, parent_kind, parent_id, relation),
            )
        conn.commit()


@pytest.fixture
def connect(tmp_path):
    path = tmp_path / "authority.sqlite3"

    def open_connection():
        return _connect(path)

    return path, open_connection


def _revocation(ledger, *, hold=False, checkpoint=1, target=_SOURCE, scopes=_CTX.effective_scope_ids):
    entry = deny.DenyEvent(
        event_id=f"revoke-{scopes[0]}-{checkpoint}", namespace=_CTX.namespace, scope_ids=scopes,
        checkpoint=checkpoint, target_ref=target, hold=hold,
    )
    ledger.append(entry)
    return entry


def _fresh_context():
    return replace(_CTX, policy_epoch=_CTX.policy_epoch + 1)


def _pending_intents(path):
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT count(*) FROM purge_intent WHERE namespace = ? AND state = 'pending'",
            (_CTX.namespace,),
        ).fetchone()[0]


def test_mfx24_cache(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    refs = read_overlay(_CTX, 0, connect=open_connection)
    cached = deny.filter_visible(_CTX, refs, ledger=ledger, connect=open_connection)
    stale_ledger = FakeLedger()
    entry = _revocation(ledger)
    unapplied = deny.filter_visible(_CTX, cached, ledger=ledger, connect=open_connection)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    stale_epoch = deny.filter_visible(_CTX, cached, ledger=ledger, connect=open_connection)
    stale_head = deny.filter_visible(_fresh_context(), cached, ledger=stale_ledger, connect=open_connection)
    assert (len(cached), len(unapplied), len(stale_epoch), len(stale_head)) == (6, 0, 0, 0)


def test_mfx24_branches(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    candidates = tuple(
        ref for ref in read_overlay(_CTX, 0, connect=open_connection)
        if ref["kind"] in {"wiki_section", "index_unit"} or ref == _CONTROL
    )
    before = deny.filter_visible(_CTX, candidates, ledger=ledger, connect=open_connection)
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    after = deny.filter_visible(_fresh_context(), candidates, ledger=ledger, connect=open_connection)
    assert ({ref["id"] for ref in before}, after) == ({"wiki-a", "index-a", "span-b"}, (_CONTROL,))


def test_mfx37_hold(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    entry = _revocation(ledger, hold=True)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    with closing(open_connection()) as conn:
        retained = conn.execute(
            "SELECT r.content FROM source_version AS v JOIN raw_object AS r "
            "ON r.namespace = v.namespace AND r.scope_ids = v.scope_ids AND r.sha256 = v.raw_hash "
            "WHERE v.namespace = ? AND v.source_id = ? AND v.revision = ?",
            (_CTX.namespace, _SOURCE["id"], _SOURCE["revision"]),
        ).fetchone()
        held = conn.execute("SELECT held FROM deny_event").fetchone()
    assert (retained, held, _pending_intents(path)) == ((_RAW,), (1,), 1)


def test_deny_changed_hold_replay_conflicts(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    entry = _revocation(ledger, hold=True)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    with pytest.raises(ValueError, match="^CONFLICT$"):
        deny.apply_revocation(_fresh_context(), replace(entry, hold=False), ledger=ledger, connect=open_connection)


def test_deny_epoch(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    deny.apply_revocation(_fresh_context(), entry, ledger=ledger, connect=open_connection)
    with closing(open_connection()) as conn:
        epoch = conn.execute(
            "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (_CTX.namespace,),
        ).fetchone()[0]
    assert epoch - _CTX.policy_epoch == 1


def test_deny_ledger(connect):
    path, open_connection = connect
    _seed(path)
    refs = read_overlay(_CTX, 0, connect=open_connection)
    cached = deny.filter_visible(_CTX, refs, ledger=FakeLedger(), connect=open_connection)
    visible = deny.filter_visible(_CTX, cached, ledger=None, connect=open_connection)
    assert (len(cached), len(visible)) == (6, 0)


@pytest.mark.parametrize("effect,old_revision", [("upsert", 1), ("remove", 1), ("upsert", 99)])
def test_deny_obsolete_target_advances_without_wedging(connect, effect, old_revision):
    path, open_connection = connect
    _seed(path)
    with closing(open_connection()) as conn:
        conn.execute("INSERT INTO canonical_revision (namespace, revision) VALUES (?, 2)", (_CTX.namespace,))
        conn.execute("INSERT INTO commit_overlay VALUES (?, 2, 'knowledge_rev', 'knowledge-a', 2, ?, 'scope-a')",
                     (_CTX.namespace, effect))
    ledger = FakeLedger()
    old = RefV1(namespace=_CTX.namespace, kind="knowledge_rev", id="knowledge-a", revision=old_revision)
    absent = RefV1(namespace=_CTX.namespace, kind="knowledge_rev", id="missing", revision=1)
    first = _revocation(ledger, target=old)
    second = _revocation(ledger, target=absent, checkpoint=2)
    deny.apply_revocation(_CTX, first, ledger=ledger, connect=open_connection)
    deny.apply_revocation(_fresh_context(), second, ledger=ledger, connect=open_connection)
    ctx = replace(_CTX, policy_epoch=_CTX.policy_epoch + 2)
    refs = read_overlay(ctx, 0, connect=open_connection)
    visible = deny.filter_visible(ctx, refs, ledger=ledger, connect=open_connection)
    with closing(open_connection()) as conn:
        applied_without_target = conn.execute(
            "SELECT count(*) FROM deny_event WHERE target_matched = 0",
        ).fetchone()[0]
    assert ({ref["id"] for ref in visible}, _pending_intents(path), applied_without_target) == (
        {"atom-a", "span-a", "span-b"}, 2, 2,
    )


@pytest.mark.parametrize("statement", [
    "UPDATE deny_event SET held = 0",
    "DELETE FROM deny_event",
    "INSERT OR REPLACE INTO deny_event SELECT * FROM deny_event",
    "INSERT OR REPLACE INTO deny_event SELECT namespace, 'replacement', scope_ids, checkpoint, "
    "target_kind, target_id, target_rev, held, policy_epoch, target_matched FROM deny_event",
    "UPDATE deny_suppression SET ref_id = ref_id || '-replacement'",
    "DELETE FROM deny_suppression",
    "INSERT OR REPLACE INTO deny_suppression SELECT * FROM deny_suppression",
    "UPDATE purge_intent SET state = 'pending'",
    "DELETE FROM purge_intent",
    "INSERT OR REPLACE INTO purge_intent SELECT * FROM purge_intent",
])
def test_deny_history_rejects_mutation(connect, statement):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    deny.apply_revocation(_CTX, _revocation(ledger, hold=True), ledger=ledger, connect=open_connection)
    with closing(open_connection()) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA recursive_triggers = OFF")
        with pytest.raises(sqlite3.IntegrityError, match=r"history (is immutable|already exists)"):
            conn.execute(statement)


def test_deny_unapplied_intersecting_partition_gates_cached_read(connect):
    path, open_connection = connect
    _seed(path)
    reader = replace(_CTX, effective_scope_ids=("scope-a", "scope-b"))
    ledger = FakeLedger(reader, partitions=(("scope-a",), ("scope-c",)))
    refs = read_overlay(reader, 0, connect=open_connection)
    cached = deny.filter_visible(reader, refs, ledger=ledger, connect=open_connection)
    _revocation(ledger, scopes=("scope-c",))
    disjoint = deny.filter_visible(reader, cached, ledger=ledger, connect=open_connection)
    _revocation(ledger)
    intersecting = deny.filter_visible(reader, cached, ledger=ledger, connect=open_connection)
    assert (len(cached), len(disjoint), len(intersecting)) == (6, 6, 0)


def test_deny_omitted_applied_partition_gates_read(connect):
    path, open_connection = connect
    _seed(path)
    reader = replace(_fresh_context(), effective_scope_ids=("scope-a", "scope-b"))
    ledger = FakeLedger(reader, partitions=(("scope-a",),))
    deny.apply_revocation(_CTX, _revocation(ledger), ledger=ledger, connect=open_connection)
    stale = FakeLedger(reader)
    assert deny.filter_visible(reader, (_CONTROL,), ledger=stale, connect=open_connection) == ()


@pytest.mark.parametrize("unavailable", [False, True])
def test_imp6_unapplied_head_cannot_hide_behind_stale_snapshot(connect, unavailable):
    path, open_connection = connect
    _seed(path)

    class LaggingLedger(FakeLedger):
        def intersecting_checkpoints(self, namespace, scope_ids):
            return {scope_ids: 0}

        def current_checkpoint(self, namespace, scope_ids):
            if unavailable:
                return None
            return super().current_checkpoint(namespace, scope_ids)

    ledger = LaggingLedger()
    _revocation(ledger)
    assert deny.filter_visible(_CTX, (_SOURCE,), ledger=ledger, connect=open_connection) == ()


def test_imp6_revocation_holds_ledger_guard_through_commit(connect):
    path, open_connection = connect
    _seed(path)
    guard = threading.Lock()
    observed = []

    class CoordinatedLedger(FakeLedger):
        def visibility_guard(self):
            return guard

    def trace(statement):
        if statement in ("BEGIN IMMEDIATE", "COMMIT"):
            observed.append((statement, guard.locked()))

    def traced_connection():
        conn = open_connection()
        conn.set_trace_callback(trace)
        return conn

    ledger = CoordinatedLedger()
    with ledger.visibility_guard():
        entry = _revocation(ledger)
    receipt = deny.apply_revocation(_CTX, entry, ledger=ledger, connect=traced_connection)
    assert receipt.policy_epoch == _CTX.policy_epoch + 1
    assert not guard.locked()
    assert observed == [("BEGIN IMMEDIATE", True), ("COMMIT", True)]


@pytest.mark.parametrize("malformed", [True, False])
def test_deny_malformed_or_raising_ledger_fails_closed(connect, malformed):
    path, open_connection = connect
    _seed(path)

    class BrokenLedger(FakeLedger):
        def current_checkpoint(self, namespace, scope_ids):
            if malformed:
                return True
            raise OSError("fake ledger unavailable")

        def intersecting_checkpoints(self, namespace, scope_ids):
            if malformed:
                return {scope_ids: True}
            raise OSError("fake ledger unavailable")

    ledger = BrokenLedger()
    entry = _revocation(ledger)
    with pytest.raises(ValueError, match="^DENIED$"):
        deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    assert deny.filter_visible(_CTX, (_CONTROL,), ledger=ledger, connect=open_connection) == ()


def test_deny_drains_ahead_ledger_in_order(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    first = _revocation(ledger)
    second = _revocation(ledger, checkpoint=2)
    with pytest.raises(ValueError, match="^CONFLICT$"):
        deny.apply_revocation(_CTX, second, ledger=ledger, connect=open_connection)
    receipt = deny.apply_revocation(_CTX, first, ledger=ledger, connect=open_connection)
    behind = deny.filter_visible(_fresh_context(), (_CONTROL,), ledger=ledger, connect=open_connection)
    deny.apply_revocation(_fresh_context(), second, ledger=ledger, connect=open_connection)
    caught_up = deny.filter_visible(
        replace(_CTX, policy_epoch=_CTX.policy_epoch + 2), (_CONTROL,), ledger=ledger, connect=open_connection,
    )
    assert (receipt.checkpoint, behind, caught_up) == (1, (), (_CONTROL,))


def test_deny_intent_failure_rolls_back_and_chains_conflict(connect):
    path, open_connection = connect
    _seed(path)
    with closing(open_connection()) as conn:
        conn.execute("CREATE TRIGGER reject_intent BEFORE INSERT ON purge_intent "
                     "BEGIN SELECT RAISE(ABORT, 'synthetic intent failure'); END")
    ledger = FakeLedger()
    entry = _revocation(ledger)
    with pytest.raises(ValueError, match="^CONFLICT$") as failure:
        deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    with closing(open_connection()) as conn:
        state = conn.execute(
            "SELECT policy_epoch, (SELECT count(*) FROM deny_event), "
            "(SELECT count(*) FROM deny_suppression), (SELECT count(*) FROM purge_intent) FROM namespace_policy"
        ).fetchone()
    assert (isinstance(failure.value.__cause__, sqlite3.IntegrityError), state) == (
        True, (_CTX.policy_epoch, 0, 0, 0),
    )


def test_deny_writer_busy_chains_timeout(connect):
    path, open_connection = connect
    _seed(path)
    ledger = FakeLedger()
    entry = _revocation(ledger)

    def impatient_connection():
        conn = open_connection()
        conn.execute("PRAGMA busy_timeout = 0")
        return conn

    with closing(open_connection()) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="^TIMEOUT$") as failure:
            deny.apply_revocation(_CTX, entry, ledger=ledger, connect=impatient_connection)
    assert failure.value.__cause__.sqlite_errorcode == sqlite3.SQLITE_BUSY


@pytest.mark.parametrize(("error_type", "sqlite_code", "expected"), [
    (sqlite3.OperationalError, sqlite3.SQLITE_BUSY, "TIMEOUT"),
    (sqlite3.IntegrityError, sqlite3.SQLITE_CONSTRAINT, "CONFLICT"),
])
def test_deny_filter_visible_propagates_coded_sqlite_read_failure(error_type, sqlite_code, expected):
    read_error = error_type("synthetic SQLite read failure")
    read_error.sqlite_errorcode = sqlite_code

    class FailingReader(sqlite3.Connection):
        def execute(self, sql, parameters=(), /):
            if sql.startswith("SELECT"):
                raise read_error
            return super().execute(sql, parameters)

    def open_connection():
        return sqlite3.connect(":memory:", factory=FailingReader)

    with pytest.raises(ValueError, match=f"^{expected}$") as failure:
        deny.filter_visible(_CTX, (_CONTROL,), ledger=FakeLedger(), connect=open_connection)
    assert failure.value.__cause__ is read_error


def test_deny_ledger_io_does_not_hold_writer_lock(connect):
    path, open_connection = connect
    _seed(path)

    def assert_writer_available():
        with closing(open_connection()) as conn:
            conn.execute("PRAGMA busy_timeout = 0")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("ROLLBACK")

    class ProbingLedger(FakeLedger):
        def current_checkpoint(self, namespace, scope_ids):
            assert_writer_available()
            return super().current_checkpoint(namespace, scope_ids)

        def event_at(self, namespace, scope_ids, checkpoint):
            assert_writer_available()
            return super().event_at(namespace, scope_ids, checkpoint)

    ledger = ProbingLedger()
    entry = _revocation(ledger)
    receipt = deny.apply_revocation(_CTX, entry, ledger=ledger, connect=open_connection)
    assert receipt.checkpoint == 1


def _require_ntfs(path):
    if sys.platform != "win32" or not _PYTHON.is_file():
        pytest.skip("Live restart requires Windows and the designated interpreter")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    volume = ctypes.create_unicode_buffer(32768)
    filesystem = ctypes.create_unicode_buffer(32)
    if not kernel.GetVolumePathNameW(str(path), volume, len(volume)):
        pytest.skip("Could not resolve the disposable database volume")
    if not kernel.GetVolumeInformationW(volume, None, 0, None, None, None, filesystem, len(filesystem)):
        pytest.skip("Could not identify the disposable database filesystem")
    if filesystem.value.upper() != "NTFS":
        pytest.skip("Live restart requires a disposable NTFS database")


def _apply_in_child(path):
    ledger = FakeLedger()
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=lambda: _connect(path))


_CHILD = """
import runpy
import sys
from pathlib import Path
import cognia

try:
    assert Path(cognia.__file__).resolve().is_relative_to(
        Path(sys.argv[1]).resolve().parents[2] / "src"
    )
except AssertionError:
    print("BAD_IMPORT_ROOT", file=sys.stderr, flush=True)
    raise
worker = runpy.run_path(sys.argv[1])["_apply_in_child"]
print("STARTED", file=sys.stderr, flush=True)
worker(Path(sys.argv[2]))
print("COMMITTED", flush=True)
sys.stdin.read(1)
"""


def _expect_ack(stream, expected, deadline):
    lines = Queue()
    threading.Thread(target=lambda: lines.put(stream.readline()), daemon=True).start()
    try:
        line = lines.get(timeout=max(0, deadline - time.monotonic()))
    except Empty:
        pytest.fail(f"Child timed out before {expected} ACK")
    if expected == "STARTED" and line.rstrip() == "BAD_IMPORT_ROOT":
        pytest.skip("Child imported Cognia outside the designated worktree")
    if line.rstrip() != expected:
        pytest.fail(f"Expected {expected} ACK, received {line!r}")


@pytest.mark.live
def test_deny_restart(connect):
    path, open_connection = connect
    _require_ntfs(path.parent)
    _seed(path)
    deadline = time.monotonic() + 30
    try:
        child = subprocess.Popen(
            [str(_PYTHON), "-c", _CHILD, str(Path(__file__).resolve()), str(path)],
            env={**os.environ, "PYTHONPATH": _SRC.as_posix()},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    except PermissionError:
        pytest.skip("The designated child interpreter could not be executed")
    try:
        _expect_ack(child.stderr, "STARTED", deadline - 5)
        _expect_ack(child.stdout, "COMMITTED", deadline - 5)
    finally:
        child.kill()
        child.wait(timeout=max(0, deadline - time.monotonic()))
        child.stdin.close()
        child.stdout.close()
        child.stderr.close()
    ledger = FakeLedger()
    entry = _revocation(ledger)
    before_replay = _pending_intents(path)
    deny.apply_revocation(_fresh_context(), entry, ledger=ledger, connect=open_connection)
    assert (before_replay, _pending_intents(path)) == (1, 1)
