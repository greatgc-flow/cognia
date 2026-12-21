import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from queue import Empty, Queue
from tempfile import gettempdir
from threading import Thread
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest

from cognia.contracts.ports import CaptureContext, StoredResult
from cognia.storage.migrations import MIGRATIONS, migrate


_REPO_ROOT = Path(__file__).resolve().parents[2]
_LEGACY_SQL = Path(__file__).resolve().parents[1] / "fixtures" / "w1a_upgrade" / "authority.sql"
_CTX = CaptureContext("actor-1", "fixture", ("engineering",), "M1")
_D1 = sha256(b'["D1"]').hexdigest()
_D2 = sha256(b'["D2"]').hexdigest()
_OUTBOX = "SELECT * FROM outbox ORDER BY event_id"
_CANONICAL_OUTBOX = "SELECT * FROM canonical_outbox ORDER BY event_id"
_RECEIPTS = "SELECT * FROM receipt ORDER BY receipt_id"
_LEGACY_RECEIPTS = "SELECT * FROM capture_receipt ORDER BY receipt_id"


def _rows(db, sql, params=()):
    return db.execute(sql, params).fetchall()


def _checks(db):
    return (
        _rows(db, "PRAGMA foreign_keys"),
        _rows(db, "PRAGMA foreign_key_check"),
        _rows(db, "PRAGMA integrity_check"),
    )


@pytest.fixture
def legacy_path():
    # Inherit the temp root's ACL so the restricted Windows test process can open it.
    root = Path(gettempdir()) / f"cognia-authority-{uuid4().hex}"
    root.mkdir()
    path = root / "authority.sqlite"
    try:
        with closing(sqlite3.connect(path)) as db:
            db.executescript(_LEGACY_SQL.read_text(encoding="utf-8"))
        yield path
    finally:
        for suffix in ("-shm", "-wal", "-journal", ""):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        root.rmdir()


@pytest.fixture
def db(legacy_path):
    with closing(sqlite3.connect(legacy_path, isolation_level=None)) as db:
        yield db


def _steps(authority):
    return (authority.authority_migration(1),)


def _proposal(db, proposal_id, digest, value, namespace="fixture"):
    db.execute(
        "INSERT INTO proposal "
        "(namespace, proposal_id, base_rev, policy_epoch, read_set_json, ops_json, "
        "digest, state, author, review_scope) VALUES (?, ?, 1, 1, '[]', ?, ?, "
        "'COMMIT_READY', 'actor-1', 'engineering')",
        (namespace, proposal_id, json.dumps([value]), digest),
    )


def _approval(db, approval_id, proposal_id, digest, namespace="fixture"):
    db.execute(
        "INSERT INTO approval "
        "(namespace, approval_id, proposal_id, proposal_digest, reviewer, policy_epoch, "
        "decision, expires_at) VALUES (?, ?, ?, ?, 'reviewer-1', 1, 'APPROVE', "
        "'2030-01-01T00:00:00Z')",
        (namespace, approval_id, proposal_id, digest),
    )


def _revision(db, revision, proposal_id=None):
    db.execute(
        "INSERT INTO canonical_revision (namespace, revision, proposal_id) VALUES (?, ?, ?)",
        ("fixture", revision, proposal_id),
    )


def _receipt(db, receipt_id, *, namespace="fixture", actor="actor-1", operation="patch", key="idem-1"):
    db.execute(
        "INSERT INTO receipt "
        "(namespace, actor, operation, idempotency_key, receipt_id, request_digest, result_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (namespace, actor, operation, key, receipt_id, _D1, json.dumps({"request_id": receipt_id})),
    )


