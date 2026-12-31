"""A4 acceptance cases for guarded canonical commits and replay."""

import ctypes
import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, digest
from io import BytesIO
from pathlib import Path
from queue import Empty, Queue
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic

import pytest

from cognia.contracts.ports import CaptureContext, Lease, NotFound, SourceOrigin
from cognia.storage import publish
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.runtime.leases import LeaseStore
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.publication_intent import load_canonical_publication


_ROOT = Path(__file__).resolve().parents[2]
_PYTHON = Path(sys.executable)
_NS = "a4"
_AUTHOR = "submitter"
_REVIEWER = "reviewer"
_SCOPE = "research"
_EPOCH = 7
_EXPIRES = "2099-01-01T00:00:00Z"
_CLOCK = datetime(2030, 1, 1, tzinfo=timezone.utc)
_SIGNER_KEY = b"A4 deterministic fixture signer"
_EFFECT_TABLES = (
    "canonical_revision", "lineage_edge", "commit_audit", "commit_overlay",
    "receipt", "canonical_outbox", "outbox", "proposal", "approval",
)


@pytest.fixture
def commit_path(request):
    yield from _scratch(request)


def _scratch(request):
    try:
        path = request.getfixturevalue("tmp_path")
    except PermissionError:
        configured = os.environ.get("COGNIA_TEST_SCRATCH", "")
        root = Path(configured)
        if not (configured and root.is_absolute() and root.is_dir() and root.resolve() == root):
            pytest.fail("tmp_path denied: set COGNIA_TEST_SCRATCH to an existing scratch folder")
        try:
            scratch = TemporaryDirectory(prefix="a4-", dir=root)
        except OSError as exc:
            pytest.fail(f"tmp_path denied: COGNIA_TEST_SCRATCH is unusable ({type(exc).__name__})")
        with scratch as path:
            yield Path(path)
    else:
        yield path


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _ref(kind, ref_id, revision):
    return {"namespace": _NS, "kind": kind, "id": ref_id, "revision": revision}


def _signature_matches(_signer, approval_digest, signature):
    return compare_digest(signature, digest(_SIGNER_KEY, approval_digest, "sha256"))


def _verify(signer, approval_digest, signature):
    return signer == _REVIEWER and _signature_matches(signer, approval_digest, signature)


def _now():
    return _CLOCK


