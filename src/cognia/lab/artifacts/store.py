"""Content-addressed storage and confined, resumable staging."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
from time import monotonic

from cognia.contracts.lab import CancelToken, Fetcher, LabError, PinnedRepo, PlannedFile

from ._safety import error, relative_path

_SHA256 = re.compile(r"[0-9a-f]{64}")
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_LEASE = "lease.sqlite3"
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
        # No component is a link, so the check is lexical. On Windows resolve() misreports a file that another
        # job creates or deletes at that moment, and a valid path would be refused.
        if not Path(os.path.abspath(path)).is_relative_to(os.path.abspath(self.root)):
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
    def job_lock(self, job_id: str, *, timeout: float = 0) -> Iterator[None]:
        """Serialize retries of the same staging job across processes; BUSY after `timeout` seconds."""
        db = self.checked(self._job_path(job_id) / _LEASE)
        busy = error("BUSY", "acquire", "This download job already has a worker.", retryable=True)
        deadline = monotonic() + timeout
        for attempt in range(3):
            try:
                db.parent.mkdir(parents=True, exist_ok=True)
                connection = self.connect(db, timeout=max(0, deadline - monotonic()))
                break
            except (FileExistsError, sqlite3.OperationalError) as exc:
                if isinstance(exc, sqlite3.OperationalError) and exc.sqlite_errorcode != sqlite3.SQLITE_CANTOPEN:
                    raise
                # Cleanup can remove the directory before SQLite opens the lease.
                if attempt < 2 and (timeout == 0 or monotonic() < deadline):
                    continue
                try:
                    db.parent.stat()
                except FileNotFoundError:
                    raise busy from None
                except OSError:
                    pass  # Preserve the open error if the directory cannot be inspected.
                raise
        with closing(connection) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    raise busy from None
                raise
            yield

    @staticmethod
    def _is_link(info: os.stat_result) -> bool:
        return stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    def _prune(self, top: Path) -> bool:
        """Delete only ``*.part`` files and directories left empty below ``top``. Never follows links."""
        removed = False
        try:
            with os.scandir(top) as listing:
                entries = list(listing)
        except OSError:
            return False
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
                if self._is_link(info):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    removed |= self._prune(Path(entry.path))
                    os.rmdir(entry.path)
                    removed = True
                elif stat.S_ISREG(info.st_mode) and entry.name.endswith(".part"):
                    os.unlink(entry.path)
                    removed = True
            except OSError:
                continue
        return removed

    def _newest(self, top: Path) -> float:
        """Newest mtime under ``top``, ignoring lease files, which any worker start rewrites."""
        newest = 0.0
        try:
            newest = top.lstat().st_mtime
            with os.scandir(top) as listing:
                entries = list(listing)
        except OSError:
            return newest
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
                if self._is_link(info):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    newest = max(newest, self._newest(Path(entry.path)))
                elif not entry.name.startswith(_LEASE):
                    newest = max(newest, info.st_mtime)
            except OSError:
                continue
        return newest

    def discard_staging(self, key: str) -> bool:
        """Remove the partials, lease and empty directories of one idle staging key; True if anything went."""
        try:
            top = self._job_path(key)
            info = top.lstat()
            if not stat.S_ISDIR(info.st_mode) or self._is_link(info):
                return False
        except (OSError, LabError):
            return False
        removed = False
        had_lease = (top / _LEASE).exists()
        try:
            with self.job_lock(key):
                removed = self._prune(top)
        except (LabError, OSError, sqlite3.Error):
            return removed  # BUSY: a worker owns it
        # The lease connection is closed now; the leftovers are best effort.
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.unlink(top / (_LEASE + suffix))
                removed = removed or had_lease
            except OSError:
                pass
        try:
            os.rmdir(top)
            removed = True
        except OSError:
            pass
        return removed

    def sweep_staging(self, *, now: float, max_age: float, keep: frozenset[str]) -> list[str]:
        """Startup cleanup of idle staging keys; see the wave-1228 cleanup rule. Never raises."""
        removed: list[str] = []
        try:
            staging = self.checked(self.root / "staging")
            with os.scandir(staging) as listing:
                names = sorted(entry.name for entry in listing)
        except (OSError, LabError):
            return removed
        for name in names:
            if name == "qw2-comparison" or name in keep or not _JOB_ID.fullmatch(name):
                continue
            try:
                top = self._job_path(name)
                info = top.lstat()
                if not stat.S_ISDIR(info.st_mode) or self._is_link(info):
                    continue
                # key == plan digest is the resumable layout; any other key is a pre-1228 job id.
                if _SHA256.fullmatch(name) and now - self._newest(top) < max_age:
                    continue
                if self.discard_staging(name):
                    removed.append(name)
            except (OSError, LabError):
                continue
        return removed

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