@pytest.mark.parametrize("replacement", ["insert", "update"])
def test_mfx10_digest_fk(db, replacement):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _approval(db, "approval-1", "proposal-1", _D1)

    with pytest.raises(sqlite3.IntegrityError) as unchanged_digest:
        db.execute(
            "UPDATE proposal SET ops_json = ? WHERE proposal_id = 'proposal-1'",
            (json.dumps(["D2"]),),
        )
    with pytest.raises(sqlite3.IntegrityError) as changed_payload:
        db.execute(
            "UPDATE proposal SET digest = ?, ops_json = ? WHERE proposal_id = 'proposal-1'",
            (_D2, json.dumps(["D2"])),
        )
    _proposal(db, "proposal-2", _D2, "D2")
    with pytest.raises(sqlite3.IntegrityError) as rebound:
        db.execute("UPDATE approval SET proposal_id = 'proposal-2' WHERE approval_id = 'approval-1'")
    with pytest.raises(sqlite3.IntegrityError) as replaced_binding:
        db.execute(
            "UPDATE approval SET proposal_id = 'proposal-2', proposal_digest = ? WHERE approval_id = 'approval-1'",
            (_D2,),
        )
    with pytest.raises(sqlite3.IntegrityError) as replaced_proposal:
        if replacement == "insert":
            db.execute(
                "INSERT OR REPLACE INTO proposal SELECT namespace, proposal_id, base_rev, policy_epoch, "
                "read_set_json, ?, digest, state, author, review_scope FROM proposal WHERE proposal_id = 'proposal-1'",
                (json.dumps(["D2"]),),
            )
        else:
            db.execute(
                "UPDATE OR REPLACE proposal SET proposal_id = 'proposal-1', digest = ? "
                "WHERE proposal_id = 'proposal-2'",
                (_D1,),
            )

    actual = _rows(
        db, "SELECT p.proposal_id, p.digest, p.ops_json FROM approval AS a JOIN proposal AS p "
        "ON (a.namespace, a.proposal_id, a.proposal_digest) = (p.namespace, p.proposal_id, p.digest)",
    )
    assert (
        unchanged_digest.value.sqlite_errorcode, changed_payload.value.sqlite_errorcode,
        rebound.value.sqlite_errorcode, replaced_binding.value.sqlite_errorcode,
        replaced_proposal.value.sqlite_errorcode, actual,
    ) == (
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY,
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, sqlite3.SQLITE_CONSTRAINT_TRIGGER,
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, [("proposal-1", _D1, json.dumps(["D1"]))],
    )


@pytest.mark.parametrize("statement, params", [
    (
        "INSERT OR REPLACE INTO approval SELECT namespace, approval_id, revision, 'proposal-2', ?, "
        "reviewer, policy_epoch, decision, expires_at, NULL FROM approval",
        (_D2,),
    ),
    (
        "INSERT OR REPLACE INTO approval SELECT namespace, 'approval-2', revision, proposal_id, proposal_digest, "
        "reviewer, policy_epoch, decision, expires_at, NULL FROM approval",
        (),
    ),
    ("DELETE FROM approval", ()),
], ids=["replace-by-id", "replace-by-review", "delete"])
def test_mfx10_approval_history(db, statement, params):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _proposal(db, "proposal-2", _D2, "D2")
    _approval(db, "approval-1", "proposal-1", _D1)
    db.execute("UPDATE approval SET revoked_at = '2029-01-01T00:00:00Z'")
    before = _rows(db, "SELECT * FROM approval")
    with pytest.raises(sqlite3.IntegrityError) as exc:
        db.execute(statement, params)

    assert (exc.value.sqlite_errorcode, _rows(db, "SELECT * FROM approval")) == (
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, before,
    )


def test_mfx10_revocation_cannot_be_cleared_or_redated(db):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _approval(db, "approval-1", "proposal-1", _D1)
    revoked_at = "2029-01-01T00:00:00Z"
    db.execute("UPDATE approval SET revoked_at = ?", (revoked_at,))

    with pytest.raises(sqlite3.IntegrityError) as cleared:
        db.execute("UPDATE approval SET revoked_at = NULL")
    with pytest.raises(sqlite3.IntegrityError) as redated:
        db.execute("UPDATE approval SET revoked_at = '2029-01-02T00:00:00Z'")

    assert (cleared.value.sqlite_errorcode, redated.value.sqlite_errorcode,
            _rows(db, "SELECT revoked_at FROM approval")) == (
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, sqlite3.SQLITE_CONSTRAINT_TRIGGER, [(revoked_at,)],
    )


