from sqlite3 import Connection


def copy_sqlite_snapshot(source: Connection, destination: Connection) -> None:
    """Copy the source into a distinct, fresh destination.

    The caller opens and closes both connections.
    """
    source.backup(destination)
