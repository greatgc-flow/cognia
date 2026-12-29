import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

import pytest


_LEGACY = Path(__file__).resolve().parents[1] / "fixtures" / "w1a_upgrade"


def _step(version: int, *statements: str) -> tuple[int, str, tuple[str, ...]]:
    encoded = json.dumps(statements, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return version, sha256(encoded).hexdigest(), statements


def add_newer_step(path: Path) -> None:
    """Commit the next contiguous ledger row, as a later release would."""
    with closing(sqlite3.connect(path)) as conn, conn:
        version, = conn.execute("SELECT MAX(version) FROM schema_migration").fetchone()
        conn.execute("INSERT INTO schema_migration VALUES (?, 'invented later step')", (version + 1,))


def crash_after_newer_step(path: Path, *, shm: bool) -> None:
    """Like `add_newer_step`, but the later release stops before SQLite merges its WAL into the ledger."""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute("CREATE TABLE unmerged (id INTEGER)")
        add_newer_step(path)
    if not shm:
        path.with_name(path.name + "-shm").unlink()
    assert path.with_name(path.name + "-wal").stat().st_size


def ledger_files(path: Path) -> dict[str, str | None]:
    """The ledger and its side files with their hashes. SQLite may rebuild the index in an existing `-shm`."""
    return {file.name: None if file.name.endswith("-shm") else sha256(file.read_bytes()).hexdigest()
            for file in path.parent.glob(path.name + "*")}


def committed(path: Path) -> list[str]:
    """Schema and rows of one database, including rows still in its WAL."""
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as connection:
        yield connection


@contextmanager
def _read_only_inspection(db):
    table_query = (
        "SELECT 'main', name FROM main.sqlite_schema WHERE type = 'table' "
        "UNION ALL SELECT 'temp', name FROM temp.sqlite_schema WHERE type = 'table' "
        "ORDER BY 1, 2"
    )
    tables = db.execute(table_query).fetchall()
    changes = db.total_changes
    unexpected_actions = []
    read_actions = {
        sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE,
    }

    def authorize(action, *details):
        if action in read_actions:
            return sqlite3.SQLITE_OK
        unexpected_actions.append((action, details))
        return sqlite3.SQLITE_DENY

    db.execute("PRAGMA query_only = ON")
    db.set_authorizer(authorize)
    try:
        yield
    finally:
        db.set_authorizer(None)
        query_only = db.execute("PRAGMA query_only").fetchone()
        db.execute("PRAGMA query_only = OFF")
        assert unexpected_actions == []
        assert query_only == (1,)
        assert not db.in_transaction
        assert db.total_changes == changes
        assert db.execute(table_query).fetchall() == tables


def test_g4_migration_read_only(db):
    from cognia.storage.migrations import MIGRATIONS, inspect_migrations, migrate

    versions = tuple(version for version, _, _ in MIGRATIONS)
    with _read_only_inspection(db):
        applied, pending = inspect_migrations(db, MIGRATIONS)
    assert (applied, tuple(pending)) == (0, versions)

    assert migrate(db, MIGRATIONS[:5]) == 5
    with _read_only_inspection(db):
        applied, pending = inspect_migrations(db, MIGRATIONS)
    assert (applied, tuple(pending)) == (5, versions[5:])

    assert migrate(db, MIGRATIONS) == versions[-1]
    with _read_only_inspection(db):
        applied, pending = inspect_migrations(db, MIGRATIONS)
    assert (applied, tuple(pending)) == (versions[-1], ())


def test_g4_migration_inspection_ignores_attached_ledger(db):
    from cognia.storage.migrations import MIGRATIONS, inspect_migrations

    db.execute("ATTACH DATABASE ':memory:' AS migrated")
    db.execute("CREATE TABLE migrated.schema_migration (version INTEGER PRIMARY KEY, digest TEXT NOT NULL)")
    db.executemany(
        "INSERT INTO migrated.schema_migration (version, digest) VALUES (?, ?)",
        [(version, digest) for version, digest, _ in MIGRATIONS],
    )
    db.commit()

    with _read_only_inspection(db):
        applied, pending = inspect_migrations(db, MIGRATIONS)
    assert (applied, tuple(pending)) == (0, tuple(version for version, _, _ in MIGRATIONS))


def test_approval_issuance_migration(db):
    from cognia.storage.migrations import MIGRATIONS, migrate

    previous = MIGRATIONS[:6]  # ND3 upgrades the schema shipped at version 6.
    db.execute("PRAGMA foreign_keys = ON")
    assert migrate(db, previous) == previous[-1][0]
    db.execute("""
        INSERT INTO proposal VALUES ('notes', 'p1', 0, 1, '{}', '[]', 'digest', 'PENDING_REVIEW', 'author', 'local')
    """)
    db.execute("""
        INSERT INTO approval (namespace, approval_id, proposal_id, proposal_digest, reviewer,
            policy_epoch, decision, expires_at, signature)
        VALUES ('notes', 'a1', 'p1', 'digest', 'reviewer', 1, 'APPROVE', '2030-01-01T00:00:00Z', X'1234')
    """)
    db.commit()
    approvals = db.execute("SELECT * FROM approval").fetchall()
    proposals = db.execute("SELECT * FROM proposal").fetchall()
    ledger = db.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall()

    assert migrate(db, MIGRATIONS) == previous[-1][0] + 1
    assert db.execute("SELECT * FROM approval").fetchall() == [(*row, None) for row in approvals]
    assert db.execute("SELECT * FROM proposal").fetchall() == proposals
    assert db.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall()[:-1] == ledger
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError, match="approval binding is immutable"):
        db.execute("UPDATE approval SET issued_at = '2029-12-31T00:00:00Z' WHERE approval_id = 'a1'")
    assert db.execute("SELECT issued_at FROM approval").fetchall() == [(None,)]