@pytest.mark.parametrize("reference", ["approval", "revision"])
def test_mfx10_rejects_deferred_delete_of_referenced_proposal(db, reference):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _proposal(db, "draft", _D2, "D2")
    if reference == "approval":
        _approval(db, "approval-1", "proposal-1", _D1)
    else:
        _revision(db, 1, "proposal-1")

    v1_ledger = _rows(db, "SELECT version, digest FROM schema_migration ORDER BY version")
    guards = authority.authority_proposal_guards_migration(2)
    version = migrate(db, (*_steps(authority), guards))

    db.execute("BEGIN")
    try:
        db.execute("PRAGMA defer_foreign_keys = ON")
        db.execute("DELETE FROM proposal WHERE proposal_id = 'draft'")
        with pytest.raises(sqlite3.IntegrityError) as deleted:
            db.execute("DELETE FROM proposal WHERE proposal_id = 'proposal-1'")
        db.execute("COMMIT")
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")

    proposals = _rows(db, "SELECT proposal_id, digest, ops_json FROM proposal")
    ledger = _rows(db, "SELECT version, digest FROM schema_migration ORDER BY version")
    assert (version, ledger, deleted.value.sqlite_errorcode, proposals, _checks(db)) == (
        2, [*v1_ledger, (2, guards[1])], sqlite3.SQLITE_CONSTRAINT_TRIGGER,
        [("proposal-1", _D1, json.dumps(["D1"]))], ([(1,)], [], [("ok",)]),
    )


def test_mfx10_update_replace_preserves_unapproved_proposals(db):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _proposal(db, "proposal-2", _D2, "D2")
    migrate(db, (*_steps(authority), authority.authority_proposal_guards_migration(2)))

    with pytest.raises(sqlite3.IntegrityError) as replaced:
        db.execute("UPDATE OR REPLACE proposal SET digest = ? WHERE proposal_id = 'proposal-1'", (_D2,))

    proposals = _rows(db, "SELECT proposal_id, digest, ops_json FROM proposal ORDER BY proposal_id")
    assert (replaced.value.sqlite_errorcode, proposals) == (
        sqlite3.SQLITE_CONSTRAINT_TRIGGER,
        [("proposal-1", _D1, json.dumps(["D1"])), ("proposal-2", _D2, json.dumps(["D2"]))],
    )


def test_mfx12_revision_unique(db, legacy_path):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _revision(db, 1)
    _proposal(db, "proposal-1", _D1, "D1")
    _proposal(db, "proposal-2", _D2, "D2")
    with closing(sqlite3.connect(legacy_path, isolation_level=None)) as contender:
        contender.execute("PRAGMA foreign_keys = ON")
        candidate_bases = _rows(contender, "SELECT base_rev FROM proposal ORDER BY proposal_id")
        _revision(db, 2, "proposal-1")
        with pytest.raises(sqlite3.IntegrityError) as exc:
            _revision(contender, 2, "proposal-2")

    head = _rows(db, "SELECT revision, proposal_id FROM canonical_revision WHERE revision >= 2")
    assert (candidate_bases, exc.value.sqlite_errorcode, head) == (
        [(1,), (1,)], sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, [(2, "proposal-1")],
    )


def test_x30_worker(db, legacy_path):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    opened = []

    def open_owner_connection():
        opened.append(True)
        return sqlite3.connect(legacy_path, isolation_level=None)

    with authority.canonical_writer(role="owner", connect=open_owner_connection) as owner:
        _revision(owner, 1)
    opened.clear()

    with pytest.raises(ValueError) as exc:
        with authority.canonical_writer(role="worker", connect=open_owner_connection) as writer:
            _revision(writer, 2)

    revisions = _rows(db, "SELECT revision FROM canonical_revision ORDER BY revision")
    assert (exc.value.args[0], opened, revisions) == ("DENIED", [], [(1,)])


