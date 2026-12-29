from __future__ import annotations

import platform
import sqlite3
import socket
import subprocess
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


def _startup_lock(tmp_path: Path, *, include_wheel: bool = True) -> Path:
    path = tmp_path / "uv.lock"
    package = """[[package]]
name = "cognia"
version = "0.0.1"
source = { editable = "." }
dependencies = [{ name = "fixture-wheel" }]

[[package]]
name = "fixture-wheel"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
"""
    if include_wheel:
        package += 'wheels = [{ url = "https://files.invalid/fixture_wheel-1.0-py3-none-any.whl", hash = "sha256:' + "0" * 64 + '", size = 1 }]\n'
    path.write_text('version = 1\nrevision = 5\nrequires-python = ">=3.12"\n\n' + package, encoding="utf-8")
    return path


def test_g4_startup_admission_lock_closure(tmp_path, monkeypatch) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path / "healthy")
    calls = {"outbound": 0, "subprocess": 0}

    def forbidden_outbound(*_args, **_kwargs):
        calls["outbound"] += 1
        raise AssertionError("startup admission attempted network access")

    def forbidden_subprocess(*_args, **_kwargs):
        calls["subprocess"] += 1
        raise AssertionError("startup admission attempted subprocess access")

    # Cache stdlib host metadata before guarding Cognia's I/O.
    platform.uname()
    platform.version()
    monkeypatch.setattr(socket, "getaddrinfo", forbidden_outbound)
    monkeypatch.setattr(socket, "create_connection", forbidden_outbound)
    monkeypatch.setattr(socket.socket, "connect", forbidden_outbound)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden_outbound)
    monkeypatch.setattr(subprocess, "Popen", forbidden_subprocess)
    writes = []
    original_open = Path.open

    def tracked_open(path, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            writes.append(path)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracked_open)

    healthy_lock = _startup_lock(tmp_path, include_wheel=True)
    (tmp_path / "gap").mkdir()
    gap_lock = _startup_lock(tmp_path / "gap", include_wheel=False)
    missing_path = tmp_path / "missing.lock"
    malformed_path = tmp_path / "malformed.lock"
    malformed_path.write_text("[[package]\n", encoding="utf-8")

    def snapshot():
        return {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    before = snapshot()
    writes.clear()
    healthy = _admit(root, db_path, ctx, lock_path=healthy_lock)
    assert healthy.admitted is True
    assert len(healthy.checks) == 5
    assert healthy.checks["lock"]["available"] is True
    assert healthy.checks["lock"]["missing"] == []
    assert healthy.checks["lock"]["no_wheel"] == []
    assert healthy.reasons == ()
    assert writes == []

    writes.clear()
    gap = _admit(root, db_path, ctx, lock_path=gap_lock)
    assert gap.admitted is False
    assert gap.checks["lock"]["available"] is False
    assert gap.checks["lock"]["missing"] == []
    assert gap.checks["lock"]["no_wheel"] == ["fixture-wheel"]
    assert gap.checks["lock"]["reason"] == "Offline lock is missing required packages or compatible wheels."
    assert gap.reasons == ("Offline lock is missing required packages or compatible wheels.",)
    assert len(gap.checks) == 5
    assert writes == []

    for invalid_lock in (missing_path, malformed_path):
        writes.clear()
        rejected = _admit(root, db_path, ctx, lock_path=invalid_lock)
        assert rejected.admitted is False
        assert rejected.checks["lock"]["available"] is False
        assert len(rejected.checks) == 5
        assert rejected.checks["lock"]["reason"]
        assert writes == []

    profile = _admit(root, db_path, ctx, profile_check=lambda: True)
    assert profile.admitted is True
    assert profile.checks["profile"] == {"available": True, "reason": None}
    assert writes == []
    assert calls == {"outbound": 0, "subprocess": 0}
    assert snapshot() == before


def test_g4_startup_admission_lock_missing_dependency(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path / "target")
    lock = tmp_path / "uv.lock"
    lock.write_text('version = 1\nrevision = 5\nrequires-python = ">=3.12"\n\n[[package]]\nname = "cognia"\nversion = "0.0.1"\nsource = { editable = "." }\ndependencies = [{ name = "missing-pkg" }]\n', encoding="utf-8")
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    result = _admit(root, db_path, ctx, lock_path=lock)
    reason = "Offline lock is missing required packages or compatible wheels."
    assert result.admitted is False
    assert result.checks["lock"]["available"] is False
    assert result.checks["lock"]["missing"] == ["missing-pkg"]
    assert result.checks["lock"]["no_wheel"] == []
    assert result.checks["lock"]["reason"] == reason
    assert reason in result.reasons
    after = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert after == before


def test_g4_startup_admission_without_lock(tmp_path) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    result = _admit(root, db_path, ctx)
    assert result.admitted is True
    assert len(result.checks) == 4
    assert "lock" not in result.checks
    assert "profile" not in result.checks


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        pytest.param(
            {"available": True, "profile_id": "llm-compile"},
            {"available": True, "reason": None, "profile_id": "llm-compile"},
            id="verified-id",
        ),
        pytest.param(
            {"available": True, "profile_id": 42},
            {"available": True, "reason": None},
            id="non-string-id",
        ),
    ],
)
def test_g4_profile_admits_verified_profile(tmp_path, profile, expected) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    result = _admit(
        root, db_path, ctx,
        qualifier=lambda *_args: (root, None),
        profile_check=lambda: profile,
    )
    assert result.admitted is True
    assert result.checks["profile"] == expected
    assert result.reasons == ()


def _raise_profile_value_error() -> bool:
    raise ValueError("secret-token /private/path")


def _raise_profile_runtime_error() -> bool:
    raise RuntimeError("SECRET-SENTINEL")


@pytest.mark.parametrize(
    "profile_check",
    [
        pytest.param(lambda: False, id="false"),
        pytest.param(
            lambda: {
                "available": False,
                "reason": "secret-token /private/path",
                "profile_id": "PRIVATE-PROFILE-SENTINEL",
            },
            id="unavailable",
        ),
        pytest.param(lambda: {"available": 1}, id="truthy-availability"),
        pytest.param(lambda: "unexpected", id="unexpected-type"),
        pytest.param(_raise_profile_value_error, id="raises"),
        pytest.param(_raise_profile_runtime_error, id="runtime-error"),
    ],
)
def test_g4_profile_blocks_unverified_or_raising_profile(tmp_path, profile_check) -> None:
    root, db_path, ctx = _startup_fixture(tmp_path)
    result = _admit(
        root, db_path, ctx,
        qualifier=lambda *_args: (root, None),
        profile_check=profile_check,
    )
    assert result.admitted is False
    reported = str(result)
    for sentinel in (
        "secret-token", "/private/path", "PRIVATE-PROFILE-SENTINEL", "SECRET-SENTINEL",
    ):
        assert sentinel not in reported
    assert result.checks["profile"] == {"available": False, "reason": "Profile check failed."}
    assert result.reasons == ("profile unavailable",)


def test_startup_admission_explains_newer_ledger(tmp_path) -> None:
    from tests.application.test_facade import NEWER_LAB
    from tests.storage.test_migrations import crash_after_newer_step, ledger_files

    root, db_path, ctx = _startup_fixture(tmp_path / "newer")
    crash_after_newer_step(db_path, shm=True)
    before = ledger_files(db_path)

    result = _admit(root, db_path, ctx)

    assert result.admitted is False
    assert result.checks["migrations"] == {
        "available": False, "version": None, "pending": (), "reason": NEWER_LAB,
    }
    assert result.reasons == (NEWER_LAB,)
    assert ledger_files(db_path) == before
