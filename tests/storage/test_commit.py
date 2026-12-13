"""A4 acceptance cases for guarded canonical commits and replay."""

import ctypes
import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, digest
from io import BytesIO
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic

import pytest

from cognia.contracts.ports import CaptureContext, Lease, SourceOrigin
from cognia.runtime.leases import LeaseStore
from cognia.storage.authority import authority_migration
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.migrations import migrate


_ROOT = Path("D:/Engram2/workspace/cognia/.worktrees/a4-commit")
_PYTHON = Path("D:/Engram2/workspace/cognia/.venv/Scripts/python.exe")
_SCRATCH = Path("D:/Engram2/_sys/data/temp/peerhub-ask-be637010d1ca4a75a608e08d3da25283")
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
    try:
        path = request.getfixturevalue("tmp_path")
    except PermissionError:
        try:
            scratch = TemporaryDirectory(prefix="a4-", dir=_SCRATCH)
        except OSError as exc:
            pytest.skip(f"NOT_RUN: tmp_path denied and A4 scratch unavailable ({exc})")
        with scratch as path:
            yield Path(path)
    else:
        yield path


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _ref(kind, ref_id, revision):
    return {"namespace": _NS, "kind": kind, "id": ref_id, "revision": revision}


def _verify(signer, approval_digest, signature):
    return signer == _REVIEWER and compare_digest(signature, digest(_SIGNER_KEY, approval_digest, "sha256"))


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

    def scheduler(self):
        def committed(task):
            return bool(self.rows(
                "SELECT 1 FROM commit_audit WHERE namespace = ? AND proposal_id = ?", (_NS, task),
            ))

        return LeaseStore(self.root / "tasks.sqlite3", lambda: _CLOCK, lambda: 1.0, committed, lambda: 0.0)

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

    def stage(self, proposal, base, source, *, claim=None, prior_origins=()):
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
        expected = {f"source_version:{origin['id']}": origin["revision"] for origin in origins}
        if claim["revision"] <= base:
            expected[f"knowledge_rev:{claim['id']}"] = claim["revision"]
        proposal_body = {
            "author_id": _AUTHOR, "namespace": _NS, "changes": change, "expected_revisions": expected,
        }
        proposal_digest = sha256(b"cognia.review.v1\n" + _canonical(proposal_body)).hexdigest()
        approval_body = {
            "proposal_digest": proposal_digest, "reviewer_id": _REVIEWER, "decision": "APPROVE",
            "expires_at": _EXPIRES, "policy_epoch": _EPOCH,
        }
        approval_digest = sha256(b"cognia.approval.v1\n" + _canonical(approval_body)).digest()
        signature = digest(_SIGNER_KEY, approval_digest, "sha256")
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO proposal (namespace, proposal_id, base_rev, policy_epoch, read_set_json, "
                "ops_json, digest, state, author, review_scope) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (_NS, proposal, base, _EPOCH, _canonical(expected).decode(), _canonical(change).decode(),
                 proposal_digest, "PENDING_REVIEW", _AUTHOR, _SCOPE),
            )
            conn.execute(
                "INSERT INTO approval (namespace, approval_id, revision, proposal_id, proposal_digest, "
                "reviewer, policy_epoch, decision, expires_at, signature) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?)",
                (_NS, f"approval-{proposal}", proposal, proposal_digest, _REVIEWER, _EPOCH,
                 "APPROVE", _EXPIRES, signature),
            )

    def apply(self, proposal, key, lease, guard, *, verify=_verify):
        approval = f"approval-{proposal}"
        request = {"proposal_id": proposal, "approval_id": approval, "approval_rev": 1}
        request_digest = sha256(_canonical(request)).hexdigest()
        return self.commit.apply_commit(
            self.ctx, proposal, approval, 1, key, request_digest, lease,
            guard=guard, connect=self.connect, verify=verify, canonicalize=_canonical,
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


def _baseline(root):
    lane = _Lane(root)
    SQLiteCaptureStore(root / "authority.sqlite3")
    with closing(lane.connect()) as conn:
        migrate(conn, (authority_migration(1), lane.commit.commit_migration(2)))
        conn.execute("INSERT INTO namespace_policy (namespace, policy_epoch) VALUES (?, ?)", (_NS, _EPOCH))
        conn.execute("INSERT INTO canonical_revision (namespace, revision) VALUES (?, 1)", (_NS,))
    return lane


def _stage_pair(root):
    lane = _baseline(root)
    left = lane.capture("left", b"first origin")
    right = lane.capture("right", b"second origin")
    with closing(lane.connect()) as conn:
        conn.executemany(
            "INSERT INTO commit_overlay (namespace, canonical_rev, kind, ref_id, ref_rev, effect) "
            "VALUES (?, 1, 'knowledge_rev', ?, 1, 'upsert')",
            [(_NS, f"support-{ref['id']}") for ref in (left, right)],
        )
    lane.stage("left", 1, left)
    lane.stage("right", 1, right)
    return lane, left, right


def _claim(scheduler, proposal):
    return scheduler.claim(proposal, _CLOCK + timedelta(minutes=5))


def _apply_outcome(lane, proposal, key, lease, guard, *, verify=_verify):
    try:
        lane.apply(proposal, key, lease, guard, verify=verify)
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
assert Path(cognia.__file__).resolve().is_relative_to(
    Path("D:/Engram2/workspace/cognia/.worktrees/a4-commit/src").resolve()
)
print("IMPORT_ROOT_OK", flush=True)

import runpy
import sys
helpers = runpy.run_path(sys.argv[1])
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