def test_authority_writer_requires_explicit_transaction_end(db, legacy_path):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    with pytest.raises(RuntimeError, match="unfinished transaction"):
        with authority.canonical_writer(role="owner", connect=lambda: sqlite3.connect(legacy_path)) as owner:
            _revision(owner, 1)

    assert _rows(db, "SELECT revision FROM canonical_revision") == []


def test_mfx15_replay(db):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _receipt(db, "receipt-patch")
    _revision(db, 1)
    db.execute(
        "INSERT INTO canonical_outbox (namespace, canonical_rev, event_type, target, digest) "
        "VALUES ('fixture', 1, 'CANONICAL_CHANGED', 'item-1', ?)",
        (_D1,),
    )
    queries = (_LEGACY_RECEIPTS, _OUTBOX, _RECEIPTS, _CANONICAL_OUTBOX)
    before = tuple(_rows(db, query) for query in queries)
    legacy_digest, legacy_result = db.execute(
        "SELECT request_digest, result_json FROM capture_receipt WHERE receipt_id = 'receipt-1'"
    ).fetchone()

    replay = authority.lookup_receipt(db, _CTX, "patch", "idem-1", _D1)
    legacy_replay = authority.lookup_receipt(db, _CTX, "capture", "idem-1", legacy_digest)
    with pytest.raises(ValueError) as canonical_conflict:
        authority.lookup_receipt(db, _CTX, "patch", "idem-1", _D2)
    with pytest.raises(ValueError) as capture_conflict:
        authority.lookup_receipt(db, _CTX, "capture", "idem-1", _D2)
    with pytest.raises(sqlite3.IntegrityError) as replaced:
        db.execute(
            "INSERT OR REPLACE INTO receipt SELECT namespace, 'receipt-replacement', actor, operation, "
            "idempotency_key, ?, result_json FROM receipt",
            (_D2,),
        )
    with pytest.raises(sqlite3.IntegrityError) as overwritten:
        db.execute("UPDATE receipt SET request_digest = ?", (_D2,))
    with pytest.raises(sqlite3.IntegrityError) as deleted:
        db.execute("DELETE FROM receipt")

    after = tuple(_rows(db, query) for query in queries)
    assert (
        replay, legacy_replay, canonical_conflict.value.args[0], capture_conflict.value.args[0],
        replaced.value.sqlite_errorcode, overwritten.value.sqlite_errorcode, deleted.value.sqlite_errorcode, after,
    ) == (
        StoredResult(_D1, {"request_id": "receipt-patch"}),
        StoredResult(legacy_digest, json.loads(legacy_result)),
        "CONFLICT", "CONFLICT", sqlite3.SQLITE_CONSTRAINT_TRIGGER,
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, sqlite3.SQLITE_CONSTRAINT_TRIGGER, before,
    )


def test_authority_fk(db):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _proposal(db, "proposal-1", _D1, "D1")
    _approval(db, "approval-1", "proposal-1", _D1)

    with pytest.raises(sqlite3.IntegrityError) as missing:
        _approval(db, "missing", "missing", _D2)
    with pytest.raises(sqlite3.IntegrityError) as foreign_namespace:
        _approval(db, "cross-namespace", "proposal-1", _D1, namespace="other")

    assert (missing.value.sqlite_errorcode, foreign_namespace.value.sqlite_errorcode,
            _rows(db, "SELECT approval_id FROM approval"), _checks(db)) == (
        sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY, sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY,
        [("approval-1",)], ([(1,)], [], [("ok",)]),
    )


