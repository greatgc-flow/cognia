from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from cognia.application.installcheck import check_startup_admission, probe_fts5
from cognia.contracts import cks
from cognia.contracts.ports import CaptureContext
from cognia.storage import migrations


class RecordingConnection:
    def __init__(self, error: sqlite3.OperationalError | None = None) -> None:
        self.error = error
        self.ddl_attempts = 0
        self.statements: list[str] = []
        self.closed = 0
        self.delegate: sqlite3.Connection | None = None

    def execute(self, statement: str) -> object:
        self.ddl_attempts += 1
        self.statements.append(statement)
        assert "CREATE VIRTUAL TABLE" in statement
        assert "USING fts5" in statement
        if self.error is not None:
            raise self.error
        assert self.delegate is not None
        return self.delegate.execute(statement)

    def close(self) -> None:
        self.closed += 1
        if self.delegate is not None:
            self.delegate.close()


def test_g4_fts_probes_in_memory() -> None:
    real_connection = RecordingConnection()
    opened_targets: list[str] = []

    def real_factory(target: str) -> RecordingConnection:
        opened_targets.append(target)
        real_connection.delegate = sqlite3.connect(target)
        return real_connection

    available = probe_fts5(real_factory)
    assert available["available"] is True
    assert opened_targets == [":memory:"]
    assert real_connection.ddl_attempts == 1
    assert len(real_connection.statements) == 1
    assert "USING fts5" in real_connection.statements[0]
    assert real_connection.closed == 1

    missing_connection = RecordingConnection(
        sqlite3.OperationalError("no such module: fts5")
    )
    opens: list[str] = []

    def missing_factory(target: str) -> RecordingConnection:
        opens.append(target)
        return missing_connection

    unavailable = probe_fts5(missing_factory)
    assert unavailable["available"] is False
    assert "fts5" in str(unavailable.get("reason", "")).lower()
    assert "use a python runtime whose sqlite is built with fts5 enabled" in str(
        unavailable.get("reason", "")
    ).lower()
    assert opens == [":memory:"]
    assert missing_connection.ddl_attempts == 1
    assert missing_connection.closed == 1


def test_g4_fts_propagates_unrelated_sqlite_error_and_closes() -> None:
    connection = RecordingConnection(sqlite3.OperationalError("database is locked"))
    opens: list[str] = []

    def factory(target: str) -> RecordingConnection:
        opens.append(target)
        return connection

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        probe_fts5(factory)
    assert opens == [":memory:"]
    assert connection.ddl_attempts == 1
    assert connection.closed == 1


def _startup_fixture(tmp_path: Path, *, migrated: bool = True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "import"
    root.mkdir()
    (root / ".cognia-root").write_bytes(b"registered")
    db_path = tmp_path / "authority.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        migrations.migrate(db, migrations.MIGRATIONS if migrated else migrations.MIGRATIONS[:5])
    return root, db_path, CaptureContext("actor", "fixture", ("scope",), "snapshot")


def _admit(root, db_path, ctx, **kwargs):
    return check_startup_admission(
        ctx=ctx, root_id="fixture", import_root=root, authority_db=db_path,
        connection_factory=sqlite3.connect, **kwargs,
    )


def test_g4_fts_blocks_startup() -> None:
    def unavailable(_target: str):
        raise sqlite3.OperationalError("no such module: fts5")

    root = Path("unused")
    result = check_startup_admission(
        ctx=CaptureContext("actor", "fixture", ("scope",), "snapshot"), root_id="fixture",
        import_root=root, connection_factory=unavailable,
        qualifier=lambda *_args: (root, None),
    )
    assert result.admitted is False
    assert result.checks["fts5"]["available"] is False
    assert len(result.reasons) >= 1


@pytest.mark.parametrize("marker", [None, b"", b"x" * 4097], ids=["missing", "empty", "oversize"])
def test_g4_root_blocks_startup_with_zero_writes(tmp_path, marker) -> None:
    root = tmp_path / "import"
    root.mkdir()
    if marker is not None:
        (root / ".cognia-root").write_bytes(marker)
    db_path = tmp_path / "authority.sqlite"
    before = set(tmp_path.rglob("*"))
    before_db = db_path.read_bytes() if db_path.exists() else None
    result = check_startup_admission(
        ctx=CaptureContext("actor", "fixture", ("scope",), "snapshot"), root_id="fixture",
        import_root=root, authority_db=db_path,
    )
    assert result.admitted is False
    assert result.checks["root"]["available"] is False
    assert set(tmp_path.rglob("*")) - before == set()
    assert (db_path.read_bytes() if db_path.exists() else None) == before_db


def test_g4_migrations_blocks_drift_and_pending(tmp_path) -> None:
    root, pending_db, ctx = _startup_fixture(tmp_path / "pending", migrated=False)
    before = pending_db.read_bytes()
    pending = _admit(root, pending_db, ctx, allow_pending=False)
    assert pending.admitted is False
    assert pending.checks["migrations"]["available"] is False
    assert pending_db.read_bytes() == before

    root, drift_db, ctx = _startup_fixture(tmp_path / "drift")
    with closing(sqlite3.connect(drift_db)) as db, db:
        db.execute("UPDATE schema_migration SET digest = 'drift' WHERE version = 1")
    before = drift_db.read_bytes()
    drift = _admit(root, drift_db, ctx)
    assert drift.admitted is False
    assert drift.checks["migrations"]["available"] is False
    assert drift_db.read_bytes() == before

    root, healthy_db, ctx = _startup_fixture(tmp_path / "healthy")
    healthy = _admit(root, healthy_db, ctx)
    assert healthy.checks["migrations"]["available"] is True


def test_startup_admission_invalid_marker_fails_root_check(tmp_path) -> None:
    root = tmp_path / "import"
    root.mkdir()
    (root / ".cognia-root").write_bytes(b"invalid")
    _, _, ctx = _startup_fixture(tmp_path / "fixture")
    result = check_startup_admission(ctx=ctx, root_id="fixture", import_root=root)
    assert result.checks["root"]["available"] is False


def test_startup_admission_missing_authority_db_fails(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    db_path.unlink()
    result = _admit(root, db_path, ctx)
    assert result.checks["migrations"]["available"] is False


def test_g4_migrations_blocks_startup_with_corrupt_authority_db(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    db_path.write_bytes(b"not a SQLite database")

    result = _admit(root, db_path, ctx)

    assert result.admitted is False
    assert result.checks["migrations"]["available"] is False


def test_startup_admission_closes_read_only_db(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    opened = []

    def opener(path):
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        opened.append(connection)
        return connection

    _admit(root, db_path, ctx, migration_connection=opener)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].execute("SELECT 1")


def test_g4_startup_admission_all_pass_and_schema_fail(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path / "all-pass")
    passed = check_startup_admission(
        ctx=ctx, root_id="fixture", import_root=root, authority_db=db_path,
    )
    assert passed.admitted is True
    assert passed.reasons == ()
    assert passed.checks["schemas"]["count"] == len(cks.Contracts().schema_names()) == 47

    class BrokenContracts:
        def __init__(self):
            raise cks.ContractIntegrityError("integrity failure")

    failed = check_startup_admission(
        ctx=ctx, root_id="fixture", import_root=root, authority_db=db_path,
        contracts_factory=BrokenContracts,
    )
    assert failed.admitted is False
    assert failed.checks["schemas"]["available"] is False
