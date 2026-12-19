from __future__ import annotations

import sqlite3

import pytest

from cognia.application.installcheck import probe_fts5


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
