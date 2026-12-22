import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
from unittest.mock import Mock

import pytest

from cognia.application import evidence, ingest
from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.lab import HostCapabilities, ResourceRequest
from cognia.contracts.ports import AuthorityContext, CaptureEvent, HandlerSpec, Lease, NotFound, RefV1, StoredResult, TaskSpec
from cognia.domain.anchors import make_anchor, resolve_anchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.runtime.dispatch import Dispatcher
from cognia.runtime.dispatch_identity import ExecutionIdentity, execution_task_id
from cognia.runtime.leases import LeaseStore
from cognia.storage import publication_intent
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.publish import EvidenceReceipt, OutboxEvent, Publisher
from cognia.storage.registered_roots import RegisteredRoots

from ..storage.conftest import _publication_run as _publication_run, publication_root as publication_root


_REAL_RETAINED_SIZE = ingest._retained_size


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
    return mark_registered(registered)


@pytest.fixture
def private_root(publication_root: Path) -> Path:
    return mark_registered(publication_root)


def mark_registered(registered: Path) -> Path:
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


def test_mfx01_paths(private_root: Path) -> None:  # AT01
    root = private_root
    first, second = capture_identical_paths(root)
    assert first.result["status"] == second.result["status"] == "OK"
    assert capture_rows(root, "SELECT COUNT(*) FROM outbox WHERE event_type='SOURCE_CAPTURED'") == [(2,)]
    assert capture_rows(root, "SELECT COUNT(*) FROM raw_object") == [(1,)]


def test_mfx01_origins(private_root: Path) -> None:  # AT01
    root = private_root
    receipts = capture_identical_paths(root)
    store = SQLiteCaptureStore(root / "capture.sqlite")
    versions = [store.resolve_source(CTX, receipt.result["data"]["source_ref"]) for receipt in receipts]
    origins = [(version.origin.root_id, version.origin.key, version.source_ref["revision"]) for version in versions]
    assert (len({version.source_ref["id"] for version in versions}), origins) == (
        2, [(ROOT_ID, "a.txt", 1), (ROOT_ID, "b.txt", 1)],
    )


@pytest.fixture
def no_source_or_store(monkeypatch: pytest.MonkeyPatch) -> None:
    read = RegisteredRoots.read

    def checked_read(self, ctx, root_id, relative_path, limit):
        if relative_path != ".cognia-root":
            pytest.fail("Source read before authorization")
        return read(self, ctx, root_id, relative_path, limit)

    def unexpected_open(_store: SQLiteCaptureStore, path: Path) -> None:
        pytest.fail("Store opened before authorization")

    monkeypatch.setattr(RegisteredRoots, "read", checked_read)
    monkeypatch.setattr(SQLiteCaptureStore, "__init__", unexpected_open)


def test_ingest_rejects_unregistered_root_before_opening_capture_store(
    root: Path, no_source_or_store: None,
) -> None:
    with pytest.raises(NotFound):
        ingest.capture_registered_file(
            CTX, registered_roots=roots(root), root_id="unregistered", relative_path="source.txt",
            idempotency_key="unregistered",
        )


