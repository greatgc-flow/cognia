"""Consent-bound installation and a pinned HTTPS Range fetcher."""

from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
import re
import hashlib
from time import monotonic
from http.client import HTTPException
import json
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from huggingface_hub import constants, get_token
from pydantic import ValidationError

from cognia.contracts.lab import CancelToken, DownloadPlan, Fetcher, InstalledArtifact, LabError, PinnedRepo, PlannedFile

from ._safety import HUB_HOSTS, ORIGIN, PICKLE_SUFFIXES, error, relative_path
from .hub import _hub_error
from .refs import validate_hub_ref
from .registry import SQLiteArtifactRegistry
from .store import BlobStore, CHUNK_SIZE, check_cancelled

Progress = Callable[[str, int, int], None]
_CDN_HOSTS = frozenset({
    "cdn-lfs.huggingface.co", "cdn-lfs.hf.co", "cdn-lfs-us-1.hf.co",
    "cdn-lfs-eu-1.hf.co", "cas-bridge.xethub.hf.co",
})
_INDEX_LIMIT = 16 << 20
_REGIONAL_CDN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.cdn\.hf\.co")


def _approved_host(netloc: str) -> bool:
    """Exact Hub/CDN hosts, or a bare regional HF CDN host (no userinfo or port)."""
    return netloc in HUB_HOSTS | _CDN_HOSTS or _REGIONAL_CDN.fullmatch(netloc) is not None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpsFetcher:
    """Stream commit-pinned HTTPS GETs, resuming via Range when accepted by the server.

    Redirects are explicitly allowlisted on each hop. The local HF bearer token
    is scoped to the canonical origin, and CDN signed URLs stay internal.
    """

    supports_range = True

    def __init__(self, *, timeout: float = 30):
        self._opener = build_opener(_NoRedirect())
        self._timeout = timeout

    def _open(self, repo: PinnedRepo, path: str, offset: int, cancel: CancelToken):
        if constants.HF_HUB_OFFLINE:
            raise error("OFFLINE", "acquire", "Hub access is disabled in offline mode.")
        validate_hub_ref(repo)
        try:
            relative_path(path)
        except ValueError:
            raise error("UNSAFE_PATH", "acquire", "The Hub file path is invalid.") from None
        repo_prefix = "datasets/" if repo.kind == "dataset" else ""
        url = f"{ORIGIN}/{repo_prefix}{repo.repo_id}/resolve/{repo.commit}/{quote(path, safe='/')}"
        token = None if constants.HF_HUB_DISABLE_IMPLICIT_TOKEN else get_token()
        for _ in range(6):
            check_cancelled(cancel)
            parts = urlsplit(url)
            # ASCII check before lowercasing: Unicode case mapping can yield ASCII letters (e.g. U+212A -> "k").
            host = parts.netloc.lower() if parts.netloc.isascii() else ""
            if parts.scheme != "https" or not _approved_host(host) or parts.fragment:
                raise error("UPSTREAM_ERROR", "acquire", "The Hub redirected to an unapproved origin.")
            headers = {"Accept-Encoding": "identity"}
            if host == "huggingface.co" and token:
                headers["Authorization"] = f"Bearer {token}"
            if offset:
                headers["Range"] = f"bytes={offset}-"
            try:
                return self._opener.open(Request(url, headers=headers), timeout=self._timeout)
            except HTTPError as exc:
                with exc:
                    if exc.code not in (301, 302, 303, 307, 308) or not exc.headers.get("Location"):
                        failure = _hub_error(exc, "acquire")
                        if offset and exc.code == 416:
                            failure = error("INTEGRITY_FAILED", "acquire", "The Hub rejected the resume offset.", retryable=True)
                        break
                    location = exc.headers["Location"]
                if any(ord(char) < 32 or ord(char) == 127 or char == "\\" for char in location):
                    raise error("UPSTREAM_ERROR", "acquire", "The Hub returned an invalid redirect.") from None
                try:
                    url = urljoin(url, location)
                except ValueError:
                    raise error("UPSTREAM_ERROR", "acquire", "The Hub returned an invalid redirect.") from None
            except (OSError, HTTPException, ValueError):
                failure = error("UPSTREAM_ERROR", "acquire", "The Hub connection failed.", retryable=True)
                break
        else:
            failure = error("UPSTREAM_ERROR", "acquire", "The Hub exceeded the redirect limit.")
        raise failure

    def _blocks(self, repo: PinnedRepo, file: PlannedFile, offset: int, cancel: CancelToken):
        with self._open(repo, file.path, offset, cancel) as response:
            append = response.status == 206
            if append:
                expected_range = f"bytes {offset}-{file.size - 1}/{file.size}"
                if not offset or response.headers.get("Content-Range") != expected_range:
                    raise error("INTEGRITY_FAILED", "acquire", "The Hub returned an unexpected byte range.", retryable=True)
            elif response.status != 200:
                raise error("UPSTREAM_ERROR", "acquire", "The Hub returned an unexpected response.", retryable=True)
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise error("UPSTREAM_ERROR", "acquire", "The Hub returned an unexpected content encoding.")
            yield append
            remaining = file.size - offset if append else file.size
            while True:
                check_cancelled(cancel)
                try:
                    block = response.read(min(CHUNK_SIZE, remaining + 1))
                except (OSError, HTTPException):
                    raise error("UPSTREAM_ERROR", "acquire", "The Hub transfer was interrupted.", retryable=True) from None
                if not block:
                    break
                remaining -= len(block)
                if remaining < 0:
                    raise error("INTEGRITY_FAILED", "verify", "The Hub sent more than the planned size.")
                yield block
            if remaining:
                raise error("INTEGRITY_FAILED", "verify", "The Hub transfer ended before the planned size.", retryable=True)

    def fetch(self, repo: PinnedRepo, path: str, dest: str, expected: PlannedFile, cancel: CancelToken) -> None:
        self.fetch_with_progress(repo, path, dest, expected, cancel, None)

    def fetch_with_progress(self, repo: PinnedRepo, path: str, dest: str, expected: PlannedFile,
                            cancel: CancelToken, progress: Callable[[int], None] | None) -> None:
        if path != expected.path:
            raise error("BAD_REQUEST", "acquire", "The requested path differs from the planned file.")
        # The caller supplies a checked staging path under its registered root.
        part = Path(dest)
        offset = part.stat().st_size if part.exists() else 0
        blocks = self._blocks(repo, expected, offset, cancel)
        try:
            append = next(blocks)
            done = offset if append else 0
            with part.open("ab" if append else "wb") as output:
                if progress is not None:
                    progress(done)
                for block in blocks:
                    output.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done)
        finally:
            blocks.close()

    def inspect_index(self, repo: PinnedRepo, file: PlannedFile, cancel: CancelToken) -> dict:
        """Read bounded index metadata at the pinned commit before building a preview."""
        if PurePosixPath(file.path).name != "model.safetensors.index.json" or file.size > _INDEX_LIMIT:
            raise error("BAD_REQUEST", "inspect", "The safetensors index is invalid or exceeds the metadata limit.")
        blocks = self._blocks(repo, file, 0, cancel)
        try:
            next(blocks)
            content = b"".join(blocks)
        finally:
            blocks.close()
        if file.sha256 and hashlib.sha256(content).hexdigest() != file.sha256:
            raise error("INTEGRITY_FAILED", "inspect", "The safetensors index did not match its expected SHA-256.")
        try:
            index = json.loads(content)
        except (UnicodeError, ValueError, RecursionError):
            index = None
        if not isinstance(index, dict):
            raise error("MISSING_ARTIFACT", "inspect", "The safetensors index is not a JSON object.")
        return index


