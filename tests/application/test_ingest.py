import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Lock

import pytest

from cognia.application import ingest
from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.lab import HostCapabilities, ResourceRequest
from cognia.contracts.ports import AuthorityContext, HandlerSpec, NotFound, RefV1, StoredResult, TaskSpec
from cognia.domain.anchors import make_anchor, resolve_anchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.runtime.dispatch import Dispatcher
from cognia.runtime.leases import LeaseStore
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.publish import OutboxEvent, Publisher
from cognia.storage.registered_roots import RegisteredRoots


CTX = AuthorityContext("owner", "synthetic-ingest", ("lab",), None, "owner", 7)
ROOT_ID = "lab-files"
NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
DEADLINE = NOW + timedelta(minutes=5)
PARSER = sha256(b"fixture byte ranges").hexdigest()
RAW = b"\xea\xb0\x80A\r\n"
RANGES = ((0, 3), (3, 4), (4, 6))
UNIT_IDS = {0: "hangul", 3: "ascii", 4: "line-ending"}
INTERPRETER = "D:/Engram2/workspace/cognia/.venv/Scripts/python.exe"
WORKTREE_SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    registered = tmp_path / "registered"
    registered.mkdir()
    marker = b"synthetic ingest root\n"
    (registered / ".cognia-root").write_bytes(marker)
    if RegisteredRoots(roots(registered)).read(CTX, ROOT_ID, ".cognia-root", len(marker) + 1) != marker:
        raise RuntimeError("Synthetic ingest root marker could not be verified")
    return registered


def roots(root: Path) -> dict[tuple[str, str], Path]:
    return {(CTX.namespace, ROOT_ID): root}


def capture(root: Path, path: str, key: str) -> StoredResult:
    return ingest.capture_registered_file(
        CTX, registered_roots=roots(root), root_id=ROOT_ID, relative_path=path, idempotency_key=key,
    )