@pytest.mark.parametrize(
    ("versions", "changed_checksum", "error_code"),
    [
        pytest.param((2,), False, "SCHEMA_GAP", id="gap"),
        pytest.param((1, 2, 3), False, "SCHEMA_NEWER", id="newer"),
        pytest.param((1,), True, "SCHEMA_DRIFT", id="drift"),
    ],
)
def test_g4_migration_reports_incompatible_ledger(db, versions, changed_checksum, error_code):
    from cognia.storage.migrations import inspect_migrations, migrate

    steps = (
        _step(1, "CREATE TABLE migration_first (id INTEGER)"),
        _step(2, "CREATE TABLE migration_second (id INTEGER)"),
        _step(3, "CREATE TABLE migration_third (id INTEGER)"),
    )
    migrate(db, ())
    db.executemany(
        "INSERT INTO schema_migration (version, digest) VALUES (?, ?)",
        [(version, "changed" if changed_checksum else steps[version - 1][1]) for version in versions],
    )
    db.commit()

    with _read_only_inspection(db), pytest.raises(ValueError) as exc:
        inspect_migrations(db, steps[:2])
    assert exc.value.args == (error_code,)


@pytest.mark.parametrize("start", [0, 5])
def test_imp3_registry_installs_intent(db, start):
    from cognia.storage.migrations import MIGRATIONS, migrate

    if start:
        assert migrate(db, MIGRATIONS[:start]) == 5
    before = db.execute("SELECT * FROM schema_migration ORDER BY version").fetchall() if start else []
    migrate(db, MIGRATIONS)
    assert db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='publication_intent'").fetchone()
    ledger = db.execute("SELECT * FROM schema_migration ORDER BY version").fetchall()
    assert ledger[:start] == before and ledger[5][0] == 6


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


def test_migration_rolls_back_all_pending_steps(db):
    from cognia.storage.migrations import migrate

    migrate(db, ())
    first = _step(1, "CREATE TABLE migration_first (id INTEGER PRIMARY KEY)")
    second = _step(
        2,
        "INSERT INTO migration_first VALUES (1)",
        "INSERT INTO migration_first VALUES (1)",
    )
    with pytest.raises(sqlite3.IntegrityError):
        migrate(db, (first, second))

    ledger = db.execute("SELECT version, digest FROM schema_migration").fetchall()
    tables = db.execute("SELECT name FROM sqlite_schema WHERE name = 'migration_first'").fetchall()
    assert (ledger, tables) == ([], [])


