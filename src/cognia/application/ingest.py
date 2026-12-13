"""Registered-file ingest and WF01 evidence composition."""

import json
import stat
from collections.abc import Callable, Mapping, Sequence, Set
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from cognia.compiler.spans import parse_spans
from cognia.contracts.ports import (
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
from cognia.runtime.workflow import compile_plan
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.publish import EvidenceReceipt, OutboxEvent, Publisher, PublishResult
from cognia.storage.registered_roots import RegisteredRoots


_ROOT_MARKER = ".cognia-root"
_CAPTURE_DB = "capture.sqlite"
_MAX_CAPTURE_BYTES = 1_048_576


def _capture_database(root: Path) -> Path:
    database = root / _CAPTURE_DB
    # SQLite opens its database and sidecars by name in the registered state directory.
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = database.with_name(database.name + suffix).lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise NotFound("Capture store unavailable.")
    return database


def capture_registered_file(
    ctx: CaptureContext,
    *,
    registered_roots: Mapping[tuple[str, str], Path],
    root_id: str,
    relative_path: str,
    idempotency_key: str,
) -> StoredResult:
    """Bind a registered path capture key to the bytes read for this attempt."""
    root_key = (ctx.namespace, root_id)
    configured = registered_roots.get(root_key)
    if configured is None or not ctx.actor_ref or not ctx.effective_scope_ids:
        raise NotFound("Source not found.")
    if not idempotency_key:
        raise ValueError("INVALID_REQUEST")

    try:
        root = configured.resolve(strict=True)
        reader = RegisteredRoots({root_key: root})
    except (OSError, RuntimeError, ValueError):
        raise NotFound("Source not found.") from None
    marker = reader.read(ctx, root_id, _ROOT_MARKER, 4097)
    if not 0 < len(marker) <= 4096:
        raise NotFound("Source not found.")

    raw = reader.read(ctx, root_id, relative_path, _MAX_CAPTURE_BYTES + 1)
    if len(raw) > _MAX_CAPTURE_BYTES:
        raise ValueError("BUDGET_EXHAUSTED")
    raw_hash = sha256(raw).hexdigest()
    origin = SourceOrigin("path", root_id, relative_path)
    payload = {"root_id": root_id, "relative_path": relative_path, "raw_sha256": raw_hash}
    request = json.dumps([sorted(set(ctx.effective_scope_ids)), payload], sort_keys=True, ensure_ascii=True)
    digest = sha256(request.encode("ascii")).hexdigest()

    store = SQLiteCaptureStore(_capture_database(root))
    scope = (ctx.actor_ref, ctx.namespace, "capture")
    try:
        with (
            store.stage_capture(ctx, raw_hash, BytesIO(raw), len(raw)) as raw_ref,
            store.unit_of_work(ctx) as unit,
        ):
            stored = unit.lookup_idempotency(scope, idempotency_key)
            if stored is not None:
                if stored.request_digest != digest:
                    raise IdempotencyConflict
                return stored

            source, created = unit.record_capture(origin, raw_ref)
            receipt = RefV1(namespace=ctx.namespace, kind="receipt", id=uuid4().hex, revision=1)
            job_id = f"capture-{source['id']}-{source['revision']}"
            result = {"status": "OK", "data": {
                "source_ref": source, "capture_receipt_ref": receipt, "job_id": job_id,
            }}
            unit.record_idempotency(scope, idempotency_key, digest, result)
            if created:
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
    enqueue: Callable[[TaskSpec, Mapping[int, bytes]], None],
    origin: str,
    seen: Set[str],
    depth: int,
    max_depth: int,
) -> None:
    """Validate the plan and all batch definitions before the first enqueue."""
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

    for task_id in order:
        enqueue(by_id[task_id], definitions[task_id])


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
    batch = parse_spans(ctx, source, authority=store, raw_store=store, parser_fp=parser_fp, parse=parse)
    version = store.resolve_source(ctx, batch.source)
    raw = store.get(ctx, version.raw_ref, None)
    files = dict(views)
    hashes = {name: sha256(body).hexdigest() for name, body in files.items()}
    evidence = EvidenceReceipt(batch, raw, dict(unit_ids), files, hashes)
    publisher.stage(ctx, event, evidence)
    return publisher.publish(ctx, event, evidence, expected=expected, lease=lease)
