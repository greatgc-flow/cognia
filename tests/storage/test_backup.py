import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

from cognia.storage import backup


def test_at19_wal(tmp_path: Path) -> None:
    source_path = tmp_path / "source.sqlite3"
    main_only_path = tmp_path / "main-only.sqlite3"
    destination_path = tmp_path / "destination.sqlite3"

    with (
        closing(sqlite3.connect(source_path)) as source,
        closing(sqlite3.connect(destination_path)) as destination,
    ):
        source.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)")
        source.commit()
        assert source.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        assert source.execute("PRAGMA wal_autocheckpoint = 0").fetchone() == (0,)
        source.execute("INSERT INTO records VALUES (?, ?)", (1, "committed to WAL"))
        source.commit()

        copyfile(source_path, main_only_path)
        with closing(sqlite3.connect(main_only_path)) as main_only:
            assert main_only.execute("SELECT COUNT(*) FROM records").fetchone() == (0,)

        backup.copy_sqlite_snapshot(source, destination)

        rows = "SELECT id, value FROM records ORDER BY id"
        assert destination.execute(rows).fetchall() == [(1, "committed to WAL")]
        assert destination.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

        destination.execute("INSERT INTO records VALUES (?, ?)", (2, "destination only"))
        destination.commit()
        assert destination.execute(rows).fetchall() == [
            (1, "committed to WAL"),
            (2, "destination only"),
        ]
        assert source.execute(rows).fetchall() == [(1, "committed to WAL")]