class _Lane:
    def __init__(self, root):
        from cognia.storage import commit
        from cognia.contracts.ports import AuthorityContext

        self.root = root
        self.commit = commit
        self.ctx = AuthorityContext(_AUTHOR, _NS, (_SCOPE,), None, "owner", _EPOCH)

    def connect(self):
        conn = sqlite3.connect(self.root / "authority.sqlite3", isolation_level=None, timeout=3)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def scheduler(self, *, observe_commits=True, elapsed=lambda: 0.0):
        def committed(task):
            if not observe_commits:
                return False
            rows = self.rows(
                "SELECT a.namespace, a.proposal_id, r.request_digest "
                "FROM commit_audit AS a JOIN receipt AS r USING (namespace, receipt_id) "
                "WHERE a.namespace = ?",
                (_NS,),
            )
            return any(
                execution_task_id(ns, "commit", proposal_id, input_digest=request_digest) == task
                for ns, proposal_id, request_digest in rows
            )

        return LeaseStore(self.root / "tasks.sqlite3", lambda: _CLOCK + timedelta(seconds=elapsed()),
                          lambda: 1.0 + elapsed(), committed, lambda: 0.0)

    def rows(self, sql, params=()):
        with closing(self.connect()) as conn:
            return conn.execute(sql, params).fetchall()

    def effects(self):
        with closing(self.connect()) as conn:
            return tuple(conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in _EFFECT_TABLES)

    def capture(self, name, content):
        store = SQLiteCaptureStore(self.root / "authority.sqlite3")
        ctx = CaptureContext(_AUTHOR, _NS, (_SCOPE,), None)
        raw_ref = store.put(ctx, sha256(content).hexdigest(), BytesIO(content), len(content))
        with store.unit_of_work(ctx) as work:
            ref, _ = work.record_capture(SourceOrigin("file", "test-root", name), raw_ref)
            work.commit()
        return ref

    def stage(self, proposal, base, source, *, claim=None, prior_origins=(), approve=True, projections=()):
        # Provisional fixture encoding for the A2b JSON fields. The signed
        # changes carry their typed lineage and the read set pins source heads.
        if claim is None:
            claim = _ref("knowledge_rev", "claim", base + 1)
        origins = (*prior_origins, source)
        change = [{
            "op": "set_text",
            "target": claim,
            "text": "A single canonical claim",
            "lineage": [{
                "from_ref": _ref("knowledge_rev", claim["id"], base + 1),
                "to_ref": _ref("knowledge_rev", f"support-{origin['id']}", 1),
                "relation": "derived_from",
                "origin_id": origin["id"],
            } for origin in origins],
        }]
        if projections:
            change = [{**change[0], "projection": projection} for projection in projections]
        expected = {f"source_version:{origin['id']}": origin["revision"] for origin in origins}
        if claim["revision"] <= base:
            expected[f"knowledge_rev:{claim['id']}"] = claim["revision"]
        proposal_body = {
            "author_id": _AUTHOR, "namespace": _NS, "changes": change, "expected_revisions": expected,
        }
        proposal_digest = sha256(b"cognia.review.v1\n" + _canonical(proposal_body)).hexdigest()
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO proposal (namespace, proposal_id, base_rev, policy_epoch, read_set_json, "
                "ops_json, digest, state, author, review_scope) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (_NS, proposal, base, _EPOCH, _canonical(expected).decode(), _canonical(change).decode(),
                 proposal_digest, "PENDING_REVIEW", _AUTHOR, _SCOPE),
            )
        if approve:
            self.approve(proposal)

    def approve(self, proposal, *, approval_id=None, revision=1, reviewer=_REVIEWER, decision="APPROVE",
                epoch=_EPOCH, legacy=False, signature=None, issued_at=None, expires_at=_EXPIRES):
        [(proposal_digest,)] = self.rows("SELECT digest FROM proposal WHERE namespace = ? AND proposal_id = ?",
                                         (_NS, proposal))
        body = {"proposal_digest": proposal_digest, "reviewer_id": reviewer, "decision": decision,
                "expires_at": expires_at, "policy_epoch": epoch}
        tag = b"cognia.approval.v1\n"
        fields = "namespace, approval_id, revision, proposal_id, proposal_digest, reviewer, policy_epoch, decision, expires_at"
        values = (_NS, approval_id or f"approval-{proposal}", revision, proposal, proposal_digest,
                  reviewer, epoch, decision, expires_at)
        if issued_at is not None:
            body["issued_at"] = issued_at
            tag = b"cognia.approval.v2\n"
            fields += ", issued_at"
            values += (issued_at,)
        approval_digest = sha256(tag + _canonical(body)).digest()
        if not legacy:
            fields += ", signature"
            values += (signature if signature is not None else digest(_SIGNER_KEY, approval_digest, "sha256"),)
        with closing(self.connect()) as conn:
            conn.execute(f"INSERT INTO approval ({fields}) VALUES ({', '.join('?' for _ in values)})", values)

    def apply(
        self, proposal, key, lease, guard, *, approval_rev=1, verify=_verify, now=_now,
        max_approval_ttl_seconds=None,
    ):
        approval = f"approval-{proposal}"
        request_digest = _request_digest(proposal, approval_rev=approval_rev)
        return self.commit.apply_commit(
            self.ctx, proposal, approval, approval_rev, key, request_digest, lease,
            guard=guard, connect=self.connect, verify=verify, canonicalize=_canonical, now=now,
            max_approval_ttl_seconds=max_approval_ttl_seconds,
        )

    def overlay(self, published_rev):
        return self.commit.read_overlay(self.ctx, published_rev, connect=self.connect)

    def owners(self):
        return self.rows(
            "SELECT proposal_id FROM canonical_revision WHERE namespace = ? AND revision > 1 ORDER BY revision",
            (_NS,),
        )

    def receipts(self):
        return [
            {"request_digest": request_digest, "result": json.loads(result)}
            for request_digest, result in self.rows(
                "SELECT request_digest, result_json FROM receipt WHERE namespace = ?", (_NS,),
            )
        ]


def _baseline(root, *, legacy=False, v5=False):
    lane = _Lane(root)
    SQLiteCaptureStore(root / "authority.sqlite3")
    with closing(lane.connect()) as conn:
        migrate(conn, MIGRATIONS[:2] if legacy else MIGRATIONS[:5])
        if not legacy and not v5:
            migrate(conn, MIGRATIONS)
        conn.execute("INSERT INTO canonical_revision (namespace, revision) VALUES (?, 1)", (_NS,))
    return lane


def _stage_pair(root, *, left_approval=True, legacy=False, v5=False):
    lane = _baseline(root, legacy=legacy, v5=v5)
    left = lane.capture("left", b"first origin")
    right = lane.capture("right", b"second origin")
    lane.stage("left", 1, left, approve=left_approval and not legacy)
    if legacy:
        lane.approve("left", legacy=True)
    with closing(lane.connect()) as conn:
        if legacy:
            migrate(conn, MIGRATIONS)
        conn.execute("INSERT INTO namespace_policy (namespace, policy_epoch) VALUES (?, ?)", (_NS, _EPOCH))
        conn.executemany(
            "INSERT INTO commit_overlay (namespace, canonical_rev, kind, ref_id, ref_rev, effect, scope_id) "
            "VALUES (?, 1, 'knowledge_rev', ?, 1, 'upsert', ?)",
            [(_NS, f"support-{ref['id']}", _SCOPE) for ref in (left, right)],
        )
    lane.stage("right", 1, right)
    return lane, left, right


def _request_digest(proposal, *, approval_rev=1):
    request = {"proposal_id": proposal, "approval_id": f"approval-{proposal}", "approval_rev": approval_rev}
    return sha256(_canonical(request)).hexdigest()


def _claim(scheduler, proposal, *, approval_rev=1):
    task_id = execution_task_id(_NS, "commit", proposal, input_digest=_request_digest(proposal, approval_rev=approval_rev))
    return scheduler.claim(task_id, _CLOCK + timedelta(minutes=5))


