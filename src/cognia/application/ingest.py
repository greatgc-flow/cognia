"""Registered-file ingest and WF01 evidence composition."""

import json
import sqlite3
import stat
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence, Set
from contextlib import ExitStack
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from sys import getsizeof
from threading import RLock
from uuid import uuid4

from cognia.application.refusal import Refused, spell
from cognia.compiler.spans import SpanBatch, parse_spans
from cognia.contracts.lab import ResourceRequest
from cognia.contracts.ports import (
    ApprovalVerifier,
    AuthorityContext,
    CaptureContext,
    CaptureEvent,
    HandlerSpec,
    IdempotencyConflict,
    Lease,
    NotFound,
    RefV1,
    SourceOrigin,
    StoredResult,
    TaskSpec,
)
from cognia.runtime.dispatch import Dispatcher
from cognia.runtime.dispatch_identity import ExecutionIdentity, bind_task, validate_task_identity
from cognia.runtime.leases import LeaseStore
from cognia.runtime.workflow import compile_plan
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.commit import apply_commit
from cognia.storage.faults import storage_fault
from cognia.storage.publish import EvidenceReceipt, OutboxEvent, Publisher, PublishResult, qualified_capture_store
from cognia.storage.registered_roots import RegisteredRoots


_ROOT_MARKER = ".cognia-root"
_CAPTURE_DB = "capture.sqlite"
_STATE_NAMES = frozenset(_CAPTURE_DB + suffix for suffix in ("", "-wal", "-shm", "-journal"))
_MAX_CAPTURE_BYTES = 1_048_576
_MAX_RETAINED_PREPARATION_BYTES = 8 * 1_048_576


def _check_component(path: Path, *, directory: bool = False, managed: bool = False) -> None:
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or managed and info.st_nlink != 1):
        raise NotFound("Source not found.")


def _check_source(root: Path, relative_path: str) -> None:
    # Preflight before the source read. The qualified store fences subsequent opens.
    for name in _STATE_NAMES:
        try:
            _check_component(root / name, managed=True)
        except FileNotFoundError:
            continue

    parts = spell(relative_path).split("/")
    if parts[0].casefold() in _STATE_NAMES:
        raise NotFound("Source not found.")
    path = root
    for part in parts[:-1]:
        path /= part
        _check_component(path, directory=True)
    path /= parts[-1]
    try:
        _check_component(path)
    except FileNotFoundError:
        raise
    except NotFound:
        raise Refused("FILE_NOT_PLAIN") from None
    # Resolve only after checking for redirects, including Windows short names.
    resolved = path.resolve(strict=True)
    if resolved.parent == root and resolved.name.casefold() in _STATE_NAMES:
        raise NotFound("Source not found.")