def test_migration_rejects_commit_without_changing_ledger(db):
    from cognia.storage.migrations import migrate

    first = _step(1, "CREATE TABLE migration_first (id INTEGER)")
    migrate(db, (first,))
    with pytest.raises(ValueError) as exc:
        migrate(db, (first, _step(2, "COMMIT")))

    ledger = db.execute("SELECT version, digest FROM schema_migration").fetchall()
    assert (exc.value.args[0], ledger) == ("NON_ATOMIC", [(1, first[1])])


def test_migration_drift(db):
    from cognia.storage.migrations import migrate

    migrate(db, (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),))
    changed = _step(1, "CREATE TABLE migration_probe (id TEXT)")
    with pytest.raises(ValueError) as exc:
        migrate(db, (changed,))
    assert exc.value.args[0] == "SCHEMA_DRIFT"


def test_migration_rejects_declared_digest_mismatch(db):
    from cognia.storage.migrations import migrate

    _, digest, _ = _step(1)
    changed = (1, digest, ("CREATE TABLE migration_probe (id INTEGER)",))
    with pytest.raises(ValueError) as exc:
        migrate(db, (changed,))
    assert exc.value.args[0] == "SCHEMA_DRIFT"


def test_migration_newer(db):
    from cognia.storage.migrations import migrate

    migrate(db, (_step(1, "CREATE TABLE migration_probe (id INTEGER)"),))
    with pytest.raises(ValueError) as exc:
        migrate(db, ())
    assert exc.value.args[0] == "SCHEMA_NEWER"


@pytest.mark.parametrize("reader", ["migrate", "inspect_migrations"])
def test_newer_ledger_has_distinct_exception(db, reader):
    from cognia.storage import migrations

    first, second = _step(1, "CREATE TABLE one (id INTEGER)"), _step(2, "CREATE TABLE two (id INTEGER)")
    migrations.migrate(db, (first, second))
    check = getattr(migrations, reader)
    with pytest.raises(ValueError) as newer:
        check(db, (first,))
    with db:
        db.execute("UPDATE schema_migration SET digest = 'drift' WHERE version = 1")
    with pytest.raises(ValueError) as drift:
        check(db, (first, second))
    with db:
        db.execute("DELETE FROM schema_migration WHERE version = 1")
    with pytest.raises(ValueError) as gap:
        check(db, ())

    assert (newer.value.args, drift.value.args, gap.value.args) == (
        ("SCHEMA_NEWER",), ("SCHEMA_DRIFT",), ("SCHEMA_GAP",))
    assert [type(error.value).__name__ for error in (newer, drift, gap)] == ["SchemaNewer", "ValueError", "ValueError"]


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


def test_migration_rejects_ledger_gap(db):
    from cognia.storage.migrations import migrate

    migrate(db, ())
    first = _step(1, "CREATE TABLE migration_first (id INTEGER)")
    second = _step(2, "CREATE TABLE migration_second (id INTEGER)")
    db.execute("INSERT INTO schema_migration (version, digest) VALUES (2, ?)", (first[1],))
    db.commit()

    with pytest.raises(ValueError) as exc:
        migrate(db, (first, second))
    assert exc.value.args[0] == "SCHEMA_GAP"


@pytest.mark.parametrize("control", ["COMMIT", "/* note */ COMMIT", "COMMIT;-- note", "SAVEPOINT s1"])
def test_migration_rejects_commit_before_any_pending_step(db, control):
    from cognia.storage.migrations import migrate

    with pytest.raises(ValueError) as exc:
        migrate(db, (_step(1, "CREATE TABLE migration_early (id INTEGER)"), _step(2, control)))

    tables = db.execute("SELECT name FROM sqlite_master WHERE name = 'migration_early'").fetchall()
    assert (exc.value.args[0], tables) == ("NON_ATOMIC", [])


def test_migration_keeps_caller_transaction(db):
    from cognia.storage.migrations import migrate

    db.execute("CREATE TABLE caller_rows (id INTEGER)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller_rows VALUES (1)")
    with pytest.raises(ValueError) as exc:
        migrate(db, ())
    rows = db.execute("SELECT id FROM caller_rows").fetchall()
    db.execute("ROLLBACK")

    assert (exc.value.args[0], rows, db.execute("SELECT id FROM caller_rows").fetchall()) == (
        "IN_TRANSACTION", [(1,)], [],
    )
