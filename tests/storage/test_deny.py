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


_SRC = Path("D:/Engram2/workspace/cognia/.worktrees/a5-deny/src")
_PYTHON = Path("D:/Engram2/workspace/cognia/.venv/Scripts/python.exe")
_CTX = AuthorityContext("owner-a", "synthetic", ("scope-a",), None, "owner", 7)
_SOURCE = RefV1(namespace=_CTX.namespace, kind="source_version", id="source-a", revision=1)
_CONTROL = RefV1(namespace=_CTX.namespace, kind="span", id="span-b", revision=1)
_RAW = b"synthetic source under retention"


class FakeLedger:
    """The external head advances separately from application to SQLite."""

    def __init__(self, ctx=_CTX):
        self._events = {}
        self._heads = {(ctx.namespace, ctx.effective_scope_ids): 0}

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


def _connect(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def _seed(path):
    SQLiteCaptureStore(path)
    with closing(_connect(path)) as conn:
        migrate(conn, (*MIGRATIONS, deny.deny_migration(len(MIGRATIONS) + 1)))
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO namespace_policy VALUES (?, ?)", (_CTX.namespace, _CTX.policy_epoch))
        partition = (_CTX.namespace, '["scope-a"]')
        for source_id, content in ((_SOURCE["id"], _RAW), ("source-b", b"independent synthetic source")):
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

    # Keep A5 API lookup in each test's call phase.
    return path, open_connection


def _revocation(ledger, *, hold=False):
    entry = deny.DenyEvent(
        event_id="revoke-a", namespace=_CTX.namespace, scope_ids=_CTX.effective_scope_ids,
        checkpoint=1, target_ref=_SOURCE, hold=hold,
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
    assert (retained, _pending_intents(path)) == ((_RAW,), 1)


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
        Path("D:/Engram2/workspace/cognia/.worktrees/a5-deny/src").resolve()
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
