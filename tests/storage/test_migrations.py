import json
import sqlite3
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest


_LEGACY = Path(__file__).resolve().parents[1] / "fixtures" / "w1a_upgrade"


def _step(version: int, *statements: str) -> tuple[int, str, tuple[str, ...]]:
    encoded = json.dumps(statements, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return version, sha256(encoded).hexdigest(), statements


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


def test_migration_empty(db):
    from cognia.storage.migrations import migrate

    version = migrate(db, ())
    ledger = db.execute("SELECT version, digest FROM schema_migration").fetchall()
    assert (version, ledger) == (0, [])


def test_migration_repeat(db):
    from cognia.storage.migrations import migrate

    step = _step(1, "CREATE TABLE migration_probe (id INTEGER)", "INSERT INTO migration_probe VALUES (1)")
    first = migrate(db, (step,))
    second = migrate(db, (step,))
    ledger = db.execute("SELECT version, digest FROM schema_migration").fetchall()
    rows = db.execute("SELECT id FROM migration_probe").fetchall()
    assert (first, second, ledger, rows) == (1, 1, [(1, step[1])], [(1,)])


def test_migration_legacy(tmp_path):
    from cognia.storage.migrations import migrate

    expected = json.loads((_LEGACY / "expected.json").read_text(encoding="utf-8"))
    raw_keys = "SELECT namespace, scope_ids, sha256 FROM raw_object ORDER BY namespace, scope_ids, sha256"
    with closing(sqlite3.connect(tmp_path / "authority.sqlite")) as connection:
        connection.executescript((_LEGACY / "authority.sql").read_text(encoding="utf-8"))
        raw_before = connection.execute(raw_keys).fetchall()

        version = migrate(connection, (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),))

        actual = {
            "source_ids": [row[0] for row in connection.execute("SELECT source_id FROM source ORDER BY source_id")],
            "source_versions": [list(row) for row in connection.execute(
                "SELECT source_id, revision FROM source_version ORDER BY source_id, revision"
            )],
            "receipt_ids": [row[0] for row in connection.execute(
                "SELECT receipt_id FROM capture_receipt ORDER BY receipt_id"
            )],
            "outbox_count": connection.execute("SELECT count(*) FROM outbox").fetchone()[0],
            "outbox": [list(row) for row in connection.execute(
                "SELECT event_id, job_id, source_id, source_revision FROM outbox ORDER BY event_id"
            )],
        }
        raw_after = connection.execute(raw_keys).fetchall()
    assert (version, actual, raw_after) == (1, expected, raw_before)


def test_migration_fault(db):
    from cognia.storage.migrations import migrate

    step = _step(
        1,
        "CREATE TABLE migration_parent (id INTEGER PRIMARY KEY)",
        "CREATE TABLE migration_child (parent_id INTEGER REFERENCES migration_parent(id))",
        "INSERT INTO migration_child VALUES (1)",
    )
    with pytest.raises(sqlite3.IntegrityError):
        migrate(db, (step,))

    tables = db.execute(
        "SELECT name FROM sqlite_schema WHERE type = 'table' AND name IN ('migration_parent', 'migration_child')"
    ).fetchall()
    assert (db.in_transaction, tables) == (False, [])


def test_migration_drift(db):
    from cognia.storage.migrations import migrate

    migrate(db, (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),))
    changed = _step(1, "CREATE TABLE migration_probe (id TEXT)")
    with pytest.raises(ValueError) as exc:
        migrate(db, (changed,))
    assert exc.value.args[0] == "SCHEMA_DRIFT"


def test_migration_newer(db):
    from cognia.storage.migrations import migrate

    migrate(db, (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),))
    with pytest.raises(ValueError) as exc:
        migrate(db, ())
    assert exc.value.args[0] == "SCHEMA_NEWER"


@pytest.mark.live
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows NTFS")
def test_migration_windows_lock(tmp_path):
    from ctypes import WinDLL, WinError, create_unicode_buffer, get_last_error

    from cognia.storage.migrations import migrate

    filesystem = create_unicode_buffer(32)
    kernel = WinDLL("kernel32", use_last_error=True)
    if not kernel.GetVolumeInformationW(tmp_path.anchor, None, 0, None, None, None, filesystem, len(filesystem)):
        raise WinError(get_last_error())
    if filesystem.value != "NTFS":
        pytest.skip("The pytest temporary directory must be on NTFS")

    path = tmp_path / "authority.sqlite"
    steps = (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),)
    with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path, timeout=0)) as contender:
        migrate(writer, ())
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as exc:
            migrate(contender, steps)
        ledger = writer.execute("SELECT version FROM schema_migration").fetchall()
    assert (exc.value.sqlite_errorcode, ledger) == (sqlite3.SQLITE_BUSY, [])


def test_migration_gap(db):
    from cognia.storage.migrations import migrate

    first = _step(1, "CREATE TABLE migration_first (id INTEGER)")
    third = _step(3, "CREATE TABLE migration_third (id INTEGER)")
    with pytest.raises(ValueError) as exc:
        migrate(db, (first, third))
    assert exc.value.args[0] == "SCHEMA_GAP"
