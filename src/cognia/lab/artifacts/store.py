"""Content-addressed storage and confined, resumable staging."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat

from cognia.contracts.lab import CancelToken, Fetcher, PinnedRepo, PlannedFile

from ._safety import error, relative_path

_SHA256 = re.compile(r"[0-9a-f]{64}")
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
CHUNK_SIZE = 1024 * 1024


def check_cancelled(cancel: CancelToken) -> None:
    if cancel.cancelled():
        raise error("CANCELLED", "acquire", "Artifact acquisition was cancelled.")


class BlobStore:
    def __init__(self, root: Path | str):
        self.root = Path(root).absolute()
        self.checked(self.root).mkdir(parents=True, exist_ok=True)

    def checked(self, path: Path) -> Path:
        """Reject links and Windows reparse points, including those on the root path."""
        if not path.is_absolute() or not path.is_relative_to(self.root) or ".." in path.parts:
            raise error("UNSAFE_PATH", "storage", "The path is outside the artifact data root.")
        for component in (*reversed(path.parents), path):
            try:
                info = component.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise error("UNSAFE_PATH", "storage", "Links and reparse points are forbidden in artifact paths.")
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise error("UNSAFE_PATH", "storage", "The path resolves outside the artifact data root.")
        return path

    def child(self, parent: Path, path: str) -> Path:
        try:
            relative_path(path)
        except ValueError:
            raise error("UNSAFE_PATH", "storage", "An artifact path is invalid.") from None
        return self.checked(parent.joinpath(*path.split("/")))

    def blob_path(self, digest: str) -> Path:
        if not _SHA256.fullmatch(digest):
            raise error("UNSAFE_PATH", "storage", "An artifact digest is invalid.")
        return self.checked(self.root / "blobs" / "sha256" / digest[:2] / digest)

    def _job_path(self, job_id: str) -> Path:
        if not _JOB_ID.fullmatch(job_id):
            raise error("UNSAFE_PATH", "storage", "The download job identifier is invalid.")
        return self.child(self.root / "staging", job_id)

    @contextmanager
    def job_lock(self, job_id: str) -> Iterator[None]:
        """Serialize retries of the same staging job across processes."""
        db = self.checked(self._job_path(job_id) / "lease.sqlite3")
        db.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect(db, timeout=0)) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    raise error("BUSY", "acquire", "This download job already has a worker.", retryable=True) from None
                raise
            yield

    def connect(self, path: Path, *, timeout: float = 30) -> sqlite3.Connection:
        for suffix in ("", "-wal", "-shm", "-journal"):
            self.checked(path.with_name(path.name + suffix))
        return sqlite3.connect(path, timeout=timeout, isolation_level=None)

    def part_path(self, job_id: str, plan_digest: str, path: str) -> Path:
        if not _SHA256.fullmatch(plan_digest):
            raise error("UNSAFE_PATH", "storage", "The download plan digest is invalid.")
        try:
            relative_path(path)
        except ValueError:
            raise error("UNSAFE_PATH", "storage", "An artifact path is invalid.") from None
        name = hashlib.sha256(path.encode("utf-8")).hexdigest()
        part = self.checked(self._job_path(job_id) / plan_digest / f"{name}.part")
        part.parent.mkdir(parents=True, exist_ok=True)
        return part

    def file_size(self, path: Path) -> int | None:
        try:
            info = self.checked(path).lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise error("UNSAFE_PATH", "storage", "An artifact file must be a regular file.")
        return info.st_size

    def digest(self, path: Path, cancel: CancelToken | None = None) -> str:
        if self.file_size(path) is None:
            raise FileNotFoundError(path)
        with self.checked(path).open("rb") as source:
            sha = hashlib.sha256()
            while block := source.read(CHUNK_SIZE):
                if cancel is not None:
                    check_cancelled(cancel)
                sha.update(block)
        return sha.hexdigest()

    def cached(self, file: PlannedFile, cancel: CancelToken | None = None) -> bool:
        if file.sha256 is None:
            return False
        blob = self.blob_path(file.sha256)
        try:
            return self.file_size(blob) == file.size and self.digest(blob, cancel) == file.sha256
        except FileNotFoundError:
            return False

    def acquire(self, repo: PinnedRepo, file: PlannedFile, part: Path,
                fetcher: Fetcher, cancel: CancelToken, progress: Callable[[int], None]) -> PlannedFile:
        check_cancelled(cancel)
        size = self.file_size(part)
        if file.sha256 and size != file.size:
            blob = self.blob_path(file.sha256)
            if self.file_size(blob) == file.size:
                # Keep a staging link so concurrent removal cannot reclaim these bytes.
                self.checked(part).unlink(missing_ok=True)
                try:
                    self.checked(part).hardlink_to(self.checked(blob))
                except FileNotFoundError:
                    pass
                else:
                    if self.digest(part, cancel) == file.sha256:
                        return file
                    self.checked(part).unlink()
                size = None
        if size is not None and (size > file.size or (size < file.size and not getattr(fetcher, "supports_range", False))):
            self.checked(part).unlink()
            size = None
        if size != file.size:
            check_cancelled(cancel)
            dest = str(self.checked(part))
            streaming_fetch = getattr(fetcher, "fetch_with_progress", None)
            if streaming_fetch is not None:
                streaming_fetch(repo, file.path, dest, file, cancel, progress)
            else:
                fetcher.fetch(repo, file.path, dest, file, cancel)
        check_cancelled(cancel)
        actual = self.file_size(part)
        if actual != file.size:
            if actual is not None and actual > file.size:
                self.checked(part).unlink()
            raise error("INTEGRITY_FAILED", "verify", "An artifact file did not match its planned size.", retryable=True)
        digest = self.digest(part, cancel)
        if file.sha256 is not None and digest != file.sha256:
            self.checked(part).unlink()
            raise error("INTEGRITY_FAILED", "verify", "An artifact file did not match its expected SHA-256.", retryable=True)
        if file.sha256 is None:
            return file.model_copy(update={"sha256": digest, "digest_source": "local"})
        return file

    def publish(self, part: Path, file: PlannedFile) -> Path:
        """Publish verified staging bytes while the registry write transaction is held."""
        assert file.sha256 is not None
        blob = self.blob_path(file.sha256)
        blob.parent.mkdir(parents=True, exist_ok=True)
        # The staging file is already verified. Atomic replacement also repairs a
        # corrupt cache entry while preserving links held by existing readers.
        if not self.cached(file):
            with self.checked(part).open("r+b") as output:
                os.fsync(output.fileno())
            self.checked(part).replace(self.checked(blob))
        else:
            self.checked(part).unlink()
        return blob

    def deletion_tree(self, path: Path) -> list[tuple[Path, bool]]:
        """Validate a managed view before deleting it, in child-first order."""
        path = self.checked(path)
        if not path.exists():
            return []
        if not path.is_dir():
            self.file_size(path)
            return [(path, False)]
        nodes = []
        for child in path.iterdir():
            nodes.extend(self.deletion_tree(child))
        nodes.append((path, True))
        return nodes