@pytest.mark.parametrize("prefix, suffix", [("", ""), ("OR IGNORE", ""), ("", "ON CONFLICT DO NOTHING")])
def test_authority_unique(db, prefix, suffix):
    from cognia.storage import authority

    migrate(db, _steps(authority))
    _receipt(db, "original")
    _receipt(db, "other-actor", actor="actor-2")
    _receipt(db, "other-namespace", namespace="other")
    _receipt(db, "other-operation", operation="correct")
    _receipt(db, "other-key", key="idem-2")

    with pytest.raises(sqlite3.IntegrityError) as duplicate:
        db.execute(
            f"INSERT {prefix} INTO receipt "
            "SELECT namespace, 'duplicate', actor, operation, idempotency_key, request_digest, result_json "
            f"FROM receipt WHERE receipt_id = 'original' {suffix}"
        )

    scoped_rows = _rows(
        db, "SELECT receipt_id FROM receipt WHERE namespace = ? AND actor = ? "
        "AND operation = ? AND idempotency_key = ?",
        ("fixture", "actor-1", "patch", "idem-1"),
    )
    lookups = (
        (_CTX, "patch", "idem-1", "original"),
        (replace(_CTX, actor_ref="actor-2"), "patch", "idem-1", "other-actor"),
        (replace(_CTX, namespace="other"), "patch", "idem-1", "other-namespace"),
        (_CTX, "correct", "idem-1", "other-operation"),
        (_CTX, "patch", "idem-2", "other-key"),
    )
    replays = [authority.lookup_receipt(db, ctx, op, key, _D1) for ctx, op, key, _ in lookups]
    assert (duplicate.value.sqlite_errorcode, scoped_rows, replays) == (
        sqlite3.SQLITE_CONSTRAINT_TRIGGER, [("original",)],
        [StoredResult(_D1, {"request_id": receipt_id}) for _, _, _, receipt_id in lookups],
    )


def test_authority_upgrade(db):
    before = _rows(db, _OUTBOX)
    legacy_version = migrate(db, MIGRATIONS[:4])
    ledger_query = "SELECT version, digest FROM schema_migration ORDER BY version"
    legacy_ledger = _rows(db, ledger_query)

    version = migrate(db, MIGRATIONS)
    registered = _rows(db, ledger_query)
    expected = [(number, step[1]) for number, step in enumerate(MIGRATIONS, 1)]

    assert (legacy_version, legacy_ledger, version, registered, len(before), _rows(db, _OUTBOX), _checks(db)) == (
        4, expected[:4], len(MIGRATIONS), expected, 2, before, ([(1,)], [], [("ok",)]),
    )


def test_authority_outbox(db):
    from cognia.storage import authority

    ddl = "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = 'outbox'"
    before = _rows(db, ddl)
    steps = _steps(authority)
    redefine_outbox = re.compile(
        r'\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?outbox\b', re.IGNORECASE,
    )
    duplicate_definitions = [sql for _, _, statements in steps for sql in statements if redefine_outbox.search(sql)]
    migrate(db, steps)
    companion = _rows(db, "SELECT name FROM sqlite_schema WHERE type = 'table' AND name = 'canonical_outbox'")

    assert (duplicate_definitions, _rows(db, ddl), companion) == ([], before, [("canonical_outbox",)])


_UPGRADE_CHILD = r"""
from pathlib import Path
import sys

try:
    import cognia
    assert Path(cognia.__file__).resolve().is_relative_to(Path(sys.argv[2]).resolve())
except (ImportError, AssertionError):
    print("invalid-import", file=sys.stderr, flush=True)
    raise
print("import-ok", file=sys.stderr, flush=True)
if sys.stdin.readline() != "start\n":
    raise RuntimeError("Migration start signal missing")

import sqlite3
from contextlib import closing

from cognia.storage import authority
from cognia.storage.migrations import migrate

with closing(sqlite3.connect(sys.argv[1], timeout=10)) as db:
    def report_begin(statement):
        if statement == "BEGIN IMMEDIATE":
            print("begin", file=sys.stderr, flush=True)

    db.set_trace_callback(report_begin)
    print(migrate(db, (authority.authority_migration(1),)))
"""


def _upgrade_child_command(legacy_path):
    src = _REPO_ROOT / "src"
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if key in os.environ}
    env["PYTHONPATH"] = src.as_posix()
    return [sys.executable, "-c", _UPGRADE_CHILD, str(legacy_path), str(src.resolve())], _REPO_ROOT, env