def qualify_import_root(
    ctx: CaptureContext, root_id: str, configured: Path,
) -> tuple[Path, RegisteredRoots]:
    """Qualify a configured import directory and its marker before opening state."""
    try:
        if ".." in configured.parts:
            raise NotFound("Source not found.")
        configured = configured.absolute()
        for directory in (*reversed(configured.parents), configured):
            _check_component(directory, directory=True)
        root = configured.resolve(strict=True)
        reader = RegisteredRoots({(ctx.namespace, root_id): root})
        try:
            _check_component(root / _ROOT_MARKER, managed=True)
            marker = reader.read(ctx, root_id, _ROOT_MARKER, 4097)
        except FileNotFoundError:
            raise Refused("ROOT_UNMARKED", root_id=root_id) from None
        if not 0 < len(marker) <= 4096:
            raise Refused("ROOT_UNMARKED", root_id=root_id)
    except (OSError, RuntimeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        raise NotFound("Source not found.") from None
    return root, reader


def capture_registered_file(
    ctx: CaptureContext,
    *,
    registered_roots: Mapping[tuple[str, str], Path],
    root_id: str,
    relative_path: str,
    idempotency_key: str,
    authorize: Callable[[RefV1], None] | None = None,
) -> StoredResult:
    """Bind a capture key to the bytes read, authorizing planned refs when required."""
    configured = registered_roots.get((ctx.namespace, root_id))
    if configured is None or not ctx.actor_ref or not ctx.effective_scope_ids:
        raise NotFound("Source not found.")
    if not idempotency_key:
        raise ValueError("INVALID_REQUEST")

    relative_path = spell(relative_path)
    root, reader = qualify_import_root(ctx, root_id, configured)
    try:
        _check_source(root, relative_path)
    except FileNotFoundError:
        raise Refused("FILE_MISSING", root_id=root_id) from None
    except (OSError, RuntimeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        raise NotFound("Source not found.") from None

    raw = reader.read(ctx, root_id, relative_path, _MAX_CAPTURE_BYTES + 1)
    if len(raw) > _MAX_CAPTURE_BYTES:
        try:
            size = (root / relative_path).stat().st_size
        except OSError:
            size = len(raw)
        raise Refused("TOO_LARGE", size=size, limit=_MAX_CAPTURE_BYTES)
    raw_hash = sha256(raw).hexdigest()
    origin = SourceOrigin("path", root_id, relative_path)
    payload = {"root_id": root_id, "relative_path": relative_path, "raw_sha256": raw_hash}
    request = json.dumps([sorted(set(ctx.effective_scope_ids)), payload], sort_keys=True, ensure_ascii=True)
    digest = sha256(request.encode("ascii")).hexdigest()

    scope = (ctx.actor_ref, ctx.namespace, "capture")
    try:
        with qualified_capture_store(root / _CAPTURE_DB) as store, ExitStack() as stack:
            if authorize is None:
                # Existing callers retain the durable staging behavior on write failure.
                stack.enter_context(store.stage_capture(ctx, raw_hash, BytesIO(raw), len(raw)))
            unit = stack.enter_context(store.unit_of_work(ctx))
            stored = unit.lookup_idempotency(scope, idempotency_key)
            if stored is not None:
                if stored.request_digest != digest:
                    raise IdempotencyConflict
                if authorize is not None:
                    authorize(stored.result["data"]["source_ref"].copy())
                    authorize(stored.result["data"]["capture_receipt_ref"].copy())
                return stored

            plan = unit.plan_capture(origin, raw_hash)
            source = plan.source_ref
            receipt = RefV1(namespace=ctx.namespace, kind="receipt", id=uuid4().hex, revision=1)
            if authorize is not None:
                authorize(source.copy())
                authorize(receipt.copy())
            unit.persist_capture(plan, raw=raw if authorize is not None else None)
            job_id = f"capture-{source['id']}-{source['revision']}"
            result = {"status": "OK", "data": {
                "source_ref": source, "capture_receipt_ref": receipt, "job_id": job_id,
            }}
            unit.record_idempotency(scope, idempotency_key, digest, result)
            if plan.new_revision:
                unit.append_outbox(CaptureEvent(job_id, source))
            unit.commit()
    except IdempotencyConflict:
        return StoredResult(digest, {"status": "CONFLICT"})
    return StoredResult(digest, result)


def enqueue_workflow(
    tasks: Sequence[TaskSpec],
    handlers: Mapping[str, HandlerSpec],
    batches: Mapping[str, Mapping[int, bytes]],
    *,
    enqueue: Callable[..., None],
    identities: Mapping[str, ExecutionIdentity] | None = None,
    origin: str,
    seen: Set[str],
    depth: int,
    max_depth: int,
) -> None:
    """Validate the whole plan before enqueueing.

    Key identities by execution task ID. Queued workers must forward the
    identity keyword to Dispatcher.enqueue. Inline owners claim the bound ID.
    """
    order = compile_plan(tasks, handlers, origin=origin, seen=seen, depth=depth, max_depth=max_depth)
    if not order:
        return

    by_id = {task.id: task for task in tasks}
    definitions = {task_id: dict(items) for task_id, items in batches.items()}
    if definitions.keys() != by_id.keys() or any(
        len(task.parents) != len(set(task.parents))
        or len(definitions[task.id]) != task.required_batches
        for task in tasks
    ):
        raise ValueError("INVALID_JOIN")

    bindings = dict(identities or {})
    for task in tasks:
        validate_task_identity(task, bindings.get(task.id))
    for task_id in order:
        task = by_id[task_id]
        identity = bindings.get(task_id)
        if identity is None:
            enqueue(task, definitions[task_id])
        else:
            bound = bind_task(identity, task.handler, task.parents, task.required_batches)
            enqueue(bound, definitions[task_id], identity=identity)


def _retained_size(value: object, seen: set[int]) -> int:
    """Estimate storage for a preparation, counting shared objects once per entry."""
    address = id(value)
    if address in seen:
        return 0
    seen.add(address)
    size = getsizeof(value)
    if is_dataclass(value) and not isinstance(value, type):
        size += getsizeof(getattr(value, "__dict__", None))
        return size + sum(_retained_size(getattr(value, item.name), seen) for item in fields(value))
    if isinstance(value, Mapping):
        return size + sum(_retained_size(key, seen) + _retained_size(item, seen) for key, item in value.items())
    if isinstance(value, (tuple, list, set, frozenset)):
        return size + sum(_retained_size(item, seen) for item in value)
    return size


_PreparationKey = tuple[str, str, str, int, str]


@dataclass
class _CapturePreparation:
    batch: SpanBatch
    raw: bytes
    inputs: dict[int, bytes]
    identity: ExecutionIdentity
    task: TaskSpec
    retained_bytes: int


@dataclass
class _DispatcherCaptures:
    lock: RLock = field(default_factory=RLock)
    preparations: OrderedDict[_PreparationKey, _CapturePreparation] = field(default_factory=OrderedDict)
    retained_bytes: int = 0

    def discard(self, key: _PreparationKey) -> None:
        self.retained_bytes -= self.preparations.pop(key).retained_bytes

    def retain(self, key: _PreparationKey, prepared: _CapturePreparation) -> None:
        if self.preparations.get(key) is prepared:
            return
        if key in self.preparations:
            self.discard(key)
        size = prepared.retained_bytes
        if size > _MAX_RETAINED_PREPARATION_BYTES:
            return
        # Active deliveries keep their own preparation reference through receipt rendering.
        while self.retained_bytes + size > _MAX_RETAINED_PREPARATION_BYTES:
            _, oldest = self.preparations.popitem(last=False)
            self.retained_bytes -= oldest.retained_bytes
        self.preparations[key] = prepared
        self.retained_bytes += size


_capture_state_lock = RLock()


def _dispatcher_captures(dispatcher: Dispatcher) -> _DispatcherCaptures:
    # Keep preparation with the dispatcher so workflows sharing its queue also share its spans.
    with _capture_state_lock:
        captures = getattr(dispatcher, "_ingest_captures", None)
        if captures is None:
            captures = _DispatcherCaptures()
            setattr(dispatcher, "_ingest_captures", captures)
        return captures


@dataclass(frozen=True)
class EvidenceWorkflow:
    """Run owner effects inline, claiming each stage only when its inputs are durable."""

    leases: LeaseStore
    deadline: datetime
    max_approval_ttl_seconds: int | None = field(kw_only=True)

    def _claim(self, identity: ExecutionIdentity) -> Lease:
        task = bind_task(identity, identity.stage, required_batches=0)
        claimed: list[Lease] = []

        def claim(item: TaskSpec, batches: Mapping[int, bytes], *, identity: ExecutionIdentity) -> None:
            validate_task_identity(item, identity)
            claimed.append(self.leases.claim(item.id, self.deadline))

        enqueue_workflow(
            [task], {task.handler: HandlerSpec("bytes", "bytes")}, {task.id: {}},
            identities={task.id: identity}, enqueue=claim, origin=task.id, seen=set(), depth=0, max_depth=0,
        )
        lease, = claimed
        return lease

    def commit(
        self, ctx: AuthorityContext, proposal_id: str, approval_id: str, approval_rev: int, key: str,
        *, connect: Callable[[], sqlite3.Connection], verify: ApprovalVerifier,
        canonicalize: Callable[[object], bytes], now: Callable[[], datetime],
        max_approval_ttl_seconds: int | None = None,
    ) -> StoredResult:
        configured_cap = self.max_approval_ttl_seconds
        if max_approval_ttl_seconds is None:
            max_approval_ttl_seconds = configured_cap
        elif type(max_approval_ttl_seconds) is not int:
            raise ValueError("APPROVAL_MISMATCH")
        elif configured_cap is not None:
            max_approval_ttl_seconds = min(configured_cap, max_approval_ttl_seconds)
        if max_approval_ttl_seconds is not None and (
            type(max_approval_ttl_seconds) is not int or max_approval_ttl_seconds < 1
        ):
            raise ValueError("APPROVAL_MISMATCH")
        request = {"proposal_id": proposal_id, "approval_id": approval_id, "approval_rev": approval_rev}
        digest = sha256(canonicalize(request)).hexdigest()
        lease = self._claim(ExecutionIdentity(ctx.namespace, "commit", proposal_id, input_digest=digest))
        return apply_commit(
            ctx, proposal_id, approval_id, approval_rev, key, digest, lease, guard=self.leases,
            connect=connect, verify=verify, canonicalize=canonicalize, now=now,
            max_approval_ttl_seconds=max_approval_ttl_seconds,
        )

    def prepare_capture(
        self, ctx: AuthorityContext, source: RefV1, *, store: SQLiteCaptureStore,
        parser_fp: str, parse: Callable[[bytes], Sequence[tuple[int, int]]],
        render: Callable[[SpanBatch, Sequence[bytes]], tuple[Mapping[int, str], Mapping[str, bytes]]],
        dispatcher: Dispatcher, receipt_root: Path,
    ) -> EvidenceReceipt:
        """Prepare evidence with the dispatcher's registration and configured receipt root.

        The receipt_root keyword is retained for existing callers.
        """
        registration = dispatcher.registration("evidence")
        captures = _dispatcher_captures(dispatcher)
        key = (source["namespace"], source["kind"], source["id"], source["revision"], parser_fp)
        with captures.lock:
            prepared = captures.preparations.get(key)
            if prepared is not None:
                version = store.resolve_source(ctx, source)
                if store.get(ctx, version.raw_ref, None) != prepared.raw:
                    prepared = None
            if prepared is None:
                batch, raw = _parse_capture(ctx, source, store, parser_fp, parse)
                inputs = {i: raw[s.start_byte:s.end_byte] for i, s in enumerate(batch.primary)}
                hashes = [span.quote_hash for span in batch.primary]
                digest = sha256(repr((parser_fp, registration, hashes)).encode()).hexdigest()
                identity = ExecutionIdentity(ctx.namespace, "evidence", source["id"], source["revision"], digest)
                task = bind_task(identity, "evidence", required_batches=len(inputs))
                size = _retained_size((key, batch, raw, inputs, identity, task), set())
                prepared = _CapturePreparation(batch, raw, inputs, identity, task, size)

            task, inputs, identity = prepared.task, prepared.inputs, prepared.identity
            # Enqueue joins a matching queued or active job using the receipt fingerprint.
            dispatcher.enqueue(task, registration[1], inputs, ResourceRequest(), self.deadline, identity=identity)
            captures.retain(key, prepared)

        if not dispatcher.has_complete_receipt(task, registration[1], inputs, identity=identity):
            dispatcher.dispatch_next()

        with captures.lock:
            # A shared queue poll may have completed a different capture.
            for pending_key, pending in tuple(captures.preparations.items()):
                if dispatcher.has_complete_receipt(
                    pending.task, registration[1], pending.inputs, identity=pending.identity,
                ):
                    captures.discard(pending_key)
            pieces = dispatcher.read_completed(task, registration[1], inputs, identity=identity)
            unit_ids, views = render(prepared.batch, pieces)
            return _receipt(prepared.batch, prepared.raw, unit_ids, views)

    def publish_capture(
        self, ctx: AuthorityContext, event: CaptureEvent, *, store: SQLiteCaptureStore, publisher: Publisher,
        parser_fp: str, parse: Callable[[bytes], Sequence[tuple[int, int]]],
        unit_ids: Mapping[int, str], views: Mapping[str, bytes], receipt: RefV1 | None = None,
    ) -> PublishResult:
        def claim(target: str, revision: int, digest: str) -> Lease:
            return self._claim(ExecutionIdentity(
                ctx.namespace, "publish", target, revision=revision, input_digest=digest,
            ))

        # Keep parse for call compatibility. Only the registered pipeline may parse a capture.
        return publisher.publish_capture(ctx, event, store=store, parser_fp=parser_fp,
                                         unit_ids=unit_ids, views=views, claim=claim, receipt=receipt)

    def unpublish_source(self, ctx: AuthorityContext, source: RefV1, *, publisher: Publisher) -> PublishResult:
        """Publish a generation without `source`, under the same lease kind as a capture."""
        def claim(target: str, revision: int, digest: str) -> Lease:
            return self._claim(ExecutionIdentity(
                ctx.namespace, "publish", target, revision=revision, input_digest=digest,
            ))

        return publisher.unpublish_source(ctx, source, claim=claim)

    def publish_staged(
        self, ctx: AuthorityContext, event: OutboxEvent, evidence: EvidenceReceipt,
        *, publisher: Publisher, expected: str | None,
    ) -> PublishResult:
        """Consume a trusted outbox event and retry the original CAS once after targeted repair."""
        if event.namespace != ctx.namespace:
            raise ValueError("INVALID_IDENTITY")

        def claim(stage: str) -> Lease:
            return self._claim(ExecutionIdentity(
                event.namespace, stage, event.target, revision=event.canonical_rev, input_digest=event.digest,
            ))

        lease = claim("publish")
        result = publisher.publish(ctx, event, evidence, expected=expected, lease=lease)
        if not result.missing or result.orphans or not result.lexical_schema_valid:
            return result
        # Inventory failures return before the publisher reaches its CAS guard.
        try:
            with self.leases.guard(lease):
                pass
        except ValueError as exc:
            if str(exc) in {"STALE_FENCE", "COMMITTED", "DEADLINE"}:
                return result
            raise
        publisher.repair(ctx, event, evidence, only=result.missing, lease=claim("repair"))
        return publisher.publish(ctx, event, evidence, expected=expected, lease=lease)


def publish_after_join(
    tasks: Sequence[TaskSpec],
    *,
    completed: Callable[[TaskSpec], bool],
    publish: Callable[[], PublishResult],
) -> PublishResult | None:
    """Poll the validated workflow's durable completions before invoking WF01."""
    if not tasks or not all(completed(task) for task in tasks):
        return None
    return publish()


def publish_captured_evidence(
    ctx: AuthorityContext,
    event: OutboxEvent,
    source: RefV1,
    *,
    store: SQLiteCaptureStore,
    publisher: Publisher,
    lease: Lease,
    parser_fp: str,
    parse: Callable[[bytes], Sequence[tuple[int, int]]],
    unit_ids: Mapping[int, str],
    views: Mapping[str, bytes],
) -> PublishResult:
    """Prepare from durable raw bytes and CAS under E1's lease and visibility guards."""
    expected = publisher.current(ctx)
    evidence = _prepare_evidence(ctx, source, store, parser_fp, parse, unit_ids, views)
    publisher.stage(ctx, event, evidence)
    return publisher.publish(ctx, event, evidence, expected=expected, lease=lease)


def _prepare_evidence(
    ctx: AuthorityContext, source: RefV1, store: SQLiteCaptureStore, parser_fp: str,
    parse: Callable[[bytes], Sequence[tuple[int, int]]], unit_ids: Mapping[int, str], views: Mapping[str, bytes],
) -> EvidenceReceipt:
    batch, raw = _parse_capture(ctx, source, store, parser_fp, parse)
    return _receipt(batch, raw, unit_ids, views)


def _parse_capture(
    ctx: AuthorityContext, source: RefV1, store: SQLiteCaptureStore, parser_fp: str,
    parse: Callable[[bytes], Sequence[tuple[int, int]]],
) -> tuple[SpanBatch, bytes]:
    batch = parse_spans(ctx, source, authority=store, raw_store=store, parser_fp=parser_fp, parse=parse)
    version = store.resolve_source(ctx, batch.source)
    return batch, store.get(ctx, version.raw_ref, None)


def _receipt(
    batch: SpanBatch, raw: bytes, unit_ids: Mapping[int, str], views: Mapping[str, bytes],
) -> EvidenceReceipt:
    files = dict(views)
    hashes = {name: sha256(body).hexdigest() for name, body in files.items()}
    return EvidenceReceipt(batch, raw, dict(unit_ids), files, hashes)
