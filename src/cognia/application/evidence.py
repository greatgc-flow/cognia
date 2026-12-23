"""Application composition for the local evidence workflow."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import accumulate
from pathlib import Path
from time import monotonic
from typing import Protocol

from cognia.application import evidence_config, ingest
from cognia.application.dispatch import Dispatcher
from cognia.application.facade import Facade
from cognia.application.guard import Policy
from cognia.application.refusal import Refused
from cognia.application.served import SERVED
from cognia.compiler.spans import SpanBatch, parse_spans
from cognia.contracts import cks
from cognia.contracts.lab import HostCapabilities
from cognia.contracts.ports import AuthorityContext, CaptureEvent, HandlerSpec, IdempotencyConflict, NotFound, RefV1
from cognia.domain.anchors import Anchor, trace_anchor
from cognia.retrieval.lexical import LexicalHit, legacy_differs
from cognia.runtime.dispatch import Dispatcher as BatchDispatcher
from cognia.runtime.leases import LeaseStore
from cognia.storage.capture import SQLiteCaptureStore, _scope
from cognia.storage.namespace import NamespaceBusy as NamespaceBusy  # for the CLI, which may not import storage
from cognia.storage.namespace import open_namespace
from cognia.storage.publish import (
    Publisher,
    Ranking,
    _connect,
    _directory,
    _managed,
    _qualified_path,
    _qualify_tree,
    qualified_capture_store,
)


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


def open_evidence(data_root: Path) -> LocalEvidence | None:
    config = load_local_config(data_root)
    if config is None or config.service_root != data_root.resolve():
        return None
    return LocalEvidence(config)


def _now() -> datetime:
    return datetime.now(UTC)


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
                            import_roots=config.registered_roots):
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
                            import_roots=config.registered_roots) as owner:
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

                with qualified_capture_store(root / "capture.sqlite") as store:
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
                if (published.missing or published.orphans or published.corrupt or not published.lexical_schema_valid
                        or not (published.swapped or published.reason in _ACCEPTED_UNSWAPPED)):
                    raise ValueError("UNAVAILABLE")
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

    def _search(self, context: dict, payload: dict) -> dict:
        served = SERVED["search"]
        if tuple(payload["views"]) != served["views"] or payload["mode"] not in served["mode"]:
            raise ValueError("UNSUPPORTED_CAPABILITY")
        ctx = self._context(context)
        snapshot = context["snapshot"]
        found, coverage, warnings, status = self._search_hits(
            ctx, snapshot, payload, min(payload["top_k"], context["budget"]["max_items"]), "search")
        self._warn_missing_files(ctx, found, warnings)
        anchors = self._with_origin(ctx, "search", found)
        hits = [{"unit_id": hit.unit_id, "target": _target(hit), "partition": "evidence",
                 "channel": "exact" if hit.unit_id == payload["query"] else "lexical",
                 "rank": rank, "anchors": [anchor]}
                for rank, (hit, anchor) in enumerate(zip(found, anchors, strict=True), 1)]
        return _result(context["request_id"], {
            "hits": hits, "coverage": coverage, "next_cursor": None,
        }, status=status, snapshot=snapshot, warnings=warnings)

    def _warn_missing_files(self, ctx: AuthorityContext, hits: Sequence[LexicalHit], warnings: list[dict]) -> None:
        """Mark each source of these hits whose file is gone from the import root."""
        refs = tuple({hit.anchor["source"]["id"]: hit.anchor["source"] for hit in hits}.values())
        if not refs:
            return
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
            del warnings[99:]  # a full list gives up its last entry, so the fact is not lost
            warnings.append({"code": "SOURCE_FILE_MISSING", "ref": None, "safe_message":
                             f"{len(gone)} files are no longer in import root {root_id}; "
                             "run kb remove to drop them."})

    def _search_hits(self, ctx: AuthorityContext, snapshot: str, payload: dict, limit: int,
                     action: str) -> tuple[list[LexicalHit], dict, list[dict], str]:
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
            if found.stale or (found.missing and not found.searched):
                raise ValueError("UNAVAILABLE")
            if not found.searched and not found.missing:
                warnings[0]["safe_message"] = _EMPTY_MESSAGE  # sources exist, but none in these scopes
            if found.missing and payload["strict"]:
                raise ValueError("INCOMPLETE_COVERAGE")
            matches = ordered(found.hits)
            hits = [hit for _, hit, _ in matches[:limit]]
            first_partial = len(matches) - found.partial + 1
            if found.partial and first_partial <= limit:
                warnings.append({"code": "CANDIDATE_UNDERFILL", "ref": None,
                                 "safe_message": _UNDERFILL_MESSAGE.format(first_partial)})
            if len(matches) > limit:
                warnings.append({"code": "RESULT_TRUNCATED", "ref": None})
            ids = sorted({ref["id"] for ref in found.missing})
            if ids:
                items = ["evidence:source:" + source_id for source_id in ids]
                if len(items) > 127:
                    items = ["evidence:sources-unavailable"]
                coverage = {"required": ["evidence", *items], "completed": ["evidence"], "missing": items}
                status = "PARTIAL"
                if len(warnings) + len(ids) > 100:
                    warnings.append({"code": "PARTITION_UNAVAILABLE", "ref": None})
                else:
                    warnings.extend({"code": "PARTITION_UNAVAILABLE", "ref": source_id} for source_id in ids)
            legacy_ids = sorted({ref["id"] for ref in found.legacy})
            if legacy_ids and legacy_differs(query):
                if len(warnings) + len(legacy_ids) > 100:
                    warnings.append({"code": "CHANNEL_UNAVAILABLE", "ref": None,
                                     "safe_message": f"{len(legacy_ids)} sources: " + _LEGACY_MESSAGE})
                else:
                    warnings.extend({"code": "CHANNEL_UNAVAILABLE", "ref": source_id,
                                     "safe_message": _LEGACY_MESSAGE} for source_id in legacy_ids)
        return hits, coverage, warnings, status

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

    def _with_origin(self, ctx: AuthorityContext, action: str, hits: Sequence[LexicalHit]) -> list[Anchor]:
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
        found, coverage, warnings, status = self._search_hits(ctx, snapshot, search, search["top_k"], "context")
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
        return result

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
