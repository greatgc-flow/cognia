"""Offline checks used by future installation admission."""

from collections.abc import Callable
import sqlite3


def probe_fts5(
    connection_factory: Callable[[str], sqlite3.Connection] = sqlite3.connect,
) -> dict[str, object]:
    """Report whether this SQLite build can create an FTS5 virtual table."""
    connection = connection_factory(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE probe USING fts5(content)")
    except sqlite3.OperationalError as error:
        if "no such module: fts5" not in str(error).lower():
            raise
        return {"available": False, "reason": "SQLite was built without the FTS5 module."}
    else:
        return {"available": True, "reason": None}
    finally:
        connection.close()