def _validate_files(plan: DownloadPlan) -> None:
    paths: set[str] = set()
    for file in plan.files:
        try:
            relative_path(file.path)
        except ValueError:
            raise error("UNSAFE_PATH", "acquire", "The plan contains an unsafe file path.") from None
        path = PurePosixPath(file.path)
        if path.suffix.lower() in PICKLE_SUFFIXES:
            raise error("UNSUPPORTED", "acquire", "The plan selects a blocked weight format.")
        key = file.path.casefold()
        if key in paths:
            raise error("UNSAFE_PATH", "acquire", "The plan contains conflicting file paths.")
        paths.add(key)
    if any(str(parent) in paths for path in paths for parent in PurePosixPath(path).parents):
        raise error("UNSAFE_PATH", "acquire", "The plan contains conflicting file and directory paths.")
    if not paths:
        raise error("MISSING_ARTIFACT", "acquire", "The plan does not contain artifact files.")


# How long an installed plan waits for the staging cleanup of the job that installed it.
_CLEANUP_WAIT_SECONDS = 10


def install(plan: DownloadPlan, consent_digest: str, store: BlobStore, registry: SQLiteArtifactRegistry,
            fetcher: Fetcher, cancel: CancelToken, *, job_id: str,
            progress: Progress | None = None) -> InstalledArtifact:
    """Acquire an approved plan and register it after all files are verified."""
    digest = plan.plan_digest
    if digest != consent_digest:
        raise error("STALE_CONSENT", "confirm", "The download plan changed. Review and confirm the current plan.")
    check_cancelled(cancel)
    try:
        plan = DownloadPlan.model_validate(plan.model_dump())
    except ValidationError:
        raise error("BAD_REQUEST", "confirm", "The download plan is invalid.") from None
    _validate_files(plan)
    if store.root != registry.store.root:
        raise error("UNSAFE_PATH", "acquire", "The store and registry must use the same data root.")

    def report(stage: str, done: int) -> None:
        if progress is not None:
            progress(stage, done, plan.total_bytes)

    def existing_only() -> InstalledArtifact:
        raise error("NOT_FOUND", "registry", "This plan has no installed artifact yet.")

    with ExitStack() as lease:
        try:
            lease.enter_context(store.job_lock(job_id))
        except LabError as busy:
            if busy.info.code != "BUSY":
                raise
            try:
                registry.get(digest)
            except Exception:
                raise busy from None
            deadline = monotonic() + _CLEANUP_WAIT_SECONDS
            while True:  # short waits, so that Stop works while the cleanup holds the lease
                check_cancelled(cancel)
                remaining = deadline - monotonic()
                try:
                    lease.enter_context(store.job_lock(job_id, timeout=max(0, min(0.2, remaining))))
                    break
                except LabError as exc:
                    if exc.info.code != "BUSY" or remaining <= 0:
                        raise
            check_cancelled(cancel)

        try:
            artifact = registry.publish(digest, existing_only)
        except LabError as exc:
            if exc.info.code != "NOT_FOUND":
                raise
        else:
            check_cancelled(cancel)
            report("registered", plan.total_bytes)
            return artifact

        parts = []
        done = 0
        report("acquire", done)
        for file in plan.files:
            part = store.part_path(job_id, digest, file.path)
            try:
                verified = store.acquire(plan.repo, file, part, fetcher, cancel,
                                         lambda count: report("acquire", done + count))
            except LabError:
                raise
            except OSError:
                raise error("INTERRUPTED", "acquire", "Artifact acquisition could not complete.", retryable=True) from None
            parts.append((part, verified))
            done += file.size
            report("verify", done)

        view = store.child(store.root / "artifacts", uuid4().hex)
        files = tuple(file for _, file in parts)

        def materialize() -> InstalledArtifact:
            check_cancelled(cancel)
            view.mkdir(parents=True, exist_ok=False)
            for part, file in parts:
                check_cancelled(cancel)
                blob = store.publish(part, file)
                dest = store.child(view, file.path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                store.checked(dest).hardlink_to(store.checked(blob))
            check_cancelled(cancel)
            return InstalledArtifact(
                artifact_id=digest, plan_digest=digest, repo=plan.repo, files=files,
                local_dir=str(view), verified="upstream" if all(file.digest_source == "upstream" for file in files) else "local",
                installed_at=datetime.now(UTC).isoformat(),
            )

        try:
            artifact = registry.publish(digest, materialize)
        except Exception:
            for path, is_dir in store.deletion_tree(view):
                if is_dir:
                    store.checked(path).rmdir()
                else:
                    store.checked(path).unlink(missing_ok=True)
            raise
        for part, _ in parts:
            store.checked(part).unlink(missing_ok=True)
        report("registered", done)
        return artifact
