"""Offline checks used by future installation admission."""

from collections.abc import Callable
from typing import Protocol
import sqlite3


class _SQLiteConnection(Protocol):
    def execute(self, statement: str) -> object: ...

    def close(self) -> None: ...


def probe_fts5(
    connection_factory: Callable[[str], _SQLiteConnection] = sqlite3.connect,
) -> dict[str, object]:
    """Report whether this SQLite build can create an FTS5 virtual table."""
    connection = connection_factory(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE probe USING fts5(content)")
    except sqlite3.OperationalError as error:
        if "no such module: fts5" not in str(error).lower():
            raise
        return {
            "available": False,
            "reason": "SQLite was built without the FTS5 module. Use a Python runtime whose SQLite is built with FTS5 enabled.",
        }
    else:
        return {"available": True, "reason": None}
    finally:
        connection.close()