def _apply_outcome(lane, proposal, key, lease, guard, **options):
    try:
        lane.apply(proposal, key, lease, guard, **options)
    except ValueError as exc:
        return str(exc)
    return "OK"


def _wait(event):
    if not event.wait(timeout=5):
        pytest.fail("Pre-CAS race latch timed out")


def test_mfx12_race(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    left_lease = _claim(scheduler, "left")
    right_lease = _claim(scheduler, "right")
    left_at_review = Event()
    right_at_guard = Event()

    class ObservedGuard:
        @contextmanager
        def guard(self, lease):
            if lease == right_lease:
                right_at_guard.set()
            with scheduler.guard(lease):
                yield

    def hold_before_cas(signer, approval_digest, signature):
        left_at_review.set()
        _wait(right_at_guard)
        return _verify(signer, approval_digest, signature)

    guard = ObservedGuard()
    with ThreadPoolExecutor(max_workers=2) as threads:
        left = threads.submit(_apply_outcome, lane, "left", "left", left_lease, guard, verify=hold_before_cas)
        _wait(left_at_review)
        right = threads.submit(_apply_outcome, lane, "right", "right", right_lease, guard)
        outcomes = (left.result(timeout=8), right.result(timeout=8))
    assert (outcomes, lane.owners()) == (("OK", "REBASE_REQUIRED"), [("left",)])


def test_mfx12_rebase(commit_path):
    lane, left, right = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    lane.apply("left", "left", _claim(scheduler, "left"), scheduler)
    stale = _apply_outcome(lane, "right", "right", _claim(scheduler, "right"), scheduler)
    (claim,) = lane.overlay(published_rev=1)
    lane.stage("right-rebased", claim["revision"], right, claim=claim, prior_origins=(left,))
    lane.apply("right-rebased", "right-rebased", _claim(scheduler, "right-rebased"), scheduler)
    origins = lane.rows(
        "SELECT DISTINCT origin_id FROM lineage_edge WHERE namespace = ? AND from_kind = 'knowledge_rev' "
        "AND from_id = ? AND from_rev = 3 AND relation = 'derived_from' ORDER BY origin_id", (_NS, "claim"),
    )
    assert (stale, lane.overlay(published_rev=1), origins) == (
        "REBASE_REQUIRED", (_ref("knowledge_rev", "claim", 3),),
        sorted([(left["id"],), (right["id"],)]),
    )


def test_mfx14_effect(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    lane.apply("left", "same-key", lease, scheduler)
    lane.apply("left", "same-key", lease, scheduler)
    assert lane.rows("SELECT canonical_rev FROM canonical_outbox WHERE namespace = ?", (_NS,)) == [(2,)]


def test_apply_commit_enforces_ttl_cap(commit_path):
    lane, _, _ = _stage_pair(commit_path, left_approval=False)
    expires_at = "2030-01-02T00:00:00Z"
    lane.approve("left", issued_at="2029-12-03T00:00:00Z", expires_at=expires_at)
    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    before = lane.effects()
    cap = 7 * 86400

    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        lane.apply("left", "ttl-key", lease, scheduler, max_approval_ttl_seconds=cap)
    assert lane.effects() == before

    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        lane.commit.apply_commit(
            lane.ctx, "left", "approval-left", 1, "ttl-key", _request_digest("left"), lease,
            guard=scheduler, connect=lane.connect, verify=_verify, canonicalize=_canonical, now=_now,
        )
    assert lane.effects() == before

    lane.approve("left", revision=2, issued_at="2029-12-26T00:00:00Z", expires_at=expires_at)
    receipt = lane.apply(
        "left", "ttl-key", _claim(scheduler, "left", approval_rev=2), scheduler,
        approval_rev=2, max_approval_ttl_seconds=cap,
    )
    assert receipt.result["status"] == "OK"
    assert lane.owners() == [("left",)]
    assert lane.rows("SELECT canonical_rev FROM canonical_outbox") == [(2,)]


def test_mfx14_replays_receipt_inserted_during_guard_entry(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler(observe_commits=False)
    lease = _claim(scheduler, "left")
    contender = []

    class ContendedGuard:
        @contextmanager
        def guard(self, lease):
            contender.append(lane.apply("left", "same-key", lease, scheduler))
            with scheduler.guard(lease):
                yield

    replay = lane.apply("left", "same-key", lease, ContendedGuard())
    assert (contender, lane.rows("SELECT canonical_rev FROM canonical_outbox"),
            lane.rows("SELECT state FROM proposal WHERE proposal_id = 'left'")) == ([replay], [(2,)], [("COMMITTED",)])


@pytest.mark.parametrize("approval_id", ["approval-left", "reviewer-later"], ids=["same-id", "same-review"])
def test_mfx10_t3_rejects_superseded_approval(commit_path, approval_id):
    lane, _, _ = _stage_pair(commit_path)
    lane.approve("left", approval_id=approval_id, revision=2, decision="REJECT")
    scheduler = lane.scheduler()
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", "left", _claim(scheduler, "left"), scheduler)
    assert (outcome, lane.effects()) == ("APPROVAL_MISMATCH", before)


@pytest.mark.parametrize("invalid", ["signature", "self-review", "expired", "revoked", "legacy", "digest", "epoch"])
def test_t3_approval_signature(commit_path, invalid):
    lane, _, _ = _stage_pair(commit_path, left_approval=False, legacy=invalid == "legacy")
    if invalid == "digest":
        with closing(lane.connect()) as conn:
            conn.execute("UPDATE proposal SET digest = ? WHERE proposal_id = 'left'",
                         (sha256(b"different reviewed payload").hexdigest(),))
    if invalid != "legacy":
        lane.approve("left", reviewer=_AUTHOR if invalid == "self-review" else _REVIEWER,
                     signature=b"wrong signature" if invalid == "signature" else None,
                     epoch=_EPOCH - 1 if invalid == "epoch" else _EPOCH)
    if invalid == "revoked":
        with closing(lane.connect()) as conn:
            conn.execute("UPDATE approval SET revoked_at = ? WHERE approval_id = 'approval-left'", (_CLOCK.isoformat(),))
    scheduler = lane.scheduler()
    before = lane.effects()
    outcome = _apply_outcome(
        lane, "left", "left", _claim(scheduler, "left"), scheduler,
        now=lambda: datetime.fromisoformat(_EXPIRES) if invalid == "expired" else _CLOCK,
        verify=_signature_matches if invalid == "self-review" else _verify,
    )
    assert (outcome, lane.effects()) == ("APPROVAL_MISMATCH", before)


def test_t3_rejects_withdrawn_proposal(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    with closing(lane.connect()) as conn:
        conn.execute("UPDATE proposal SET state = 'WITHDRAWN' WHERE proposal_id = 'left'")
    scheduler = lane.scheduler()
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", "left", _claim(scheduler, "left"), scheduler)
    assert (outcome, lane.effects()) == ("CONFLICT", before)


@pytest.mark.parametrize("failure", ["constraint", "busy"])
def test_t3_atomic_effects(commit_path, monkeypatch, failure):
    lane, _, _ = _stage_pair(commit_path)
    connect = lane.connect

    def no_busy_wait():
        conn = connect()
        conn.execute("PRAGMA busy_timeout = 0")
        return conn

    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    with closing(connect()) as blocker:
        if failure == "constraint":
            blocker.execute("CREATE TRIGGER reject_outbox BEFORE INSERT ON canonical_outbox "
                            "BEGIN SELECT RAISE(ABORT, 'fixture rejects outbox'); END")
        else:
            monkeypatch.setattr(lane, "connect", no_busy_wait)
            blocker.execute("BEGIN IMMEDIATE")
        before = lane.effects()
        outcome = _apply_outcome(lane, "left", "left", lease, scheduler)
    assert (outcome, lane.effects()) == ("CONFLICT" if failure == "constraint" else "TIMEOUT", before)


def test_t3_propagates_missing_migration_error(commit_path):
    lane = _baseline(commit_path, legacy=True)
    scheduler = lane.scheduler(observe_commits=False)
    lease = _claim(scheduler, "left")
    with pytest.raises(sqlite3.OperationalError, match="no such table: namespace_policy"):
        lane.apply("left", "left", lease, scheduler)


@pytest.mark.parametrize("statement", [
    "UPDATE namespace_policy SET policy_epoch = 1",
    "DELETE FROM namespace_policy",
    "INSERT OR REPLACE INTO namespace_policy VALUES ('a4', 1)",
], ids=["decrease", "delete", "replace"])
def test_t3_policy_epoch_cannot_reopen_history(commit_path, statement):
    lane, _, _ = _stage_pair(commit_path)
    with closing(lane.connect()) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)
    assert lane.rows("SELECT policy_epoch FROM namespace_policy") == [(_EPOCH,)]


def test_mfx15_change(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    original = lane.apply("left", "same-key", _claim(scheduler, "left"), scheduler)
    changed = _apply_outcome(lane, "right", "same-key", _claim(scheduler, "right"), scheduler)
    assert (changed, lane.receipts()) == ("CONFLICT", [asdict(original)])


def test_x05_source(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    lane.capture("left", b"changed after review")
    scheduler = lane.scheduler()
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", "left", _claim(scheduler, "left"), scheduler)
    assert (outcome, lane.effects()) == ("CONFLICT", before)


def test_at42_guard(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    scheduler.cancel(lease.task)
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", "left", lease, scheduler)
    assert (outcome, lane.effects()) == ("CANCELLED", before)


_CHILD = """
import cognia
from pathlib import Path
import sys
test_file = Path(sys.argv[1]).resolve()
assert Path(cognia.__file__).resolve().is_relative_to(test_file.parents[2] / "src")
print("IMPORT_ROOT_OK", flush=True)

import runpy
helpers = runpy.run_path(str(test_file))
helpers["_commit_then_hold_reply"](Path(sys.argv[2]))
"""


def _commit_then_hold_reply(root):
    import sys

    lane = _Lane(root)
    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    result = lane.apply("left", "crash-key", lease, scheduler)
    if lane.receipts() != [asdict(result)]:
        raise RuntimeError("Commit returned before the receipt was visible on a new connection")
    ack = {"lease": asdict(lease), "stored": asdict(result)}
    print(json.dumps(ack, default=datetime.isoformat), file=sys.stderr, flush=True)
    if sys.stdin.buffer.read(1) == b"R":
        print(json.dumps(asdict(result)), flush=True)


def _require_ntfs(path):
    if os.name != "nt" or not _PYTHON.is_file():
        pytest.skip("NOT_RUN: crash test requires Windows and the specified interpreter")
    kernel = ctypes.windll.kernel32
    volume = ctypes.create_unicode_buffer(32768)
    filesystem = ctypes.create_unicode_buffer(32)
    if not kernel.GetVolumePathNameW(str(path.resolve()), volume, len(volume)) or not kernel.GetVolumeInformationW(
        volume, None, 0, None, None, None, filesystem, len(filesystem),
    ) or filesystem.value.upper() != "NTFS":
        pytest.skip("NOT_RUN: crash database requires a verified NTFS volume")


def _read_ack(pipe, deadline, description):
    result = Queue(maxsize=1)
    Thread(target=lambda: result.put(pipe.readline()), daemon=True).start()
    try:
        line = result.get(timeout=max(0, deadline - monotonic()))
    except Empty:
        pytest.fail(f"Timed out waiting for {description}")
    return line.strip()


@pytest.mark.live
def test_mfx14_crash(commit_path):
    _require_ntfs(commit_path)
    lane, _, _ = _stage_pair(commit_path)
    deadline = monotonic() + 30
    try:
        child = subprocess.Popen(
            [str(_PYTHON), "-c", _CHILD, str(Path(__file__).resolve()), str(lane.root)],
            cwd=_ROOT, env={**os.environ, "PYTHONPATH": (_ROOT / "src").as_posix()},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    except PermissionError as exc:
        pytest.skip(f"NOT_RUN: specified child interpreter denied ({exc})")
    with child:
        try:
            if _read_ack(child.stdout, deadline - 5, "import root ACK") != "IMPORT_ROOT_OK":
                pytest.skip("NOT_RUN: child did not acknowledge the required import root")
            raw_ack = _read_ack(child.stderr, deadline - 5, "durable commit ACK")
            if not raw_ack:
                pytest.fail("Child exited before the durable commit ACK")
            try:
                ack = json.loads(raw_ack)
            except json.JSONDecodeError:
                pytest.fail(f"Child failed before it acknowledged durable commit: {raw_ack}")
            if child.poll() is not None:
                pytest.fail("Child exited before the parent could kill it ahead of reply")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=max(0, deadline - monotonic()))

    lease_fields = ack["lease"]
    for field in ("expires_utc", "deadline_utc"):
        lease_fields[field] = datetime.fromisoformat(lease_fields[field])
    reopened = _Lane(commit_path)
    replay = reopened.apply("left", "crash-key", Lease(**lease_fields), reopened.scheduler())
    assert (asdict(replay), reopened.receipts()) == (ack["stored"], [ack["stored"]])


def test_imp17_commit_rejects_raw_proposal_id_lease(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    raw_lease = scheduler.claim("left", _CLOCK + timedelta(minutes=5))
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", "raw-key", raw_lease, scheduler)
    assert (outcome, lane.effects()) == ("DENIED", before)


@pytest.mark.parametrize("fault", ["multiple", "malformed", "missing-key"])
def test_imp17_commit_rejects_invalid_projections_without_receipt_or_outbox(commit_path, fault):
    lane, source, _ = _stage_pair(commit_path)
    hashes = {name: sha256(name.encode()).hexdigest() for name in ("lexical", "wiki.md", "dense.bin")}
    if fault == "malformed":
        hashes["lexical"] = "z" * 64
    if fault == "missing-key":
        del hashes["wiki.md"]
    projection = {"source_id": source["id"], "hashes": hashes}
    projections = (projection, projection) if fault == "multiple" else (projection,)
    lane.stage("invalid", 1, source, projections=projections)
    scheduler = lane.scheduler()
    before = lane.effects()

    outcome = _apply_outcome(lane, "invalid", "invalid", _claim(scheduler, "invalid"), scheduler)

    assert outcome == "APPROVAL_MISMATCH"
    assert lane.effects() == before


def test_imp3_v5_watermark_baseline(commit_path, monkeypatch):
    lane, source, _ = _stage_pair(commit_path, v5=True)
    with closing(lane.connect()) as db, db:
        digest, = db.execute("SELECT digest FROM proposal WHERE proposal_id='left'").fetchone()
        db.execute("INSERT INTO canonical_revision(namespace, revision, proposal_id) VALUES (?, 2, 'left')", (_NS,))
        db.execute("""INSERT INTO receipt(namespace, receipt_id, actor, operation, idempotency_key,
                      request_digest, result_json) VALUES (?, 'old', ?, 'apply_commit', 'old', ?, '{}')""",
                   (_NS, _AUTHOR, _request_digest("left")))
        db.execute("""INSERT INTO commit_audit(namespace, canonical_rev, proposal_id, proposal_digest,
                      approval_id, approval_rev, actor, policy_epoch, receipt_id, disposition)
                      VALUES (?, 2, 'left', ?, 'approval-left', 1, ?, ?, 'old', 'apply')""",
                   (_NS, digest, _AUTHOR, _EPOCH))
        db.execute("INSERT INTO canonical_outbox(namespace, canonical_rev, event_type, target, digest) "
                   "VALUES (?, 2, 'CANONICAL_COMMITTED', 'left', ?)", (_NS, digest))
        db.execute("INSERT INTO publication_generation VALUES (?, 'legacy', 2, 7, 1, 1, '{}')", (_NS,))
        db.execute("INSERT INTO publication_pointer VALUES (?, 'legacy')", (_NS,))
        migrate(db, MIGRATIONS)
    lane.stage("next", 2, source)
    scheduler = lane.scheduler()
    lane.apply("next", "next", _claim(scheduler, "next"), scheduler)

    def resolve(ctx, rev):
        return load_canonical_publication(ctx, rev, connect=lane.connect)

    with pytest.raises(NotFound):
        resolve(lane.ctx, 2)
    assert resolve(lane.ctx, 3).binding is None
    publisher = publish.Publisher(
        registered_roots={(_NS, "root"): commit_path}, root_id="root", lease_guard=scheduler,
        current_epoch=lambda: _EPOCH, visible_refs=lambda ctx, refs: refs, visibility_guard=nullcontext,
        now=_now, canonical_authority=resolve,
    )
    monkeypatch.setattr(publisher, "current", lambda ctx: "legacy")
    monkeypatch.setattr(publisher, "_root", lambda ctx: commit_path)
    monkeypatch.setattr(publish, "_connect", lambda *a, **kw: closing(lane.connect()))
    assert publisher.canonical_watermark(lane.ctx) == 3


def test_imp3_v5_commit_without_projection(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    result = lane.apply("left", "upgrade", _claim(scheduler, "left"), scheduler)
    assert lane.rows("SELECT canonical_rev, binding_json FROM publication_intent") == [(2, "null")]
    authority = load_canonical_publication(lane.ctx, 2, connect=lane.connect)
    assert authority.event.receipt == result and authority.binding is None


def test_imp3_mfx14_one_intent_per_commit_after_100_lost_replies(commit_path, monkeypatch):
    class Interrupted(BaseException):
        pass

    class InterruptCommit(sqlite3.Connection):
        def __exit__(self, kind, value, traceback):
            if kind is None and self.in_transaction:
                if after_commit:
                    super().__exit__(kind, value, traceback)
                raise Interrupted
            return super().__exit__(kind, value, traceback)

    def connect():
        db = sqlite3.connect(commit_path / "authority.sqlite3", isolation_level=None, factory=InterruptCommit)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    lane, source, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    hashes = {name: sha256(name.encode()).hexdigest() for name in ("lexical", "wiki.md", "dense.bin")}
    projection = {"source_id": source["id"], "hashes": hashes}
    committed = []
    for base in range(1, 101):
        proposal = f"intent-{base}"
        lane.stage(proposal, base, source, claim=_ref("knowledge_rev", proposal, base + 1),
                   projections=(projection,) if base % 2 else ())
        lease = _claim(scheduler, proposal)
        for after_commit in (False, True):
            with monkeypatch.context() as patch:
                patch.setattr(lane, "connect", connect)
                with pytest.raises(Interrupted):
                    lane.apply(proposal, proposal, lease, scheduler)
            lane = _Lane(commit_path)
            # Only the authority connection was interrupted. Its scheduler still holds the lease.
            for table in ("publication_intent", "receipt", "commit_audit", "canonical_outbox"):
                assert lane.rows(f"SELECT count(*) FROM {table}") == [(base - 1 + int(after_commit),)]
        committed.append((proposal, lease))

    # No reply escaped either interruption. Recover exclusively from durable state.
    reopened = _Lane(commit_path)
    recovered_scheduler = reopened.scheduler()
    receipts = reopened.rows("SELECT idempotency_key, request_digest, result_json FROM receipt ORDER BY rowid")
    expected = {key: (request_digest, json.loads(result)) for key, request_digest, result in receipts}
    for proposal, lease in committed:
        replay = reopened.apply(proposal, proposal, lease, recovered_scheduler)
        assert (replay.request_digest, replay.result) == expected[proposal]
    assert len(receipts) == 100
    assert reopened.rows("SELECT idempotency_key, request_digest, result_json FROM receipt ORDER BY rowid") == receipts
    assert reopened.rows("SELECT canonical_rev FROM canonical_outbox ORDER BY canonical_rev") == [
        (revision,) for revision in range(2, 102)
    ]
    assert reopened.rows("SELECT name FROM sqlite_schema WHERE type = 'table' AND name = 'publication_intent'"), (
        "T3 did not persist a canonical intent table"
    )
    assert reopened.rows("SELECT canonical_rev FROM publication_intent ORDER BY canonical_rev") == [
        (revision,) for revision in range(2, 102)
    ]
    for revision in range(2, 102, 2):
        publication = load_canonical_publication(reopened.ctx, revision, connect=reopened.connect)
        assert publication.event.receipt.result == expected[f"intent-{revision - 1}"][1]
        assert publication.binding is not None
        assert publication.binding["source"] == source and publication.binding["hashes"] == hashes


def test_imp3_historical_idempotency_response_remains_byte_for_byte(commit_path):
    lane, _, _ = _stage_pair(commit_path, v5=True)
    original_lease = _claim(lane.scheduler(), "left")
    legacy = {"status": "OK", "data": {"canonical_rev": 2, "receipt_ref": _ref("receipt", "legacy", 1)}}
    encoded = json.dumps(legacy, indent=2)
    request_digest = _request_digest("left")
    with closing(lane.connect()) as conn, conn:
        proposal_digest, = conn.execute(
            "SELECT digest FROM proposal WHERE namespace = ? AND proposal_id = 'left'", (_NS,),
        ).fetchone()
        conn.execute(
            "INSERT INTO canonical_revision(namespace, revision, proposal_id) VALUES (?, 2, 'left')", (_NS,),
        )
        conn.execute(
            "INSERT INTO receipt(namespace, receipt_id, actor, operation, idempotency_key, request_digest, result_json) "
            "VALUES (?, 'legacy', ?, 'apply_commit', 'old-key', ?, ?)",
            (_NS, _AUTHOR, request_digest, encoded),
        )
        conn.execute(
            "INSERT INTO commit_audit(namespace, canonical_rev, proposal_id, proposal_digest, approval_id, "
            "approval_rev, actor, policy_epoch, receipt_id, disposition) "
            "VALUES (?, 2, 'left', ?, 'approval-left', 1, ?, ?, 'legacy', 'apply')",
            (_NS, proposal_digest, _AUTHOR, _EPOCH),
        )
        conn.execute(
            "INSERT INTO canonical_outbox(namespace, canonical_rev, event_type, target, digest) "
            "VALUES (?, 2, 'CANONICAL_COMMITTED', 'left', ?)", (_NS, proposal_digest),
        )
        conn.execute(
            "UPDATE proposal SET state = 'COMMITTED' WHERE namespace = ? AND proposal_id = 'left'", (_NS,),
        )
        # Capture the real v5 state before invoking the registered v6 migration.
        receipt_bytes_sql = "SELECT CAST(result_json AS BLOB) FROM receipt WHERE namespace = ?"
        historical_bytes = conn.execute(receipt_bytes_sql, (_NS,)).fetchall()
        assert historical_bytes == [(encoded.encode(),)]
        migrate(conn, MIGRATIONS)

    pre_replay = lane.effects()
    assert lane.rows("SELECT canonical_rev FROM publication_intent WHERE namespace = ?", (_NS,)) == []
    assert lane.rows("SELECT canonical_rev FROM publication_baseline WHERE namespace = ?", (_NS,)) == [(1,), (2,)]

    # Reopening a new lane re-reads the migrated database, as a process restart would.
    reopened = _Lane(commit_path)
    scheduler = reopened.scheduler()
    reopened_bytes = reopened.rows(receipt_bytes_sql, (_NS,))
    assert reopened_bytes == historical_bytes
    audit_before = reopened.rows(
        "SELECT canonical_rev, proposal_id, proposal_digest, approval_id, approval_rev, actor, policy_epoch, "
        "receipt_id, disposition FROM commit_audit WHERE namespace = ?", (_NS,),
    )
    outbox_before = reopened.rows(
        "SELECT canonical_rev, event_type, target, digest FROM canonical_outbox WHERE namespace = ?", (_NS,),
    )
    intents_before = reopened.rows(
        "SELECT canonical_rev FROM publication_intent WHERE namespace = ? ORDER BY canonical_rev", (_NS,),
    )
    publication_before = reopened.effects()

    # Retry with the original lease after the durable commit, as in crash recovery.
    replay = reopened.apply("left", "old-key", original_lease, scheduler)

    assert (replay.request_digest, replay.result) == (request_digest, legacy)
    assert reopened.rows(receipt_bytes_sql, (_NS,)) == historical_bytes
    assert reopened.rows(
        "SELECT canonical_rev, proposal_id, proposal_digest, approval_id, approval_rev, actor, policy_epoch, "
        "receipt_id, disposition FROM commit_audit WHERE namespace = ?", (_NS,),
    ) == audit_before
    assert reopened.rows(
        "SELECT canonical_rev, event_type, target, digest FROM canonical_outbox WHERE namespace = ?", (_NS,),
    ) == outbox_before
    assert reopened.rows(
        "SELECT canonical_rev FROM publication_intent WHERE namespace = ? ORDER BY canonical_rev", (_NS,),
    ) == intents_before == []
    assert reopened.effects() == publication_before == pre_replay
    assert reopened.rows(
        "SELECT canonical_rev FROM publication_intent WHERE namespace = ? AND canonical_rev = 2", (_NS,),
    ) == []
    with pytest.raises(NotFound):
        load_canonical_publication(reopened.ctx, 2, connect=reopened.connect)


def test_imp3_canonical_intent_is_atomic_and_immutable(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    assert lane.rows("SELECT name FROM sqlite_schema WHERE type='table' AND name='publication_intent'"), (
        "T3 did not persist a canonical intent table"
    )
    scheduler = lane.scheduler()
    lease = _claim(scheduler, "left")
    before = lane.effects()
    with closing(lane.connect()) as conn:
        conn.execute("CREATE TRIGGER reject_intent BEFORE INSERT ON publication_intent "
                     "BEGIN SELECT RAISE(ABORT, 'fixture rejects intent'); END")
        assert _apply_outcome(lane, "left", "atomic", lease, scheduler) == "CONFLICT"
        assert lane.effects() == before
        assert not lane.rows("SELECT 1 FROM publication_intent")
        conn.execute("DROP TRIGGER reject_intent")

    lane.apply("left", "atomic", lease, scheduler)
    stored = lane.rows("SELECT * FROM publication_intent")
    assert len(stored) == 1
    with closing(lane.connect()) as conn:
        for statement in ("UPDATE publication_intent SET canonical_rev = 100", "DELETE FROM publication_intent"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement)
    assert lane.rows("SELECT * FROM publication_intent") == stored


@pytest.mark.parametrize("foreign", ["publish-stage", "repair-stage", "other-namespace", "other-target", "other-digest"])
def test_imp17_commit_rejects_foreign_stage_and_namespace_leases(commit_path, foreign):
    lane, _, _ = _stage_pair(commit_path)
    scheduler = lane.scheduler()
    req_digest = _request_digest("left")
    if foreign == "publish-stage":
        task_id = execution_task_id(_NS, "publish", "left", revision=2, input_digest=req_digest)
    elif foreign == "repair-stage":
        task_id = execution_task_id(_NS, "repair", "left", revision=2, input_digest=req_digest)
    elif foreign == "other-namespace":
        task_id = execution_task_id("other-ns", "commit", "left", input_digest=req_digest)
    elif foreign == "other-target":
        task_id = execution_task_id(_NS, "commit", "right", input_digest=req_digest)
    else:
        task_id = execution_task_id(_NS, "commit", "left", input_digest=sha256(b"other").hexdigest())
    foreign_lease = scheduler.claim(task_id, _CLOCK + timedelta(minutes=5))
    before = lane.effects()
    outcome = _apply_outcome(lane, "left", f"foreign-{foreign}", foreign_lease, scheduler)
    assert (outcome, lane.effects()) == ("DENIED", before)


def test_imp17_commit_preserves_business_identity_and_mfx13_mfx14(commit_path):
    lane, _, _ = _stage_pair(commit_path)
    elapsed = 0.0
    scheduler = lane.scheduler(elapsed=lambda: elapsed)
    req_digest = _request_digest("left")
    stale_commit = scheduler.claim(
        execution_task_id(_NS, "commit", "left", input_digest=req_digest), _CLOCK + timedelta(minutes=5),
    )
    elapsed = (stale_commit.expires_utc - _CLOCK).total_seconds() + 1
    publish_lease = scheduler.claim(
        execution_task_id(_NS, "publish", "left", revision=2, input_digest=req_digest), _CLOCK + timedelta(minutes=5),
    )
    repair_lease = scheduler.claim(
        execution_task_id(_NS, "repair", "left", revision=2, input_digest=req_digest), _CLOCK + timedelta(minutes=5),
    )
    assert scheduler.recover() == (stale_commit.task,)
    fresh_commit = _claim(scheduler, "left")
    assert fresh_commit.fence > stale_commit.fence
    before = lane.effects()
    late_outcome = _apply_outcome(lane, "left", "imp17-key", stale_commit, scheduler)
    assert (late_outcome, lane.effects()) == ("CANCELLED", before)
    first = lane.apply("left", "imp17-key", fresh_commit, scheduler)
    committed = lane.effects()
    replay = lane.apply("left", "imp17-key", fresh_commit, scheduler)
    assert lane.effects() == committed != before
    assert len(lane.receipts()) == 1

    with scheduler.guard(publish_lease):
        publish_guarded = True
    with scheduler.guard(repair_lease):
        repair_guarded = True

    outbox_rows = lane.rows(
        "SELECT canonical_rev, target FROM canonical_outbox WHERE namespace = ?", (_NS,),
    )
    audit_rows = lane.rows(
        "SELECT proposal_id FROM commit_audit WHERE namespace = ?", (_NS,),
    )
    assert (first == replay, outbox_rows, audit_rows, publish_guarded, repair_guarded) == (
        True, [(2, "left")], [("left",)], True, True,
    )


@pytest.mark.parametrize("configured", [None, "relative", "missing", "file", "usable"])
def test_a_denied_tmp_path_uses_only_a_usable_configured_scratch(tmp_path, monkeypatch, configured):
    class Denied:
        def getfixturevalue(self, name):
            raise PermissionError(name)

    (tmp_path / "file").write_bytes(b"")
    (tmp_path / "usable").mkdir()
    value = {None: None, "relative": "relative"}.get(configured, str(tmp_path / str(configured)))
    if value is None:
        monkeypatch.delenv("COGNIA_TEST_SCRATCH", raising=False)
    else:
        monkeypatch.setenv("COGNIA_TEST_SCRATCH", value)
    scratch = _scratch(Denied())
    if configured != "usable":
        with pytest.raises(pytest.fail.Exception, match="COGNIA_TEST_SCRATCH"):
            next(scratch)
        return
    assert next(scratch).parent == tmp_path / "usable"
    scratch.close()
    assert not list((tmp_path / "usable").iterdir())