def _wait_for_signal(process, expected, deadline):
    messages = Queue()
    Thread(target=lambda: messages.put(process.stderr.readline().strip()), daemon=True).start()
    try:
        signal = messages.get(timeout=max(0, deadline - monotonic()))
    except Empty:
        pytest.fail(f"Timed out waiting for migration child signal {expected!r}")
    if signal == "invalid-import":
        pytest.skip("NOT_RUN: migration child imported Cognia outside the worktree or could not import it")
    if expected == "import-ok" and "access is denied" in signal.casefold():
        pytest.skip("NOT_RUN: access to the migration child interpreter was denied")
    if signal != expected:
        pytest.fail(f"Expected migration child signal {expected!r}, received {signal!r}")


def _wait_for_upgrade_exit(process, deadline):
    process.wait(timeout=max(1, deadline - monotonic()))


def test_authority_upgrade_reaps_child_after_deadline():
    process = Mock(spec=subprocess.Popen)

    _wait_for_upgrade_exit(process, monotonic())

    process.wait.assert_called_once_with(timeout=1)


def test_authority_upgrade_child_targets_current_repo_root():
    legacy_path = Path("legacy.db")
    argv, cwd, env = _upgrade_child_command(legacy_path)

    assert cwd == Path(__file__).resolve().parents[2]
    assert cwd.is_dir()
    assert argv == [sys.executable, "-c", _UPGRADE_CHILD, str(legacy_path), str((cwd / "src").resolve())]
    assert env["PYTHONPATH"] == (cwd / "src").as_posix()
    assert "a2b-authority" not in _UPGRADE_CHILD


@pytest.mark.live
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows NTFS")
def test_authority_windows_upgrade(db, legacy_path):
    from ctypes import WinDLL, WinError, create_unicode_buffer, get_last_error

    from cognia.storage import authority

    deadline = monotonic() + 30
    work_deadline = deadline - 3
    filesystem = create_unicode_buffer(32)
    kernel = WinDLL("kernel32", use_last_error=True)
    if not kernel.GetVolumeInformationW(
        legacy_path.anchor, None, 0, None, None, None, filesystem, len(filesystem),
    ):
        raise WinError(get_last_error())
    if filesystem.value != "NTFS":
        pytest.skip("Requires the disposable database to reside on NTFS")

    before = _rows(db, _OUTBOX)
    step = authority.authority_migration(1)
    processes = []
    argv, cwd, env = _upgrade_child_command(legacy_path)
    try:
        for _ in range(2):
            try:
                process = subprocess.Popen(
                    argv, cwd=cwd, env=env, text=True, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
            except (FileNotFoundError, PermissionError) as exc:
                pytest.skip(f"NOT_RUN: migration child interpreter unavailable ({exc})")
            processes.append(process)
        for process in processes:
            _wait_for_signal(process, "import-ok", work_deadline)

        # Hold the initial writer lock until both children enter A2's BEGIN.
        db.execute("BEGIN IMMEDIATE")
        for process in processes:
            process.stdin.write("start\n")
            process.stdin.flush()
        for process in processes:
            _wait_for_signal(process, "begin", work_deadline)
        db.execute("ROLLBACK")

        outcomes = []
        for process in processes:
            output, error = process.communicate(timeout=max(0, work_deadline - monotonic()))
            outcomes.append((process.returncode, output.strip(), error.strip()))
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")
        for process in processes:
            if process.poll() is None:
                process.kill()
        for process in processes:
            _wait_for_upgrade_exit(process, deadline)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()

    db.execute("PRAGMA foreign_keys = ON")
    ledger = _rows(db, "SELECT version, digest FROM schema_migration ORDER BY version")
    assert (outcomes, ledger, len(before), _rows(db, _OUTBOX), _checks(db)) == (
        [(0, "1", ""), (0, "1", "")], [(1, step[1])], 2, before, ([(1,)], [], [("ok",)]),
    )