def capture_rows(root: Path, query: str) -> list[tuple]:
    uri = (root / "capture.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return db.execute(query).fetchall()


def capture_identical_paths(root: Path) -> tuple[StoredResult, StoredResult]:
    (root / "a.txt").write_bytes("승인 필요".encode())
    (root / "b.txt").write_bytes("승인 필요".encode())
    return capture(root, "a.txt", "import-a"), capture(root, "b.txt", "import-b")


def test_mfx01_paths(root: Path) -> None:  # AT01
    capture_identical_paths(root)
    assert capture_rows(root, "SELECT COUNT(*) FROM raw_object") == [(1,)]


def test_mfx01_origins(root: Path) -> None:  # AT01
    receipts = capture_identical_paths(root)
    store = SQLiteCaptureStore(root / "capture.sqlite")
    versions = [store.resolve_source(CTX, receipt.result["data"]["source_ref"]) for receipt in receipts]
    origins = [(version.origin.root_id, version.origin.key, version.source_ref["revision"]) for version in versions]
    assert (len({version.source_ref["id"] for version in versions}), origins) == (
        2, [(ROOT_ID, "a.txt", 1), (ROOT_ID, "b.txt", 1)],
    )


def test_ingest_rejects_unregistered_root_before_opening_capture_store(
    root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store_opens = []

    def unexpected_open(_store: SQLiteCaptureStore, path: Path) -> None:
        store_opens.append(path)
        raise RuntimeError("Capture store opened before root authorization")

    monkeypatch.setattr(SQLiteCaptureStore, "__init__", unexpected_open)
    rejected = False
    try:
        ingest.capture_registered_file(
            CTX, registered_roots=roots(root), root_id="unregistered", relative_path="source.txt",
            idempotency_key="unregistered",
        )
    except NotFound:
        rejected = True

    assert (rejected, store_opens) == (True, [])


_CAPTURE_CHILD = """
import json
import sys
from pathlib import Path
import cognia

if not Path(cognia.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve()):
    raise RuntimeError('Incorrect Cognia import root')
from cognia.application import ingest
from cognia.contracts.ports import AuthorityContext

print('READY', file=sys.stderr, flush=True)
request = json.load(sys.stdin)
context = request['context']
context['effective_scope_ids'] = tuple(context['effective_scope_ids'])
ctx = AuthorityContext(**context)
receipt = ingest.capture_registered_file(
    ctx, registered_roots={(ctx.namespace, request['root_id']): Path(request['root'])},
    root_id=request['root_id'], relative_path=request['path'], idempotency_key=request['key'],
)
if receipt.result['status'] != 'OK':
    raise RuntimeError('Capture failed before the replay checkpoint')
"""


def test_mfx14_capture(root: Path) -> None:  # X03, X21, supporting capture replay
    capture_file = ingest.capture_registered_file
    (root / "source.txt").write_bytes(RAW)
    request = json.dumps({
        "context": vars(CTX), "root": str(root), "root_id": ROOT_ID,
        "path": "source.txt", "key": "replay",
    }).encode()
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    env["PYTHONPATH"] = str(WORKTREE_SRC)
    with subprocess.Popen(
        [INTERPRETER, "-B", "-c", _CAPTURE_CHILD, str(WORKTREE_SRC)],
        env=env, stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, shell=False,
    ) as child:
        ready = child.stderr.readline()
        if ready.strip() != b"READY":
            raise RuntimeError(f"Capture child did not acknowledge startup: {ready!r}")
        try:
            _, stderr = child.communicate(request, timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        if child.returncode != 0:
            raise RuntimeError(f"Capture child exited with {child.returncode}: {stderr!r}")

    (digest, original_json), = capture_rows(root, "SELECT request_digest, result_json FROM capture_receipt")
    replayed = capture_file(
        CTX, registered_roots=roots(root), root_id=ROOT_ID, relative_path="source.txt", idempotency_key="replay",
    )
    counts = capture_rows(root, "SELECT (SELECT COUNT(*) FROM capture_receipt), (SELECT COUNT(*) FROM outbox)")
    assert (replayed, counts) == (StoredResult(digest, json.loads(original_json)), [(1, 1)])


def test_mfx15_capture(root: Path) -> None:  # X21
    path = root / "source.txt"
    path.write_bytes(RAW)
    original = capture(root, path.name, "same-key")
    path.write_bytes(RAW + b"updated")

    conflict = capture(root, path.name, "same-key")
    stored = capture_rows(root, "SELECT request_digest, result_json FROM capture_receipt")

    assert (conflict.result["status"], [(digest, json.loads(result)) for digest, result in stored]) == (
        "CONFLICT", [(original.request_digest, original.result)],
    )


@dataclass
class Clock:
    elapsed: float = 0

    def utc(self) -> datetime:
        return NOW + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed


@dataclass
class Visibility:
    lock: Lock = field(default_factory=Lock)
    epoch: int = CTX.policy_epoch
    current_checkpoint: int = 4
    applied_checkpoint: int = 4

    @contextmanager
    def guard(self) -> Iterator[None]:
        with self.lock:
            yield

    def visible(self, ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> tuple[RefV1, ...]:
        if ctx.policy_epoch != self.epoch or self.applied_checkpoint != self.current_checkpoint:
            return ()
        return refs


@dataclass
class Projection:
    root: Path
    clock: Clock
    leases: LeaseStore
    publisher: Publisher


@pytest.fixture
def projection(root: Path) -> Projection:
    clock = Clock()
    visibility = Visibility()
    leases = LeaseStore(root / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.0)
    publisher = Publisher(
        registered_roots=roots(root), root_id=ROOT_ID, lease_guard=leases, current_epoch=lambda: visibility.epoch,
        visible_refs=visibility.visible, visibility_guard=visibility.guard, now=clock.utc,
    )
    return Projection(root, clock, leases, publisher)


def expected_projection(source: RefV1) -> tuple[SpanBatch, dict[str, bytes], OutboxEvent]:
    # These vectors come from the fixed input, without consulting parser output or the stage database.
    spans = tuple(
        PrimarySpan(start, end, sha256(RAW[start:end]).hexdigest(), "text", make_anchor(source, RAW, start, end, PARSER))
        for start, end in RANGES
    )
    views = {"wiki.md": b"# Synthetic evidence\n", "dense.bin": b"synthetic projection\n"}
    inventory = {
        "raw_hash": sha256(RAW).hexdigest(), "parser_fp": PARSER, "units": sorted(UNIT_IDS.items()),
        "spans": [[span.start_byte, span.end_byte, span.quote_hash, span.disposition, span.anchor] for span in spans],
    }
    lexical_hash = sha256(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    target = f"evidence-{source['id']}"
    digest = sha256(target.encode()).hexdigest()
    hashes = {name: sha256(body).hexdigest() for name, body in views.items()}
    receipt = StoredResult(sha256(f"apply {target}".encode()).hexdigest(), {
        "status": "OK", "data": {
            "canonical_rev": 1,
            "receipt_ref": {"namespace": CTX.namespace, "kind": "receipt", "id": "synthetic-t3", "revision": 1},
            "publication": {"target": target, "proposal_digest": digest, "source": source.copy(),
                            "hashes": {**hashes, "lexical": lexical_hash}},
        },
    })
    return SpanBatch(source, PARSER, spans, {}), views, OutboxEvent(CTX.namespace, 1, "CANONICAL_COMMITTED", target, digest, receipt)


def prepare(projection: Projection):
    (projection.root / "source.txt").write_bytes(RAW)
    source = capture(projection.root, "source.txt", "project").result["data"]["source_ref"]
    batch, views, event = expected_projection(source)
    store = SQLiteCaptureStore(projection.root / "capture.sqlite")
    return batch, views, event, store


def test_mfx02_trace(projection: Projection) -> None:  # AT02, AT26
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    lease = projection.leases.claim(event.target, DEADLINE)
    publish_evidence(CTX, event, batch.source, store=store, publisher=projection.publisher, lease=lease,
                     parser_fp=PARSER, parse=lambda _: RANGES, unit_ids=UNIT_IDS, views=views)

    generation = projection.publisher.current(CTX)
    captured = store.get(CTX, store.resolve_source(CTX, batch.source).raw_ref, None)
    path = projection.root / "projections" / str(generation) / "lexical.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        index = LexicalIndex(db)
        traced = {unit: [resolve_anchor(hit.anchor, captured, PARSER) for hit in index.lookup(generation, unit)]
                  for unit in UNIT_IDS.values()}

    assert traced == {"hangul": [b"\xea\xb0\x80"], "ascii": [b"A"], "line-ending": [b"\r\n"]}


def test_mfx13_capture(projection: Projection) -> None:  # AT11, X02
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    stale = projection.leases.claim(event.target, DEADLINE)
    projection.clock.elapsed = (stale.expires_utc - NOW).total_seconds() + 1
    projection.leases.recover()
    fresh = projection.leases.claim(event.target, DEADLINE)
    arguments = dict(store=store, publisher=projection.publisher, parser_fp=PARSER, parse=lambda _: RANGES,
                     unit_ids=UNIT_IDS, views=views)

    late = publish_evidence(CTX, event, batch.source, lease=stale, **arguments)
    pointer = projection.publisher.current(CTX)
    current = publish_evidence(CTX, event, batch.source, lease=fresh, **arguments)

    assert (late.swapped, pointer, current.swapped, projection.publisher.current(CTX)) == (
        False, None, True, current.generation,
    )


def test_mfx23_ingest(projection: Projection, monkeypatch: pytest.MonkeyPatch) -> None:  # X18
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    publisher = projection.publisher
    lease = projection.leases.claim(event.target, DEADLINE)
    stage = publisher.stage

    def drop_indexed_unit(*args, **kwargs):
        staged = stage(*args, **kwargs)
        with closing(sqlite3.connect(staged.lexical_path)) as db, db:
            db.execute("""
                DELETE FROM lexical_fts WHERE rowid IN (
                    SELECT row_id FROM lexical_units WHERE generation = ? AND unit_id = 'ascii'
                )
            """, (staged.generation,))
        return staged

    arguments = dict(store=store, publisher=publisher, lease=lease, parser_fp=PARSER, parse=lambda _: RANGES,
                     unit_ids=UNIT_IDS, views=views)
    with monkeypatch.context() as patch:
        patch.setattr(publisher, "stage", drop_indexed_unit)
        broken = publish_evidence(CTX, event, batch.source, **arguments)
    pointer = publisher.current(CTX)
    repaired = publish_evidence(CTX, event, batch.source, **arguments)
    generation = publisher.current(CTX)
    path = projection.root / "projections" / str(generation) / "lexical.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        gaps = LexicalIndex(db).verify(generation, batch, UNIT_IDS)

    assert (broken.missing, broken.swapped, pointer, repaired.swapped, generation, len(gaps)) == (
        {"ascii"}, False, None, True, repaired.generation, 0,
    )


HANDLERS = {"evidence": HandlerSpec("bytes", "bytes")}


@dataclass(frozen=True)
class LabProbe:
    def probe(self) -> HostCapabilities:
        return HostCapabilities(os="synthetic", python="fixture", cpu_logical=2, ram_total_bytes=2**30,
                                ram_free_bytes=2**30, disk_free_bytes=2**30)


@pytest.mark.parametrize("tasks,batches,reason", [
    ((TaskSpec("a", "evidence", ("b",), 1), TaskSpec("b", "evidence", ("a",), 1)),
     {"a": {0: b"a"}, "b": {0: b"b"}}, "CYCLE"),
    ((TaskSpec("a", "evidence", (), 0), TaskSpec("b", "evidence", ("a", "a"), 2)),
     {"a": {}, "b": {0: b"b0", 1: b"b1"}}, "INVALID_JOIN"),
    ((TaskSpec("a", "evidence", (), 0), TaskSpec("b", "evidence", ("a",), 1)),
     {"a": {}, "b": {0: b"b0", 1: b"surplus"}}, "INVALID_JOIN"),
], ids=["cycle", "duplicate-parent", "surplus-batch"])
def test_mfx31_ingest(tasks, batches, reason) -> None:  # AT39, X28
    enqueued = []

    def enqueue(task, definitions):
        enqueued.append((task, definitions))

    rejected = None
    try:
        ingest.enqueue_workflow(tasks, HANDLERS, batches, enqueue=enqueue, origin="source", seen=set(),
                                depth=0, max_depth=1)
    except ValueError as error:
        rejected = str(error)

    assert (rejected, len(enqueued)) == (reason, 0)


def test_mfx32_ingest(projection: Projection) -> None:  # X31
    enqueue_workflow = ingest.enqueue_workflow
    batch, _, _, store = prepare(projection)
    raw_ref = store.resolve_source(CTX, batch.source).raw_ref
    receipt_root = projection.root / "dispatch-receipts"
    attempts = []

    def run_batch(_handler: str, payload: bytes) -> bytes:
        index = int(payload)
        attempts.append(index)
        if index == 1 and attempts.count(index) == 1:
            raise OSError("synthetic batch failure")
        return store.get(CTX, raw_ref, RANGES[index])

    dispatcher = Dispatcher(projection.leases, LabProbe(), receipt_root,
                            {name: (spec, 1, ()) for name, spec in HANDLERS.items()}, run_batch=run_batch)

    def enqueue(task, definitions):
        dispatcher.enqueue(task, 1, definitions, ResourceRequest(), DEADLINE)

    parents = tuple(TaskSpec(name, "evidence", (), 0) for name in ("a", "b", "c"))
    task = TaskSpec("project", "evidence", tuple(parent.id for parent in parents), 3)
    definitions = {parent.id: {} for parent in parents} | {task.id: {0: b"0", 1: b"1", 2: b"2"}}
    enqueue_workflow((*parents, task), HANDLERS, definitions,
                     enqueue=enqueue, origin=batch.source["id"], seen=set(), depth=0, max_depth=1)
    parent_dispatches = [dispatcher.dispatch_next() for _ in parents]
    group = receipt_root / sha256(task.id.encode()).hexdigest()
    dispatcher.dispatch_next()
    before = (len(list(group.glob("*.batch"))), (group / "complete").is_file())
    projection.clock.elapsed += 2
    dispatcher.dispatch_next()
    after = (len(list(group.glob("*.batch"))), (group / "complete").is_file())

    assert (parent_dispatches, before, after, attempts) == (["a", "b", "c"], (2, False), (3, True), [0, 1, 2, 1])