def redirect_directory(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_ingest_rejects_redirected_root_before_resolution(
    root: Path, no_source_or_store: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = root.parent / "redirected"
    redirect_directory(link, root)
    resolve = Path.resolve

    def checked_resolve(path, *args, **kwargs):
        if path == link:
            pytest.fail("Resolved substituted root")
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", checked_resolve)
    with pytest.raises(NotFound):
        capture(link, "source.txt", "redirected")


def assert_guard_rejects(guard: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = guard.parent / "source.txt"
    source.write_bytes(RAW)
    assert source.is_file()
    probes: list[Path] = []
    lstat = Path.lstat

    def checked_lstat(path: Path):
        if path == source:
            pytest.fail("Source probed before authorization")
        probes.append(path)
        return lstat(path)

    # The public error deliberately hides which managed path failed.
    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", checked_lstat)
        with pytest.raises(NotFound, match=r"^Source not found\.$"):
            capture(guard.parent, source.name, "guard")
    assert guard in probes
    assert source.read_bytes() == RAW


@pytest.mark.parametrize("case", ["missing", "empty", "oversized", "linked", "directory"])
def test_ingest_rejects_invalid_marker(
    root: Path, case: str, no_source_or_store: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = root / "candidate"
    directory.mkdir()
    marker = directory / ".cognia-root"
    if case == "linked":
        marker.hardlink_to(root / marker.name)
    elif case == "directory":
        marker.mkdir()
    elif case != "missing":
        marker.write_bytes(b"" if case == "empty" else b"x" * 4097)
    assert_guard_rejects(marker, monkeypatch)


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_ingest_rejects_unsafe_store_before_source_probe(
    root: Path, suffix: str, no_source_or_store: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = root / ("capture.sqlite" + suffix)
    state.mkdir()
    assert_guard_rejects(state, monkeypatch)


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
@pytest.mark.parametrize("variant", ["direct", "case", "hardlink", "redirect"])
def test_ingest_excludes_capture_state_before_read(
    root: Path, suffix: str, variant: str, no_source_or_store: None,
) -> None:
    state = root / ("capture.sqlite" + suffix)
    name = state.name
    state.write_bytes(b"synthetic state")
    if variant == "case":
        name = name.upper()
    elif variant == "hardlink":
        name = "alias.txt"
        (root / name).hardlink_to(state)
    elif variant == "redirect":
        redirect_directory(root / "alias", root)
        name = "alias/" + name
    with pytest.raises(NotFound):
        capture(root, name, "reserved")


def test_ingest_m2_rejects_replacement_at_sqlite_open(private_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = private_root
    (root / "source.txt").write_bytes(RAW)
    protected = root / "protected.sqlite"
    protected.touch()
    connect = sqlite3.connect
    replaced = []

    def replace_then_connect(path, *args, **kwargs):
        if Path(path) == root / "capture.sqlite" and not Path(path).exists():
            Path(path).hardlink_to(protected)
            replaced.append(path)
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", replace_then_connect)
    with pytest.raises(NotFound):
        capture(root, "source.txt", "replacement")
    assert replaced == [root / "capture.sqlite"] and protected.read_bytes() == b""


_CAPTURE_CHILD = """
import json
import sys
from pathlib import Path
import cognia

if not Path(cognia.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve()):
    raise RuntimeError('Incorrect Cognia import root')
from cognia.application import ingest
from cognia.contracts.ports import AuthorityContext

print('STARTED', file=sys.stderr, flush=True)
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


def wait_for_ready(child: subprocess.Popen[bytes], timeout: float, expected: bytes = b"READY") -> None:
    stderr = child.stderr
    assert stderr is not None
    lines: list[bytes] = []

    def read_ack() -> None:
        lines.append(stderr.readline(4096))

    reader = Thread(target=read_ack, daemon=True)
    reader.start()
    try:
        reader.join(timeout)
        if reader.is_alive():
            raise subprocess.TimeoutExpired(child.args, timeout)
        if not lines or lines[0].strip() != expected:
            raise RuntimeError(f"Capture child did not acknowledge startup: {lines!r}")
    except BaseException as startup:
        # Startup failure only: signal EOF first. Even before STARTED, a child
        # still stuck after five seconds must be terminated. Preserve the failure.
        try:
            assert child.stdin is not None
            child.stdin.close()
        except OSError as cleanup:
            startup.add_note(f"Capture child stdin close failed: {cleanup}")
        try:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            reader.join(timeout=5)
            if reader.is_alive():
                startup.add_note("Capture child stderr reader did not exit")
            else:
                stderr.close()
        except (OSError, subprocess.TimeoutExpired) as cleanup:
            startup.add_note(f"Capture child cleanup failed: {cleanup}")
        raise


def capture_child() -> subprocess.Popen[bytes]:
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    env["PYTHONPATH"] = str(WORKTREE_SRC)
    return subprocess.Popen(
        [INTERPRETER, "-B", "-c", _CAPTURE_CHILD, str(WORKTREE_SRC)],
        env=env, stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, shell=False,
    )


@pytest.mark.parametrize("stuck", [False, True])
def test_mfx14_startup_timeout_reaps_child(stuck: bool) -> None:
    child = Mock(args=["capture"])
    exited = Event()

    def read_ack(limit: int) -> bytes:
        exited.wait()
        return b""

    child.kill.side_effect = exited.set
    if stuck:
        child.stderr.readline.return_value = b"WRONG\n"
        child.wait.side_effect = [subprocess.TimeoutExpired(child.args, 5), -1]
    else:
        child.stderr.readline.side_effect = read_ack
        child.stdin.close.side_effect = exited.set
    try:
        if stuck:
            with pytest.raises(RuntimeError, match="WRONG"):
                wait_for_ready(child, timeout=5, expected=b"STARTED")
            child.kill.assert_called_once_with()
            assert child.wait.call_count == 2
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                wait_for_ready(child, timeout=0, expected=b"STARTED")
            child.kill.assert_not_called()
            child.wait.assert_called_once_with(timeout=5)
        child.stdin.close.assert_called_once_with()
    finally:
        exited.set()


def test_mfx14_capture(private_root: Path) -> None:  # X03, X21, supporting capture replay
    root = private_root
    capture_file = ingest.capture_registered_file
    (root / "source.txt").write_bytes(RAW)
    request = json.dumps({
        "context": vars(CTX), "root": str(root), "root_id": ROOT_ID,
        "path": "source.txt", "key": "replay",
    }).encode()
    # Popen.__exit__ waits indefinitely, so enter only after startup succeeds.
    child = capture_child()
    wait_for_ready(child, timeout=20, expected=b"STARTED")
    wait_for_ready(child, timeout=20)
    with child:
        try:
            _, stderr = child.communicate(request, timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=5)
            raise
        if child.returncode != 0:
            raise RuntimeError(f"Capture child exited with {child.returncode}: {stderr!r}")

    (digest, original_json), = capture_rows(root, "SELECT request_digest, result_json FROM capture_receipt")
    replayed = capture_file(
        CTX, registered_roots=roots(root), root_id=ROOT_ID, relative_path="source.txt", idempotency_key="replay",
    )
    counts = capture_rows(root, "SELECT (SELECT COUNT(*) FROM capture_receipt), (SELECT COUNT(*) FROM outbox)")
    assert (replayed, counts) == (StoredResult(digest, json.loads(original_json)), [(1, 1)])


def test_mfx15_capture(private_root: Path) -> None:  # X21
    root = private_root
    path = root / "source.txt"
    path.write_bytes(RAW)
    original = capture(root, path.name, "same-key")
    path.write_bytes(RAW + b"updated")

    conflict = capture(root, path.name, "same-key")
    stored = capture_rows(root, "SELECT request_digest, result_json FROM capture_receipt")

    assert (conflict.result["status"], [(digest, json.loads(result)) for digest, result in stored]) == (
        "CONFLICT", [(original.request_digest, original.result)],
    )
    path.write_bytes(RAW)
    assert capture(root, path.name, "same-key") == original
    assert capture_rows(root, "SELECT (SELECT COUNT(*) FROM capture_receipt), COUNT(*) FROM outbox") == [(1, 1)]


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

    def claim_publish(self, event: OutboxEvent) -> Lease:
        task = execution_task_id(
            CTX.namespace, "publish", event.target, revision=event.canonical_rev, input_digest=event.digest,
        )
        return self.leases.claim(task, DEADLINE)


@pytest.fixture
def projection(publication_root: Path) -> Projection:
    return open_projection(mark_registered(publication_root), trusted_capture)


def open_projection(root: Path, pipeline) -> Projection:
    clock = Clock()
    visibility = Visibility()
    leases = LeaseStore(root / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.0)

    def resolve(ctx, revision):
        def connect():
            return sqlite3.connect((root / "capture.sqlite").as_uri() + "?mode=ro", uri=True)

        return publication_intent.load_canonical_publication(ctx, revision, connect=connect)

    publisher = Publisher(
        registered_roots=roots(root), root_id=ROOT_ID, lease_guard=leases, current_epoch=lambda: visibility.epoch,
        visible_refs=visibility.visible, visibility_guard=visibility.guard, now=clock.utc,
        canonical_authority=resolve,
        capture_pipelines={PARSER: pipeline},
    )
    return Projection(root, clock, leases, publisher)


def trusted_capture(ctx, source, store):
    _, views, _ = projection_vectors(source)
    return ingest._prepare_evidence(ctx, source, store, PARSER, lambda _: RANGES, UNIT_IDS, views)


def projection_vectors(source: RefV1, raw: bytes = RAW):
    # These vectors come from the fixed input, without consulting parser output or the stage database.
    spans = tuple(
        PrimarySpan(start, end, sha256(raw[start:end]).hexdigest(), "text", make_anchor(source, raw, start, end, PARSER))
        for start, end in (*RANGES[:-1], (RANGES[-1][0], len(raw)))
    )
    views = {"wiki.md": b"# Synthetic evidence\n", "dense.bin": b"synthetic projection\n"}
    inventory = {
        "raw_hash": sha256(raw).hexdigest(), "parser_fp": PARSER, "units": sorted(UNIT_IDS.items()),
        "spans": [[span.start_byte, span.end_byte, span.quote_hash, span.disposition, span.anchor] for span in spans],
    }
    lexical_hash = sha256(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    hashes = {name: sha256(body).hexdigest() for name, body in views.items()}
    return SpanBatch(source, PARSER, spans, {}), views, {**hashes, "lexical": lexical_hash}


def expected_projection(source: RefV1) -> tuple[SpanBatch, dict[str, bytes], OutboxEvent]:
    batch, views, hashes = projection_vectors(source)
    target = f"evidence-{source['id']}"
    digest = sha256(target.encode()).hexdigest()
    receipt = StoredResult(sha256(f"apply {target}".encode()).hexdigest(), {
        "status": "OK", "data": {
            "canonical_rev": 1,
            "receipt_ref": {"namespace": CTX.namespace, "kind": "receipt", "id": "synthetic-t3", "revision": 1},
            "publication": {"target": target, "proposal_digest": digest, "source": source.copy(),
                            "hashes": hashes},
        },
    })
    return batch, views, OutboxEvent(CTX.namespace, 1, "CANONICAL_COMMITTED", target, digest, receipt)


def prepare(projection: Projection):
    (projection.root / "source.txt").write_bytes(RAW)
    source = capture(projection.root, "source.txt", "project").result["data"]["source_ref"]
    batch, views, event = expected_projection(source)
    visibility = Visibility()

    def resolve(ctx, revision):
        _, _, trusted = expected_projection(source)
        return publication_intent.CanonicalPublication(trusted, trusted.receipt.result["data"]["publication"])

    projection.publisher = Publisher(
        registered_roots=roots(projection.root), root_id=ROOT_ID, lease_guard=projection.leases,
        current_epoch=lambda: visibility.epoch, visible_refs=visibility.visible,
        visibility_guard=visibility.guard, now=projection.clock.utc, canonical_authority=resolve,
    )
    store = SQLiteCaptureStore(projection.root / "capture.sqlite")
    return batch, views, event, store


def test_mfx02_canonical_component_trace(projection: Projection) -> None:  # AT02, AT26
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    lease = projection.claim_publish(event)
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


def test_mfx13_canonical_component_fence(projection: Projection) -> None:  # AT11, X02
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    stale = projection.claim_publish(event)
    projection.clock.elapsed = (stale.expires_utc - NOW).total_seconds() + 1
    projection.leases.recover()
    fresh = projection.claim_publish(event)
    arguments = dict(store=store, publisher=projection.publisher, parser_fp=PARSER, parse=lambda _: RANGES,
                     unit_ids=UNIT_IDS, views=views)

    late = publish_evidence(CTX, event, batch.source, lease=stale, **arguments)
    pointer = projection.publisher.current(CTX)
    current = publish_evidence(CTX, event, batch.source, lease=fresh, **arguments)

    assert (late.swapped, pointer, current.swapped, projection.publisher.current(CTX)) == (
        False, None, True, current.generation,
    )


def test_mfx23_canonical_component_repair(projection: Projection, monkeypatch: pytest.MonkeyPatch) -> None:  # X18
    publish_evidence = ingest.publish_captured_evidence
    batch, views, event, store = prepare(projection)
    publisher = projection.publisher
    lease = projection.claim_publish(event)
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


def captured_event(root: Path) -> tuple[int, CaptureEvent]:
    path = root / "source.txt"
    path.write_bytes(RAW)
    data = capture(root, path.name, "wf01").result["data"]
    path.write_bytes(b"changed after capture")
    [(event_id, job_id, source_id, revision)] = capture_rows(
        root, "SELECT event_id, job_id, source_id, source_revision FROM outbox WHERE event_type='SOURCE_CAPTURED'",
    )
    source = RefV1(namespace=CTX.namespace, kind="source_version", id=source_id, revision=revision)
    assert (job_id, source) == (data["job_id"], data["source_ref"])
    return event_id, CaptureEvent(job_id, source)


def deliver(projection: Projection, event: CaptureEvent, views: dict[str, bytes]):
    return ingest.EvidenceWorkflow(projection.leases, DEADLINE, max_approval_ttl_seconds=None).publish_capture(
        CTX, event, store=SQLiteCaptureStore(projection.root / "capture.sqlite"),
        publisher=projection.publisher, parser_fp=PARSER, unit_ids=UNIT_IDS, views=views,
        parse=Mock(side_effect=AssertionError("Caller parser must never run")),
    )


def assert_pinned_trace(root: Path, event: CaptureEvent, generation: str, views: dict[str, bytes]) -> None:
    publisher = open_projection(root, trusted_capture).publisher
    assert publisher.current(CTX, view="evidence") == generation
    store = SQLiteCaptureStore(root / "capture.sqlite")
    captured = store.get(CTX, store.resolve_source(CTX, event.source_ref).raw_ref, None)
    assert captured == RAW
    batch, _, _ = projection_vectors(event.source_ref)
    with publisher.pin(CTX, generation, view="evidence") as token:
        for name, body in views.items():
            assert publisher.read_pinned(CTX, token, name) == body
        for span in batch.primary:
            unit = UNIT_IDS[span.start_byte]
            [(key, hit)] = publisher.lookup_pinned(CTX, token, unit)
            assert (key, hit.unit_id, hit.anchor) == (generation, unit, span.anchor)
            assert resolve_anchor(hit.anchor, captured, PARSER) == RAW[span.start_byte:span.end_byte]
    assert publisher.lookup_pinned(CTX, token, "ascii") == []


def test_mfx02_trace(projection: Projection) -> None:  # AT02, AT26
    _, event = captured_event(projection.root)
    _, views, _ = projection_vectors(event.source_ref)
    result = deliver(projection, event, views)
    assert result.swapped
    assert_pinned_trace(projection.root, event, result.generation, views)


def test_mfx13_capture(projection: Projection, monkeypatch: pytest.MonkeyPatch) -> None:  # AT11, X02
    event_id, event = captured_event(projection.root)
    _, views, _ = projection_vectors(event.source_ref)
    claim = projection.leases.claim
    leases: list[Lease] = []

    def expire_first_claim(task, deadline):
        lease = claim(task, deadline)
        leases.append(lease)
        if len(leases) == 1:
            projection.clock.elapsed = (lease.expires_utc - NOW).total_seconds() + 1
            projection.leases.recover()
        return lease

    monkeypatch.setattr(projection.leases, "claim", expire_first_claim)
    stale = deliver(projection, event, views)
    assert not stale.swapped and projection.publisher.current(CTX, view="evidence") is None
    successor = deliver(projection, event, views)
    first, second = leases
    assert first.task == second.task == execution_task_id(
        CTX.namespace, "publish", event.job_id, revision=event_id, input_digest=successor.generation,
    )
    assert first.fence < second.fence and stale.generation == successor.generation
    assert successor.swapped and projection.publisher.current(CTX, view="evidence") == successor.generation
    assert not deliver(projection, event, views).swapped


WF_VIEWS = {"wiki.md": b"# Evidence\n" + RAW, "dense.bin": b"eab080|41|0d0a"}
HEX_WORKER = (INTERPRETER, "-c", "import sys; print(sys.stdin.buffer.read().hex(), end='')")


@dataclass
class RegisteredPipeline:
    fail_ascii_once: bool = False
    worker_argv: tuple[str, ...] = ()
    parsed: list[bytes] = field(default_factory=list)
    attempts: list[bytes] = field(default_factory=list)
    rendered: list[SpanBatch] = field(default_factory=list)
    model: Mock = field(default_factory=lambda: Mock(side_effect=AssertionError("Unexpected model call")))
    dispatcher: Dispatcher = field(init=False)

    def parse(self, raw):
        self.parsed.append(raw)
        return RANGES

    def run_batch(self, handler, payload):
        if handler != "evidence":
            return self.model(payload)
        self.attempts.append(payload)
        if self.fail_ascii_once and payload == b"A" and self.attempts.count(payload) == 1:
            raise OSError("synthetic batch failure")
        return payload.hex().encode("ascii")

    def render(self, batch, pieces):
        self.rendered.append(batch)
        raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
        return UNIT_IDS, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}

    def callback(self, root: Path, leases: LeaseStore):
        receipts = root / "dispatch-receipts"
        workflow = ingest.EvidenceWorkflow(leases, DEADLINE, max_approval_ttl_seconds=None)
        dispatcher = Dispatcher(leases, LabProbe(), receipts, {
            "evidence": (HandlerSpec("bytes", "bytes"), 1, self.worker_argv),
            "model": (HandlerSpec("bytes", "bytes"), 1, ()),
        }, run_batch=self.run_batch)
        self.dispatcher = dispatcher

        def pipeline(ctx, source, store):
            return workflow.prepare_capture(
                ctx, source, store=store, parser_fp=PARSER, parse=self.parse, render=self.render,
                dispatcher=dispatcher, receipt_root=receipts,
            )

        return pipeline

    def reopen(self, root: Path) -> Projection:
        def pipeline(ctx, source, store):
            return callback(ctx, source, store)

        projection = open_projection(root, pipeline)
        callback = self.callback(root, projection.leases)
        return projection


def test_e2a_worker_registration_separates_durable_batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source: RefV1 = {"namespace": CTX.namespace, "kind": "source_version", "id": "source", "revision": 1}
    batch, _, _ = projection_vectors(source)
    monkeypatch.setattr(ingest, "_parse_capture", lambda *args: (batch, RAW))
    leases = LeaseStore(tmp_path / "leases.sqlite", lambda: NOW, lambda: 0., lambda _: False, lambda: 0.)
    for argv in (HEX_WORKER, ()):
        pipeline = RegisteredPipeline(worker_argv=argv)
        callback = pipeline.callback(tmp_path, leases)
        callback(CTX, source, Mock(spec=SQLiteCaptureStore))
        assert pipeline.attempts == [RAW[:3], b"A", b"\r\n"]
    assert len(list((tmp_path / "dispatch-receipts").glob("*/complete"))) == 2


@pytest.fixture
def prepared_capture_store(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> SQLiteCaptureStore:
    raw = getattr(request, "param", RAW)

    def parse_capture(ctx, source, store, parser_fp, parse):
        batch, _, _ = projection_vectors(source, raw)
        return batch, raw

    monkeypatch.setattr(ingest, "_parse_capture", parse_capture)
    store = Mock(spec=SQLiteCaptureStore)
    store.get.return_value = raw
    return store


_RETENTION_BUDGET = 32_768
_RETENTION_RAW = RAW + b"Evidence line.\r\n" * 800
_OVERSIZED_RAW = _RETENTION_RAW + b"Supplemental evidence.\r\n" * 200


@pytest.fixture
def retention_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ingest, "_MAX_RETAINED_PREPARATION_BYTES", _RETENTION_BUDGET, raising=False)
    clock = Clock()
    leases = LeaseStore(tmp_path / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.)
    pipeline = RegisteredPipeline()
    run_batch = pipeline.run_batch

    def fail_ascii(handler, payload):
        if handler == "evidence" and payload == b"A":
            pipeline.attempts.append(payload)
            raise OSError("synthetic batch failure")
        return run_batch(handler, payload)

    worker = Mock(wraps=run_batch, side_effect=fail_ascii)
    monkeypatch.setattr(pipeline, "run_batch", worker)
    return pipeline, pipeline.callback(tmp_path, leases), clock, worker


def _retained_payload_bytes(preparations) -> int:
    total = 0
    for prepared in preparations.values():
        total += len(prepared.raw) + sum(len(piece) for piece in prepared.inputs.values())
        for span in prepared.batch.primary:
            data = (span.start_byte, span.end_byte, span.quote_hash, span.disposition, span.anchor)
            total += len(json.dumps(data, separators=(",", ":")).encode("utf-8"))
    return total


@pytest.mark.parametrize("prepared_capture_store", [_RETENTION_RAW], indirect=True, ids=["three-captures"])
def test_e2a_retention_bounds_incomplete_captures(tmp_path, prepared_capture_store, retention_pipeline) -> None:
    pipeline, callback, _, _ = retention_pipeline
    captures = ingest._dispatcher_captures(pipeline.dispatcher)
    retained_bytes = []
    assert _RETENTION_BUDGET // 2 <= 2 * len(_RETENTION_RAW) < _RETENTION_BUDGET

    for source_id in ("source-a", "source-b", "source-c"):
        source = RefV1(namespace=CTX.namespace, kind="source_version", id=source_id, revision=1)
        with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
            callback(CTX, source, prepared_capture_store)
        retained_bytes.append(_retained_payload_bytes(captures.preparations))

    assert len(list((tmp_path / "dispatch-receipts").glob("*/complete"))) == len(pipeline.rendered) == 0
    assert max(retained_bytes) <= _RETENTION_BUDGET


@pytest.mark.parametrize("prepared_capture_store", [_RETENTION_RAW], indirect=True, ids=["span-metadata-boundary"])
def test_e2a_retention_counts_span_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepared_capture_store: SQLiteCaptureStore,
    retention_pipeline,
) -> None:
    pipeline, callback, _, _ = retention_pipeline
    # Admission must reach whatever estimator was in effect before this test's setattr (possibly a wrapper),
    # while calibration always measures with the pristine estimator.
    admission_size = ingest._retained_size
    measured: dict[str, int] = {}
    admitted: list[object] = []

    def admit(value, seen):
        if isinstance(value, tuple) and len(value) == 6 and isinstance(value[1], SpanBatch):
            admitted.append(value)
        return admission_size(value, seen)

    def calibrated_size(value, seen):
        if isinstance(value, tuple) and len(value) == 6 and isinstance(value[1], SpanBatch):
            key, batch, raw, inputs, identity, task = value
            without_spans = (key, replace(batch, primary=()), raw, inputs, identity, task)
            measured["without_spans"] = _REAL_RETAINED_SIZE(without_spans, set())
            measured["with_spans"] = _REAL_RETAINED_SIZE(value, set())
            # Raw bytes, slices and bookkeeping fit; the same preparation with spans does not.
            monkeypatch.setattr(ingest, "_MAX_RETAINED_PREPARATION_BYTES", (
                measured["without_spans"] + measured["with_spans"]
            ) // 2)
        return admit(value, seen)

    monkeypatch.setattr(ingest, "_retained_size", calibrated_size)
    source = RefV1(namespace=CTX.namespace, kind="source_version", id="boundary", revision=1)
    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        callback(CTX, source, prepared_capture_store)
    assert len(admitted) >= 1

    captures = ingest._dispatcher_captures(pipeline.dispatcher)
    receipts = tmp_path / "dispatch-receipts"
    assert measured["without_spans"] < ingest._MAX_RETAINED_PREPARATION_BYTES < measured["with_spans"]
    assert len(captures.preparations) == 0
    assert len(list(receipts.glob("*/complete"))) == len(pipeline.rendered) == 0

    # A fresh callback under a larger cap retains the complete batch on the same failing worker.
    large_root = tmp_path / "large-cap"
    large_root.mkdir()
    monkeypatch.setattr(ingest, "_retained_size", _REAL_RETAINED_SIZE)
    monkeypatch.setattr(ingest, "_MAX_RETAINED_PREPARATION_BYTES", measured["with_spans"] + 1)
    clock = Clock()
    leases = LeaseStore(large_root / "leases.sqlite", clock.utc, clock.monotonic, lambda _: False, lambda: 0.)
    large_pipeline = RegisteredPipeline()
    run_batch = large_pipeline.run_batch

    def fail_ascii(handler, payload):
        if handler == "evidence" and payload == b"A":
            large_pipeline.attempts.append(payload)
            raise OSError("synthetic batch failure")
        return run_batch(handler, payload)

    worker = Mock(wraps=run_batch, side_effect=fail_ascii)
    monkeypatch.setattr(large_pipeline, "run_batch", worker)
    large_callback = large_pipeline.callback(large_root, leases)
    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        large_callback(CTX, source, prepared_capture_store)
    retained, = ingest._dispatcher_captures(large_pipeline.dispatcher).preparations.values()
    expected_batch, _, _ = projection_vectors(source, _RETENTION_RAW)
    assert retained.batch == expected_batch
    assert len(ingest._dispatcher_captures(large_pipeline.dispatcher).preparations) == 1
    assert len(list((large_root / "dispatch-receipts").glob("*/complete"))) == len(large_pipeline.rendered) == 0


@pytest.mark.parametrize("prepared_capture_store", [_OVERSIZED_RAW], indirect=True, ids=["oversized"])
def test_e2a_retention_skips_oversized_capture(tmp_path, prepared_capture_store, retention_pipeline) -> None:
    pipeline, callback, _, _ = retention_pipeline
    source = RefV1(namespace=CTX.namespace, kind="source_version", id="source-large", revision=1)
    assert len(_OVERSIZED_RAW) < _RETENTION_BUDGET < 2 * len(_OVERSIZED_RAW)

    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        callback(CTX, source, prepared_capture_store)

    assert len(list((tmp_path / "dispatch-receipts").glob("*/complete"))) == len(pipeline.rendered) == 0
    assert len(ingest._dispatcher_captures(pipeline.dispatcher).preparations) == 0


@pytest.mark.parametrize("prepared_capture_store", [_RETENTION_RAW], indirect=True, ids=["redelivery"])
def test_e2a_evicted_capture_redelivery(tmp_path, monkeypatch, prepared_capture_store, retention_pipeline) -> None:
    pipeline, callback, clock, worker = retention_pipeline
    parse_capture = Mock(wraps=ingest._parse_capture)
    monkeypatch.setattr(ingest, "_parse_capture", parse_capture)
    enqueue = Mock(wraps=pipeline.dispatcher.enqueue)
    monkeypatch.setattr(pipeline.dispatcher, "enqueue", enqueue)
    first = RefV1(namespace=CTX.namespace, kind="source_version", id="source-a", revision=1)
    second = RefV1(namespace=CTX.namespace, kind="source_version", id="source-b", revision=1)
    captures = ingest._dispatcher_captures(pipeline.dispatcher)
    receipts = tmp_path / "dispatch-receipts"

    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        callback(CTX, first, prepared_capture_store)
    first_task = enqueue.call_args.args[0].id
    assert first_task in {prepared.task.id for prepared in captures.preparations.values()}
    first_receipts = receipts / sha256(first_task.encode()).hexdigest()
    assert len(list(first_receipts.glob("*.batch"))) == 2

    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        callback(CTX, second, prepared_capture_store)
    assert len(list(receipts.glob("*/complete"))) == len(pipeline.rendered) == 0
    assert parse_capture.call_count == 2
    evicted = first_task not in {prepared.task.id for prepared in captures.preparations.values()}

    worker.side_effect = None
    clock.elapsed += 2
    attempts_before_redelivery = len(pipeline.attempts)
    completed = callback(CTX, first, prepared_capture_store)
    assert [call.args[1]["id"] for call in parse_capture.call_args_list] == ["source-a", "source-b", "source-a"]
    assert evicted
    assert enqueue.call_args.args[0].id == first_task
    assert completed.batch.source == first
    assert completed.files["wiki.md"] == b"# Evidence\n" + _RETENTION_RAW
    assert pipeline.attempts[attempts_before_redelivery:] == [b"A"]
    assert set(receipts.glob("*/complete")) == {first_receipts / "complete"}
    assert len(pipeline.rendered) == 1

    attempts = len(pipeline.attempts)
    replay = callback(CTX, first, prepared_capture_store)
    assert enqueue.call_args.args[0].id == first_task
    assert len(pipeline.attempts) == attempts
    assert replay == completed
    assert set(receipts.glob("*/complete")) == {first_receipts / "complete"}


def test_e2a_releases_completed_capture_preparations(tmp_path: Path, prepared_capture_store: SQLiteCaptureStore) -> None:
    pipeline = RegisteredPipeline()
    leases = LeaseStore(tmp_path / "leases.sqlite", lambda: NOW, lambda: 0., lambda _: False, lambda: 0.)
    callback = pipeline.callback(tmp_path, leases)

    for source_id in ("source-a", "source-b", "source-c"):
        source = RefV1(namespace=CTX.namespace, kind="source_version", id=source_id, revision=1)
        assert callback(CTX, source, prepared_capture_store).batch.source == source

    assert len(list((tmp_path / "dispatch-receipts").glob("*/complete"))) == 3
    assert not ingest._dispatcher_captures(pipeline.dispatcher).preparations


def test_e2a_replay_uses_current_renderer_without_redispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepared_capture_store: SQLiteCaptureStore,
) -> None:
    pipeline = RegisteredPipeline()
    renderer = Mock(return_value=(UNIT_IDS, WF_VIEWS))
    monkeypatch.setattr(pipeline, "render", renderer)
    leases = LeaseStore(tmp_path / "leases.sqlite", lambda: NOW, lambda: 0., lambda _: False, lambda: 0.)
    callback = pipeline.callback(tmp_path, leases)
    dispatch_next = Mock(wraps=pipeline.dispatcher.dispatch_next)
    monkeypatch.setattr(pipeline.dispatcher, "dispatch_next", dispatch_next)
    source = RefV1(namespace=CTX.namespace, kind="source_version", id="source", revision=1)

    first = callback(CTX, source, prepared_capture_store)
    updated_views = {**WF_VIEWS, "wiki.md": b"# Updated evidence\n" + RAW}
    renderer.return_value = (UNIT_IDS, updated_views)
    replay = callback(CTX, source, prepared_capture_store)

    dispatch_next.assert_called_once_with()
    assert pipeline.attempts == [RAW[:3], b"A", b"\r\n"]
    assert first.files == WF_VIEWS
    assert replay.files == updated_views
    assert renderer.call_count == 2


def test_e2a_capture_join_uses_dispatcher_worker_argv(private_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, event = captured_event(private_root)
    pipeline = RegisteredPipeline(worker_argv=HEX_WORKER)
    dispatch = Dispatcher.dispatch_next
    calls = []

    def counted_dispatch(dispatcher):
        calls.append(dispatcher)
        return dispatch(dispatcher)

    monkeypatch.setattr(Dispatcher, "dispatch_next", counted_dispatch)
    projection = pipeline.reopen(private_root)
    assert projection.publisher.current(CTX, view="evidence") is None
    published = deliver(projection, event, WF_VIEWS)
    assert published.swapped and projection.publisher.current(CTX, view="evidence") == published.generation
    assert len(list((private_root / "dispatch-receipts").glob("*/complete"))) == 1
    assert len(calls) == 1
    restarted = RegisteredPipeline(worker_argv=HEX_WORKER)
    replay = deliver(restarted.reopen(private_root), event, WF_VIEWS)
    assert not replay.swapped and replay.generation == published.generation
    assert len(calls) == 1 and not restarted.attempts


def test_e2a_shared_queue_retry(private_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A queue poll consumed by unrelated work leaves capture pending for redelivery."""
    _, event = captured_event(private_root)
    pipeline = RegisteredPipeline(worker_argv=HEX_WORKER)
    pipeline.model.side_effect = None
    pipeline.model.return_value = b"unrelated result"
    projection = pipeline.reopen(private_root)
    dispatcher = pipeline.dispatcher
    dispatch_next = Mock(wraps=dispatcher.dispatch_next)
    monkeypatch.setattr(dispatcher, "dispatch_next", dispatch_next)
    dispatcher.enqueue(
        TaskSpec("unrelated", "model", (), 1), 1, {0: b"unrelated"},
        ResourceRequest(), DEADLINE,
    )
    receipts = private_root / "dispatch-receipts"
    unrelated_completion = receipts / sha256(b"unrelated").hexdigest() / "complete"

    assert projection.publisher.current(CTX, view="evidence") is None
    with pytest.raises(BlockingIOError, match="^Evidence batches incomplete$"):
        deliver(projection, event, WF_VIEWS)
    dispatch_next.assert_called_once_with()
    pipeline.model.assert_called_once_with(b"unrelated")
    assert set(receipts.glob("*/complete")) == {unrelated_completion}
    assert not pipeline.attempts and not pipeline.rendered
    assert projection.publisher.current(CTX, view="evidence") is None

    completed = deliver(projection, event, WF_VIEWS)
    generation = projection.publisher.current(CTX, view="evidence")
    assert completed.swapped and generation is not None and generation == completed.generation
    assert dispatch_next.call_count == 2
    completions = set(receipts.glob("*/complete"))
    assert unrelated_completion in completions and len(completions) == 2
    expected_attempts = [RAW[:3], b"A", b"\r\n"]
    assert pipeline.attempts == expected_attempts
    assert pipeline.parsed == [RAW] and len(pipeline.rendered) == 1

    replay = deliver(projection, event, WF_VIEWS)
    assert not replay.swapped and replay.generation == generation
    assert projection.publisher.current(CTX, view="evidence") == generation
    assert dispatch_next.call_count == 2
    assert set(receipts.glob("*/complete")) == completions
    assert pipeline.attempts == expected_attempts
    pipeline.model.assert_called_once_with(b"unrelated")


def test_mfx32_ingest(private_root: Path) -> None:  # X31
    _, event = captured_event(private_root)
    pipeline = RegisteredPipeline(fail_ascii_once=True)
    projection = pipeline.reopen(private_root)
    receipts = private_root / "dispatch-receipts"
    with pytest.raises(BlockingIOError):
        deliver(projection, event, WF_VIEWS)
    assert pipeline.attempts == [RAW[:3], b"A", b"\r\n"]
    assert len(list(receipts.glob("*/*.batch"))) == 2
    assert not list(receipts.glob("*/complete")) and not pipeline.rendered
    assert projection.publisher.current(CTX, view="evidence") is None
    projection.clock.elapsed += 2
    result = deliver(projection, event, WF_VIEWS)
    assert pipeline.attempts == [RAW[:3], b"A", b"\r\n", b"A"]
    assert len(list(receipts.glob("*/*.batch"))) == 3
    assert len(list(receipts.glob("*/complete"))) == len(pipeline.rendered) == 1
    assert result.swapped and projection.publisher.current(CTX, view="evidence") == result.generation
    pipeline.model.assert_not_called()


def test_mfx23_ingest(private_root: Path) -> None:  # X18
    event_id, event = captured_event(private_root)
    pipeline = RegisteredPipeline()
    projection = pipeline.reopen(private_root)
    with pytest.raises(NotFound):
        deliver(projection, CaptureEvent("unrecorded", event.source_ref), WF_VIEWS)
    assert not pipeline.parsed and not pipeline.attempts
    published = deliver(projection, event, WF_VIEWS)
    assert published.swapped and published.lexical_schema_valid
    assert not (published.missing or published.orphans or published.corrupt)
    expected, _, _ = projection_vectors(event.source_ref)
    assert pipeline.parsed == [RAW] and pipeline.rendered == [expected]
    assert pipeline.attempts == [RAW[:3], b"A", b"\r\n"]
    reopened = pipeline.reopen(private_root)
    replay = deliver(reopened, event, WF_VIEWS)
    assert not replay.swapped and replay.generation == published.generation
    assert pipeline.attempts == [RAW[:3], b"A", b"\r\n"]
    pipeline.model.assert_not_called()
    assert reopened.publisher.current(CTX) is None and reopened.publisher.canonical_watermark(CTX) == 0
    assert capture_rows(private_root, "SELECT name FROM sqlite_schema WHERE name IN ('approval','canonical_revision')") == []
    uri = (private_root / "publication.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("SELECT generation, event_id FROM evidence_generation").fetchall() == [
            (published.generation, event_id),
        ]
        assert db.execute("SELECT generation FROM evidence_pointer").fetchall() == [(published.generation,)]
    assert_pinned_trace(private_root, event, published.generation, WF_VIEWS)


def commit_projection(
    projection: Projection, *, invalid_source=False, workflow=None,
    issued_at=None, expires_at="2099-01-01T00:00:00Z", max_approval_ttl_seconds=None,
):
    (projection.root / "source.txt").write_bytes(RAW)
    source = capture(projection.root, "source.txt", "project").result["data"]["source_ref"]
    batch, views, hashes = projection_vectors(source)
    target = f"evidence-{source['id']}"

    def connect():
        return sqlite3.connect(projection.root / "capture.sqlite", isolation_level=None)

    def canonical(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

    expected = {f"source_version:{source['id']}": source["revision"]}
    changes = [{"op": "set_text", "text": "claim", "target": {
        "namespace": CTX.namespace, "kind": "knowledge_rev", "id": "claim", "revision": 1,
    }, "projection": {"source_id": "unknown" if invalid_source else source["id"], "hashes": hashes}}]
    body = dict(author_id=CTX.actor_ref, namespace=CTX.namespace, changes=changes, expected_revisions=expected)
    digest = sha256(b"cognia.review.v1\n" + canonical(body)).hexdigest()
    approval = dict(
        proposal_digest=digest, reviewer_id="reviewer", decision="APPROVE",
        expires_at=expires_at, policy_epoch=CTX.policy_epoch,
    )
    tag = b"cognia.approval.v1\n"
    if issued_at is not None:
        approval["issued_at"] = issued_at
        tag = b"cognia.approval.v2\n"
    signed_digest = sha256(tag + canonical(approval)).digest()

    def verify(signer, actual_digest, signature):
        return signer == "reviewer" and actual_digest == signed_digest and signature == b"fixture"

    with closing(connect()) as db:
        migrate(db, MIGRATIONS)
        db.execute("INSERT INTO namespace_policy(namespace, policy_epoch) VALUES (?, ?)",
                   (CTX.namespace, CTX.policy_epoch))
        db.execute("""
            INSERT INTO proposal(namespace, proposal_id, base_rev, policy_epoch, read_set_json,
                                 ops_json, digest, state, author, review_scope)
            VALUES (?, ?, 0, ?, ?, ?, ?, 'PENDING_REVIEW', ?, 'lab')
        """, (CTX.namespace, target, CTX.policy_epoch, json.dumps(expected), json.dumps(changes),
              digest, CTX.actor_ref))
        db.execute("""
            INSERT INTO approval(namespace, approval_id, revision, proposal_id, proposal_digest,
                                 reviewer, policy_epoch, decision, expires_at, signature, issued_at)
            VALUES (?, 'approval', 1, ?, ?, 'reviewer', ?, 'APPROVE', ?, ?, ?)
        """, (CTX.namespace, target, digest, CTX.policy_epoch, expires_at, b"fixture", issued_at))

    if workflow is None:
        workflow = ingest.EvidenceWorkflow(projection.leases, DEADLINE, max_approval_ttl_seconds=None)
    override = {} if max_approval_ttl_seconds is None else {"max_approval_ttl_seconds": max_approval_ttl_seconds}
    receipt = workflow.commit(
        CTX, target, "approval", 1, "commit-key", connect=connect, canonicalize=canonical,
        verify=verify,
        now=projection.clock.utc,
        **override,
    )
    with closing(connect()) as db:
        [row] = db.execute("SELECT namespace, canonical_rev, event_type, target, digest FROM canonical_outbox")
        [(request_digest, stored)] = db.execute(
            "SELECT request_digest, result_json FROM receipt WHERE operation='apply_commit'"
        )
    assert tuple(row) == (CTX.namespace, 1, "CANONICAL_COMMITTED", target, digest)
    reloaded = StoredResult(request_digest, json.loads(stored))
    assert reloaded == receipt
    event = OutboxEvent(*row, reloaded)
    evidence = EvidenceReceipt(batch, RAW, UNIT_IDS, views, {k: sha256(v).hexdigest() for k, v in views.items()})
    return workflow, event, evidence


def test_evidence_workflow_requires_explicit_ttl():
    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        ingest.EvidenceWorkflow(Mock(), DEADLINE)


@pytest.mark.parametrize("override", [86401.0, True, "86401"])
def test_evidence_commit_rejects_non_integer_ttl_override(monkeypatch, override):
    claim = Mock()
    apply_commit = Mock()
    monkeypatch.setattr(ingest.EvidenceWorkflow, "_claim", claim)
    monkeypatch.setattr(ingest, "apply_commit", apply_commit)
    workflow = ingest.EvidenceWorkflow(Mock(), DEADLINE, max_approval_ttl_seconds=86400)

    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        workflow.commit(
            CTX, "proposal", "approval", 1, "key", connect=Mock(), verify=Mock(),
            canonicalize=Mock(return_value=b"request"), now=lambda: NOW,
            max_approval_ttl_seconds=override,
        )
    claim.assert_not_called()
    apply_commit.assert_not_called()


@pytest.mark.parametrize("configured, override", [
    pytest.param(86400, 0, id="override-0"),
    pytest.param(86400, -1, id="override-minus-1"),
    pytest.param(86400, -10**30, id="override-huge-negative"),
    pytest.param(-5, None, id="configured-negative"),
])
def test_evidence_commit_rejects_nonpositive_ttl_before_lease(monkeypatch, configured, override):
    claim = Mock()
    apply_commit = Mock()
    monkeypatch.setattr(ingest.EvidenceWorkflow, "_claim", claim)
    monkeypatch.setattr(ingest, "apply_commit", apply_commit)
    workflow = ingest.EvidenceWorkflow(Mock(), DEADLINE, max_approval_ttl_seconds=configured)
    extra = {} if override is None else {"max_approval_ttl_seconds": override}

    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        workflow.commit(
            CTX, "proposal", "approval", 1, "key", connect=Mock(), verify=Mock(),
            canonicalize=Mock(return_value=b"request"), now=lambda: NOW, **extra,
        )
    claim.assert_not_called()
    apply_commit.assert_not_called()


@pytest.mark.parametrize("override, issued_at, rejected", [
    pytest.param(86400, "2026-12-12T00:00:00Z", True, id="tighter-override"),
    pytest.param(2592000, "2026-12-12T00:00:00Z", False, id="looser-override-within-configured"),
    pytest.param(2592000, "2026-12-04T00:00:00Z", True, id="looser-override-over-configured"),
])
def test_evidence_commit_override_precedence(projection, override, issued_at, rejected):
    workflow = ingest.EvidenceWorkflow(projection.leases, DEADLINE, max_approval_ttl_seconds=604800)
    options = dict(
        workflow=workflow, issued_at=issued_at, expires_at="2026-12-14T00:00:00Z",
        max_approval_ttl_seconds=override,
    )
    if rejected:
        with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
            commit_projection(projection, **options)
        assert capture_rows(projection.root, "SELECT revision FROM canonical_revision") == []
        assert capture_rows(projection.root, "SELECT canonical_rev FROM canonical_outbox") == []
        assert capture_rows(projection.root, "SELECT 1 FROM receipt WHERE operation='apply_commit'") == []
    else:
        _, event, _ = commit_projection(projection, **options)
        assert event.canonical_rev == 1


@pytest.mark.parametrize(
    "configured, issued_at, rejected",
    [
        pytest.param(False, None, False, id="uncapped-v1"),
        pytest.param(True, None, True, id="capped-v1"),
        pytest.param(True, "2026-11-19T00:00:00Z", True, id="capped-v2-30-days"),
        pytest.param(True, "2026-12-12T00:00:00Z", False, id="capped-v2-7-days"),
    ],
)
def test_evidence_commit_uses_configured_ttl(projection, tmp_path, monkeypatch, configured, issued_at, rejected):
    # The service root needs private storage, which tmp_path does not give on Windows.
    data_root = projection.root.with_name(projection.root.name + "-service")
    data_root.mkdir()
    service_file = tmp_path / "service.toml"
    policy = "[policy]\napproval_ttl_max_seconds = 604800\n" if configured else ""
    service_file.write_text(policy + f"""
[[evidence]]
service_root = {json.dumps(data_root.as_posix())}
namespace = "{CTX.namespace}"
actor = "{CTX.actor_ref}"
scopes = ["lab"]
role = "owner"
policy_epoch = {CTX.policy_epoch}
policy = "local-evidence"
root_id = "{ROOT_ID}"
profile = "builtin-local"
import_roots = {{ {ROOT_ID} = {json.dumps(projection.root.as_posix())} }}
""", encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(service_file))
    monkeypatch.setattr(evidence, "_now", projection.clock.utc)
    monkeypatch.setattr(evidence, "monotonic", projection.clock.monotonic)
    monkeypatch.setattr(evidence, "open_namespace", lambda *args, **kwargs: nullcontext())
    workflows = []

    def stop_at_preparation(workflow, *args, **kwargs):
        workflows.append(workflow)
        raise ValueError("UNSUPPORTED_CAPABILITY")

    # Capture is the public route that constructs the workflow. Stop before
    # rendering and use that same instance for the real authority commit.
    monkeypatch.setattr(ingest.EvidenceWorkflow, "prepare_capture", stop_at_preparation)
    service = evidence.open_evidence(data_root)
    assert service is not None
    (projection.root / "source.txt").write_bytes(RAW)
    request = {
        "version": "1.0", "request_id": "capture1", "trace_id": "trace1",
        "namespace": CTX.namespace, "scope_ids": ["lab"], "snapshot": "latest",
        "deadline_at": "2026-12-13T00:00:02Z", "idempotency_key": "project",
        "budget": {"max_bytes": 1024, "max_items": 10, "max_tokens": 100, "max_fanout": 2},
        "payload": {"root_id": ROOT_ID, "relative_path": "source.txt"},
    }
    result = service.dispatch("capture", request)
    assert len(workflows) == 1, result
    workflow, = workflows

    options = dict(workflow=workflow, issued_at=issued_at, expires_at="2026-12-19T00:00:00Z")
    if rejected:
        with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
            commit_projection(projection, **options)
        assert capture_rows(projection.root, "SELECT revision FROM canonical_revision") == []
        assert capture_rows(projection.root, "SELECT canonical_rev FROM canonical_outbox") == []
        assert capture_rows(projection.root, "SELECT 1 FROM receipt WHERE operation='apply_commit'") == []
    else:
        _, event, _ = commit_projection(projection, **options)
        assert event.canonical_rev == 1


def reopen_canonical_publication(projection: Projection, revision: int) -> tuple[Publisher, OutboxEvent]:
    def connect():
        return sqlite3.connect((projection.root / "capture.sqlite").as_uri() + "?mode=ro", uri=True)

    def resolve(ctx: AuthorityContext, canonical_rev: int):
        return publication_intent.load_canonical_publication(ctx, canonical_rev, connect=connect)

    event = resolve(CTX, revision).event
    visibility = Visibility()
    publisher = Publisher(
        registered_roots=roots(projection.root), root_id=ROOT_ID, lease_guard=projection.leases,
        current_epoch=lambda: visibility.epoch, visible_refs=visibility.visible,
        visibility_guard=visibility.guard, now=projection.clock.utc, canonical_authority=resolve,
    )
    return publisher, event


def test_imp3_publishes_reopened_a4_event_once_across_ten_redeliveries(projection: Projection) -> None:
    _, committed, evidence = commit_projection(projection)
    publisher, event = reopen_canonical_publication(projection, committed.canonical_rev)
    assert event == committed
    lease = projection.claim_publish(event)

    published, = publisher.process(CTX, [(event, evidence, lease)])
    repeated = publisher.process(CTX, [(event, evidence, lease)] * 10)

    assert published.swapped and publisher.current(CTX) == published.generation
    assert len(repeated) == 10 and sum(result.swapped for result in repeated) == 0
    with closing(sqlite3.connect(projection.root / "publication.sqlite")) as db:
        assert db.execute("SELECT generation FROM publication_generation").fetchall() == [(published.generation,)]
    assert publisher.canonical_watermark(CTX) == event.canonical_rev  # PROVISIONAL


@pytest.mark.parametrize("binding", ["source", "source-revision", "canonical-revision", "target", "digest",
                                     "inventory", "legacy-receipt"])
def test_imp3_rejects_altered_canonical_delivery(projection: Projection, binding: str) -> None:
    _, committed, evidence = commit_projection(projection)
    publisher, event = reopen_canonical_publication(projection, committed.canonical_rev)
    data = dict(event.receipt.result["data"])
    expected = dict(data["publication"])
    candidate = event
    altered_evidence = evidence
    if binding in {"source", "source-revision"}:
        if binding == "source":
            (projection.root / "other.txt").write_bytes(RAW)
            source = capture(projection.root, "other.txt", "other").result["data"]["source_ref"]
        else:
            source = {**evidence.batch.source, "revision": evidence.batch.source["revision"] + 1}
        batch, _, hashes = projection_vectors(source)
        altered_evidence = replace(evidence, batch=batch)
        expected.update(source=source, hashes=hashes)
    elif binding == "canonical-revision":
        candidate = replace(event, canonical_rev=event.canonical_rev + 1)
        data["canonical_rev"] = candidate.canonical_rev
    elif binding == "target":
        candidate = replace(event, target="altered-target")
        expected["target"] = candidate.target
    elif binding == "digest":
        candidate = replace(event, digest=sha256(b"altered digest").hexdigest())
        expected["proposal_digest"] = candidate.digest
    elif binding == "inventory":
        wiki = b"# Altered projection\n"
        digest = sha256(wiki).hexdigest()
        altered_evidence = replace(evidence, files={**evidence.files, "wiki.md": wiki},
                                   hashes={**evidence.hashes, "wiki.md": digest})
        expected["hashes"] = {**expected["hashes"], "wiki.md": digest}
    if binding == "legacy-receipt":
        del data["publication"]
    else:
        data["publication"] = expected
    candidate = replace(candidate, receipt=StoredResult(event.receipt.request_digest, {"status": "OK", "data": data}))
    lease = projection.claim_publish(candidate)

    denied, = publisher.process(CTX, [(candidate, altered_evidence, lease)])

    assert not denied.swapped and publisher.current(CTX) is None
    if (candidate.target, candidate.canonical_rev, candidate.digest) != (event.target, event.canonical_rev, event.digest):
        lease = projection.claim_publish(event)
    accepted, = publisher.process(CTX, [(event, evidence, lease)])
    assert accepted.swapped


def test_imp3_mfx23_checks_staged_file_against_durable_intent(projection: Projection) -> None:
    _, committed, evidence = commit_projection(projection)
    publisher, event = reopen_canonical_publication(projection, committed.canonical_rev)
    staged = publisher.stage(CTX, event, evidence)
    wiki = staged.lexical_path.with_name("wiki.md")
    wiki.write_bytes(b"# Altered after stage\n")
    lease = projection.claim_publish(event)

    rejected = publisher.publish(CTX, event, evidence, expected=None, lease=lease)

    assert not rejected.swapped and publisher.current(CTX) is None
    wiki.write_bytes(evidence.files["wiki.md"])
    assert publisher.publish(CTX, event, evidence, expected=None, lease=lease).swapped


@pytest.mark.parametrize("fault", ["parser", "units", "views"])
def test_imp3_rejects_altered_first_capture(projection: Projection, fault: str) -> None:
    (projection.root / "source.txt").write_bytes(RAW)
    data = capture(projection.root, "source.txt", "first").result["data"]
    event = CaptureEvent(data["job_id"], data["source_ref"])
    _, views, _ = projection_vectors(event.source_ref)
    workflow = ingest.EvidenceWorkflow(projection.leases, DEADLINE, max_approval_ttl_seconds=None)
    genuine = dict(store=SQLiteCaptureStore(projection.root / "capture.sqlite"), publisher=projection.publisher,
                   parser_fp=PARSER, parse=lambda _: RANGES, unit_ids=UNIT_IDS, views=views)
    altered = {
        "parser": dict(parse=lambda _: ((0, len(RAW)),), unit_ids={0: "whole"}),
        "units": dict(unit_ids={**UNIT_IDS, 0: "other"}),
        "views": dict(views={**views, "wiki.md": b"altered"}),
    }[fault]
    with pytest.raises(ValueError, match="Capture mismatch"):
        workflow.publish_capture(CTX, event, **(genuine | altered))
    assert projection.publisher.current(CTX, view="evidence") is None
    assert workflow.publish_capture(CTX, event, **genuine).swapped


def test_imp3_mfx02_publishes_durable_capture_without_review(projection: Projection) -> None:
    (projection.root / "source.txt").write_bytes(RAW)
    captured = capture(projection.root, "source.txt", "capture-only")
    [(job_id, source_id, revision)] = capture_rows(
        projection.root, "SELECT job_id, source_id, source_revision FROM outbox WHERE event_type='SOURCE_CAPTURED'",
    )
    source = RefV1(namespace=CTX.namespace, kind="source_version", id=source_id, revision=revision)
    assert source == captured.result["data"]["source_ref"]
    before = capture_rows(projection.root, "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")
    assert ("approval",) not in before and ("canonical_revision",) not in before
    store = SQLiteCaptureStore(projection.root / "capture.sqlite")
    parse = Mock(return_value=RANGES)
    workflow = ingest.EvidenceWorkflow(projection.leases, DEADLINE, max_approval_ttl_seconds=None)
    _, views, _ = projection_vectors(source)
    arguments = dict(store=store, publisher=projection.publisher, parser_fp=PARSER,
                     parse=parse, unit_ids=UNIT_IDS, views=views)

    with pytest.raises(NotFound):
        workflow.publish_capture(CTX, CaptureEvent(job_id + "-fabricated", source), **arguments)
    parse.assert_not_called()
    assert projection.publisher.current(CTX, view="evidence") is None

    published = workflow.publish_capture(CTX, CaptureEvent(job_id, source), **arguments)

    assert published.swapped and projection.publisher.current(CTX, view="evidence") == published.generation
    assert projection.publisher.current(CTX) is None  # PROVISIONAL
    with projection.publisher.pin(CTX, published.generation, view="evidence") as token:
        for name, body in views.items():
            assert projection.publisher.read_pinned(CTX, token, name) == body
    assert projection.publisher.read_pinned(CTX, token, "wiki.md") is None
    replay = workflow.publish_capture(CTX, CaptureEvent(job_id, source), **arguments)
    assert not replay.swapped and replay.generation == published.generation
    parse.assert_not_called()
    assert capture_rows(projection.root, "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name") == before
    assert projection.publisher.canonical_watermark(CTX) == 0  # PROVISIONAL
    lexical = projection.root / "projections" / published.generation / "lexical.sqlite"
    with closing(sqlite3.connect(lexical.as_uri() + "?mode=ro", uri=True)) as db:
        hit, = LexicalIndex(db).lookup(published.generation, "hangul")
    assert resolve_anchor(hit.anchor, RAW, PARSER) == RAW[:3]


def test_imp17_commit_rejects_projection_outside_signed_read_set(projection):
    with pytest.raises(ValueError, match="APPROVAL_MISMATCH"):
        commit_projection(projection, invalid_source=True)
    with closing(sqlite3.connect(projection.root / "capture.sqlite")) as db:
        assert not db.execute("SELECT 1 FROM canonical_outbox").fetchall()
        assert not db.execute("SELECT 1 FROM receipt WHERE operation='apply_commit'").fetchall()


def test_imp17_commit_and_publish_repair_missing_unit_under_distinct_leases(projection):
    workflow, event, evidence = commit_projection(projection)
    batch = evidence.batch
    staged = projection.publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        db.execute("DELETE FROM lexical_fts WHERE rowid IN (SELECT row_id FROM lexical_units WHERE unit_id='ascii')")
        assert set(LexicalIndex(db).verify(staged.generation, batch, UNIT_IDS)) == {"ascii"}

    result = workflow.publish_staged(CTX, event, evidence, publisher=projection.publisher, expected=None)
    assert result.swapped and projection.publisher.current(CTX) == staged.generation
    with closing(sqlite3.connect(staged.lexical_path)) as db:
        assert not LexicalIndex(db).verify(staged.generation, batch, UNIT_IDS)


@pytest.mark.parametrize("fault", ["orphan", "schema", "cancel", "expired", "during_repair", "before_retry"])
def test_imp17_invalid_inventory_or_stale_publication_never_swaps(projection, monkeypatch, fault):
    workflow, event, evidence = commit_projection(projection)
    publisher = projection.publisher
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        db.execute("DELETE FROM lexical_fts WHERE rowid IN (SELECT row_id FROM lexical_units WHERE unit_id='ascii')")
        if fault == "orphan":
            db.execute("UPDATE lexical_units SET unit_id='orphan' WHERE unit_id='ascii'")
        if fault == "schema":
            db.execute("DROP TABLE lexical_fts")
    before = staged.lexical_path.read_bytes()
    publish = publisher.publish
    repair = publisher.repair
    attempts = []

    def observe_publish(*args, lease, **kwargs):
        attempts.append(lease)
        result = publish(*args, lease=lease, **kwargs)
        if len(attempts) == 1:
            assert "ascii" in result.missing
            assert result.orphans == ({"orphan"} if fault == "orphan" else set())
            assert result.lexical_schema_valid == (fault != "schema")
            if fault == "cancel":
                projection.leases.cancel(lease.task)
            if fault == "expired":
                projection.clock.elapsed = (lease.expires_utc - NOW).total_seconds() + 1
        return result

    guard = projection.leases.guard

    @contextmanager
    def expire_at_repair(lease):
        if fault == "during_repair" and lease.task.startswith("exec:v1:repair:"):
            projection.clock.elapsed = (attempts[0].expires_utc - NOW).total_seconds() + 1
        with guard(lease):
            yield

    def observe_repair(*args, **kwargs):
        repair(*args, **kwargs)
        if fault == "before_retry":
            projection.clock.elapsed = (attempts[0].expires_utc - NOW).total_seconds() + 1

    spy = Mock(side_effect=observe_repair)
    monkeypatch.setattr(projection.leases, "guard", expire_at_repair)
    monkeypatch.setattr(publisher, "publish", observe_publish)
    monkeypatch.setattr(publisher, "repair", spy)
    if fault == "during_repair":
        with pytest.raises(ValueError, match="STALE_FENCE"):
            workflow.publish_staged(CTX, event, evidence, publisher=publisher, expected=None)
        spy.assert_called_once()
        assert len(attempts) == 1 and publisher.current(CTX) is None
        assert staged.lexical_path.read_bytes() == before
        return
    result = workflow.publish_staged(CTX, event, evidence, publisher=publisher, expected=None)
    assert not result.swapped and publisher.current(CTX) is None
    if fault == "before_retry":
        spy.assert_called_once()
        assert attempts == [attempts[0], attempts[0]]
        assert not result.missing
    else:
        spy.assert_not_called()
        assert len(attempts) == 1
        assert staged.lexical_path.read_bytes() == before


def test_imp17_repair_without_lease_rejected(projection: Projection):
    batch, views, event, _ = prepare(projection)
    evidence = EvidenceReceipt(batch, RAW, UNIT_IDS, views, {k: sha256(v).hexdigest() for k, v in views.items()})
    projection.publisher.stage(CTX, event, evidence)
    with pytest.raises(TypeError, match="lease"):
        projection.publisher.repair(CTX, event, evidence, only={"ascii"})
    with pytest.raises(ValueError, match="STALE_FENCE"):
        projection.publisher.repair(CTX, event, evidence, only={"ascii"}, lease=None)


def test_imp17_workflow_enqueues_bound_stages_only(tmp_path):
    stages = ("commit", "publish", "repair")
    handlers = {stage: HandlerSpec("bytes", "bytes") for stage in stages}
    identities = [ExecutionIdentity(CTX.namespace, stage, "proposal", input_digest="digest",
                                    revision=None if stage == "commit" else 2) for stage in stages]
    tasks = [TaskSpec(item.task_id(), item.stage, (), 0) for item in identities]
    leases = LeaseStore(tmp_path / "tasks.sqlite", lambda: NOW, lambda: 0., lambda _: False, lambda: 0.)
    dispatcher = Dispatcher(leases, LabProbe(), tmp_path / "receipts",
                            {key: (spec, 1, ()) for key, spec in handlers.items()}, run_batch=lambda _, b: b)

    def enqueue(task, batches, *, identity=None):
        dispatcher.enqueue(task, 1, batches, ResourceRequest(), DEADLINE, identity=identity)

    def schedule(**kwargs):
        ingest.enqueue_workflow(tasks, handlers, {task.id: {} for task in tasks}, enqueue=enqueue,
                                origin="source", seen=set(), depth=0, max_depth=1, **kwargs)

    with pytest.raises(ValueError, match="INVALID_IDENTITY"):
        schedule()
    assert dispatcher.dispatch_next() is None
    schedule(identities={item.task_id(): item for item in identities})
    assert {dispatcher.dispatch_next() for _ in tasks} == {item.task_id() for item in identities}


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
def test_mfx31_ingest(tmp_path: Path, tasks, batches, reason) -> None:  # AT39, X28
    leases = LeaseStore(tmp_path / "leases.sqlite", lambda: NOW, lambda: 0., lambda _: False, lambda: 0.)
    dispatcher = Dispatcher(leases, LabProbe(), tmp_path / "receipts",
                            {"evidence": (HANDLERS["evidence"], 1, ())}, run_batch=lambda _, data: data)
    enqueued = []

    def enqueue(task, definitions):
        enqueued.append((task, definitions))
        dispatcher.enqueue(task, 1, definitions, ResourceRequest(), DEADLINE)

    rejected = None
    try:
        ingest.enqueue_workflow(tasks, HANDLERS, batches, enqueue=enqueue, origin="source", seen=set(),
                                depth=0, max_depth=1)
    except ValueError as error:
        rejected = str(error)

    assert (rejected, len(enqueued)) == (reason, 0)
    assert dispatcher.dispatch_next() is None


def test_mfx32_canonical_component_join(projection: Projection) -> None:  # X31
    enqueue_workflow = ingest.enqueue_workflow
    batch, views, event, store = prepare(projection)
    raw_ref = store.resolve_source(CTX, batch.source).raw_ref
    receipt_root = projection.root / "dispatch-receipts"
    attempts = []

    def run_batch(_handler: str, payload: bytes) -> bytes:
        index = int(payload)
        attempts.append(index)
        if index == 1 and attempts.count(index) == 1:
            raise OSError("synthetic batch failure")
        return bytes([index]) + store.get(CTX, raw_ref, RANGES[index])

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
    swaps = []
    publication_calls = 0

    def completed(item: TaskSpec) -> bool:
        directory = receipt_root / sha256(item.id.encode()).hexdigest()
        return (directory / "complete").is_file() and len(list(directory.glob("*.batch"))) == item.required_batches

    def joined_ranges(raw: bytes) -> list[tuple[int, int]]:
        pieces = sorted(path.read_bytes() for path in group.glob("*.batch"))
        assert [piece[0] for piece in pieces] == list(range(task.required_batches))
        assert b"".join(piece[1:] for piece in pieces) == raw
        ranges = []
        start = 0
        for piece in pieces:
            end = start + len(piece) - 1
            ranges.append((start, end))
            start = end
        return ranges

    def publish():
        nonlocal publication_calls
        publication_calls += 1
        result = ingest.publish_captured_evidence(
            CTX, event, batch.source, store=store, publisher=projection.publisher,
            lease=projection.claim_publish(event), parser_fp=PARSER,
            parse=joined_ranges, unit_ids=UNIT_IDS, views=views,
        )
        if result.swapped:
            swaps.append(result.generation)
        return result

    def attempt_publication():
        return ingest.publish_after_join((*parents, task), completed=completed, publish=publish)

    assert attempt_publication() is None
    assert (swaps, projection.publisher.current(CTX)) == ([], None)
    dispatcher.dispatch_next()
    before = (len(list(group.glob("*.batch"))), (group / "complete").is_file())
    assert attempt_publication() is None
    assert (swaps, projection.publisher.current(CTX)) == ([], None)
    projection.clock.elapsed += 2
    dispatcher.dispatch_next()
    after = (len(list(group.glob("*.batch"))), (group / "complete").is_file())

    assert (parent_dispatches, before, after, attempts) == (["a", "b", "c"], (2, False), (3, True), [0, 1, 2, 1])
    # Keep the successful child receipts intact while withholding one parent completion.
    assert all(completed(item) for item in (*parents, task))
    pointer = projection.publisher.current(CTX)
    blocked = ingest.publish_after_join(
        (*parents, task), completed=lambda item: item.id != "b" and completed(item), publish=publish,
    )
    assert blocked is None
    assert (publication_calls, projection.publisher.current(CTX)) == (0, pointer)
    result = attempt_publication()
    assert publication_calls == 1
    assert result is not None and result.swapped
    generation = projection.publisher.current(CTX)
    assert swaps == [generation] == [result.generation]
    path = projection.root / "projections" / str(generation) / "lexical.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert not LexicalIndex(db).verify(generation, batch, UNIT_IDS)
