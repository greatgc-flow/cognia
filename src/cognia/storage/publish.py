"""Durable publication of verified projection generations."""

import json
import os
import sqlite3
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import ExitStack, closing, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from typing import BinaryIO, ContextManager, TypeVar
from uuid import uuid4

from cognia.compiler.spans import SpanBatch
from cognia.contracts.ports import AuthorityContext, CaptureEvent, Lease, LeaseGuardPort, NotFound, RefV1
from cognia.domain.anchors import InvalidAnchor
from cognia.retrieval.exact_dense import scan_exact_dense
from cognia.retrieval.lexical import (
    LexicalHit, LexicalIndex, QueryPlan, UnitFacts, normalize_compact, plan_query, ranked_facts_from_row,
)
from cognia.retrieval.ranking import coverage, floor, full_key, partial_key, weights
from cognia.retrieval.semantic import with_neighbours
from cognia.runtime.dispatch import IncompleteReceipt
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.storage import catalogue, semantic_store
from cognia.storage._ownership import _private
from cognia.storage.capture import SQLiteCaptureStore, _scope
from cognia.storage.faults import QualifiedCaptureIOError, storage_fault
from cognia.storage.generation import Artifact, snapshot, suppressed, suppressed_many
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.publication_intent import (
    CanonicalPublication, HistoricalRevision, OutboxEvent as OutboxEvent,
)
from cognia.storage.registered_roots import RegisteredRoots


_MARKER = ".cognia-root"
_STATE = "publication.sqlite"
_PROJECTIONS = "projections"
_LEXICAL = "lexical.sqlite"
_VIEWS = frozenset({"wiki.md", "dense.bin"})
_PIN_TTL = timedelta(minutes=1)
_SEMANTIC_DIMENSION = 384  # the pinned e5-small vector length
# Part of the capture identity: bump when the lexical index format changes so each source republishes once.
_LEXICAL_INDEX_VERSION = 2
_LEASE_REJECTIONS = frozenset({"STALE_FENCE", "COMMITTED", "DEADLINE"})


@dataclass(frozen=True)
class _Publication:
    generation: str
    revision: int
    target: str
    digest: str
    evidence_view: bool = False


@dataclass(frozen=True)
class EvidenceReceipt:
    batch: SpanBatch
    raw: bytes
    unit_ids: Mapping[int, str]
    files: Mapping[str, bytes]
    hashes: Mapping[str, str]


@dataclass(frozen=True)
class StagedGeneration:
    generation: str
    lexical_path: Path


@dataclass(frozen=True)
class PublishResult:
    generation: str
    swapped: bool = False
    missing: frozenset[str] = field(default_factory=frozenset)
    orphans: frozenset[str] = field(default_factory=frozenset)
    lexical_schema_valid: bool = True
    corrupt: frozenset[str] = field(default_factory=frozenset)
    reason: str = field(default="", compare=False)


@dataclass(frozen=True)
class _Pin:
    ctx: AuthorityContext
    generation: str
    expires: datetime
    view: str


@dataclass(frozen=True)
class PinnedLookup:
    # (generation key, hit, 1-based rank): rank=None ranks within that generation; the ranked path gives
    # the position in one order across the whole generation set, so its ranks compare across generations.
    hits: tuple[tuple[str, LexicalHit, int], ...]
    missing: tuple[RefV1, ...]  # allowed sources whose generation could not be searched
    stale: bool  # pin invalid at start, after an opened source or at the end; all other fields empty
    legacy: tuple[RefV1, ...] = ()  # allowed sources served from a legacy lexical file
    searched: int = 0  # allowed generations actually searched (lets callers tell "all missing" from "no hits")
    partial: int = 0  # the last `partial` hits match only part of the query (ranked path only)


@dataclass(frozen=True)
class SemanticTarget:
    """One visible, verified artifact of a pinned generation and the state of its vector sidecar."""

    key: str
    source_ref: RefV1
    lexical_hash: str
    path: Path  # the artifact's lexical file
    has_valid_sidecar: bool
    fingerprint: str


@dataclass(frozen=True)
class SemanticLookup:
    hits: tuple[tuple[str, LexicalHit, float], ...]  # (generation key, hit, score), best first
    absent: tuple[RefV1, ...]  # allowed sources with no usable vectors for this fingerprint
    stale: bool  # pin invalid at start or at the end; all other fields empty


@dataclass(frozen=True)
class Ranking:
    """Ask `search_pinned` for one global order across sources, with a partial tier."""

    fill: int  # visible slots; 0 disables the partial tier
    source_order: Callable[[RefV1], tuple[str, ...]] = lambda ref: ()  # never the source id


_PARTIAL_MAX_PARTS = 64

_T = TypeVar("_T")
_Hits = tuple[tuple[str, LexicalHit, int], ...]
_Select = Callable[[_Hits], Iterable[tuple[str, LexicalHit, int]]]


class _StaleRank(Exception):
    """The pinned search can no longer be served: a file changed or the pin lapsed during the scan."""


class _Damaged(Exception):
    """A source's lexical file is missing, not a plain file, or failed its hash check."""


class _Restamped(_Damaged):
    """A lexical file failed its stamp check and its bytes differ: it changed under the search."""


class _CatalogueFallback(Exception):
    """Abandon the catalogue ranked attempt and replay once from authoritative source files."""


_CATALOGUE_READ_TIMEOUT = 0.05  # 50 ms bounded lock wait for ranked catalogue reads


@dataclass(frozen=True)
class _RankedCandidate:
    key: str
    hit: LexicalHit
    tier: str  # "literal", "full", or "partial"
    from_catalogue: bool
    facts: UnitFacts | None = None
    part_mask: int = 0


def _anchors_equal(left: object, right: object) -> bool:
    return left == right and _json(left) == _json(right)


def _verified_key(cand: _RankedCandidate, informative: tuple[int, ...]) -> tuple:
    facts_sig = None if cand.facts is None else (cand.facts.exact, cand.facts.length)
    return (
        cand.key, cand.tier, cand.hit.unit_id, _json(cand.hit.anchor),
        facts_sig, cand.part_mask, informative if cand.tier == "partial" else (),
    )


_Read = TypeVar("_Read", LexicalHit, UnitFacts)


def _typed(item: _Read) -> _Read:
    """Check the values read from a possibly unhashed file before they can reach a sort key."""
    if type(item.unit_id) is not str or type(item.anchor["start_byte"]) is not int:
        raise ValueError("malformed lexical record")
    return item


def _numbered(ordered: list[tuple[str, LexicalHit, bool]]) -> _Hits:
    return tuple((key, hit, n) for n, (key, hit, _) in enumerate(ordered, 1))


def _served(hits: _Hits, select: _Select | None) -> list[str]:
    """The source key of each hit the caller serves."""
    return [key for key, _, _ in (hits if select is None else select(hits))]


def _without(
    failed: Set[str], artifacts: dict[str, Artifact], missing: list[RefV1], legacy: list[RefV1],
) -> tuple[list[RefV1], list[RefV1]]:
    """Return (missing, legacy) with the sources that failed confirmation counted as missing."""
    dropped = [artifact["source"] for key, artifact in artifacts.items() if key in failed]
    gone = {_ref_key(ref) for ref in dropped}
    return missing + dropped, [ref for ref in legacy if _ref_key(ref) not in gone]


def _ref_key(ref: RefV1) -> tuple:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


class _Hold:
    """A search's hold on its pin, renewed after each opened source exactly as `legacy_sources` does."""

    def __init__(self, publisher: "Publisher", token: str, pin: _Pin) -> None:
        self._publisher, self._token, self.pin = publisher, token, pin

    def held(self) -> bool:
        """Call under the visibility guard."""
        return self._publisher._pins.get(self._token) == self.pin and self._publisher._now() < self.pin.expires

    def renew(self) -> None:
        publisher = self._publisher
        with publisher._visibility_guard():
            now = publisher._now()
            if publisher._pins.get(self._token) != self.pin or now >= self.pin.expires:
                raise _StaleRank
            self.pin = replace(self.pin, expires=now + _PIN_TTL)
            publisher._pins[self._token] = self.pin


class _InvalidEvidence(ValueError):
    pass


class _UnavailableAuthority(_InvalidEvidence):
    """A missing reader or invisible intent cannot justify durable quarantine."""


