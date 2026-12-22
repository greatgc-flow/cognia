"""SQLite artifact and blob-reference authority."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3

from cognia.contracts.lab import InstalledArtifact

from ._safety import error
from .store import BlobStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    local_dir TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS artifact_blobs (
    artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    PRIMARY KEY (artifact_id, sha256)
);
CREATE INDEX IF NOT EXISTS artifact_blobs_digest ON artifact_blobs(sha256);
"""


class SQLiteArtifactRegistry:
    def __init__(self, store: BlobStore):
        self.store = store
        self._db = store.checked(store.root / "artifacts.sqlite3")
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(self.store.connect(self._db)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn

    def _view(self, artifact: InstalledArtifact) -> Path:
        path = Path(artifact.local_dir)
        base = self.store.root / "artifacts"
        if path.parent != base:
            raise error("UNSAFE_PATH", "registry", "Artifact views must be inside the managed artifacts directory.")
        return self.store.child(base, path.name)

    def _find(self, conn: sqlite3.Connection, artifact_id: str) -> InstalledArtifact | None:
        row = conn.execute("SELECT payload FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
        return InstalledArtifact.model_validate_json(row[0]) if row else None

    def _get(self, conn: sqlite3.Connection, artifact_id: str) -> InstalledArtifact:
        artifact = self._find(conn, artifact_id)
        if artifact is None:
            raise error("NOT_FOUND", "registry", "The artifact is not registered.")
        return artifact

    def _insert(self, conn: sqlite3.Connection, artifact: InstalledArtifact) -> None:
        hashes = {file.sha256 for file in artifact.files}
        if not hashes or None in hashes:
            raise error("INTEGRITY_FAILED", "registry", "Every registered file requires a verified digest.")
        try:
            conn.execute("INSERT INTO artifacts VALUES (?, ?, ?)",
                         (artifact.artifact_id, artifact.local_dir, artifact.model_dump_json()))
            conn.executemany("INSERT INTO artifact_blobs VALUES (?, ?)",
                             [(artifact.artifact_id, digest) for digest in hashes])
        except sqlite3.IntegrityError:
            raise error("CONFLICT", "registry", "The artifact identifier or directory is already registered.") from None

    def _validate_files(self, artifact: InstalledArtifact) -> None:
        view = self._view(artifact)
        for file in artifact.files:
            path = self.store.child(view, file.path)
            try:
                if (file.sha256 is not None and self.store.file_size(path) == file.size
                        and self.store.cached(file)
                        and (os.path.samefile(path, self.store.blob_path(file.sha256))
                             or self.store.digest(path) == file.sha256)):
                    continue
            except FileNotFoundError:
                pass
            raise error("INTEGRITY_FAILED", "registry", "A verified artifact file or blob is missing or corrupt.")

    def register(self, artifact: InstalledArtifact) -> InstalledArtifact:
        with self._write() as conn:
            self._validate_files(artifact)
            existing = self._find(conn, artifact.artifact_id)
            if existing != artifact:
                self._insert(conn, artifact)
        return artifact

    def publish(self, artifact_id: str, materialize: Callable[[], InstalledArtifact]) -> InstalledArtifact:
        """Serialize publication with removal while keeping network I/O outside the transaction."""
        with self._write() as conn:
            existing = self._find(conn, artifact_id)
            if existing is not None:
                self._validate_files(existing)
                return existing
            artifact = materialize()
            self._view(artifact)
            self._insert(conn, artifact)
            return artifact

    def get(self, artifact_id: str) -> InstalledArtifact:
        with self._connection() as conn:
            return self._get(conn, artifact_id)

    def list(self) -> list[InstalledArtifact]:
        with self._connection() as conn:
            rows = conn.execute("SELECT payload FROM artifacts ORDER BY artifact_id")
            return [InstalledArtifact.model_validate_json(row[0]) for row in rows]

    def unregister(self, artifact_id: str) -> None:
        """Drop the registry rows only (install rollback). Files belong to the caller's staged install."""
        with self._write() as conn:
            artifact = self._find(conn, artifact_id)
            if artifact is None:
                return
            if artifact.pinned:
                raise error("PINNED", "registry", "Unpin the artifact before removing it.")
            conn.execute("DELETE FROM artifact_blobs WHERE artifact_id = ?", (artifact_id,))
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))

    def set_pinned(self, artifact_id: str, pinned: bool) -> InstalledArtifact:
        with self._write() as conn:
            artifact = self._get(conn, artifact_id).model_copy(update={"pinned": pinned})
            conn.execute("UPDATE artifacts SET payload = ? WHERE artifact_id = ?",
                         (artifact.model_dump_json(), artifact_id))
            return artifact

    def remove(self, artifact_id: str, *, in_use: frozenset[str] = frozenset()) -> None:
        with self._write() as conn:
            artifact = self._get(conn, artifact_id)
            if artifact.pinned:
                raise error("PINNED", "registry", "Unpin the artifact before removing it.")
            if artifact_id in in_use:
                raise error("IN_USE", "registry", "Unload the artifact and stop active runs before removing it.")
            view = self._view(artifact)
            self.store.deletion_tree(view)
            hashes = [row[0] for row in conn.execute(
                "SELECT sha256 FROM artifact_blobs WHERE artifact_id = ?", (artifact_id,),
            )]
            for digest in hashes:
                self.store.file_size(self.store.blob_path(digest))
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))

        # Commit the removal before deleting bytes. A crash may leave unreferenced
        # data, while a failed commit cannot leave an installed record without files.
        with self._write() as conn:
            if conn.execute("SELECT 1 FROM artifacts WHERE local_dir = ?", (str(view),)).fetchone() is None:
                for path, is_dir in self.store.deletion_tree(view):
                    path = self.store.checked(path)
                    if is_dir:
                        path.rmdir()
                    else:
                        path.unlink(missing_ok=True)
            for digest in hashes:
                if conn.execute("SELECT 1 FROM artifact_blobs WHERE sha256 = ?", (digest,)).fetchone() is None:
                    self.store.blob_path(digest).unlink(missing_ok=True)
