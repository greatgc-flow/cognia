"""Application composition for the local evidence workflow."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from array import array
from bisect import bisect_right
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from hashlib import sha256
from itertools import accumulate
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Protocol, TypeVar

from cognia.application import evidence_config, guard, ingest, kb_folder
from cognia.application.dispatch import Dispatcher
from cognia.application.facade import Facade
from cognia.application.guard import Policy
from cognia.application.refusal import Refused
from cognia.application.served import SERVED
from cognia.application.warnings import make_room
from cognia.compiler.spans import SpanBatch, parse_spans
from cognia.contracts import cks
from cognia.contracts.lab import HostCapabilities, LabError
from cognia.contracts.ports import (
    AuthorityContext, CaptureEvent, HandlerSpec, IdempotencyConflict, NotFound, RefV1, SourceVersion,
)
from cognia.domain.anchors import Anchor, trace_anchor
from cognia.retrieval.fusion import RankedRow
from cognia.retrieval.lexical import LexicalHit, legacy_differs
from cognia.retrieval.semantic import apply_floor, chunks, embed_text, fuse_channels, routing_label
from cognia.runtime.dispatch import Dispatcher as BatchDispatcher
from cognia.runtime.dispatch import IncompleteReceipt
from cognia.runtime.leases import LeaseStore
from cognia.storage.capture import SQLiteCaptureStore, _scope
from cognia.storage.faults import storage_fault
from cognia.storage.generation import suppressed_many
from cognia.storage.migrations import SchemaNewer as SchemaNewer  # for the CLI, like NamespaceBusy below
from cognia.storage.namespace import NamespaceBusy as NamespaceBusy  # for the CLI, which may not import storage
from cognia.storage.namespace import open_namespace
from cognia.storage.publish import (
    PinnedLookup,
    Publisher,
    Ranking,
    SemanticTarget,
    VectorReadUnavailable,
    _connect,
    _directory,
    _managed,
    _managed_exists,
    _qualified_path,
    _qualify_tree,
    qualified_capture_store,
)

if TYPE_CHECKING:
    from cognia.application.semantic_model import Embedder


_T = TypeVar("_T")
_ACCEPTED_UNSWAPPED = frozenset({"current", "published"})
_EMPTY_SNAPSHOT = "evidence-empty"
_GROUP_TEXT_MAX = 65_536
# dependency_status holds 256 items: 2 dependencies, these, and "projection:more".
_DAMAGED_MAX = 253
_PENDING = {"code": "PROJECTION_PENDING", "ref": None}
_LEGACY_MESSAGE = (
    "This source was indexed before Korean matching, so some Korean matches may be missing. "
    "Run `kb reindex` to update it."
)
_EMPTY_MESSAGE = "No evidence is indexed for these scope_ids yet."
_UNDERFILL_MESSAGE = "Hits from rank {} on match only part of the query."
_UNSEARCHABLE_MESSAGE = (
    "{} of {} lines ({} bytes) are not valid UTF-8 and are not searchable; save the file as UTF-8."
)
_MODEL_MESSAGE = (
    "Search by meaning is unavailable: the model is not installed or failed verification, "
    "or its vectors cannot be read. Literal results only."
)
_SKIPPED_MESSAGE = "Search by meaning skipped this source: run `kb embed`."
_EMBED_BATCH = 16
# The capture hook stops this long before the request deadline.
_EMBED_RESERVE = timedelta(seconds=2)


class LocalConfig(Protocol):
    service_root: Path
    identity: AuthorityContext
    policy: Policy
    root_id: str
    registered_roots: Mapping[tuple[str, str], Path]
    parser_fp: str
    model_profiles: Sequence[object]

    def current_epoch(self, namespace: str) -> int: ...
    def parse(self, raw: bytes) -> Sequence[tuple[int, int]]: ...
    def run_batch(self, handler: str, payload: bytes) -> bytes: ...
    def render(self, batch: SpanBatch, pieces: Sequence[bytes]) -> tuple[Mapping[int, str], Mapping[str, bytes]]: ...


def load_local_config(data_root: Path) -> LocalConfig | None:
    """Resolve service-provisioned evidence configuration for the selected root."""
    return evidence_config.load(data_root)


def open_evidence(
    data_root: Path, *, preserve_storage_faults: bool = False, check_local_folders: bool = False,
) -> LocalEvidence | None:
    try:
        config = load_local_config(data_root)
        if config is None:
            if check_local_folders:
                evidence_config.diagnose(data_root, check_local_folders=True)
            return None
        if config.service_root != evidence_config.resolve_config_path(data_root):
            return None
    except OSError as exc:
        if preserve_storage_faults or not storage_fault(exc):
            raise
        return None
    if check_local_folders:
        from cognia.application.private_folders import check_config

        check_config(config, data_root)
    return LocalEvidence(config)


def _now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def _capture_deadline(deadline: datetime) -> Iterator[None]:
    try:
        yield
    except IncompleteReceipt:
        if _now() >= deadline:
            raise TimeoutError("TIMEOUT") from None
        raise
    except LabError as exc:
        if exc.info.code == "STALE_FENCE" and exc.info.message == "The dispatch deadline has expired.":
            raise TimeoutError("TIMEOUT") from None
        raise
    except ValueError as exc:
        if str(exc) == "DEADLINE":
            raise TimeoutError("TIMEOUT") from None
        raise


@contextmanager
def _after_writes() -> Iterator[None]:
    """A newer ledger that is refused inside this block may follow changes that the same request committed."""
    try:
        yield
    except SchemaNewer:
        raise SchemaNewer(saved=True) from None


def _result(request_id: str, data: dict, *, status: str = "OK", snapshot: str | None = None,
            warnings: Sequence[dict] = ()) -> dict:
    return {
        "version": cks.RESULT_VERSION, "request_id": request_id, "status": status,
        "snapshot": snapshot, "data": data, "warnings": list(warnings),
        "usage": {"wall_ms": 0, "tokens_measured": None}, "error": None,
    }


def _target(hit: LexicalHit) -> RefV1:
    source = hit.anchor["source"]
    key = json.dumps([hit.unit_id, hit.anchor], sort_keys=True).encode()
    return RefV1(namespace=source["namespace"], kind="span", id=sha256(key).hexdigest(),
                 revision=source["revision"])


def _unsearchable(batch: SpanBatch) -> tuple[dict, ...]:
    """The warning for the lines of a capture that search cannot find, if it has any."""
    skipped = [span.end_byte - span.start_byte for span in batch.primary if span.disposition != "text"]
    if not skipped:
        return ()
    message = _UNSEARCHABLE_MESSAGE.format(len(skipped), len(batch.primary), sum(skipped))
    return ({"code": "LINES_NOT_SEARCHABLE", "ref": None, "safe_message": message},)


@contextmanager
def _existing_database(path: Path) -> Iterator[sqlite3.Connection]:
    """Open existing qualified state for a read without creating a database."""
    try:
        with _connect(path, create=False) as db:
            db.execute("PRAGMA query_only=ON")
            yield db
    except FileNotFoundError:
        raise NotFound from None


class _EvidenceHost:
    def probe(self) -> HostCapabilities:
        # Only the inline evidence handler is registered and it requests no external resources.
        return HostCapabilities(
            os=sys.platform, python=sys.version.split()[0], cpu_logical=os.cpu_count() or 1,
            ram_total_bytes=0, ram_free_bytes=0, disk_free_bytes=0,
        )


class LocalEvidence:
    """The MVP-A routes for a single service-configured namespace."""

    def __init__(self, config: LocalConfig) -> None:
        self._service_root = config.service_root
        self._authority = self._service_root / "publication.sqlite"
        self._config = config
        self._identity = config.identity

    def init(self, request_id: str) -> dict:
        return _result(request_id, {"initialized": True})

    @property
    def identity(self) -> AuthorityContext:
        """The service's configured identity; the CLI's selector requests latest."""
        return replace(self._identity, snapshot="latest")

    @property
    def deadline_ms(self) -> int | None:
        """The configured query deadline cap in milliseconds, or None when unset."""
        return self._config.policy.slo.query_hard_deadline_ms

    @property
    def fanout_cap(self) -> int | None:
        """The configured query fan-out cap, or None when unset."""
        return self._config.policy.slo.query_fanout_cap

    def dispatch(self, operation: str, request: dict) -> dict:
        return self.execute(operation, request, client="cli")[1]

    def execute(self, operation: str, request: dict, *, identity: AuthorityContext | None = None,
                client: str, base_revision: int | None = None) -> tuple[int, dict]:
        handlers = {name: self._unsupported for name in cks.operations()}
        handlers.update(capture=self._capture, status=self._status, doctor=self._doctor,
                        search=self._search, trace=self._trace, read=self._read,
                        context=self._pack, capabilities=self._capabilities)

        # A caller can never widen or swap the principal: any other identity loses its scopes.
        bound = self.identity
        if identity is not None and identity != bound:
            bound = replace(bound, effective_scope_ids=())
        identity = bound
        # A missing or malformed value is left to the facade's request validation.
        value = request.get("scope_ids")
        scopes = tuple(value) if isinstance(value, list) else ()

        def resolve_pin(namespace: str, selector: str) -> str | None:
            generation = _EMPTY_SNAPSHOT
            if operation in {"search", "trace", "read", "context"}:
                ctx = replace(identity, effective_scope_ids=scopes)
                generation = self._publisher(operation).current(ctx, view="evidence") or _EMPTY_SNAPSHOT
            return generation if selector in {"latest", generation} else None

        facade = Facade(Dispatcher(handlers), policy=self._config.policy,
                        current_epoch=self._config.current_epoch, resolve_pin=resolve_pin, clock=_now)
        # Capture has no canonical revision precondition. The capture store assigns source revisions.
        if operation == "capture":
            base_revision = 0
        return facade.execute(
            operation, request, identity=identity, client=client, base_revision=base_revision,
        )

    @staticmethod
    def _unsupported(context: dict, payload: dict) -> dict:
        raise ValueError("UNSUPPORTED_CAPABILITY")

    def _context(self, context: dict) -> AuthorityContext:
        return replace(self._identity, effective_scope_ids=tuple(context["effective_scope_ids"]),
                       policy_epoch=context["policy_epoch"], snapshot=context["snapshot"])

    def legacy_paths(
        self, scope_ids: Sequence[str], namespace: str | None = None,
    ) -> tuple[tuple[str, str, str | None], ...]:
        """List legacy-indexed sources as (source id, root id, relative path or None) under the granted scopes."""
        granted = tuple(scope_ids)
        if (self._identity.role != "owner" or not set(granted).issubset(self._identity.effective_scope_ids)
                or namespace not in (None, self._identity.namespace)):
            raise PermissionError("DENIED")
        ctx = replace(self._identity, effective_scope_ids=granted,
                      policy_epoch=self._config.current_epoch(self._identity.namespace))
        publisher = self._publisher("capture")
        generation = publisher.current(ctx, view="evidence")
        if generation is None:
            return ()
        ctx = replace(ctx, snapshot=generation)
        with publisher.pin(ctx, generation, view="evidence") as token:
            refs = publisher.legacy_sources(ctx, token)
        reader = self._capture_reader()
        found = []
        for ref in refs:
            try:
                origin = reader.resolve_source(ctx, ref).origin
            except NotFound:
                found.append((ref["id"], self._config.root_id, None))
                continue
            path = origin.kind == "path" and origin.root_id == self._config.root_id
            found.append((ref["id"], origin.root_id, origin.key if path else None))
        return tuple(found)

    def folder_inventory(self, request: dict) -> kb_folder.Inventory:
        """Authorize the walk and read the selected capture and publication state."""
        identity = self.identity
        identity = replace(identity, policy_epoch=self._config.current_epoch(identity.namespace))
        guard.forward("capture", request, identity=identity, policy=self._config.policy,
                      now=_now(), send=lambda *_: None)
        root_id = self._config.root_id
        if request["payload"]["root_id"] != root_id:
            raise NotFound
        ctx = replace(identity, effective_scope_ids=tuple(request["scope_ids"]))
        root, reader = ingest.qualify_import_root(ctx, root_id, self._root())
        captured = {}
        database = root / "capture.sqlite"
        if _managed_exists(database):
            with _existing_database(database) as db:
                rows = db.execute("""
                    SELECT s.origin_key, s.source_id, v.revision, v.raw_hash
                    FROM source s JOIN source_version v ON v.source_id=s.source_id
                    WHERE s.namespace=? AND s.scope_ids=? AND s.origin_kind='path' AND s.root_id=?
                    AND v.revision=(SELECT MAX(w.revision) FROM source_version w WHERE w.source_id=s.source_id)
                """, (*_scope(ctx), root_id))
                for name, source_id, revision, digest in rows:
                    ref = RefV1(namespace=ctx.namespace, kind="source_version", id=source_id, revision=revision)
                    if self._allowed(ctx, "capture", ref):
                        captured[name] = kb_folder.Captured(source_id, revision, digest)

        publisher = self._publisher("capture")
        generation = publisher.current(ctx, view="evidence")
        inventory = kb_folder.Inventory(root, root_id, reader, ctx, captured, set())
        if generation is None:
            return inventory
        pin_ctx = replace(ctx, snapshot=generation)
        with ExitStack() as stack:
            try:
                token = stack.enter_context(publisher.pin(pin_ctx, generation, view="evidence"))
            except NotFound:
                return replace(inventory, published=None)
            pinned = publisher._pinned(pin_ctx, token)
        if pinned is None:
            return replace(inventory, published=None)

        source_ids = {item.source_id for item in captured.values()}
        refs = [artifact["source"] for artifact in pinned[2].values()
                if artifact["source"]["id"] in source_ids and self._allowed(pin_ctx, "capture", artifact["source"])]
        with _existing_database(root / "publication.sqlite") as db:
            suppressed = suppressed_many(db, ctx.namespace, refs)
        return replace(inventory, published={(ref["id"], ref["revision"]) for ref in refs
                                             if (ref["kind"], ref["id"], ref["revision"]) not in suppressed})

    def embed(self, scope_ids: Sequence[str], namespace: str | None = None) -> dict:
        """Write the missing vectors of the current generation under the granted scopes."""
        granted = tuple(scope_ids)
        if (self._identity.role != "owner" or not set(granted).issubset(self._identity.effective_scope_ids)
                or namespace not in (None, self._identity.namespace)):
            raise PermissionError("DENIED")
        if getattr(self._config, "semantic", None) is None:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        ctx = replace(self._identity, effective_scope_ids=granted,
                      policy_epoch=self._config.current_epoch(self._identity.namespace))
        with closing(self._open_embedder()) as embedder:
            return self._embed_missing(ctx, embedder)

    def _open_embedder(self) -> Embedder:
        settings = getattr(self._config, "semantic")
        opener = getattr(self._config, "semantic_opener", None)
        if opener is not None:
            return opener(settings)
        from cognia.application.semantic_model import open_embedder

        return open_embedder(settings, self._service_root)

    def _embed_missing(self, ctx: AuthorityContext, embedder: Embedder,
                       deadline: datetime | None = None, source: RefV1 | None = None) -> dict:
        """Give every visible source without valid vectors (or only `source`) its own.

        Each read and write has its own pin, and none is held while the model runs.
        """
        from cognia.application.semantic_model import SemanticUnavailable

        report: dict = {"embedded": [], "skipped": [], "failed": [], "remaining": 0}
        publisher = self._publisher("search")
        if publisher.current(ctx, view="evidence") is None:
            return report
        fingerprint = embedder.fingerprint
        targets = self._under_pin(publisher, ctx, partial(
            publisher.semantic_targets, fp16=fingerprint[:16], full_fp=fingerprint, source=source))
        todo: list[SemanticTarget] = []
        for target in targets:
            if target.has_valid_sidecar:
                report["skipped"].append(target.source_ref["id"])
            else:
                todo.append(target)

        def late() -> bool:
            return deadline is not None and _now() >= deadline - _EMBED_RESERVE

        for done, target in enumerate(todo):
            source_id = target.source_ref["id"]
            rows: list[tuple[str, bytes]] = []
            try:
                lines = self._under_pin(publisher, ctx, partial(publisher.read_lines, target=target))
                for batch in chunks(lines, _EMBED_BATCH):
                    if late():
                        report["remaining"] += len(todo) - done
                        return report
                    # The embedder adds the passage prefix itself.
                    vectors = embedder.embed_passages(
                        [(embed_text(body) or "").removeprefix("passage: ") for _, body in batch])
                    rows.extend((unit_id, array("f", vector).tobytes())
                                for (unit_id, _), vector in zip(batch, vectors, strict=True))
                # The last batch or the wait for the pin can use up the time: start no write then.
                outcome = "late" if late() else self._under_pin(
                    publisher, ctx, lambda pinned, token: "late" if late() else publisher.write_semantic(
                        pinned, token, target=target, rows=rows))
                if outcome == "late":
                    report["remaining"] += len(todo) - done
                    return report
                written = outcome == "written"
            except SemanticUnavailable as error:
                report["failed"].append({"id": source_id, "code": error.code})
                report["remaining"] += 1
            except (TimeoutError, NotFound):  # before OSError, which includes TimeoutError
                report["remaining"] += 1
            except (OSError, sqlite3.Error):
                report["failed"].append({"id": source_id, "code": "SEMANTIC_STORAGE"})
                report["remaining"] += 1
            else:
                if written:
                    report["embedded"].append(source_id)
                else:
                    report["remaining"] += 1
        return report

    @staticmethod
    def _under_pin(publisher: Publisher, ctx: AuthorityContext, use: Callable[[AuthorityContext, str], _T]) -> _T:
        """`use` under a fresh pin on the current evidence generation; NotFound when that cannot be had."""
        for _ in range(2):  # the pointer can move between current() and pin(): try once more
            generation = publisher.current(ctx, view="evidence")
            if generation is None:
                break
            pinned = replace(ctx, snapshot=generation)
            try:
                with publisher.pin(pinned, generation, view="evidence") as token:
                    return use(pinned, token)
            except NotFound:
                continue
        raise NotFound

    def _embed_captured(self, ctx: AuthorityContext, source: RefV1, deadline: datetime) -> None:
        """Best effort vectors for the source just captured; a failure never fails the capture.

        The deadline is checked between steps, so the model load or one batch can overrun it.
        """
        if (getattr(self._config, "semantic", None) is None
                or not getattr(self._config, "semantic_capture_hook", True)
                or _now() >= deadline - _EMBED_RESERVE):
            return
        try:
            with closing(self._open_embedder()) as embedder:
                if _now() < deadline - _EMBED_RESERVE:  # opening the model takes time
                    self._embed_missing(ctx, embedder, deadline, source)
        except Exception:  # `kb embed` and search report what is still missing
            pass

    def unpublish(self, root_id: str, relative_path: str, *, scope_ids: Sequence[str] | None = None,
                  namespace: str | None = None) -> dict:
        """Drop the source captured from `relative_path` from search; the capture and its files stay.

        Returns what was removed. `Refused` says why nothing can be; `TimeoutError` says to run it again.
        """
        granted = self._identity.effective_scope_ids if scope_ids is None else tuple(scope_ids)
        if (self._identity.role != "owner" or not set(granted).issubset(self._identity.effective_scope_ids)
                or namespace not in (None, self._identity.namespace)):
            raise PermissionError("DENIED")
        config = self._config
        if root_id != config.root_id:
            raise Refused("NOT_PUBLISHED")
        ctx = replace(self._identity, effective_scope_ids=granted,
                      policy_epoch=config.current_epoch(self._identity.namespace))
        root = self._root()
        ingest.qualify_import_root(ctx, root_id, root)
        with open_namespace(ctx.namespace, authorities=[(ctx.namespace, self._authority)],
                            import_roots=config.registered_roots,
                            import_ledger=root / "publication.sqlite"), _after_writes():
            latest, job_id = self._latest_capture(ctx, root_id, relative_path)
            publisher = self._publisher("capture")
            generation = publisher.current(ctx, view="evidence")
            published = removed = None
            if generation is not None:
                pinned = replace(ctx, snapshot=generation)
                try:
                    with publisher.pin(pinned, generation, view="evidence") as token:
                        published = publisher.published_in(pinned, token, latest)
                        removed = publisher.removed_in(pinned, token, latest)
                except NotFound:
                    if publisher.current(ctx, view="evidence") == generation:
                        raise
                    raise TimeoutError("UNAVAILABLE") from None  # another writer moved the pointer
            if publisher.hidden(ctx, latest):
                raise Refused("NOT_PUBLISHED")
            if published is None:
                if removed is not None:
                    raise Refused("NOT_PUBLISHED")
                raise Refused("JOB_WAITING", job_id=job_id)
            lease_path = self._service_root / "lease.sqlite3"
            with _qualified_path(lease_path):
                leases = LeaseStore(lease_path, _now, monotonic, lambda _: False, lambda: 0.0)
                leases.recover()
                workflow = ingest.EvidenceWorkflow(
                    leases, _now() + timedelta(seconds=30),
                    max_approval_ttl_seconds=config.max_approval_ttl_seconds,
                )
                result = workflow.unpublish_source(
                    ctx, latest, publisher=self._publisher("capture", leases=leases))
        if not (result.swapped or result.reason == "current"):
            raise TimeoutError("UNAVAILABLE")
        return {"removed": True, "generation": result.generation, "source_ref": latest}

    def _latest_capture(self, ctx: AuthorityContext, root_id: str, relative_path: str) -> tuple[RefV1, str]:
        """The newest captured revision of the file at `relative_path` and the job that captured it."""
        try:
            with _existing_database(self._root() / "capture.sqlite") as db:
                row = db.execute("""
                    SELECT o.source_id, o.source_revision, o.job_id FROM source s
                    JOIN outbox o ON o.source_id=s.source_id AND o.event_type='SOURCE_CAPTURED'
                    WHERE s.namespace=? AND s.scope_ids=? AND s.origin_kind='path'
                      AND s.root_id=? AND s.origin_key=?
                    ORDER BY o.source_revision DESC LIMIT 1
                """, (*_scope(ctx), root_id, relative_path)).fetchone()
        except NotFound:  # nothing was ever captured here
            row = None
        if row is None:
            raise Refused("NOT_PUBLISHED")
        return RefV1(namespace=ctx.namespace, kind="source_version", id=row[0], revision=row[1]), row[2]

    def _root(self) -> Path:
        root = self._config.registered_roots.get((self._identity.namespace, self._config.root_id))
        if root is None:
            raise NotFound
        return root

    def _allowed(self, ctx: AuthorityContext, action: str, ref: RefV1) -> bool:
        return (ref["namespace"] == ctx.namespace
                and self._config.current_epoch(ctx.namespace) == ctx.policy_epoch
                and self._config.policy.authorize(ctx.actor_ref, action, ref, ctx.policy_epoch) is True)

    def _publisher(self, action: str, *, leases=None, pipeline=None, origins: dict | None = None) -> Publisher:
        def visible(ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> tuple[RefV1, ...]:
            allowed = tuple(ref for ref in refs if self._allowed(ctx, action, ref))
            if action not in {"search", "trace", "read", "context"} or not allowed:
                return allowed
            # One capture open for the whole batch; a ref without a captured version is not visible.
            try:
                resolved = self._capture_reader().resolve_sources(ctx, allowed)
            except NotFound:
                return ()
            accepted = []
            for ref in allowed:
                found = resolved.get((ref["namespace"], ref["kind"], ref["id"], ref["revision"]))
                if found is None:
                    continue
                if origins is not None:
                    origins[ref["id"]] = (found.origin.root_id, found.origin.kind, found.origin.key)
                accepted.append(ref)
            return tuple(accepted)

        return Publisher(
            registered_roots=self._config.registered_roots, root_id=self._config.root_id,
            lease_guard=leases, current_epoch=lambda: self._config.current_epoch(self._identity.namespace),
            visible_refs=visible, visibility_guard=nullcontext, now=_now,
            capture_pipelines={self._config.parser_fp: pipeline} if pipeline is not None else None,
        )

    def _capture_reader(self) -> SQLiteCaptureStore:
        # Use the qualified database connector without initializing capture state.
        return SQLiteCaptureStore(lambda: _existing_database(self._root() / "capture.sqlite"))

    def _capture(self, context: dict, payload: dict) -> dict:
        ctx = self._context(context)
        config = self._config
        if ctx.role != "owner" or payload.get("root_id") != config.root_id:
            raise NotFound
        if "relative_path" not in payload:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        deadline = datetime.fromisoformat(context["deadline_at"])
        root = self._root()
        # Namespace startup can write state. Capture requalifies the root before reading the source.
        ingest.qualify_import_root(ctx, config.root_id, root)

        def authorize(ref: RefV1) -> None:
            if not self._allowed(ctx, "capture", ref):
                raise PermissionError

        with open_namespace(ctx.namespace, authorities=[(ctx.namespace, self._authority)],
                            import_roots=config.registered_roots,
                            import_ledger=root / "publication.sqlite") as owner, _after_writes():
            stored = ingest.capture_registered_file(
                ctx, registered_roots=config.registered_roots, root_id=config.root_id,
                relative_path=payload["relative_path"], idempotency_key=context["idempotency"]["key"],
                authorize=authorize,
            )
            if stored.result["status"] == "CONFLICT":
                raise IdempotencyConflict
            data = stored.result["data"]
            source = data["source_ref"]
            lease_path = self._service_root / "lease.sqlite3"
            receipts = self._service_root / "evidence-receipts"
            _managed(receipts, directory=True)
            receipts.mkdir(exist_ok=True)
            _qualify_tree(receipts, root=self._service_root)
            with _directory(receipts), _qualified_path(lease_path):
                leases = LeaseStore(lease_path, _now, monotonic, lambda _: False, lambda: 0.0)
                leases.recover()
                workflow = ingest.EvidenceWorkflow(
                    leases, deadline,
                    max_approval_ttl_seconds=self._config.max_approval_ttl_seconds,
                )
                dispatcher = BatchDispatcher(leases, _EvidenceHost(), receipts,
                                             {"evidence": (HandlerSpec("bytes", "bytes"), 1, ())},
                                             run_batch=config.run_batch)

                def prepare(identity, ref, store):
                    return workflow.prepare_capture(
                        identity, ref, store=store, parser_fp=config.parser_fp, parse=config.parse,
                        render=config.render, dispatcher=dispatcher, receipt_root=receipts,
                    )

                with _capture_deadline(deadline), qualified_capture_store(root / "capture.sqlite") as store:
                    evidence = prepare(ctx, source, store)
                    # The routing table only supplies lookup terms. A route
                    # becomes readable through a matching verified pinned hit.
                    with owner.connect("authority") as db:
                        self._record_routes(db, evidence.batch, evidence.unit_ids)
                    publisher = self._publisher("capture", leases=leases, pipeline=prepare)
                    published = workflow.publish_capture(
                        ctx, CaptureEvent(data["job_id"], source), store=store, publisher=publisher,
                        parser_fp=config.parser_fp, parse=config.parse, unit_ids=evidence.unit_ids, views=evidence.files,
                        receipt=data["capture_receipt_ref"],
                    )
                if published.reason == "removed":
                    raise Refused("REMOVED_SINCE")
                if published.missing or published.orphans or published.corrupt or not published.lexical_schema_valid:
                    raise ValueError("UNAVAILABLE")
                if not (published.swapped or published.reason in _ACCEPTED_UNSWAPPED):
                    if published.reason in {"lease", "cas"} and _now() >= deadline:
                        raise TimeoutError("TIMEOUT")
                    raise ValueError("UNAVAILABLE")
        self._embed_captured(ctx, source, deadline)
        return _result(context["request_id"], data, status="ACCEPTED", warnings=_unsearchable(evidence.batch))

    @staticmethod
    def _record_routes(db: sqlite3.Connection, batch: SpanBatch, unit_ids: Mapping[int, str]) -> None:
        db.execute("""
            CREATE TABLE IF NOT EXISTS evidence_trace_route (
                target_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
                source_revision INTEGER NOT NULL, unit_id TEXT NOT NULL
            )
        """)
        for span in batch.primary:
            if span.anchor is not None:
                unit_id = unit_ids[span.start_byte]
                target = _target(LexicalHit(unit_id, span.anchor))
                db.execute("INSERT OR IGNORE INTO evidence_trace_route VALUES (?, ?, ?, ?)",
                           (target["id"], batch.source["id"], batch.source["revision"], unit_id))

    @property
    def search_modes(self) -> tuple[str, ...]:
        modes = tuple(mode for mode in SERVED["search"]["mode"] if mode != "hybrid")
        if getattr(self._config, "semantic", None) is not None:
            return (*modes, "hybrid")
        return modes

    def _search(self, context: dict, payload: dict) -> dict:
        if tuple(payload["views"]) != SERVED["search"]["views"] or payload["mode"] not in self.search_modes:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        ctx = self._context(context)
        snapshot = context["snapshot"]
        limit = min(payload["top_k"], context["budget"]["max_items"])
        if payload["mode"] == "hybrid":
            found, channels, coverage, warnings, status = self._search_hybrid(ctx, snapshot, payload, limit)
        else:
            found, coverage, warnings, status = self._search_hits(ctx, snapshot, payload, limit, "search")
            channels = ["lexical"] * len(found)
        resolved = self._warn_missing_files(ctx, found, warnings)
        anchors = self._with_origin(ctx, "search", found, resolved=resolved if payload["mode"] != "exact" else None)
        hits = [{"unit_id": hit.unit_id, "target": _target(hit), "partition": "evidence",
                 "channel": "exact" if hit.unit_id == payload["query"] else channel,
                 "rank": rank, "anchors": [anchor]}
                for rank, (hit, channel, anchor) in enumerate(zip(found, channels, anchors, strict=True), 1)]
        return _result(context["request_id"], {
            "hits": hits, "coverage": coverage, "next_cursor": None,
        }, status=status, snapshot=snapshot, warnings=warnings)

    def _warn_missing_files(
        self, ctx: AuthorityContext, hits: Sequence[LexicalHit], warnings: list[dict],
    ) -> dict[tuple, SourceVersion]:
        """Mark missing import files and return the resolved source versions."""
        refs = tuple({hit.anchor["source"]["id"]: hit.anchor["source"] for hit in hits}.values())
        if not refs:
            return {}
        gone = []
        resolved = self._capture_reader().resolve_sources(ctx, refs)
        for ref in refs:
            found = resolved.get((ref["namespace"], ref["kind"], ref["id"], ref["revision"]))
            if found is None or found.origin.kind != "path" or found.origin.root_id != self._config.root_id:
                continue
            try:
                (self._root() / found.origin.key).lstat()
            except FileNotFoundError:
                gone.append((ref["id"], found.origin.key))
            except OSError:  # only a file that is known to be absent counts
                pass
        root_id = self._config.root_id
        if len(warnings) + len(gone) <= 100:
            for source_id, path in gone:
                text = f" is no longer in import root {root_id}; run kb remove to drop it."
                room = 512 - len("File ") - len(text)  # the contract's safe_message limit
                if len(path) > room:
                    path = "..." + path[-(room - 3):]
                warnings.append({"code": "SOURCE_FILE_MISSING", "ref": source_id,
                                 "safe_message": f"File {path}{text}"})
        else:
            warnings[:] = make_room(warnings, 99)
            warnings.append({"code": "SOURCE_FILE_MISSING", "ref": None, "safe_message":
                             f"{len(gone)} files are no longer in import root {root_id}; "
                             "run kb remove to drop them."})
        return resolved

    def _search_hits(self, ctx: AuthorityContext, snapshot: str, payload: dict, limit: int,
                     action: str, *, warning_limit: int = 100) -> tuple[list[LexicalHit], dict, list[dict], str]:
        """Ranked verified hits (at most limit), coverage, warnings and status."""
        hits: list[LexicalHit] = []
        warnings: list[dict] = [{"code": "LEXICAL_ONLY", "ref": None}]
        coverage = {"required": ["evidence"], "completed": ["evidence"], "missing": []}
        status = "OK"
        if snapshot == _EMPTY_SNAPSHOT:
            warnings[0]["safe_message"] = _EMPTY_MESSAGE
        else:
            origins: dict = {}
            publisher = self._publisher(action, origins=origins)
            query = payload["query"]
            exact = payload["mode"] == "exact"
            rank = None if exact else Ranking(limit, lambda ref: origins.get(ref["id"], ()))

            def ordered(candidates) -> list:
                matches = list(candidates)
                if exact:
                    matches = [match for match in matches if match[1].unit_id == query]
                    matches.sort(key=lambda item: (item[1].unit_id != query, item[2], item[0], item[1].unit_id))
                return matches

            with publisher.pin(ctx, snapshot, view="evidence") as token:
                found = publisher.search_pinned(
                    ctx, token, query, rank=rank, select=lambda candidates: ordered(candidates)[:limit])
            self._lookup_check(found, payload["strict"])
            if not found.searched and not found.missing:
                warnings[0]["safe_message"] = _EMPTY_MESSAGE  # sources exist, but none in these scopes
            matches = ordered(found.hits)
            hits = [hit for _, hit, _ in matches[:limit]]
            first_partial = len(matches) - found.partial + 1
            if found.partial and first_partial <= limit:
                warnings.append({"code": "CANDIDATE_UNDERFILL", "ref": None,
                                 "safe_message": _UNDERFILL_MESSAGE.format(first_partial)})
            if len(matches) > limit:
                warnings.append({"code": "RESULT_TRUNCATED", "ref": None})
            coverage, status = self._lookup_report(found, query, warnings, warning_limit)
        return hits, coverage, warnings, status

    @staticmethod
    def _lookup_check(found: PinnedLookup, strict: bool) -> None:
        """Refuse a lookup that cannot answer the request."""
        if found.stale or (found.missing and not found.searched):
            raise ValueError("UNAVAILABLE")
        if found.missing and strict:
            raise ValueError("INCOMPLETE_COVERAGE")

    @staticmethod
    def _lookup_report(found: PinnedLookup, query: str, warnings: list[dict],
                       limit: int = 100) -> tuple[dict, str]:
        """Coverage and status of a lookup; its partition and legacy warnings join `warnings`, up to `limit`."""
        coverage = {"required": ["evidence"], "completed": ["evidence"], "missing": []}
        status = "OK"
        ids = sorted({ref["id"] for ref in found.missing})
        legacy_ids = sorted({ref["id"] for ref in found.legacy}) if legacy_differs(query) else []
        if ids:
            items = ["evidence:source:" + source_id for source_id in ids]
            if len(items) > 127:
                items = ["evidence:sources-unavailable"]
            coverage = {"required": ["evidence", *items], "completed": ["evidence"], "missing": items}
            status = "PARTIAL"
            if len(warnings) + len(ids) + bool(legacy_ids) > limit:  # leave the legacy warning its place
                warnings.append({"code": "PARTITION_UNAVAILABLE", "ref": None})
            else:
                warnings.extend({"code": "PARTITION_UNAVAILABLE", "ref": source_id} for source_id in ids)
        if legacy_ids:
            if len(warnings) + len(legacy_ids) > limit:
                warnings.append({"code": "CHANNEL_UNAVAILABLE", "ref": None,
                                 "safe_message": f"{len(legacy_ids)} sources: " + _LEGACY_MESSAGE})
            else:
                warnings.extend({"code": "CHANNEL_UNAVAILABLE", "ref": source_id,
                                 "safe_message": _LEGACY_MESSAGE} for source_id in legacy_ids)
        return coverage, status

    def _search_hybrid(self, ctx: AuthorityContext, snapshot: str, payload: dict,
                       limit: int) -> tuple[list[LexicalHit], list[str], dict, list[dict], str]:
        """`_search_hits` fused with search by meaning, and the channel that found each hit.

        Without a model or any vectors the hits are those of lexical mode.
        """
        settings = getattr(self._config, "semantic")
        query = payload["query"]
        vector: list[float] | None = None
        fingerprint = ""
        try:  # no pin is held while the model loads and runs
            with closing(self._open_embedder()) as embedder:
                fingerprint = embedder.fingerprint
                vector = embedder.embed_query(query)
        except Exception:  # any model failure leaves the literal search
            pass
        found = PinnedLookup((), (), False)
        dense: list[tuple[str, LexicalHit]] = []  # ("<key>|<unit_id>", hit), best first
        absent: tuple[RefV1, ...] = ()
        meaning = vector is not None  # whether search by meaning ran
        if snapshot != _EMPTY_SNAPSHOT:
            origins: dict = {}
            publisher = self._publisher("search", origins=origins)
            rank = Ranking(limit, lambda ref: origins.get(ref["id"], ()))
            with publisher.pin(ctx, snapshot, view="evidence") as token:
                # Fusion can lift any lexical hit, so with a query vector every one is verified.
                found = publisher.search_pinned(
                    ctx, token, query, rank=rank,
                    select=None if vector is not None else lambda candidates: list(candidates)[:limit])
                near = None
                if vector is not None:
                    try:
                        near = publisher.search_semantic(
                            ctx, token, vector, fingerprint, min(2 * limit, 200), fallback_on_vector_error=True,
                            source_order=rank.source_order,
                        )
                    except VectorReadUnavailable:
                        vector, meaning = None, False
                    except (OSError, sqlite3.Error) as exc:
                        if storage_fault(exc):
                            raise
                        vector, meaning = None, False
            self._lookup_check(found, payload["strict"])
            if near is not None:
                if near.stale:
                    raise ValueError("UNAVAILABLE")
                # Equal scores follow the file and the line, as in word search, not the random source id.
                nearest = sorted(near.hits, key=lambda item: (
                    -item[2], origins.get(item[1].anchor["source"]["id"], ()), item[1].anchor["start_byte"]))
                by_id = {f"{key}|{hit.unit_id}": hit for key, hit, _ in nearest}
                scored = [(f"{key}|{hit.unit_id}", score) for key, hit, score in nearest]
                dense = [(row_id, by_id[row_id]) for row_id, _ in apply_floor(scored, settings.floor)]
                absent = near.absent
                meaning = bool(near.hits) or not near.absent

        warnings: list[dict] = [] if meaning else [{"code": "LEXICAL_ONLY", "ref": None}]
        if not found.searched and not found.missing:  # nothing in these scopes: say it as word search does
            meaning = False
            warnings = [{"code": "LEXICAL_ONLY", "ref": None, "safe_message": _EMPTY_MESSAGE}]
        lexical = [(f"{key}|{hit.unit_id}", hit) for key, hit, _ in found.hits]
        lexical_keys = {row_id for row_id, _ in lexical}
        if meaning:
            def rows(hits: list[tuple[str, LexicalHit]], exact: bool) -> list[RankedRow]:
                return [RankedRow(n, evidence_unit_key=row_id, anchors=(hit.anchor,),
                                  exact_identifier=exact and hit.unit_id == query)
                        for n, (row_id, hit) in enumerate(hits, 1)]

            fused = [str(hit.evidence_unit_key)
                     for hit in fuse_channels(rows(lexical, True), rows(dense, False), lexical_keys)]
            by_id = dict([*dense, *lexical])
            matches = [by_id[row_id] for row_id in fused]
            channels = ["lexical" if row_id in lexical_keys else "dense" for row_id in fused]
        else:
            matches = [hit for _, hit in lexical]
            channels = ["lexical"] * len(matches)
            first_partial = len(matches) - found.partial + 1
            if found.partial and first_partial <= limit:
                warnings.append({"code": "CANDIDATE_UNDERFILL", "ref": None,
                                 "safe_message": _UNDERFILL_MESSAGE.format(first_partial)})
        if len(matches) > limit:
            warnings.append({"code": "RESULT_TRUNCATED", "ref": None})
        ids = sorted({ref["id"] for ref in absent})
        # Room for what follows: the model warning, or at least a summary of the skipped sources.
        coverage, status = self._lookup_report(found, query, warnings, 100 - (vector is None) - bool(ids))
        if meaning:
            coverage["routing"] = routing_label(fingerprint, settings.floor)
        if vector is None:
            warnings.append({"code": "CHANNEL_UNAVAILABLE", "ref": None, "safe_message": _MODEL_MESSAGE})
        if len(warnings) + len(ids) > 100:
            warnings.append({"code": "CHANNEL_UNAVAILABLE", "ref": None,
                             "safe_message": f"{len(ids)} sources: " + _SKIPPED_MESSAGE})
        else:
            warnings.extend({"code": "CHANNEL_UNAVAILABLE", "ref": source_id,
                             "safe_message": _SKIPPED_MESSAGE} for source_id in ids)
        return matches[:limit], channels[:limit], coverage, warnings, status

    def _trace(self, context: dict, payload: dict) -> dict:
        ctx = self._context(context)
        if payload["direction"] not in SERVED["trace"]["direction"]:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        hit = self._locate(ctx, context["snapshot"], payload["ref"], "trace",
                           {"span", "source_version"})
        return self._trace_hit(context, payload, ctx, hit)

    def _locate(self, ctx: AuthorityContext, snapshot: str, root: RefV1, action: str,
                kinds: set[str]) -> LexicalHit:
        """The verified pinned hit for a routed span or source_version ref, else NotFound."""
        if snapshot == _EMPTY_SNAPSHOT or root["kind"] not in kinds:
            raise NotFound
        with _existing_database(self._authority) as db:
            if not db.execute("""
                SELECT 1 FROM sqlite_schema WHERE type='table' AND name='evidence_trace_route'
            """).fetchone():
                raise NotFound
            if root["kind"] == "span":
                routes = db.execute("""
                    SELECT source_id, source_revision, unit_id FROM evidence_trace_route WHERE target_id=?
                """, (root["id"],)).fetchall()
            else:
                routes = db.execute("""
                    SELECT source_id, source_revision, unit_id FROM evidence_trace_route
                    WHERE source_id=? AND source_revision=?
                """, (root["id"], root["revision"])).fetchall()
        publisher = self._publisher(action)
        with publisher.pin(ctx, snapshot, view="evidence") as token:
            for _, _, unit_id in routes:
                for _, hit in publisher.lookup_pinned(ctx, token, unit_id):
                    source = hit.anchor["source"]
                    if hit.unit_id == unit_id and root in (source, _target(hit)):
                        return hit
            # A hit found before `remove` still traces; read, context and search do not see it.
            if action == "trace":
                for source_id, revision, unit_id in routes:
                    source = RefV1(namespace=ctx.namespace, kind="source_version", id=source_id, revision=revision)
                    hit = publisher.lookup_removed(ctx, token, source, unit_id)
                    if hit is not None and root in (source, _target(hit)):
                        return hit
        raise NotFound

    def _passage(self, ctx: AuthorityContext, hit: LexicalHit, action: str) -> bytes:
        """The verified quote bytes of a hit, once the span and its source are both allowed."""
        if not all(self._allowed(ctx, action, ref) for ref in (_target(hit), hit.anchor["source"])):
            raise PermissionError
        store = self._capture_reader()
        return trace_anchor(ctx, hit.anchor, self._config.parser_fp, store, store)

    def _with_origin(
        self, ctx: AuthorityContext, action: str, hits: Sequence[LexicalHit], *,
        resolved: Mapping[tuple, SourceVersion] | None = None,
    ) -> list[Anchor]:
        """A copy of each verified hit's anchor that names the imported file and lines of its bytes.

        A source that was not imported from a path, or a ref the actor may not use, gets no origin.
        """
        reader = self._capture_reader()
        files: dict[tuple[str, int], tuple[str, str, list[int]] | None] = {}
        anchors: list[Anchor] = []
        for hit in hits:
            anchor, source = hit.anchor, hit.anchor["source"]
            # The facade authorizes result refs after the handler, so check before any byte is read.
            if not all(self._allowed(ctx, action, ref) for ref in (_target(hit), source)):
                anchors.append(anchor)
                continue
            key = (source["id"], source["revision"])
            if key not in files:
                version = None
                if resolved is not None:
                    version = resolved.get((source["namespace"], source["kind"], source["id"], source["revision"]))
                if version is None:
                    version = reader.resolve_source(ctx, source)
                files[key] = None
                if version.origin.kind == "path":
                    raw = reader.get(ctx, version.raw_ref, None)
                    # The byte offset where each line starts, then the length of the file.
                    starts = list(accumulate(map(len, raw.splitlines(keepends=True)), initial=0))
                    files[key] = (version.origin.root_id, version.origin.key, starts)
            found = files[key]
            if found is None:
                anchors.append(anchor)
                continue
            root_id, relative_path, starts = found
            anchors.append({**anchor, "origin": {
                "root_id": root_id, "relative_path": relative_path,
                "line_start": bisect_right(starts, anchor["start_byte"]),
                "line_end": bisect_right(starts, anchor["end_byte"] - 1),
            }})
        return anchors

    def _read(self, context: dict, payload: dict) -> dict:
        ctx = self._context(context)
        ref = payload["ref"]
        hit = self._locate(ctx, context["snapshot"], ref, "read", {"span"})
        passage = self._passage(ctx, hit, "read")
        if len(passage) > context["budget"]["max_bytes"]:
            raise ValueError("BUDGET_EXHAUSTED")
        return _result(context["request_id"], {
            "ref": ref, "text": passage.decode("utf-8"), "ir": None,
            "anchors": self._with_origin(ctx, "read", [hit]),
            "epistemic": None, "dispute": None, "valid_from": None, "valid_to": None, "report": None,
        }, snapshot=context["snapshot"], warnings=({"code": "EVIDENCE_ONLY", "ref": None},))

    def _pack(self, context: dict, payload: dict) -> dict:
        if tuple(payload["views"]) != SERVED["context"]["views"]:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        ctx = self._context(context)
        snapshot = context["snapshot"]
        budget = context["budget"]
        search = {"query": payload["query"], "mode": "lexical", "strict": payload["strict"],
                  "views": ["evidence"], "top_k": min(budget["max_items"], 100)}
        found, coverage, warnings, status = self._search_hits(
            ctx, snapshot, search, search["top_k"], "context", warning_limit=98,
        )
        limit = min(payload["max_tokens"], budget["max_tokens"], budget["max_bytes"])
        groups, omitted, used, short = [], [], 0, False
        for hit in found:
            span = _target(hit)
            text = self._passage(ctx, hit, "context")
            size = len(text)
            if size <= _GROUP_TEXT_MAX and used + size <= limit:
                used += size
                groups.append({"canonical_ref": span, "logic_group": None, "mandatory_refs": [],
                               "evidence": [hit.anchor], "text": text.decode("utf-8"), "token_count": size})
            else:
                short = True
                if len(omitted) < 1000:
                    omitted.append(span)
        if short and payload["strict"]:
            raise ValueError("BUDGET_EXHAUSTED")
        if short:
            status = "PARTIAL"
        warnings = [*warnings, {"code": "EVIDENCE_ONLY", "ref": None},
                    {"code": "TOKEN_COUNT_ESTIMATED", "ref": None}]
        return _result(context["request_id"], {
            "groups": groups, "token_count": {"value": used, "kind": "estimated", "tokenizer_fp": None},
            "omitted_refs": omitted, "coverage": coverage, "insufficient_budget": short,
        }, status=status, snapshot=snapshot, warnings=warnings)

    def _capabilities(self, context: dict, payload: dict) -> dict:
        data = self._health(context)["data"]
        return _result(context["request_id"], {key: value for key, value in data.items() if key != "checks"})

    def _trace_hit(self, context: dict, payload: dict, ctx: AuthorityContext, hit: LexicalHit) -> dict:
        root = payload["ref"]
        source, span = hit.anchor["source"], _target(hit)
        nodes, edges = [root], []
        if (root == span and "parsed_from" in payload["edge_types"]
                and min(payload["max_nodes"], context["budget"]["max_items"]) >= 2):
            if not all(self._allowed(ctx, "trace", ref) for ref in (span, source)):
                raise PermissionError
            store = self._capture_reader()
            trace_anchor(ctx, hit.anchor, self._config.parser_fp, store, store)
            nodes.append(source)
            edges.append({"edge_id": span["id"], "space": "lineage", "relation": "parsed_from",
                          "from": span, "to": source})
        data: dict = {"root": root, "nodes": nodes, "edges": edges, "next_cursor": None}
        if root == span:
            origin = self._with_origin(ctx, "trace", [hit])[0].get("origin")
            if origin is not None:
                data["origin"] = origin
        return _result(context["request_id"], data, snapshot=context["snapshot"])

    def _status(self, context: dict, payload: dict) -> dict:
        ctx = self._context(context)
        job_id = payload["job_id"]
        with _existing_database(self._root() / "capture.sqlite") as db:
            rows = db.execute("""
                SELECT o.source_id, o.source_revision FROM outbox o
                JOIN source_version v ON v.source_id=o.source_id AND v.revision=o.source_revision
                WHERE o.job_id=? AND o.event_type='SOURCE_CAPTURED' AND v.namespace=?
                  AND EXISTS (
                    SELECT 1 FROM capture_receipt r
                    WHERE r.source_id=o.source_id AND r.source_revision=o.source_revision
                      AND r.namespace=v.namespace AND r.actor=?
                  )
            """, (job_id, ctx.namespace, ctx.actor_ref)).fetchall()
        if not rows:
            raise NotFound
        # outbox.job_id is unique, so the job has exactly this one row.
        source = RefV1(namespace=ctx.namespace, kind="source_version", id=rows[0][0], revision=rows[0][1])
        reader = self._capture_reader()
        reader.resolve_source(ctx, source)
        if not self._allowed(ctx, "status", source):
            raise PermissionError
        # A status request pins no snapshot, so read the evidence view that is current now.
        publisher = self._publisher("status")
        generation = publisher.current(ctx, view="evidence")
        published = removed = None
        if generation is not None:
            pinned = replace(ctx, snapshot=generation)
            try:
                with publisher.pin(pinned, generation, view="evidence") as token:
                    published = publisher.published_in(pinned, token, source)
                    if published is None:
                        removed = publisher.removed_in(pinned, token, source)
            except NotFound:  # the pointer moved between current() and pin(): not yet
                pass
        # A removed source was published: its job stays done, with nothing left to search.
        done = published is not None or removed is not None
        succeeded = len(rows) if done else 0
        batch = parse_spans(ctx, source, authority=reader, raw_store=reader,
                            parser_fp=self._config.parser_fp, parse=self._config.parse)
        return _result(context["request_id"], {
            "job_id": job_id, "workflow": "WF01", "state": "SUCCEEDED" if done else "PROJECTING",
            "stage_receipts": [],
            "counts": {"total": len(rows), "succeeded": succeeded, "failed": 0,
                       "pending": len(rows) - succeeded, "cancelled": 0},
            "committed_revision": removed if published is None else published,
            "searchable_snapshot": None if published is None else generation,
        }, warnings=(*(() if done else (_PENDING,)), *_unsearchable(batch)))

    def _doctor(self, context: dict, payload: dict) -> dict:
        result = self._health(context)
        state, codes = self._sweep_projections(self._context(context))
        if len(codes) > _DAMAGED_MAX:
            codes = (*codes[:_DAMAGED_MAX], "projection:more")
        result["data"]["checks"].append({"check": "sqlite_integrity", "required": False, "state": state})
        result["data"]["dependency_status"].extend(
            {"name": "evidence-projections", "required": False, "state": "FAILED", "detail_code": code}
            for code in codes)
        settings = getattr(self._config, "semantic", None)
        if settings is not None:
            self._report_model(result["data"], settings.profile_id)
        return result

    def _report_model(self, data: dict, profile_id: str) -> None:
        """Report the pins of the semantic profile as the model's state; the model is not loaded."""
        state, detail = "OK", None
        try:
            from cognia.application import wiring  # needs the model libraries

            wiring.read_arm_pins(self._service_root, profile_id)
        except LabError as error:
            state, detail = (("MISSING", "SEMANTIC_UNPINNED") if error.info.code == "UNPINNED"
                             else ("FAILED", "SEMANTIC_INTEGRITY"))
        except Exception:  # doctor reports missing libraries or unreadable pins, it does not fail on them
            state, detail = "FAILED", "SEMANTIC_INTEGRITY"
        for item in data["dependency_status"]:
            if item["name"] == "model":
                item.update(state=state, detail_code=detail)
        data["checks"].append({"check": "model_profile", "required": False,
                               "state": "PASS" if state == "OK" else "FAIL"})

    def _sweep_projections(self, ctx: AuthorityContext) -> tuple[str, tuple[str, ...]]:
        """The sqlite_integrity state and the damaged projections of the published generation."""
        # The policy allows "doctor" no source ref, so visibility is that of the search serving the files.
        publisher = self._publisher("search")
        try:
            generation = publisher.current(ctx, view="evidence")
            if generation is None:
                return "NOT_RUN", ()
            ctx = replace(ctx, snapshot=generation)
            with publisher.pin(ctx, generation, view="evidence") as token:
                codes = publisher.damaged_pinned(ctx, token)
        except (NotFound, OSError):  # OSError includes the TimeoutError of a lapsed pin
            return "NOT_RUN", ()
        except sqlite3.DatabaseError:
            return "FAIL", ()
        return ("FAIL" if codes else "PASS"), codes

    def _health(self, context: dict) -> dict:
        """Dependency state without reading any source; `capabilities` reports exactly this."""
        dependency, check = "DEGRADED", "NOT_RUN"
        try:
            with _existing_database(self._authority) as db:
                available = any(name == "fts5" for (name,) in db.execute("PRAGMA module_list"))
            dependency, check = ("OK", "PASS") if available else ("FAILED", "FAIL")
        except NotFound:
            # Doctor is read-only even when the configured authority has yet to open.
            pass
        except sqlite3.OperationalError:
            dependency, check = "FAILED", "FAIL"
        return _result(context["request_id"], {
            "service_mode": "evidence_only", "registry": [],
            "dependency_status": [
                {"name": "sqlite-fts5", "required": True, "state": dependency, "detail_code": None},
                {"name": "model", "required": False, "state": "OK" if self._config.model_profiles else "MISSING",
                 "detail_code": None},
            ],
            "checks": [{"check": "fts", "required": True, "state": check}],
        })