def _digest(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _snapshot_manifest(
    conn: sqlite3.Connection, namespace: str, generation: str, *, evidence_view: bool,
) -> tuple[str, str] | None:
    table = "evidence_generation" if evidence_view else "publication_generation"
    return conn.execute(
        f"SELECT generation, manifest FROM {table} WHERE namespace = ? AND generation = ?",
        (namespace, generation),
    ).fetchone()


def _removed(conn: sqlite3.Connection, namespace: str, generation: str) -> dict[str, dict]:
    """The sources `remove` dropped, by source id, as this evidence generation records them."""
    row = _snapshot_manifest(conn, namespace, generation, evidence_view=True)
    return {} if row is None else json.loads(row[1]).get("removed", {})


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _matches_event_lease(ctx: AuthorityContext, event: _Publication, lease: Lease, stage: str) -> bool:
    try:
        expected = execution_task_id(
            ctx.namespace, stage, event.target, revision=event.revision, input_digest=event.digest,
        )
    except ValueError:
        return False
    return lease.task == expected


def _event_key(event: OutboxEvent) -> str:
    identity = (event.namespace, event.canonical_rev, event.event_type, event.target,
                event.digest, event.receipt.request_digest, event.receipt.result)
    return sha256(_json(identity).encode()).hexdigest()


def _lexical_receipt(evidence: EvidenceReceipt) -> str:
    batch = evidence.batch
    inventory = {
        "raw_hash": sha256(evidence.raw).hexdigest(), "parser_fp": batch.parser_fp,
        "units": sorted(evidence.unit_ids.items()),
        "spans": [[s.start_byte, s.end_byte, s.quote_hash, s.disposition, s.anchor] for s in batch.primary],
    }
    return sha256(_json(inventory).encode()).hexdigest()


def _canonical_request(event: OutboxEvent) -> _Publication:
    return _Publication(_event_key(event), event.canonical_rev, event.target, event.digest)


def _check_canonical(ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
                     authority: CanonicalPublication) -> None:
    result = event.receipt.result
    data = result.get("data")
    ref = data.get("receipt_ref") if isinstance(data, dict) else None
    if (event.namespace != ctx.namespace or event.event_type != "CANONICAL_COMMITTED" or not event.target
            or type(event.canonical_rev) is not int or event.canonical_rev <= 0 or not _digest(event.digest)
            or not _digest(event.receipt.request_digest) or result.get("status") != "OK"
            or not isinstance(ref, dict) or ref.get("namespace") != ctx.namespace
            or ref.get("kind") != "receipt" or not ref.get("id") or ref.get("revision") != 1
            or type(data.get("canonical_rev")) is not int or data["canonical_rev"] != event.canonical_rev
            or evidence.batch.source["namespace"] != ctx.namespace):
        raise _InvalidEvidence("Invalid T3 publication input")
    binding = {
        "target": event.target, "proposal_digest": event.digest, "source": evidence.batch.source,
        "hashes": {**evidence.hashes, "lexical": _lexical_receipt(evidence)},
    }
    if (_event_key(authority.event) != _event_key(event) or _json(authority.binding) != _json(binding)
            or data.get("publication") != binding):
        raise _InvalidEvidence("Evidence does not match T3 publication binding")


def _expected_units(evidence: EvidenceReceipt) -> frozenset[str]:
    if (evidence.files.keys() != _VIEWS or evidence.hashes.keys() != _VIEWS
            or any(sha256(body).hexdigest() != evidence.hashes[name] for name, body in evidence.files.items())):
        raise _InvalidEvidence("Invalid projection receipt")
    indexed = [span for span in evidence.batch.primary if span.disposition != "pending"]
    offsets = {span.start_byte for span in indexed}
    units = frozenset(evidence.unit_ids.values())
    if (evidence.unit_ids.keys() != offsets or len(units) != len(indexed)
            or any(not isinstance(unit, str) or not unit for unit in units)):
        raise _InvalidEvidence("Invalid lexical inventory")
    for span in indexed:
        anchor = span.anchor
        if (anchor is None or anchor["source"] != evidence.batch.source or anchor["start_byte"] != span.start_byte
                or anchor["end_byte"] != span.end_byte or anchor["quote_hash"] != span.quote_hash):
            raise _InvalidEvidence("Invalid lexical lineage")
    return units


def _managed(path: Path, *, directory: bool = False) -> Path:
    """Reject aliases at service-managed components before opening them."""
    _managed_exists(path, directory=directory)
    return path


def _managed_exists(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    is_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not is_type(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not directory and info.st_nlink != 1):
        raise NotFound("Publication path unavailable")
    return True


@contextmanager
def _windows_handle(
    path: Path, *, directory: bool = False, access: int = 0, create: bool = False,
) -> Iterator[int]:
    import ctypes
    from ctypes import wintypes
    from _winapi import CloseHandle, CreateFile, DuplicateHandle, GetCurrentProcess

    from cognia.storage import _win32

    open_existing, open_always = 3, 4
    open_reparse_point, backup_semantics = 0x00200000, 0x02000000
    share_read, share_write = 1, 2
    flags = open_reparse_point | (backup_semantics if directory else 0)
    # Omitting FILE_SHARE_DELETE keeps every opened pathname component in place. A folder
    # shares writing too: Windows opens it for write to rename a file into it.
    handle = CreateFile(
        str(path), access, share_read | share_write, 0, open_always if create else open_existing, flags, 0)
    try:
        attributes = (wintypes.DWORD * 2)()
        query = _win32.kernel32().GetFileInformationByHandleEx
        query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        query.restype = wintypes.BOOL
        file_attribute_tag_info = 9
        if not query(handle, file_attribute_tag_info, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (attributes[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(attributes[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory):
            raise NotFound("Publication path unavailable")
        if access:
            process = GetCurrentProcess()
            duplicate_same_access = 2
            yield DuplicateHandle(process, handle, process, 0, False, duplicate_same_access)
        else:
            yield handle
    finally:
        CloseHandle(handle)


@contextmanager
def _directory(path: Path) -> Iterator[int | None]:
    """Keep each component open without traversing links or reparse points."""
    with ExitStack() as stack:
        if os.name == "nt":
            current = Path(path.anchor)
            stack.enter_context(_windows_handle(current, directory=True))
            for part in path.parts[1:]:
                current /= part
                stack.enter_context(_windows_handle(current, directory=True))
            yield None
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(path.anchor, flags)
            stack.callback(os.close, fd)
            for part in path.parts[1:]:
                try:
                    fd = os.open(part, flags, dir_fd=fd)
                except NotADirectoryError as exc:
                    raise NotFound("Publication path unavailable") from exc
                stack.callback(os.close, fd)
            yield fd


class _Scope:
    """The folder handles and privacy decisions that one public call shares (Windows handles).

    Nothing is opened until the first qualified open at or below the root. The handles close
    with `stack`.
    """

    def __init__(self, stack: ExitStack) -> None:
        self._stack = stack
        self.root: Path | None = None
        self.held: set[Path] = set()
        self.qualified: set[tuple[Path, bool, bool]] = set()

    def hold(self, folder: Path, *, lock: bool = False) -> None:
        """Keep `folder` open for the call; a reparse point or a non-folder raises `NotFound`.

        `lock` is for a folder that may have nothing open below it: Windows applies the
        missing delete sharing, which refuses a rename, only to a handle that has access.
        """
        access = 0x0001 if lock else 0  # FILE_LIST_DIRECTORY
        try:
            handle = self._stack.enter_context(_windows_handle(folder, directory=True, access=access))
        except FileNotFoundError:
            raise
        except OSError as exc:
            if storage_fault(exc):
                raise
            raise NotFound("Publication path unavailable") from exc
        if access:
            from _winapi import CloseHandle

            self._stack.callback(CloseHandle, handle)  # with access, the handle is a duplicate
        self.held.add(folder)

    def hold_chain(self, folder: Path) -> None:
        """Before the first qualified open under the root, hold anchor to root and `projections`."""
        root = self.root
        if os.name != "nt" or root is None or root in self.held or root not in (folder, *folder.parents):
            return
        for path in reversed(root.parents):
            self.hold(path)
        self.hold(root, lock=True)
        with suppress(FileNotFoundError):
            self.hold(root / _PROJECTIONS, lock=True)


_SCOPE: ContextVar[_Scope | None] = ContextVar("_SCOPE", default=None)


@contextmanager
def _scoped() -> Iterator[None]:
    """Give one public call its own `_Scope`; use as a decorator."""
    with ExitStack() as stack:
        token = _SCOPE.set(_Scope(stack))
        try:
            yield
        finally:
            _SCOPE.reset(token)


def _walk(folder: Path) -> ContextManager[int | None]:
    """`_directory(folder)`, unless the current call already holds that folder."""
    scope = _SCOPE.get()
    if scope is not None and folder in scope.held:
        return nullcontext()
    return _directory(folder)


@contextmanager
def _file(path: Path, *, writable: bool = True, create: bool = False) -> Iterator[BinaryIO]:
    with _walk(path.parent) as parent:
        mode = os.O_RDWR if writable else os.O_RDONLY
        if os.name == "nt":
            from msvcrt import open_osfhandle
            from _winapi import CloseHandle

            generic_read, generic_write = 0x80000000, 0x40000000
            access = generic_read | generic_write if writable else generic_read
            with _windows_handle(path, access=access, create=create) as handle:
                try:
                    fd = open_osfhandle(handle, mode | os.O_BINARY)
                except OSError:
                    CloseHandle(handle)
                    raise
        else:
            flags = mode | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path.name, flags | (os.O_CREAT if create else 0), 0o600, dir_fd=parent)
        with os.fdopen(fd, "r+b" if writable else "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise NotFound("Publication path unavailable")
            yield stream


def _qualify(path: Path, *, directory: bool, ancestor: bool = False) -> None:
    scope = _SCOPE.get()
    if scope is not None and (path, directory, ancestor) in scope.qualified:
        return
    try:
        if _private(path, directory=directory, ancestor=ancestor) is not True:
            raise NotFound("Publication path unavailable")
    except OSError as exc:
        if storage_fault(exc):
            raise
        raise NotFound("Publication path unavailable") from exc
    if scope is not None:
        scope.qualified.add((path, directory, ancestor))


def _qualify_tree(directory: Path, *, root: Path | None = None) -> None:
    # Reject aliases all the way from the anchor, including above the ACL boundary.
    for path in (*reversed(directory.parents), directory):
        _managed(path, directory=True)

    # Require private storage through the registered root's parent. Every
    # higher ancestor must protect the next entry, all the way to the anchor.
    boundary = (root or directory).parent
    ancestor = False
    for path in (directory, *directory.parents):
        _qualify(path, directory=True, ancestor=ancestor)
        if path == boundary:
            ancestor = True


@contextmanager
def _qualified_path(
    path: Path, *, create: bool = True, root: Path | None = None,
    capture: bool = False,
) -> Iterator[None]:
    scope = _SCOPE.get()
    if scope is not None:
        scope.hold_chain(path.parent)
    with _walk(path.parent), ExitStack() as stack:
        _qualify_tree(path.parent, root=root)
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = path.with_name(path.name + suffix)
            if _managed_exists(candidate):
                try:
                    _qualify(candidate, directory=False)
                except NotFound as exc:
                    # SQLite can remove a sidecar between lstat and the privacy check.
                    if (not suffix or not isinstance(exc.__cause__, FileNotFoundError)
                            or _managed_exists(candidate)):
                        raise
        if capture and create and not _managed_exists(path):
            # Keep the first SQLite handle open until the newly created path is
            # checked and pinned. No PRAGMA, schema or data writes before then.
            stack.enter_context(closing(sqlite3.connect(path, isolation_level=None)))
            _managed(path)
            _qualify(path, directory=False)
        if os.name == "nt":
            stack.enter_context(_windows_handle(path, create=create))
        if capture:
            _managed(path)
            _qualify(path, directory=False)
        yield


@contextmanager
def qualified_capture_store(path: Path) -> Iterator[SQLiteCaptureStore]:
    """Keep the qualified directory and database pinned through all capture opens."""
    qualified = False
    try:
        with _qualified_path(path, capture=True):
            qualified = True
            yield SQLiteCaptureStore(path)
    except IncompleteReceipt:
        raise
    except OSError as exc:
        if storage_fault(exc):
            raise
        if qualified and not isinstance(exc, (FileNotFoundError, NotADirectoryError, PermissionError, TimeoutError)):
            raise QualifiedCaptureIOError("Qualified capture storage is unavailable") from exc
        raise NotFound("Source not found.") from exc


@contextmanager
def _connect(
    path: Path, *, create: bool = True, root: Path | None = None,
) -> Iterator[sqlite3.Connection]:
    with _qualified_path(path, create=create, root=root):
        target = path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        with closing(sqlite3.connect(target, uri=True, isolation_level=None)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            yield conn


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        with _directory(path) as fd:
            os.fsync(fd)


def _hash_file(path: Path) -> str:
    with _file(path) as stream:
        os.fsync(stream.fileno())
        return file_digest(stream, "sha256").hexdigest()


def _sync_stage(root: Path, staged: StagedGeneration) -> None:
    directory = staged.lexical_path.parent
    for path in (directory, directory.parent, root):
        _sync_directory(path)


def _inventory_failed(result: PublishResult) -> bool:
    return not result.lexical_schema_valid or bool(result.missing or result.orphans or result.corrupt)


def _inventory(
    db: sqlite3.Connection, generation: str, batch: SpanBatch, raw: bytes, unit_ids: Mapping[int, str],
) -> PublishResult:
    tables = dict(db.execute("""
        SELECT name, type FROM pragma_table_list
        WHERE schema = 'main' AND name IN ('lexical_units', 'lexical_fts')
    """))
    if tables != {"lexical_units": "table", "lexical_fts": "virtual"}:
        return PublishResult(generation, missing=frozenset(unit_ids.values()), lexical_schema_valid=False)
    issues = LexicalIndex(db).verify_content(
        generation, batch, raw, unit_ids,
        normalize=normalize_compact,
    )
    missing: set[str] = set()
    orphans: set[str] = set()
    corrupt: set[str] = set()
    for key, faults in issues.items():
        if isinstance(key, tuple):
            orphans.add(f"fts-row:{key[1]}")
            continue
        if "orphan" in faults:
            orphans.add(key)
        if "missing" in faults or "anchor" in faults:
            missing.add(key)
        if faults.intersection({"body", "compact", "grams", "duplicate"}):
            corrupt.add(key)
    return PublishResult(generation, missing=frozenset(missing), orphans=frozenset(orphans),
                         corrupt=frozenset(corrupt))


def _manifest(root: Path, staged: StagedGeneration, evidence: EvidenceReceipt) -> Artifact | None:
    try:
        for name, digest in evidence.hashes.items():
            if _hash_file(staged.lexical_path.with_name(name)) != digest:
                return None
        lexical_hash = _hash_file(staged.lexical_path)
        info = os.stat(staged.lexical_path)
    except FileNotFoundError:
        return None
    _sync_stage(root, staged)
    files = {name: (digest, len(evidence.files[name])) for name, digest in evidence.hashes.items()}
    return {"source": evidence.batch.source, "lexical_hash": lexical_hash,
            "verified_lexical_hash": lexical_hash, "files": files,
            "lexical_stat": [info.st_size, info.st_mtime_ns]}


def _verified_and_intact(staged: StagedGeneration, artifact: Artifact) -> bool:
    # Even a clean pre-IMP-5 artifact requires explicit re-ingestion before carry or serving.
    if not artifact.get("lexical_hash") or artifact.get("verified_lexical_hash") != artifact["lexical_hash"]:
        raise RuntimeError("rebuild required: re-ingest from source")
    hashes = {name: digest for name, (digest, _) in artifact["files"].items()}
    if hashes.keys() != _VIEWS:
        return False
    hashes[_LEXICAL] = artifact["lexical_hash"]
    try:
        for name, digest in hashes.items():
            with _file(staged.lexical_path.with_name(name), writable=False) as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    return False
    except FileNotFoundError:
        return False
    return True


def _hash_matches(path: Path, digest: str) -> bool:
    try:
        with _file(path, writable=False) as stream:
            return file_digest(stream, "sha256").hexdigest() == digest
    except FileNotFoundError:
        return False


@contextmanager
def _search_index(path: Path, artifact: Artifact, root: Path) -> Iterator[tuple[LexicalIndex, bool]]:
    """Open one source for search; yield its index and whether the whole lexical file was hashed.

    A file whose size and mtime equal the manifest's stamp is not hashed here: `_hash_served`
    does that for the sources a result serves. After a hash here, `artifact` (this call's own
    copy of the manifest entry) holds the current stamp, so reopening does not hash again.
    Raises `_Damaged` for a failed file: missing, not a plain file, or one that cannot be read
    and whose hash then differs.
    """
    try:
        with _stamped_index(path, artifact, root) as opened:
            yield opened
    except NotFound:
        try:
            plain = _managed_exists(path)
        except NotFound:
            plain = False
        if plain:
            raise  # the file is in place, so the failure is not this source's
        raise _Damaged from None


def _stamp_matches(info: os.stat_result, stamp: list[int] | None) -> bool:
    """Whether a lexical file is still the plain file whose size and mtime the manifest recorded."""
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and [info.st_size, info.st_mtime_ns] == stamp)


@contextmanager
def _stamped_index(path: Path, artifact: Artifact, root: Path) -> Iterator[tuple[LexicalIndex, bool]]:
    if not artifact.get("lexical_hash") or artifact.get("verified_lexical_hash") != artifact["lexical_hash"]:
        raise RuntimeError("rebuild required: re-ingest from source")
    if artifact["files"].keys() != _VIEWS:
        raise _Damaged
    digest, stamp = artifact["lexical_hash"], artifact.get("lexical_stat")
    hashed = stamp is None
    if hashed and not _hash_matches(path, digest):
        raise _Damaged
    try:
        with _connect(path, root=root, create=False) as db:
            if not hashed:
                info = os.lstat(path)  # the open connection's handle keeps this name on one file
                if not _stamp_matches(info, stamp):
                    if not _hash_matches(path, digest):
                        raise _Restamped
                    hashed = True
                    artifact["lexical_stat"] = [info.st_size, info.st_mtime_ns]
            else:
                with suppress(OSError):
                    info = os.lstat(path)
                    artifact["lexical_stat"] = [info.st_size, info.st_mtime_ns]
            yield LexicalIndex(db, initialize_schema=False), hashed
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as exc:
        if storage_fault(exc) in ("full", "io", "locked"):
            raise
        if _hash_matches(path, digest):
            raise  # the published bytes are intact, so this is not damage
        raise _Damaged from None


def _hash_served(path: Path, digest: str) -> bool:
    """Hash a lexical file the search already opened, through one handle below its held folder."""
    scope = _SCOPE.get()
    try:
        if scope is not None and path.parent in scope.held:
            scope.hold(path.parent, lock=True)
        with _walk(path.parent) as parent:
            if os.name == "nt":
                from msvcrt import open_osfhandle
                from _winapi import CloseHandle

                with _windows_handle(path, access=0x80000000) as handle:  # generic read
                    try:
                        fd = open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
                    except OSError:
                        CloseHandle(handle)
                        raise
            else:
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                        and file_digest(stream, "sha256").hexdigest() == digest)
    except (FileNotFoundError, NotFound):
        return False


def _catalogue_db(root: Path, *, create: bool = False) -> ContextManager[sqlite3.Connection]:
    return _connect(root / _PROJECTIONS / catalogue.NAME, root=root, create=create)


@contextmanager
def _catalogue_ranked_db(root: Path) -> Iterator[sqlite3.Connection]:
    """Open the qualified catalogue for a bounded-wait read-only ranked snapshot."""
    path = root / _PROJECTIONS / catalogue.NAME
    with _qualified_path(path, create=False, root=root):
        target = path.as_uri() + "?mode=rw"
        with closing(sqlite3.connect(target, uri=True, isolation_level=None, timeout=_CATALOGUE_READ_TIMEOUT)) as conn:
            conn.execute("BEGIN DEFERRED")
            try:
                yield conn
            finally:
                if conn.in_transaction:
                    with suppress(sqlite3.Error):
                        conn.execute("ROLLBACK")


def _verify_catalogue_row(
    index: LexicalIndex,
    key: str,
    expected_source: RefV1,
    query: str,
    plan: QueryPlan | None,
    partial_plan: QueryPlan | None,
    informative: tuple[int, ...],
    cand: _RankedCandidate,
) -> bool:
    """Verify one catalogue-selected row against the authoritative source index."""
    if cand.tier == "literal":
        auth = index.literal_hit(key, query)
        return (auth is not None and auth.unit_id == cand.hit.unit_id
                and _anchors_equal(auth.anchor, cand.hit.anchor)
                and auth.anchor.get("source") == expected_source)
    if cand.tier == "full":
        if plan is None or cand.facts is None or cand.facts.unit_id == query:
            return False
        rows = index._db.execute("""
            SELECT u.unit_id, u.anchor, lexical_fts.body
            FROM lexical_fts JOIN lexical_units AS u ON u.row_id = lexical_fts.rowid
            WHERE lexical_fts MATCH ? AND u.generation = ? AND u.unit_id = ?
        """, (plan.full, key, cand.facts.unit_id)).fetchall()
        if len(rows) != 1:
            return False
        auth_facts = ranked_facts_from_row(rows[0], plan.parts)
        return (auth_facts.unit_id == cand.facts.unit_id
                and auth_facts.exact == cand.facts.exact
                and auth_facts.length == cand.facts.length
                and _anchors_equal(auth_facts.anchor, cand.facts.anchor)
                and auth_facts.anchor.get("source") == expected_source)
    if cand.tier == "partial":
        if partial_plan is None or cand.facts is None or cand.facts.unit_id == query:
            return False
        if index._db.execute("""
            SELECT 1 FROM lexical_fts JOIN lexical_units AS u ON u.row_id = lexical_fts.rowid
            WHERE lexical_fts MATCH ? AND u.generation = ? AND u.unit_id = ?
        """, (partial_plan.full, key, cand.facts.unit_id)).fetchone() is not None:
            return False
        rows = index._db.execute("""
            SELECT u.row_id, u.unit_id, u.anchor, f.body
            FROM lexical_units AS u JOIN lexical_fts AS f ON f.rowid = u.row_id
            WHERE u.generation = ? AND u.unit_id = ?
        """, (key, cand.facts.unit_id)).fetchall()
        if len(rows) != 1:
            return False
        auth_rowid, u_id, u_anchor, u_body = rows[0]
        parts = partial_plan.parts[:_PARTIAL_MAX_PARTS]
        auth_facts = ranked_facts_from_row((u_id, u_anchor, u_body), parts)
        if not (auth_facts.unit_id == cand.facts.unit_id
                and auth_facts.exact == cand.facts.exact
                and auth_facts.length == cand.facts.length
                and _anchors_equal(auth_facts.anchor, cand.facts.anchor)
                and auth_facts.anchor.get("source") == expected_source):
            return False
        auth_mask = 0
        for i in informative:
            if index._db.execute(
                "SELECT 1 FROM lexical_fts WHERE rowid = ? AND lexical_fts MATCH ?",
                (auth_rowid, partial_plan.clauses[i]),
            ).fetchone() is not None:
                auth_mask |= 1 << i
        return auth_mask == cand.part_mask
    return False


def _catalogued_hashes(artifacts: Mapping[str, Artifact], visible: Set[tuple]) -> dict[str, str]:
    return {
        key: artifact["lexical_hash"] for key, artifact in artifacts.items()
        if _digest(key) and _ref_key(artifact["source"]) in visible and artifact.get("lexical_hash")
        and artifact.get("verified_lexical_hash") == artifact["lexical_hash"] and artifact["files"].keys() == _VIEWS
    }


def _unrouted(root: Path, artifacts: Mapping[str, Artifact], visible: Set[tuple], query: str) -> set[str]:
    """The visible sources the routing catalogue rules out for `query`.

    A missing or unreadable catalogue rules out none, and neither does a source whose manifest
    entry search would refuse.
    """
    hashes = _catalogued_hashes(artifacts, visible)
    try:
        with _catalogue_db(root) as db:
            return catalogue.unrouted(db, hashes, query)
    except (sqlite3.Error, OSError, NotFound, RuntimeError):
        return set()


def _drifted(root: Path, hashes: Mapping[str, str]) -> set[str]:
    """The sources (key to lexical hash) whose catalogue rows are not complete; all of them if it cannot be read.

    An absent catalogue is not built yet, so it differs from none.
    """
    try:
        if not _managed_exists(root / _PROJECTIONS / catalogue.NAME):
            return set()
        with _catalogue_db(root) as db:
            return catalogue.incomplete(db, hashes)
    except (sqlite3.Error, OSError, NotFound, RuntimeError):
        return set(hashes)


def _sidecar(root: Path, key: str, fp16: str) -> Path:
    return root / _PROJECTIONS / key / f"semantic-{fp16}.sqlite"


def _sidecar_valid(root: Path, key: str, artifact: Artifact, fp16: str, fp: str) -> bool:
    meta = semantic_store.read_meta(_connect, _sidecar(root, key, fp16), root=root)
    expected = {"fingerprint": fp, "generation_key": key, "lexical_hash": artifact["lexical_hash"]}
    return (meta is not None and meta.get("dimension") == str(_SEMANTIC_DIMENSION)
            and semantic_store.is_valid(meta, expected, int(meta["stored"])))


class VectorReadUnavailable(Exception):
    """The optional vector sidecar could not be read."""


@contextmanager
def _vector_read(fallback: bool) -> Iterator[None]:
    try:
        yield
    except (OSError, sqlite3.Error) as exc:
        if fallback:
            raise VectorReadUnavailable from exc
        raise


def _vector_batches(path: Path, root: Path, fallback: bool) -> Iterator[dict[str, memoryview]]:
    with _vector_read(fallback):
        yield from semantic_store.read_batches(_connect, path, root=root)


def _active(conn: sqlite3.Connection, namespace: str, evidence_view: bool = False) -> tuple[str, int] | None:
    if evidence_view:
        return conn.execute("""
            SELECT p.generation, g.event_id FROM evidence_pointer p
            JOIN evidence_generation g USING(namespace, generation) WHERE p.namespace = ?
        """, (namespace,)).fetchone()
    return conn.execute("""
        SELECT p.generation, g.canonical_rev FROM publication_pointer AS p
        JOIN publication_generation AS g USING (namespace, generation) WHERE p.namespace = ?
    """, (namespace,)).fetchone()


class Publisher:
    """Stage an authorized projection and publish its pointer under the scheduler guard.

    Visibility and policy writers must take visibility_guard before changing the
    state observed by visible_refs or current_epoch. Acquire it after the lease
    guard and before the publication writer transaction when locks are combined.
    """

    def __init__(
        self, *, registered_roots: Mapping[tuple[str, str], Path], root_id: str,
        lease_guard: LeaseGuardPort, current_epoch: Callable[[], int],
        visible_refs: Callable[[AuthorityContext, tuple[RefV1, ...]], tuple[RefV1, ...]],
        visibility_guard: Callable[[], ContextManager[None]],
        now: Callable[[], datetime],
        canonical_authority: Callable[[AuthorityContext, int], CanonicalPublication] | None = None,
        capture_pipelines: Mapping[
            str, Callable[[AuthorityContext, RefV1, SQLiteCaptureStore], EvidenceReceipt]
        ] | None = None,
    ) -> None:
        self._canonical_authority = canonical_authority
        self._capture_pipelines = dict(capture_pipelines or {})
        self._roots = dict(registered_roots)
        self._root_id = root_id
        self._guard = lease_guard
        self._epoch = current_epoch
        self._visible = visible_refs
        self._visibility_guard = visibility_guard
        self._now = now
        self._pins: dict[str, _Pin] = {}

    def _root(self, ctx: AuthorityContext, *, writer: bool = False) -> Path:
        if not ctx.actor_ref or not ctx.effective_scope_ids or (writer and ctx.role != "owner"):
            raise NotFound("Publication unavailable")
        configured = self._roots.get((ctx.namespace, self._root_id))
        if configured is None:
            raise NotFound("Publication unavailable")
        root = Path(os.path.abspath(configured))
        try:
            _qualify_tree(root)
            marker_path = _managed(root / _MARKER)
            _qualify(marker_path, directory=False)
            with _file(marker_path, writable=False) as marker_file:
                marker = marker_file.read(4097)
        except OSError as exc:
            if storage_fault(exc):
                raise
            raise NotFound("Publication unavailable") from exc
        if not marker or len(marker) > 4096:
            raise NotFound("Publication unavailable")
        scope = _SCOPE.get()
        if scope is not None and scope.root is None:
            scope.root = root
        return root

    @staticmethod
    def _initialize(root: Path) -> None:
        with _connect(root / _STATE) as conn:
            migrate(conn, MIGRATIONS)
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Publication requires SQLite WAL mode")

    def _allowed(self, ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> bool:
        return ctx.policy_epoch == self._epoch() and self._visible(ctx, refs) == refs

    def _visible_set(self, ctx: AuthorityContext, refs: Iterable[RefV1]) -> set[tuple]:
        """Keys (`_ref_key`) of the refs `ctx` may see, decided by one `visible_refs` call."""
        unique = tuple({_ref_key(ref): ref for ref in refs}.values())
        if not unique or ctx.policy_epoch != self._epoch():
            return set()
        return {_ref_key(ref) for ref in self._visible(ctx, unique)}

    @staticmethod
    def _staged(root: Path, generation: str, *, create: bool = False) -> StagedGeneration:
        directory = root / _PROJECTIONS / generation
        scope = _SCOPE.get()
        if scope is not None and not create and directory.parent in scope.held:
            # The held `projections` replaces the walks: hold and check this source's folder.
            _qualify(directory.parent, directory=True)
            with suppress(FileNotFoundError):
                scope.hold(directory, lock=True)
                _qualify(directory, directory=True)
            return StagedGeneration(generation, directory / _LEXICAL)
        for path in (directory.parent, directory):
            with _directory(path.parent) as parent:
                _managed(path, directory=True)
                if create:
                    try:
                        if parent is None:
                            path.mkdir()
                        else:
                            os.mkdir(path.name, dir_fd=parent)
                    except FileExistsError:
                        pass
                # Verify the opened directory even when another writer just created it.
                try:
                    with _directory(path):
                        _qualify(path, directory=True)
                except FileNotFoundError:
                    if create:
                        raise
                    break
        return StagedGeneration(generation, directory / _LEXICAL)

    @staticmethod
    def _published(root: Path, namespace: str, request: _Publication) -> bool:
        table = "evidence_generation" if request.evidence_view else "publication_generation"
        with _connect(root / _STATE, create=False) as conn:
            return conn.execute(
                f"SELECT 1 FROM {table} WHERE namespace = ? AND generation = ?",
                (namespace, request.generation),
            ).fetchone() is not None

    @staticmethod
    def _removed_entry(root: Path, namespace: str, generation: str, source_id: str) -> dict | None:
        if not _managed_exists(root / _STATE):
            return None
        with _connect(root / _STATE, create=False) as conn:
            return _removed(conn, namespace, generation).get(source_id)

    def current(self, ctx: AuthorityContext, *, view: str = "canonical") -> str | None:
        if view not in {"canonical", "evidence"}:
            raise ValueError("Unknown publication view")
        root = self._root(ctx)
        if ctx.policy_epoch != self._epoch() or not _managed_exists(root / _STATE):
            return None
        with _connect(root / _STATE, create=False) as conn:
            table = "evidence_pointer" if view == "evidence" else "publication_pointer"
            if not conn.execute("SELECT 1 FROM sqlite_schema WHERE name = ?", (table,)).fetchone():
                return None
            pointer = _active(conn, ctx.namespace, view == "evidence")
        return None if pointer is None else pointer[0]

    def canonical_watermark(self, ctx: AuthorityContext) -> int:
        """PROVISIONAL. Extend the migration baseline with contiguous verified T3 coverage."""
        active = self.current(ctx)
        if ctx.policy_epoch != self._epoch():
            return 0
        generations: dict[int, str] = {}
        if active is not None:
            with _connect(self._root(ctx) / _STATE, create=False) as conn:
                generations = dict(conn.execute(
                    "SELECT canonical_rev, generation FROM publication_generation WHERE namespace=?", (ctx.namespace,),
                ))
        revision = 1
        while self._canonical_authority is not None:
            try:
                authority = self._canonical_authority(ctx, revision)
            except HistoricalRevision:
                revision += 1
                continue
            except NotFound:
                break
            event = authority.event
            if (event.namespace != ctx.namespace or event.canonical_rev != revision
                    or event.receipt.result["data"].get("publication") != authority.binding
                    or (authority.binding is not None and generations.get(revision) != _event_key(event))):
                break
            revision += 1
        return revision - 1

    def _authorize(self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt) -> _Publication:
        if self._canonical_authority is None or event.namespace != ctx.namespace:
            raise _UnavailableAuthority("Missing publication authority")
        try:
            authority = self._canonical_authority(ctx, event.canonical_rev)
        except NotFound:
            raise _UnavailableAuthority("Missing publication authority") from None
        _check_canonical(ctx, event, evidence, authority)
        return _canonical_request(event)

    def publish_capture(
        self, ctx: AuthorityContext, event: CaptureEvent, *, store: SQLiteCaptureStore, parser_fp: str,
        unit_ids: Mapping[int, str], views: Mapping[str, bytes], claim: Callable[[str, int, str], Lease],
        batch: SpanBatch | None = None, receipt: RefV1 | None = None,
    ) -> PublishResult:
        """Bind the trusted parser's inventory to a scoped, durable capture before staging.

        `receipt` is the capture receipt of this request: one a removal has already seen cannot publish.
        """
        root = self._root(ctx, writer=True)
        path = root / "capture.sqlite"
        source = event.source_ref.copy()
        if (type(store) is not SQLiteCaptureStore or store.path != path
                or source["namespace"] != ctx.namespace or source["kind"] != "source_version"
                or type(source["revision"]) is not int or not _digest(parser_fp)
                or not self._allowed(ctx, (source,))):
            raise NotFound("Capture unavailable")
        with _qualified_path(path, create=False, capture=True), ExitStack() as stack:
            authority = SQLiteCaptureStore(path)
            db = stack.enter_context(authority._connect())
            row = db.execute("""
                SELECT o.event_id, v.raw_hash, r.content FROM outbox o
                JOIN source_version v ON v.source_id=o.source_id AND v.revision=o.source_revision
                JOIN raw_object r ON r.namespace=v.namespace AND r.scope_ids=v.scope_ids AND r.sha256=v.raw_hash
                WHERE o.event_type='SOURCE_CAPTURED' AND o.job_id=? AND o.source_id=? AND o.source_revision=?
                  AND v.namespace=? AND v.scope_ids=?
            """, (event.job_id, source["id"], source["revision"], *_scope(ctx))).fetchone()
            if row is None:
                raise NotFound("Capture unavailable")
            event_id, raw_hash, raw = row
            accepted = None if receipt is None else db.execute(
                "SELECT rowid FROM capture_receipt WHERE receipt_id=? AND namespace=? AND source_id=?",
                (receipt["id"], ctx.namespace, source["id"]),
            ).fetchone()
            pipeline = self._capture_pipelines.get(parser_fp)
            if pipeline is None or sha256(raw).hexdigest() != raw_hash:
                raise _InvalidEvidence("Capture mismatch")
            # Only the composition-time parser and renderer may supply staged bytes.
            evidence = pipeline(ctx, source.copy(), authority)
        if (evidence.batch.source != source or evidence.batch.parser_fp != parser_fp or evidence.raw != raw
                or evidence.unit_ids != unit_ids or evidence.files != views
                or (batch is not None and evidence.batch != batch)):
            raise _InvalidEvidence("Capture mismatch")
        identity = ("SOURCE_CAPTURED", event_id, event.job_id, source, raw_hash, parser_fp,
                    _lexical_receipt(evidence), evidence.hashes, _LEXICAL_INDEX_VERSION)
        digest = sha256(_json(identity).encode()).hexdigest()
        request = _Publication(digest, event_id, event.job_id, digest, evidence_view=True)
        expected = self.current(ctx, view="evidence")
        entry = None if expected is None else self._removed_entry(root, ctx.namespace, expected, source["id"])
        if entry is not None and accepted is not None and accepted[0] <= entry["receipts"]:
            return PublishResult(digest, reason="removed")
        if expected == digest:
            return PublishResult(digest, reason="current")
        if expected is not None and self._published(root, ctx.namespace, request):
            if entry is None or entry["source"]["revision"] != source["revision"]:
                return PublishResult(digest, reason="published")
            # Re-add after `remove`: these bytes publish again, under an identity that names the removal.
            identity = (*identity, ("REPUBLISHED_AFTER", entry["removed_by"]))
            digest = sha256(_json(identity).encode()).hexdigest()
            request = _Publication(digest, event_id, event.job_id, digest, evidence_view=True)
            if expected == digest:
                return PublishResult(digest, reason="current")
            if self._published(root, ctx.namespace, request):
                return PublishResult(digest, reason="published")
        lease = claim(event.job_id, event_id, digest)
        self._stage(root, ctx, request, evidence)
        return self._publish(root, ctx, request, evidence, expected, lease)

    def unpublish_source(
        self, ctx: AuthorityContext, source: RefV1, *, claim: Callable[[str, int, str], Lease],
    ) -> PublishResult:
        """Publish an evidence generation that no longer holds `source`; its capture and files stay."""
        root = self._root(ctx, writer=True)
        if (source["namespace"] != ctx.namespace or source["kind"] != "source_version"
                or not self._allowed(ctx, (source,))):
            raise NotFound("Publication unavailable")
        expected = self.current(ctx, view="evidence")
        if expected is None:
            raise NotFound("Publication unavailable")
        with _connect(root / _STATE, create=False) as conn:
            parent = snapshot(conn, ctx.namespace, expected, evidence_view=True) or {}
            key = next((key for key, artifact in parent.items()
                        if artifact["source"]["id"] == source["id"]
                        and artifact["source"]["revision"] == source["revision"]), None)
            if key is None:
                raise NotFound("Publication unavailable")
            published_order = conn.execute(
                "SELECT event_id FROM evidence_generation WHERE namespace = ? AND generation = ?",
                (ctx.namespace, key),
            ).fetchone()[0]
            parent_removed = _removed(conn, ctx.namespace, expected)
            order = _active(conn, ctx.namespace, evidence_view=True)[1]
        digest = sha256(_json(("SOURCE_REMOVED", expected, source, _LEXICAL_INDEX_VERSION)).encode()).hexdigest()
        request = _Publication(digest, order, f"remove-{source['id']}-{source['revision']}", digest,
                               evidence_view=True)
        if self._published(root, ctx.namespace, request):
            return PublishResult(digest, reason="published")
        lease = claim(request.target, order, digest)
        if not _matches_event_lease(ctx, request, lease, "publish"):
            return PublishResult(digest, reason="lease")
        if ctx.policy_epoch != self._epoch():
            return PublishResult(digest, reason="epoch")
        carried = self._carry(root, ctx, request, expected, source)
        if isinstance(carried, PublishResult):
            return carried
        # Receipt rows are never deleted, so the highest rowid marks every request accepted so far.
        receipts = 0
        if _managed_exists(root / "capture.sqlite"):
            with _connect(root / "capture.sqlite", create=False) as conn:
                receipts = conn.execute(
                    "SELECT COALESCE(MAX(rowid), 0) FROM capture_receipt WHERE namespace = ? AND source_id = ?",
                    (ctx.namespace, source["id"]),
                ).fetchone()[0]
        entry = {"source": source, "generation": key, "published_order": published_order, "removed_by": digest,
                 "receipts": receipts}
        payload = _json({"removed": {**parent_removed, source["id"]: entry}, "carried": carried})
        swapped = self._swap(root, ctx, request, (source,), payload, expected, lease)
        return PublishResult(digest, swapped=swapped, reason="" if swapped else "cas")

    def stage(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
        *, after_lexical_stage: Callable[[], None] | None = None,
    ) -> StagedGeneration:
        root = self._root(ctx, writer=True)
        return self._stage(root, ctx, self._authorize(ctx, event, evidence), evidence, after_lexical_stage)

    def _stage(self, root: Path, ctx: AuthorityContext, request: _Publication, evidence: EvidenceReceipt,
               after_lexical_stage: Callable[[], None] | None = None) -> StagedGeneration:
        _expected_units(evidence)
        if not self._allowed(ctx, (evidence.batch.source,)):
            raise NotFound("Publication unavailable")
        self._initialize(root)
        staged = self._staged(root, request.generation, create=True)
        with _connect(staged.lexical_path, root=root) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._published(root, ctx.namespace, request):
                return staged
            try:
                LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, evidence.unit_ids)
            except InvalidAnchor as exc:
                raise _InvalidEvidence("Invalid lexical evidence") from exc
            if after_lexical_stage is not None:
                after_lexical_stage()
            for name, body in evidence.files.items():
                with _file(staged.lexical_path.with_name(name), create=True) as stream:
                    stream.truncate()
                    stream.write(body)
                    stream.flush()
                    os.fsync(stream.fileno())
        _sync_stage(root, staged)
        return staged

    def repair(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt, *, only: Set[str], lease: Lease,
    ) -> None:
        root = self._root(ctx, writer=True)
        request = self._authorize(ctx, event, evidence)
        _expected_units(evidence)
        if lease is None or not _matches_event_lease(ctx, request, lease, "repair"):
            raise ValueError("STALE_FENCE")
        if not self._allowed(ctx, (evidence.batch.source,)):
            raise NotFound("Publication unavailable")
        staged = self._staged(root, _event_key(event))
        # Match publish's lexical reservation order and commit inside both guards.
        with _connect(staged.lexical_path, root=root, create=False) as db:
            db.execute("BEGIN IMMEDIATE")
            with self._guard.guard(lease), self._visibility_guard(), db:
                if not self._allowed(ctx, (evidence.batch.source,)):
                    raise NotFound("Publication unavailable")
                if self._published(root, ctx.namespace, request):
                    raise ValueError("Published generation is immutable")
                LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, evidence.unit_ids, only=only)

    def publish(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
        *, expected: str | None, lease: Lease, before_cas: Callable[[], None] | None = None,
    ) -> PublishResult:
        root = self._root(ctx, writer=True)
        request = self._authorize(ctx, event, evidence)
        return self._publish(root, ctx, request, evidence, expected, lease, before_cas)

    def _publish(self, root: Path, ctx: AuthorityContext, request: _Publication, evidence: EvidenceReceipt,
                 expected: str | None, lease: Lease, before_cas: Callable[[], None] | None = None) -> PublishResult:
        _expected_units(evidence)
        generation = request.generation
        if not _matches_event_lease(ctx, request, lease, "publish"):
            return PublishResult(generation, reason="lease")
        if ctx.policy_epoch != self._epoch():
            return PublishResult(generation, reason="epoch")
        staged = self._staged(root, generation)
        if not _managed_exists(staged.lexical_path):
            return PublishResult(generation, reason="unstaged")
        if self._published(root, ctx.namespace, request):
            return PublishResult(generation, reason="published")
        # A SQLite writer reservation keeps stage and repair off this generation until CAS completes.
        with _connect(staged.lexical_path, root=root, create=False) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._published(root, ctx.namespace, request):
                return PublishResult(generation, reason="published")
            inventory = _inventory(db, generation, evidence.batch, evidence.raw, evidence.unit_ids)
            if _inventory_failed(inventory):
                return inventory
            manifest = _manifest(root, staged, evidence)
            if manifest is None:
                return PublishResult(generation, reason="manifest")
            source = manifest["source"]
            carried = self._carry(root, ctx, request, expected, source)
            if isinstance(carried, PublishResult):
                return carried
            removed: dict[str, dict] = {}
            if request.evidence_view and expected is not None:
                with _connect(root / _STATE, create=False) as conn:
                    removed = _removed(conn, ctx.namespace, expected)
            entry = removed.pop(source["id"], None)
            if entry is not None and entry["source"]["revision"] > source["revision"]:
                return PublishResult(generation, reason="superseded")
            self._catalogue(root, db, generation, manifest["lexical_hash"], carried)
            if before_cas is not None:
                before_cas()
            # No `removed` key when nothing is removed, so those manifests keep their bytes.
            payload = _json({**manifest, "carried": carried} | ({"removed": removed} if removed else {}))
            swapped = self._swap(root, ctx, request, (source,), payload, expected, lease)
        return PublishResult(generation, swapped=swapped, reason="" if swapped else "cas")

    def _catalogue(self, root: Path, staged: sqlite3.Connection, generation: str, lexical_hash: str,
                   carried: Mapping[str, Artifact]) -> None:
        """Add this publication's source to the routing catalogue, and each carried source it lacks.

        The catalogue only chooses the files a search opens, so a failure here does not stop the
        publication; what is still missing is written at the next one. A catalogue file that is not a
        database is replaced. A busy one is left as it is.
        """
        with suppress(sqlite3.Error, OSError, NotFound):
            try:
                self._fill_catalogue(root, staged, generation, lexical_hash, carried)
            except sqlite3.DatabaseError as exc:
                if storage_fault(exc) != "damaged":
                    raise
                (root / _PROJECTIONS / catalogue.NAME).unlink()
                self._fill_catalogue(root, staged, generation, lexical_hash, carried)

    def _fill_catalogue(self, root: Path, staged: sqlite3.Connection, generation: str, lexical_hash: str,
                        carried: Mapping[str, Artifact]) -> None:
        hashes = {key: artifact["lexical_hash"] for key, artifact in carried.items() if artifact.get("lexical_hash")}
        with _catalogue_db(root, create=True) as db:
            catalogue.initialize(db)
            catalogue.add(db, generation, lexical_hash, staged)
            for key in catalogue.incomplete(db, hashes):
                # One bad member is skipped, not fatal; search reports a damaged file.
                with suppress(sqlite3.Error, OSError, NotFound, RuntimeError):
                    path = self._staged(root, key).lexical_path
                    with _connect(path, root=root, create=False) as source:
                        if _hash_matches(path, hashes[key]):
                            catalogue.add(db, key, hashes[key], source)

    def _carry(self, root: Path, ctx: AuthorityContext, request: _Publication,
               expected: str | None, source: RefV1) -> dict[str, Artifact] | PublishResult:
        if expected is None:
            return {}
        carried: dict[str, Artifact] = {}
        with _connect(root / _STATE, create=False) as conn:
            parent = snapshot(conn, ctx.namespace, expected, evidence_view=request.evidence_view)
            if parent is None:
                return PublishResult(request.generation, reason="carry")
            others = [artifact["source"] for artifact in parent.values() if artifact["source"]["id"] != source["id"]]
            hidden = suppressed_many(conn, ctx.namespace, others)
            for key, artifact in parent.items():
                ref = artifact["source"]
                if request.evidence_view and ref["id"] == source["id"] and ref["revision"] > source["revision"]:
                    return PublishResult(request.generation, reason="superseded")
                if ref["id"] == source["id"] or (ref["kind"], ref["id"], ref["revision"]) in hidden:
                    continue
                if not _digest(key) or ref["namespace"] != ctx.namespace:
                    return PublishResult(request.generation, reason="carry")
                # D1: metadata only; search checks the carried files when it serves them.
                if not artifact.get("lexical_hash") or artifact.get("verified_lexical_hash") != artifact["lexical_hash"]:
                    raise RuntimeError("rebuild required: re-ingest from source")
                if artifact["files"].keys() != _VIEWS:
                    return PublishResult(request.generation, reason="carry")
                carried[key] = artifact
        return carried

    @contextmanager
    def _fenced_writer(self, root: Path, lease: Lease) -> Iterator[sqlite3.Connection | None]:
        with ExitStack() as stack:
            try:
                stack.enter_context(self._guard.guard(lease))
            except ValueError as exc:
                if str(exc) in _LEASE_REJECTIONS:
                    yield None
                    return
                raise
            # Ledger publishers use the same guard. Hold it through the authority commit.
            stack.enter_context(self._visibility_guard())
            with _connect(root / _STATE, create=False) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn

    def _swap(
        self, root: Path, ctx: AuthorityContext, request: _Publication, refs: tuple[RefV1, ...],
        manifest: str, expected: str | None, lease: Lease,
    ) -> bool:
        with self._fenced_writer(root, lease) as conn:
            if conn is None:
                return False
            active = _active(conn, ctx.namespace, request.evidence_view)
            pointer, revision = active if active is not None else (None, 0)
            if pointer != expected or not self._allowed(ctx, refs):
                return False
            number = request.revision
            if request.evidence_view:
                # A source may publish again for one capture event, so rows count publications.
                # _carry has already refused an older revision of the same source.
                # For the evidence view this column is a publication order, not a capture event id.
                number = conn.execute(
                    "SELECT COALESCE(MAX(event_id), 0) + 1 FROM evidence_generation WHERE namespace = ?",
                    (ctx.namespace,),
                ).fetchone()[0]
            elif number == revision:
                return False
            prefix = "evidence" if request.evidence_view else "publication"
            conn.execute(f"INSERT INTO {prefix}_generation VALUES (?, ?, ?, ?, ?, ?, ?)", (
                ctx.namespace, request.generation, number, ctx.policy_epoch, lease.epoch, lease.fence, manifest,
            ))
            if number < revision:
                # Verified late canonical coverage closes a gap without rolling back the pointer.
                return False
            conn.execute(f"""
                INSERT INTO {prefix}_pointer (namespace, generation) VALUES (?, ?)
                ON CONFLICT (namespace) DO UPDATE SET generation = excluded.generation
            """, (ctx.namespace, request.generation))
        return True

    @contextmanager
    def pin(self, ctx: AuthorityContext, generation: str | None, *, view: str = "canonical") -> Iterator[str]:
        if generation is None or self.current(ctx, view=view) != generation:
            raise NotFound("Publication unavailable")
        token = uuid4().hex
        self._pins[token] = _Pin(ctx, generation, self._now() + _PIN_TTL, view)
        try:
            yield token
        finally:
            self._pins.pop(token, None)

    def published_in(self, ctx: AuthorityContext, token: str, source: RefV1) -> int | None:
        """The publication order of the pinned evidence generation if it holds `source` or a newer revision.

        The caller has already authorized `source`. A pin that is gone, changed or expired raises `TimeoutError`.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        if not any(artifact["source"]["id"] == source["id"] and artifact["source"]["revision"] >= source["revision"]
                   for artifact in artifacts.values()):
            return None
        with _connect(root / _STATE, create=False) as conn:
            return conn.execute(
                "SELECT event_id FROM evidence_generation WHERE namespace = ? AND generation = ?",
                (ctx.namespace, pin.generation),
            ).fetchone()[0]

    def hidden(self, ctx: AuthorityContext, source: RefV1) -> bool:
        """True when this caller may not be told about `source`: denied by policy, or suppressed."""
        if not self._allowed(ctx, (source,)):
            return True
        state = self._root(ctx) / _STATE
        if not _managed_exists(state):
            return False
        with _connect(state, create=False) as conn:
            return suppressed(conn, ctx.namespace, source)

    def removed_in(self, ctx: AuthorityContext, token: str, source: RefV1) -> int | None:
        """The publication order `source` or a newer revision had before the pinned generation removed it.

        The caller has already authorized `source`. A pin that is gone, changed or expired raises `TimeoutError`.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, _ = pinned
        with _connect(root / _STATE, create=False) as conn:
            entry = _removed(conn, ctx.namespace, pin.generation).get(source["id"])
        if entry is None or entry["source"]["revision"] < source["revision"]:
            return None
        return entry["published_order"]

    @_scoped()
    def lookup_removed(self, ctx: AuthorityContext, token: str, source: RefV1, unit_id: str) -> LexicalHit | None:
        """For trace only: a unit of a source the pinned generation removed, from the files that served it."""
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, _ = pinned
        with _connect(root / _STATE, create=False) as conn:
            entry = _removed(conn, ctx.namespace, pin.generation).get(source["id"])
            if entry is None or entry["source"] != source or suppressed(conn, ctx.namespace, source):
                return None
            row = _snapshot_manifest(conn, ctx.namespace, entry["generation"], evidence_view=True)
        if row is None or not self._allowed(ctx, (source,)):
            return None
        key, artifact = row[0], json.loads(row[1])
        if artifact.get("source") != source or not self._servable(root, key, artifact):
            return None
        with _connect(root / _PROJECTIONS / key / _LEXICAL, root=root, create=False) as db:
            found = LexicalIndex(db, initialize_schema=False).lookup(key, unit_id)
        hit = next((hit for hit in map(_typed, found)
                    if hit.unit_id == unit_id and hit.anchor["source"] == source), None)
        with self._visibility_guard():
            if not _Hold(self, token, pin).held() or not self._allowed(ctx, (source,)):
                return None
        return hit

    def _pinned(self, ctx: AuthorityContext, token: str) -> tuple[Path, _Pin, dict[str, Artifact]] | None:
        pin = self._pins.get(token)
        if pin is None or pin.ctx != ctx or self._now() >= pin.expires or ctx.policy_epoch != self._epoch():
            return None
        root = self._root(ctx)
        with _connect(root / _STATE, create=False) as conn:
            resolved = _snapshot_manifest(conn, ctx.namespace, pin.generation, evidence_view=pin.view == "evidence")
        if resolved is None:
            return None
        generation, manifest = resolved
        if generation != pin.generation:
            return None
        current = json.loads(manifest)
        artifacts: dict[str, Artifact] = current.pop("carried", {})
        current.pop("removed", None)
        if "source" in current:  # a removal generation has no artifact of its own
            artifacts[generation] = current
        return root, pin, artifacts

    def _scan(
        self, root: Path, artifacts: dict[str, Artifact], visible: Set[tuple], hold: _Hold,
        read: Callable[[str, RefV1, LexicalIndex], _T], confirmed: set[str],
    ) -> Iterator[tuple[str, RefV1, _T | None]]:
        """Yield each visible source as (key, ref, read(key, ref, index)), in manifest order; None means missing.

        `confirmed` collects the sources whose lexical file was hashed. The pin is renewed after
        each opened source; a lapsed pin raises `_StaleRank`.
        """
        for key, artifact in artifacts.items():
            ref = artifact["source"]
            if _ref_key(ref) not in visible:
                continue
            if not _digest(key):
                yield key, ref, None
                continue
            staged = self._source_folder(root, key)
            found = None
            if staged is not None:
                with suppress(_Damaged), _search_index(staged.lexical_path, artifact, root) as (index, hashed):
                    found = read(key, ref, index)
                    if hashed:
                        confirmed.add(key)
            yield key, ref, found
            hold.renew()

    def _source_folder(self, root: Path, key: str):
        """`_staged`, with a link or file in place of this source's folder as None: only it is missing."""
        try:
            return self._staged(root, key)
        except NotFound:
            try:
                _managed_exists(root / _PROJECTIONS / key, directory=True)
            except NotFound:
                return None
            raise

    @contextmanager
    def _reopened(
        self, root: Path, key: str, artifact: Artifact, confirmed: set[str], hold: _Hold,
    ) -> Iterator[LexicalIndex]:
        """Open a source again; a failed stamp check is stale, any other damage is `_Damaged`."""
        staged = self._source_folder(root, key)
        if staged is None:
            raise _Damaged
        try:
            with _search_index(staged.lexical_path, artifact, root) as (index, hashed):
                if hashed:
                    confirmed.add(key)
                yield index
        except _Restamped:
            raise _StaleRank from None
        except _Damaged:
            hold.renew()
            raise
        hold.renew()

    def _confirm(
        self, root: Path, artifacts: dict[str, Artifact], served: list[str],
        confirmed: set[str], hold: _Hold,
    ) -> set[str]:
        """Hash the lexical file of each served source not yet hashed; return the keys that fail."""
        failed: set[str] = set()
        for key in dict.fromkeys(served):
            if key in confirmed:
                continue
            if _hash_served(root / _PROJECTIONS / key / _LEXICAL, artifacts[key]["lexical_hash"]):
                confirmed.add(key)
            else:
                failed.add(key)
            hold.renew()
        return failed

    def _partial_tier(
        self, root: Path, artifacts: dict[str, Artifact], eligible: list[str], plan, query: str,
        rank: Ranking, free: int, excluded: dict[str, set[str]], counted: dict[str, tuple],
        failed: set[str], confirmed: set[str], hold: _Hold, nonmatching_rows: int,
    ) -> list[tuple[str, float, object]]:
        """Return the best `free + 1` partial candidates as (key, coverage, facts).

        A source that turns out damaged is added to `failed`, and the caller ranks again.
        `counted` keeps each source's part counts for that next round.
        Skipped catalogue members contribute `nonmatching_rows` units and zero matches per part.
        """
        parts = plan.parts[:_PARTIAL_MAX_PARTS]
        counts: dict[str, tuple[int, ...]] = {}
        n, dfs = nonmatching_rows, [0] * len(parts)
        for key in eligible:
            if key not in counted:
                try:
                    with self._reopened(root, key, artifacts[key], confirmed, hold) as index:
                        counted[key] = index.part_counts(key, parts)
                except _Damaged:
                    failed.add(key)
                    continue
            total, per_part = counted[key]
            counts[key] = per_part
            n += total
            dfs = [a + b for a, b in zip(dfs, per_part)]
        ws = weights(n, dfs)
        lowest = floor(ws, n=n, dfs=dfs)
        if lowest is None:
            return []
        candidates: list[tuple[str, float, object]] = []
        for key in eligible:
            informative = [i for i, w in enumerate(ws) if w > 0 and key in counts and counts[key][i] > 0]
            if not informative:
                continue
            ref = artifacts[key]["source"]
            masks: dict[int, int] = {}
            kept: list[tuple[float, object]] = []
            try:
                with self._reopened(root, key, artifacts[key], confirmed, hold) as index:
                    for i in informative:
                        for rowid in index.part_rowids(key, parts[i], query):
                            masks[rowid] = masks.get(rowid, 0) | 1 << i
                    groups: dict[float, list[int]] = {}
                    for rowid, mask in masks.items():
                        c = coverage(mask, ws)
                        if c >= lowest:
                            groups.setdefault(c, []).append(rowid)
                    for c in sorted(groups, reverse=True):
                        kept.extend((c, f) for f in map(_typed, index.facts_for(sorted(groups[c]), parts))
                                    if f.anchor["source"] == ref and f.unit_id not in excluded[key])
                        if len(kept) >= free + 1:
                            break
            except _Damaged:
                failed.add(key)
                continue
            order = rank.source_order(ref)
            kept.sort(key=lambda item: partial_key(item[1], item[0], order))
            candidates.extend((key, c, f) for c, f in kept[:free + 1])
        candidates.sort(key=lambda item: partial_key(item[2], item[1], rank.source_order(artifacts[item[0]]["source"])))
        return candidates[:free + 1]

    def _partial_tier_mixed(
        self, root: Path, artifacts: dict[str, Artifact], file_eligible: list[str],
        cat_eligible: dict[str, int], cat_session: catalogue.RankedCatalogue,
        cat_counts_cache: dict[str, tuple[int, ...]] | None,
        plan: QueryPlan, query: str, rank: Ranking, free: int,
        excluded: dict[str, set[str]], file_counted: dict[str, tuple],
        failed: set[str], confirmed: set[str], hold: _Hold,
        order_idx: Mapping[str, int],
    ) -> tuple[list[tuple[str, float, UnitFacts, bool, int]], tuple[int, ...], dict[str, tuple[int, ...]] | None]:
        """Return (best free+1 partial candidates, informative part indices, cached catalogue counts)."""
        parts = plan.parts[:_PARTIAL_MAX_PARTS]
        clauses = plan.clauses[:_PARTIAL_MAX_PARTS]
        n, dfs = 0, [0] * len(parts)
        if cat_eligible:
            if cat_counts_cache is None:
                try:
                    _, _, cat_counts_cache = cat_session.part_counts(cat_eligible, clauses, on_batch=hold.renew)
                except (sqlite3.Error, OSError, NotFound, catalogue.CatalogueReadError) as exc:
                    raise _CatalogueFallback from exc
            for key, rows in cat_eligible.items():
                n += rows
                per_part = cat_counts_cache.get(key)
                if per_part is not None:
                    dfs = [a + b for a, b in zip(dfs, per_part)]
        file_counts: dict[str, tuple[int, ...]] = {}
        known_failed = len(failed)
        for key in file_eligible:
            if key not in file_counted:
                try:
                    with self._reopened(root, key, artifacts[key], confirmed, hold) as index:
                        file_counted[key] = index.part_counts(key, parts)
                except _Damaged:
                    failed.add(key)
                    continue
            total, per_part = file_counted[key]
            file_counts[key] = per_part
            n += total
            dfs = [a + b for a, b in zip(dfs, per_part)]
        if len(failed) > known_failed:
            return [], (), cat_counts_cache
        ws = weights(n, dfs)
        lowest = floor(ws, n=n, dfs=dfs)
        if lowest is None:
            return [], (), cat_counts_cache
        informative = tuple(i for i, w in enumerate(ws) if w > 0)
        candidates: list[tuple[str, float, UnitFacts, bool, int]] = []
        if cat_eligible and cat_counts_cache is not None:
            cat_informative = tuple(
                i for i in informative
                if any(key in cat_counts_cache and cat_counts_cache[key][i] > 0 for key in cat_eligible)
            )
            if cat_informative:
                try:
                    cat_masks = cat_session.part_masks(
                        cat_eligible.keys(), clauses, cat_informative, query, on_batch=hold.renew)
                except (sqlite3.Error, OSError, NotFound, catalogue.CatalogueReadError) as exc:
                    raise _CatalogueFallback from exc
                for key in cat_eligible:
                    gen_masks = cat_masks.get(key)
                    if not gen_masks:
                        continue
                    ref = artifacts[key]["source"]
                    groups: dict[float, list[int]] = {}
                    for rowid, mask in gen_masks.items():
                        c = coverage(mask, ws)
                        if c >= lowest:
                            groups.setdefault(c, []).append(rowid)
                    kept_cat: list[tuple[float, UnitFacts, int]] = []
                    seen_ids: set[str] = set()
                    for c in sorted(groups, reverse=True):
                        try:
                            fetched = cat_session.facts_for_rowids(
                                key, sorted(groups[c]), parts, ref, on_batch=hold.renew)
                        except (sqlite3.Error, OSError, NotFound, catalogue.CatalogueReadError) as exc:
                            raise _CatalogueFallback from exc
                        for rowid, f in fetched:
                            if f.unit_id in seen_ids:
                                raise _CatalogueFallback
                            seen_ids.add(f.unit_id)
                            if f.unit_id not in excluded[key]:
                                kept_cat.append((c, f, gen_masks[rowid]))
                        if len(kept_cat) >= free + 1:
                            break
                    order = rank.source_order(ref)
                    kept_cat.sort(key=lambda item: partial_key(item[1], item[0], order))
                    candidates.extend((key, c, f, True, mask) for c, f, mask in kept_cat[:free + 1])
        for key in file_eligible:
            file_inf = [i for i in informative if key in file_counts and file_counts[key][i] > 0]
            if not file_inf:
                continue
            ref = artifacts[key]["source"]
            masks: dict[int, int] = {}
            kept_file: list[tuple[float, UnitFacts]] = []
            try:
                with self._reopened(root, key, artifacts[key], confirmed, hold) as index:
                    for i in file_inf:
                        for rowid in index.part_rowids(key, parts[i], query):
                            masks[rowid] = masks.get(rowid, 0) | 1 << i
                    groups = {}
                    for rowid, mask in masks.items():
                        c = coverage(mask, ws)
                        if c >= lowest:
                            groups.setdefault(c, []).append(rowid)
                    for c in sorted(groups, reverse=True):
                        kept_file.extend((c, f) for f in map(_typed, index.facts_for(sorted(groups[c]), parts))
                                         if f.anchor["source"] == ref and f.unit_id not in excluded[key])
                        if len(kept_file) >= free + 1:
                            break
            except _Damaged:
                failed.add(key)
                continue
            order = rank.source_order(ref)
            kept_file.sort(key=lambda item: partial_key(item[1], item[0], order))
            candidates.extend((key, c, f, False, 0) for c, f in kept_file[:free + 1])
        candidates.sort(
            key=lambda item: (partial_key(item[2], item[1], rank.source_order(artifacts[item[0]]["source"])),
                              order_idx[item[0]])
        )
        return candidates[:free + 1], informative, cat_counts_cache

    def _confirm_selected(
        self, root: Path, artifacts: dict[str, Artifact], ordered: list[_RankedCandidate],
        select: _Select, query: str, plan: QueryPlan | None, partial_plan: QueryPlan | None,
        informative: tuple[int, ...], confirmed: set[str], verified_cat_rows: set[tuple], hold: _Hold,
    ) -> set[str]:
        """Verify selected hits: hash file sources, and open/hash/verify selected catalogue rows."""
        numbered = tuple((c.key, c.hit, n) for n, c in enumerate(ordered, 1))
        selected_cands: list[_RankedCandidate] = []
        for key, hit, rank_pos in select(numbered):
            if 1 <= rank_pos <= len(ordered) and ordered[rank_pos - 1].key == key and ordered[rank_pos - 1].hit == hit:
                selected_cands.append(ordered[rank_pos - 1])
            else:
                match = next((c for c in ordered if c.key == key and c.hit == hit), None)
                if match is not None:
                    selected_cands.append(match)
        by_key: dict[str, list[_RankedCandidate]] = {}
        for cand in selected_cands:
            by_key.setdefault(cand.key, []).append(cand)
        bad: set[str] = set()
        for key, cands in by_key.items():
            cat_cands = [c for c in cands if c.from_catalogue]
            if not cat_cands:
                if key in confirmed:
                    continue
                if _hash_served(root / _PROJECTIONS / key / _LEXICAL, artifacts[key]["lexical_hash"]):
                    confirmed.add(key)
                else:
                    bad.add(key)
                hold.renew()
                continue
            pending = [(c, _verified_key(c, informative)) for c in cat_cands]
            if key in confirmed and all(vkey in verified_cat_rows for _, vkey in pending):
                continue
            staged = self._source_folder(root, key)
            if staged is None:
                bad.add(key)
                hold.renew()
                continue
            try:
                failed_hash = False
                with _search_index(staged.lexical_path, artifacts[key], root) as (index, hashed):
                    if hashed:
                        confirmed.add(key)
                    elif key not in confirmed:
                        if not _hash_served(staged.lexical_path, artifacts[key]["lexical_hash"]):
                            bad.add(key)
                            failed_hash = True
                        else:
                            confirmed.add(key)
                    if not failed_hash:
                        if index.legacy:
                            raise _CatalogueFallback
                        expected_source = artifacts[key]["source"]
                        for cand, vkey in pending:
                            if vkey in verified_cat_rows:
                                continue
                            if not _verify_catalogue_row(
                                index, key, expected_source, query, plan, partial_plan, informative, cand,
                            ):
                                raise _CatalogueFallback
                            verified_cat_rows.add(vkey)
            except _Restamped:
                raise _StaleRank from None
            except _Damaged:
                bad.add(key)
            hold.renew()
        return bad

    def _search_ranked_catalogue(
        self, ctx: AuthorityContext, root: Path, artifacts: dict[str, Artifact], hold: _Hold,
        query: str, rank: Ranking, select: _Select,
    ) -> PinnedLookup:
        """Rank a paged lookup directly from one catalogue snapshot, verifying selected rows against files."""
        plan = plan_query(query)
        partial_plan = plan if plan is not None and len(plan.parts) >= 2 else None
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        hashes = _catalogued_hashes(artifacts, visible)
        order_idx = {key: i for i, key in enumerate(artifacts)}
        sources = {key: artifact["source"] for key, artifact in artifacts.items()}
        try:
            db_cm = _catalogue_ranked_db(root)
            cat_db = db_cm.__enter__()
        except (sqlite3.Error, OSError, NotFound) as exc:
            raise _CatalogueFallback from exc
        try:
            cat_session = catalogue.RankedCatalogue(cat_db)
            try:
                cat_valid = cat_session.eligible(hashes, on_batch=hold.renew)
            except (sqlite3.Error, OSError, NotFound, catalogue.CatalogueReadError) as exc:
                raise _CatalogueFallback from exc
            cat_eligible: dict[str, int] = {}
            for key in artifacts:
                rows = cat_valid.get(key)
                if rows is None:
                    continue
                folder = root / _PROJECTIONS / key
                path = folder / _LEXICAL
                with suppress(OSError, NotFound):
                    if (_managed_exists(folder, directory=True)
                            and _managed_exists(path)
                            and _stamp_matches(os.lstat(path), artifacts[key].get("lexical_stat"))):
                        cat_eligible[key] = rows
            literal: list[tuple[str, LexicalHit, bool]] = []
            full: list[tuple[str, UnitFacts, bool]] = []
            missing: list[RefV1] = []
            legacy: list[RefV1] = []
            file_eligible: list[str] = []
            confirmed: set[str] = set()
            searched = len(cat_eligible)
            if cat_eligible:
                try:
                    for key, hit in cat_session.literal_hits(list(cat_eligible), query, sources, on_batch=hold.renew):
                        literal.append((key, hit, True))
                    if plan is not None:
                        for key, f in cat_session.full_facts(
                            cat_eligible.keys(), query, plan, sources, on_batch=hold.renew,
                        ):
                            full.append((key, f, True))
                except (sqlite3.Error, OSError, NotFound, catalogue.CatalogueReadError) as exc:
                    raise _CatalogueFallback from exc
            routed = {key: artifact for key, artifact in artifacts.items() if key not in cat_eligible}

            def read(key: str, ref: RefV1, index: LexicalIndex):
                hit = index.literal_hit(key, query)
                if hit is not None:
                    hit = _typed(hit)
                return (index.legacy, hit if hit is not None and hit.anchor["source"] == ref else None,
                        [f for f in map(_typed, index.full_facts(key, query, plan)) if f.anchor["source"] == ref])

            for key, ref, found in self._scan(root, routed, visible, hold, read, confirmed):
                if found is None:
                    missing.append(ref)
                    continue
                is_legacy, hit, facts = found
                if is_legacy:
                    legacy.append(ref)
                else:
                    file_eligible.append(key)
                if hit is not None:
                    literal.append((key, hit, False))
                full.extend((key, f, False) for f in facts)
                searched += 1

            def source(key: str) -> tuple[str, ...]:
                return rank.source_order(artifacts[key]["source"])

            literal.sort(key=lambda item: (source(item[0]), item[1].anchor["start_byte"], item[1].unit_id,
                                           order_idx[item[0]]))
            full.sort(key=lambda item: (full_key(item[1], source(item[0])), order_idx[item[0]]))
            failed: set[str] = set()
            file_part_counts: dict[str, tuple] = {}
            cat_counts_cache: dict[str, tuple[int, ...]] | None = None
            verified_cat_rows: set[tuple] = set()
            informative: tuple[int, ...] = ()
            ordered: list[_RankedCandidate] = []
            counted = False
            while True:
                known = len(failed)
                literal = [item for item in literal if item[0] not in failed]
                full = [item for item in full if item[0] not in failed]
                file_eligible = [key for key in file_eligible if key not in failed]
                if failed:
                    cat_eligible = {key: rows for key, rows in cat_eligible.items() if key not in failed}
                free = rank.fill - len(literal) - len(full)
                partial: list[tuple[str, float, UnitFacts, bool, int]] = []
                counted = False
                informative = ()
                if free > 0 and partial_plan is not None and (file_eligible or cat_eligible):
                    excluded: dict[str, set[str]] = {key: set() for key in (*file_eligible, *cat_eligible)}
                    for key, hit, _ in literal:
                        excluded.setdefault(key, set()).add(hit.unit_id)
                    for key, f, _ in full:
                        excluded.setdefault(key, set()).add(f.unit_id)
                    partial, informative, cat_counts_cache = self._partial_tier_mixed(
                        root, artifacts, file_eligible, cat_eligible, cat_session, cat_counts_cache,
                        partial_plan, query, rank, free, excluded, file_part_counts, failed, confirmed, hold, order_idx,
                    )
                    counted = True
                    if len(failed) > known:
                        continue
                ordered = (
                    [_RankedCandidate(key, hit, "literal", from_cat) for key, hit, from_cat in literal]
                    + [_RankedCandidate(key, LexicalHit(f.unit_id, f.anchor), "full", from_cat, f)
                       for key, f, from_cat in full]
                    + [_RankedCandidate(key, LexicalHit(f.unit_id, f.anchor), "partial", from_cat, f, mask)
                       for key, _, f, from_cat, mask in partial]
                )
                bad = self._confirm_selected(
                    root, artifacts, ordered, select, query, plan, partial_plan,
                    informative, confirmed, verified_cat_rows, hold,
                )
                if not bad:
                    break
                failed |= bad
        except _StaleRank:
            db_cm.__exit__(None, None, None)
            return PinnedLookup((), (), True)
        except BaseException as exc:
            db_cm.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            db_cm.__exit__(None, None, None)

        missing, legacy = _without(failed, artifacts, missing, legacy)
        searched -= len(failed)
        with self._visibility_guard():
            if not hold.held():
                return PinnedLookup((), (), True)
            stats_keys = (set(file_eligible) | set(cat_eligible)) if counted else set()
            keys = {c.key for c in ordered} | stats_keys
            allowed = self._visible_set(
                ctx, [*(artifacts[key]["source"] for key in keys), *missing, *legacy])

            def permitted(key: str) -> bool:
                return _ref_key(artifacts[key]["source"]) in allowed

            if not all(permitted(key) for key in stats_keys):
                return PinnedLookup((), (), True)
            kept_cands: list[_RankedCandidate] = []
            hits: list[tuple[str, LexicalHit, int]] = []
            partial_count = 0
            for cand in ordered:
                if permitted(cand.key):
                    kept_cands.append(cand)
                    hits.append((cand.key, cand.hit, len(hits) + 1))
                    partial_count += cand.tier == "partial"
            final_hits = tuple(hits)
            for key, hit, rank_pos in select(final_hits):
                if not (1 <= rank_pos <= len(kept_cands)):
                    return PinnedLookup((), (), True)
                cand = kept_cands[rank_pos - 1]
                if cand.key != key or cand.hit != hit or key not in confirmed:
                    return PinnedLookup((), (), True)
                if cand.from_catalogue:
                    if _verified_key(cand, informative) not in verified_cat_rows:
                        return PinnedLookup((), (), True)
            return PinnedLookup(
                final_hits, tuple(ref for ref in missing if _ref_key(ref) in allowed), False,
                tuple(ref for ref in legacy if _ref_key(ref) in allowed), searched, partial_count,
            )

    def _search_ranked_files(
        self, ctx: AuthorityContext, root: Path, artifacts: dict[str, Artifact], hold: _Hold,
        query: str, rank: Ranking, select: _Select | None, *, use_catalogue: bool,
    ) -> PinnedLookup:
        plan = plan_query(query)
        literal: list[tuple[str, LexicalHit]] = []
        full: list[tuple[str, object]] = []
        missing: list[RefV1] = []
        legacy: list[RefV1] = []
        eligible: list[str] = []
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        confirmed: set[str] = set()
        partial_plan = plan if plan is not None and len(plan.parts) >= 2 else None
        nonmatches: dict[str, int] = {}
        if use_catalogue:
            hashes = _catalogued_hashes(artifacts, visible)
            expression = None if plan is None else plan.full
            if partial_plan is not None:
                expression = " OR ".join((f"({partial_plan.full})", *partial_plan.clauses[:_PARTIAL_MAX_PARTS]))
            try:
                with _catalogue_db(root) as db:
                    candidates = catalogue.nonmatches(db, hashes, query, expression)
            except (sqlite3.Error, OSError, NotFound, RuntimeError):
                candidates = {}
            # Leave absent, changed and unstamped files to _scan: it hashes them and reports the missing ones.
            for key, rows in candidates.items():
                path = root / _PROJECTIONS / key / _LEXICAL
                with suppress(OSError, NotFound):
                    if _managed_exists(path) and _stamp_matches(os.lstat(path), artifacts[key].get("lexical_stat")):
                        nonmatches[key] = rows
        nonmatching_rows = sum(nonmatches.values())
        searched = len(nonmatches)
        routed = {key: artifact for key, artifact in artifacts.items() if key not in nonmatches}

        def read(key: str, ref: RefV1, index: LexicalIndex):
            hit = index.literal_hit(key, query)
            if hit is not None:
                hit = _typed(hit)
            return (index.legacy, hit if hit is not None and hit.anchor["source"] == ref else None,
                    [f for f in map(_typed, index.full_facts(key, query, plan)) if f.anchor["source"] == ref])

        try:
            for key, ref, found in self._scan(root, routed, visible, hold, read, confirmed):
                if found is None:
                    missing.append(ref)
                    continue
                is_legacy, hit, facts = found
                if is_legacy:
                    legacy.append(ref)
                else:
                    eligible.append(key)
                if hit is not None:
                    literal.append((key, hit))
                full.extend((key, f) for f in facts)
                searched += 1
        except _StaleRank:
            return PinnedLookup((), (), True)

        def source(key: str) -> tuple[str, ...]:
            return rank.source_order(artifacts[key]["source"])

        literal.sort(key=lambda item: (source(item[0]), item[1].anchor["start_byte"], item[1].unit_id))
        full.sort(key=lambda item: full_key(item[1], source(item[0])))
        failed: set[str] = set()
        part_counts: dict[str, tuple] = {}
        try:
            while True:  # rank the remaining sources until no new one fails
                known = len(failed)
                literal = [item for item in literal if item[0] not in failed]
                full = [item for item in full if item[0] not in failed]
                eligible = [key for key in eligible if key not in failed]
                free = rank.fill - len(literal) - len(full)
                partial: list[tuple[str, float, object]] = []
                counted = False
                if free > 0 and partial_plan is not None and (eligible or nonmatches):
                    excluded: dict[str, set[str]] = {key: set() for key in eligible}
                    for key, hit in literal:
                        excluded.setdefault(key, set()).add(hit.unit_id)
                    for key, f in full:
                        excluded.setdefault(key, set()).add(f.unit_id)
                    partial = self._partial_tier(root, artifacts, eligible, partial_plan, query, rank, free,
                                                 excluded, part_counts, failed, confirmed, hold, nonmatching_rows)
                    counted = True
                    if len(failed) > known:
                        continue
                ordered = ([(key, hit, False) for key, hit in literal]
                           + [(key, LexicalHit(f.unit_id, f.anchor), False) for key, f in full]
                           + [(key, LexicalHit(f.unit_id, f.anchor), True) for key, _, f in partial])
                bad = self._confirm(root, artifacts, _served(_numbered(ordered), select), confirmed, hold)
                if not bad:
                    break
                failed |= bad
        except _StaleRank:
            return PinnedLookup((), (), True)
        missing, legacy = _without(failed, artifacts, missing, legacy)
        searched -= len(failed)
        with self._visibility_guard():
            if not hold.held():
                return PinnedLookup((), (), True)
            stats_keys = set(eligible).union(nonmatches) if counted else set()
            keys = {key for key, _, _ in ordered} | stats_keys
            allowed = self._visible_set(
                ctx, [*(artifacts[key]["source"] for key in keys), *missing, *legacy])

            def permitted(key: str) -> bool:
                return _ref_key(artifacts[key]["source"]) in allowed

            if not all(permitted(key) for key in stats_keys):
                return PinnedLookup((), (), True)
            hits: list[tuple[str, LexicalHit, int]] = []
            partial_count = 0
            for key, hit, is_partial in ordered:
                if permitted(key):
                    hits.append((key, hit, len(hits) + 1))
                    partial_count += is_partial
            if not confirmed.issuperset(_served(tuple(hits), select)):
                return PinnedLookup((), (), True)  # a revocation moved an unhashed source into the selection
            return PinnedLookup(
                tuple(hits), tuple(ref for ref in missing if _ref_key(ref) in allowed), False,
                tuple(ref for ref in legacy if _ref_key(ref) in allowed), searched, partial_count,
            )

    def _search_ranked(
        self, ctx: AuthorityContext, token: str, query: str, rank: Ranking, select: _Select | None,
    ) -> PinnedLookup:
        pinned = self._pinned(ctx, token)
        if pinned is None:
            return PinnedLookup((), (), True)
        root, pin, artifacts = pinned
        hold = _Hold(self, token, pin)
        if select is None:
            return self._search_ranked_files(ctx, root, artifacts, hold, query, rank, None, use_catalogue=True)
        try:
            return self._search_ranked_catalogue(ctx, root, artifacts, hold, query, rank, select)
        except _CatalogueFallback:
            try:
                hold.renew()
            except _StaleRank:
                return PinnedLookup((), (), True)
            if ctx.policy_epoch != self._epoch():
                return PinnedLookup((), (), True)
            return self._search_ranked_files(ctx, root, artifacts, hold, query, rank, select, use_catalogue=False)

    @_scoped()
    def search_pinned(self, ctx: AuthorityContext, token: str, query: str, *,
                      rank: Ranking | None = None, select: _Select | None = None) -> PinnedLookup:
        """Search every visible source of the pinned generation.

        Without `rank`, the routing catalogue picks the sources that can hit and only those are
        opened. Each opened lexical file is stat-checked; the files of the hits `select` picks
        (default: all hits) are also hashed, and a source that fails is reported missing instead.
        """
        if rank is not None:
            return self._search_ranked(ctx, token, query, rank, select)
        pinned = self._pinned(ctx, token)
        if pinned is None:
            return PinnedLookup((), (), True)
        root, pin, artifacts = pinned
        hold = _Hold(self, token, pin)
        hits: list[tuple[str, LexicalHit, int]] = []
        missing: list[RefV1] = []
        legacy: list[RefV1] = []
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        confirmed: set[str] = set()
        unrouted = _unrouted(root, artifacts, visible, query)
        searched = len(unrouted)  # the catalogue answered for these: no unit of theirs can hit
        routed = {key: artifact for key, artifact in artifacts.items() if key not in unrouted}

        def read(key: str, ref: RefV1, index: LexicalIndex):
            return index.legacy, [hit for hit in map(_typed, index.lookup(key, query)) if hit.anchor["source"] == ref]

        def live(failed: Set[str]) -> _Hits:
            return tuple(item for item in hits if item[0] not in failed)

        try:
            for key, ref, found in self._scan(root, routed, visible, hold, read, confirmed):
                if found is None:
                    missing.append(ref)
                    continue
                is_legacy, matches = found
                if is_legacy:
                    legacy.append(ref)
                searched += 1
                hits.extend((key, hit, n) for n, hit in enumerate(matches, 1))
            failed: set[str] = set()
            while bad := self._confirm(root, artifacts, _served(live(failed), select), confirmed, hold):
                failed |= bad
        except _StaleRank:
            return PinnedLookup((), (), True)
        hits = list(live(failed))
        missing, legacy = _without(failed, artifacts, missing, legacy)
        searched -= len(failed)
        with self._visibility_guard():
            if not hold.held():
                return PinnedLookup((), (), True)
            allowed = self._visible_set(
                ctx, [*(artifacts[key]["source"] for key in dict.fromkeys(key for key, _, _ in hits)),
                      *missing, *legacy])
            shown = tuple(item for item in hits if _ref_key(artifacts[item[0]]["source"]) in allowed)
            if not confirmed.issuperset(_served(shown, select)):
                return PinnedLookup((), (), True)  # a revocation moved an unhashed source into the selection
            return PinnedLookup(
                shown, tuple(ref for ref in missing if _ref_key(ref) in allowed),
                False, tuple(ref for ref in legacy if _ref_key(ref) in allowed), searched,
            )

    @_scoped()
    def legacy_sources(self, ctx: AuthorityContext, token: str) -> tuple[RefV1, ...]:
        """List visible sources of the pinned generation whose lexical index is legacy (read-only).

        `()` means nothing is legacy. A pin that is gone, changed or expired raises `TimeoutError`.
        The pin is renewed after each artifact so a long scan can finish.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        legacy: list[RefV1] = []
        for key, artifact in artifacts.items():
            ref = artifact["source"]
            if self._allowed(ctx, (ref,)) and _digest(key):
                staged = self._staged(root, key)
                if _verified_and_intact(staged, artifact):
                    with _connect(staged.lexical_path, root=root, create=False) as db:
                        if LexicalIndex(db, initialize_schema=False).legacy:
                            legacy.append(ref)
            with self._visibility_guard():
                now = self._now()
                if self._pins.get(token) != pin or now >= pin.expires:
                    raise TimeoutError("UNAVAILABLE")
                pin = replace(pin, expires=now + _PIN_TTL)
                self._pins[token] = pin
        with self._visibility_guard():
            if self._pins.get(token) != pin or self._now() >= pin.expires:
                raise TimeoutError("UNAVAILABLE")
            return tuple(ref for ref in legacy if self._allowed(ctx, (ref,)))

    def damaged_pinned(self, ctx: AuthorityContext, token: str) -> tuple[str, ...]:
        """Name (`projection:<key>`) each visible source of the pinned generation with damaged files (read-only).

        A source with intact files and wrong routing-catalogue rows is named `catalogue:<key>`.
        Every file is hashed; hidden sources are never opened or named. A pin that is gone, changed or
        expired raises `TimeoutError`. The pin is renewed after each source so a long sweep can finish.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        hold = _Hold(self, token, pin)
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        damaged: list[str] = []
        intact: dict[str, str] = {}  # key -> lexical hash
        try:
            for key, artifact in artifacts.items():
                if _ref_key(artifact["source"]) not in visible:
                    continue
                try:
                    if _digest(key) and _verified_and_intact(self._staged(root, key), artifact):
                        intact[key] = artifact["lexical_hash"]
                except (NotFound, OSError, RuntimeError):  # refused, unreadable or needs a rebuild
                    pass
                if key not in intact:
                    damaged.append(key)
                hold.renew()
        except _StaleRank:
            raise TimeoutError("UNAVAILABLE") from None
        drifted = _drifted(root, intact) if intact else set()
        with self._visibility_guard():
            # An epoch change hides every source, which must not read as "nothing is damaged".
            if not hold.held() or ctx.policy_epoch != self._epoch():
                raise TimeoutError("UNAVAILABLE")
            found = [("projection", key) for key in damaged] + [("catalogue", key) for key in intact if key in drifted]
            allowed = self._visible_set(ctx, (artifacts[key]["source"] for _, key in found))
            return tuple(f"{kind}:{key}" for kind, key in found if _ref_key(artifacts[key]["source"]) in allowed)

    def _servable(self, root: Path, key: str, artifact: Artifact) -> bool:
        """True when this source's folder and published files are intact."""
        if not _digest(key):
            return False
        try:
            staged = self._staged(root, key)
        except NotFound:
            try:
                _managed_exists(root / _PROJECTIONS / key, directory=True)
            except NotFound:
                return False  # a link or file in place of this source's folder
            raise
        return _verified_and_intact(staged, artifact)

    def _unchanged(
        self, ctx: AuthorityContext, root: Path, artifacts: dict[str, Artifact], target: SemanticTarget,
    ) -> Artifact | None:
        """The target's artifact, if it is still pinned, allowed, intact and has the same lexical file."""
        artifact = artifacts.get(target.key)
        if (artifact is None or not self._allowed(ctx, (artifact["source"],))
                or not self._servable(root, target.key, artifact)
                or artifact["lexical_hash"] != target.lexical_hash):
            return None
        return artifact

    @_scoped()
    def semantic_targets(
        self, ctx: AuthorityContext, token: str, fp16: str, full_fp: str, source: RefV1 | None = None,
    ) -> tuple[SemanticTarget, ...]:
        """List the visible, verified artifacts of the pinned generation, or only that of `source` (read-only).

        The pin is renewed after each checked source so a long list can finish. A pin that is gone,
        changed or expired raises `TimeoutError`.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        hold = _Hold(self, token, pin)
        targets: list[SemanticTarget] = []
        for key, artifact in artifacts.items():
            if _ref_key(artifact["source"]) not in visible or (source is not None and artifact["source"] != source):
                continue
            if self._servable(root, key, artifact):
                targets.append(SemanticTarget(
                    key, artifact["source"], artifact["lexical_hash"], root / _PROJECTIONS / key / _LEXICAL,
                    _sidecar_valid(root, key, artifact, fp16, full_fp), full_fp,
                ))
            try:
                hold.renew()
            except _StaleRank:
                raise TimeoutError("UNAVAILABLE") from None
        with self._visibility_guard():
            # An epoch change hides every source, which must not read as "nothing to embed".
            if not hold.held() or ctx.policy_epoch != self._epoch():
                raise TimeoutError("UNAVAILABLE")
            allowed = self._visible_set(ctx, (target.source_ref for target in targets))
            return tuple(target for target in targets if _ref_key(target.source_ref) in allowed)

    @_scoped()
    def read_lines(
        self, ctx: AuthorityContext, token: str, target: SemanticTarget,
    ) -> tuple[tuple[str, str], ...]:
        """Return the target's line windows as `(unit_id, text)` in row order.

        A lapsed pin raises `TimeoutError`; a target that can no longer be read raises `NotFound`.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        artifact = self._unchanged(ctx, root, artifacts, target)
        if artifact is None:
            raise NotFound("Publication unavailable")
        with _connect(root / _PROJECTIONS / target.key / _LEXICAL, root=root, create=False) as db:
            lines = semantic_store.lines_of(db, target.key)
        with self._visibility_guard():
            if not _Hold(self, token, pin).held():
                raise TimeoutError("UNAVAILABLE")
            if not self._allowed(ctx, (artifact["source"],)):
                raise NotFound("Publication unavailable")
        return with_neighbours(lines)

    @_scoped()
    def write_semantic(
        self, ctx: AuthorityContext, token: str, target: SemanticTarget, rows: Iterable[tuple[str, bytes]],
    ) -> str:
        """Replace the target's vector sidecar: "written", or "skipped" when the target has changed."""
        pinned = self._pinned(ctx, token)
        if pinned is None:
            raise TimeoutError("UNAVAILABLE")
        root, pin, artifacts = pinned
        artifact = self._unchanged(ctx, root, artifacts, target)
        if artifact is None:
            return "skipped"
        rows = list(rows)
        if any(len(vec) != 4 * _SEMANTIC_DIMENSION for _, vec in rows):
            raise ValueError("INVALID_REQUEST")
        fp16 = target.fingerprint[:16]
        final = _sidecar(root, target.key, fp16)
        meta = {
            "schema": "1", "fingerprint": target.fingerprint, "generation_key": target.key,
            "lexical_hash": artifact["lexical_hash"], "dimension": str(_SEMANTIC_DIMENSION),
            "count": str(len(rows)), "complete": "1",
        }
        semantic_store.remove_stale_tmp(final.parent, fp16)
        semantic_store.write_sidecar(_connect, final, meta, rows, root=root)
        with self._visibility_guard():
            if not _Hold(self, token, pin).held():
                raise TimeoutError("UNAVAILABLE")
        return "written"

    @_scoped()
    def search_semantic(
        self, ctx: AuthorityContext, token: str, qvec: Sequence[float], fp: str, k: int,
        *, fallback_on_vector_error: bool = False,
        source_order: Callable[[RefV1], tuple[str, ...]] = lambda ref: (),
    ) -> SemanticLookup:
        """Return the `k` nearest units of the visible sources (read-only, no pin renewal).

        Equal scores follow `source_order`, so a new index with new source ids keeps the same `k`.
        """
        pinned = self._pinned(ctx, token)
        if pinned is None:
            return SemanticLookup((), (), True)
        root, pin, artifacts = pinned
        visible = self._visible_set(ctx, (artifact["source"] for artifact in artifacts.values()))
        fp16 = fp[:16]
        served = [key for key, artifact in artifacts.items() if _ref_key(artifact["source"]) in visible]
        served.sort(key=lambda key: (source_order(artifacts[key]["source"]), key))
        places = {key: f"{place:08}|" for place, key in enumerate(served)}  # the scan breaks ties by row id
        best: dict[str, memoryview] = {}  # "<place>|<unit_id>" -> vector, the top k of the batches so far
        ranked: tuple[tuple[str, float], ...] = ()
        found: dict[str, tuple[str, LexicalHit]] = {}  # "<place>|<unit_id>" -> (key, hit)
        absent: list[RefV1] = []

        def nearest(rows: Mapping[str, memoryview]) -> tuple[tuple[str, float], ...]:
            return scan_exact_dense(
                qvec, profile_id=fp16, dimension=_SEMANTIC_DIMENSION, authorized_ids=rows.keys(),
                read_batches=lambda *_: (rows,), limit=k,
            )

        for key, artifact in artifacts.items():
            ref = artifact["source"]
            if key not in places or not self._servable(root, key, artifact):
                continue
            place = places[key]
            with _vector_read(fallback_on_vector_error):
                valid = _sidecar_valid(root, key, artifact, fp16, fp)
            if not valid:
                absent.append(ref)
                continue
            with closing(_vector_batches(_sidecar(root, key, fp16), root, fallback_on_vector_error)) as batches:
                for batch in batches:
                    rows = {f"{place}{unit_id}": vector for unit_id, vector in batch.items()}
                    # Rescore both sides together: a lone row and a tied row can differ by one ulp
                    # between scans, so merging by score alone would break the unit-id tie order.
                    # Copies let the batch buffer go.
                    pool = best | {row_id: memoryview(bytes(rows[row_id])).cast("f") for row_id, _ in nearest(rows)}
                    ranked = nearest(pool)
                    best = {row_id: pool[row_id] for row_id, _ in ranked}
            mine = [row_id for row_id in best if row_id.startswith(place)]
            if not mine:
                continue
            with _connect(root / _PROJECTIONS / key / _LEXICAL, root=root, create=False) as db:
                for row_id in mine:
                    unit_id = row_id[len(place):]
                    row = db.execute(
                        "SELECT anchor FROM lexical_units WHERE generation = ? AND unit_id = ?", (key, unit_id),
                    ).fetchone()
                    anchor = None if row is None else json.loads(row[0])
                    if anchor is not None and anchor["source"] == ref:
                        found[row_id] = key, LexicalHit(unit_id, anchor)
        with self._visibility_guard():
            if not _Hold(self, token, pin).held():
                return SemanticLookup((), (), True)
            allowed = self._visible_set(
                ctx, [*(artifacts[key]["source"] for key, _ in found.values()), *absent])
            return SemanticLookup(
                tuple((*found[row_id], score) for row_id, score in ranked
                      if row_id in found and _ref_key(artifacts[found[row_id][0]]["source"]) in allowed),
                tuple(ref for ref in absent if _ref_key(ref) in allowed), False,
            )

    def lookup_pinned(self, ctx: AuthorityContext, token: str, query: str) -> list[tuple[str, LexicalHit]]:
        found = self.search_pinned(ctx, token, query)
        return [] if found.stale else [(key, hit) for key, hit, _ in found.hits]

    def read_pinned(self, ctx: AuthorityContext, token: str, name: str) -> bytes | None:
        if name not in _VIEWS:
            return None
        pinned = self._pinned(ctx, token)
        if pinned is None:
            return None
        root, pin, artifacts = pinned
        verified = artifacts.get(pin.generation)
        if verified is None:
            return None
        refs = (verified["source"],)
        if not self._allowed(ctx, refs):
            return None
        if not _verified_and_intact(self._staged(root, pin.generation), verified):
            return None
        digest, size = verified["files"][name]
        roots = RegisteredRoots({(ctx.namespace, self._root_id): root})
        try:
            body = roots.read(ctx, self._root_id, f"{_PROJECTIONS}/{pin.generation}/{name}", size + 1)
        except NotFound:
            return None
        if len(body) != size or sha256(body).hexdigest() != digest:
            return None
        with self._visibility_guard():
            if not self._allowed(ctx, refs) or self._now() >= pin.expires or token not in self._pins:
                return None
            return body

    def process(
        self, ctx: AuthorityContext, batch: Iterable[tuple[OutboxEvent, EvidenceReceipt, Lease]],
    ) -> list[PublishResult]:
        root = self._root(ctx, writer=True)
        if ctx.policy_epoch != self._epoch():
            raise NotFound("Publication unavailable")
        self._initialize(root)
        results = []
        for event, evidence, lease in batch:
            if event.namespace != ctx.namespace or ctx.policy_epoch != self._epoch():
                raise NotFound("Publication unavailable")
            request = _canonical_request(event)
            generation = request.generation
            # Reject malformed offsets before the lexical fingerprint sorts them.
            if (not _matches_event_lease(ctx, request, lease, "publish")
                    or any(type(offset) is not int for offset in evidence.unit_ids)):
                results.append(PublishResult(generation))
                continue
            # Poison belongs to this delivery. A genuine receipt can be redelivered
            # with repaired bytes or inventory and must remain publishable.
            delivery = sha256(_json((
                generation, evidence.batch.source, _lexical_receipt(evidence), evidence.hashes,
                {name: sha256(body).hexdigest() for name, body in evidence.files.items()},
            )).encode()).hexdigest()
            with _connect(root / _STATE, create=False) as conn:
                quarantined = conn.execute("""
                    SELECT 1 FROM publication_quarantine WHERE namespace = ? AND event_key = ?
                """, (ctx.namespace, delivery)).fetchone()
            if quarantined:
                results.append(PublishResult(generation))
                continue
            expected = self.current(ctx)
            try:
                self.stage(ctx, event, evidence)
            except _UnavailableAuthority:
                results.append(PublishResult(generation))
                continue
            except _InvalidEvidence:
                with self._fenced_writer(root, lease) as conn:
                    if conn is not None and ctx.policy_epoch == self._epoch():
                        conn.execute("INSERT OR IGNORE INTO publication_quarantine VALUES (?, ?, ?)", (
                            ctx.namespace, delivery, event.canonical_rev,
                        ))
                results.append(PublishResult(generation))
                continue
            try:
                results.append(self.publish(ctx, event, evidence, expected=expected, lease=lease))
            except _UnavailableAuthority:
                results.append(PublishResult(generation))
        return results

    def quarantined(self, ctx: AuthorityContext) -> tuple[int, ...]:
        root = self._root(ctx, writer=True)
        if ctx.policy_epoch != self._epoch() or not _managed(root / _STATE).is_file():
            return ()
        with _connect(root / _STATE, create=False) as conn:
            return tuple(row[0] for row in conn.execute("""
                SELECT canonical_rev FROM publication_quarantine WHERE namespace = ? ORDER BY canonical_rev
            """, (ctx.namespace,)))
