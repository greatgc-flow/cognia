import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event, Lock
from unittest.mock import Mock

import pytest

from cognia.application.ingest import EvidenceWorkflow
from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.ports import AuthorityContext, CaptureEvent, Lease, NotFound, RefV1, StoredResult
from cognia.domain.anchors import make_anchor, resolve_anchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.runtime.leases import LeaseStore
from cognia.storage import deny, publish
from cognia.storage.generation import snapshot
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.registered_roots import RegisteredRoots

from . import test_deny as a5
from .test_migrations import add_newer_step, committed, crash_after_newer_step, ledger_files


CTX = AuthorityContext("owner", "fixture", ("lab",), None, "owner", 7)
ROOT_ID = "synthetic-publish"
NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
DEADLINE = NOW + timedelta(minutes=5)
PARSER = sha256(b"fixture parser").hexdigest()


class Interrupted(RuntimeError):
    pass


def interrupt() -> None:
    raise Interrupted("injected publication interruption")


@dataclass
class Lab:
    root: Path
    leases: LeaseStore
    epoch: int = CTX.policy_epoch
    applied_checkpoint: int = 0
    ledger_checkpoint: int = 0
    before_guard_exit: Callable[[], None] | None = None
    ledger_guard: Lock = field(default_factory=Lock)

    def advance_ledger(self) -> None:
        with self.ledger_guard:
            self.ledger_checkpoint += 1

    @contextmanager
    def freeze_visibility(self) -> Iterator[None]:
        with self.ledger_guard:
            yield

    def visible(self, ctx: AuthorityContext, refs: tuple[RefV1, ...]) -> tuple[RefV1, ...]:
        # Synthetic A5 seam for a single intersecting ledger partition.
        if ctx.policy_epoch != self.epoch or self.ledger_checkpoint != self.applied_checkpoint:
            return ()
        return refs

    @contextmanager
    def guard(self, lease: Lease) -> Iterator[None]:
        with self.leases.guard(lease):
            yield
            if self.before_guard_exit is not None:
                self.before_guard_exit()

    def open(self, *, trusted=True, source_id="S1", pending=False, sources=None, parts=None, now=lambda: NOW):
        def resolve(ctx, revision):
            if sources is not None and revision not in sources:
                raise NotFound("Unknown synthetic revision")
            owner = source_id if sources is None else sources[revision]
            event, _ = inputs(revision, source_id=owner, pending=pending,
                              parts=None if parts is None else parts[revision])
            return publish.CanonicalPublication(event, event.receipt.result["data"]["publication"])

        return publish.Publisher(
            registered_roots={(CTX.namespace, ROOT_ID): self.root},
            root_id=ROOT_ID,
            lease_guard=self,
            current_epoch=lambda: self.epoch,
            visible_refs=self.visible,
            visibility_guard=self.freeze_visibility,
            now=now,
            canonical_authority=resolve if trusted else None,
        )


@pytest.fixture
def lab(publication_root: Path) -> Lab:
    root = publication_root
    marker = b"synthetic lab root\n"
    (root / ".cognia-root").write_bytes(marker)
    roots = RegisteredRoots({(CTX.namespace, ROOT_ID): root})
    if roots.read(CTX, ROOT_ID, ".cognia-root", len(marker) + 1) != marker:
        raise RuntimeError("Synthetic root marker could not be verified")
    leases = LeaseStore(root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    return Lab(root, leases)


def inputs(revision: int, *, poison: bool = False, source_id: str = "S1", pending: bool = False,
           namespace: str = CTX.namespace, parts: tuple[tuple[str, bytes], ...] | None = None):
    proposal = f"proposal-{source_id}-{revision}"
    source: RefV1 = {"namespace": namespace, "kind": "source_version", "id": source_id, "revision": revision}
    if parts is None:
        parts = (("first", f"revision {revision}\n".encode()), ("second", b"second unit\n"))
    raw = b"".join(body for _, body in parts)
    if pending:
        spans = [PrimarySpan(0, len(raw), sha256(raw).hexdigest(), "pending", None)]
        unit_ids = {}
    else:
        spans = []
        unit_ids = {}
        start = 0
        for unit_id, body in parts:
            end = start + len(body)
            anchor = make_anchor(source, raw, start, end, PARSER)
            spans.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
            unit_ids[start] = unit_id
            start = end
    wiki = f"# Revision {revision}\n".encode()
    dense = f"synthetic dense view {revision}\n".encode()
    hashes = {"wiki.md": sha256(wiki).hexdigest(), "dense.bin": sha256(dense).hexdigest()}
    digest = sha256(proposal.encode()).hexdigest()
    lexical = json.dumps({"raw_hash": sha256(raw).hexdigest(), "parser_fp": PARSER,
                          "units": sorted(unit_ids.items()), "spans": [
                              [s.start_byte, s.end_byte, s.quote_hash, s.disposition, s.anchor] for s in spans
                          ]}, sort_keys=True, separators=(",", ":"))
    t3 = StoredResult(
        sha256(f"apply {proposal}".encode()).hexdigest(),
        {"status": "OK", "data": {"canonical_rev": revision, "receipt_ref": {
            "namespace": namespace, "kind": "receipt", "id": f"receipt-{source_id}-{revision}", "revision": 1,
        }, "publication": {"target": proposal, "proposal_digest": digest, "source": source.copy(),
                           "hashes": {**hashes, "lexical": sha256(lexical.encode()).hexdigest()}}}},
    )
    event = publish.OutboxEvent(namespace, revision, "CANONICAL_COMMITTED", proposal, digest, t3)
    evidence = publish.EvidenceReceipt(
        batch=SpanBatch(source, PARSER, tuple(spans), {}),
        raw=raw,
        unit_ids=unit_ids,
        files={"wiki.md": wiki, "dense.bin": dense},
        hashes=hashes | ({"dense.bin": sha256(b"bad").hexdigest()} if poison else {}),
    )
    return event, evidence


def _claim_publish(leases: LeaseStore, event: publish.OutboxEvent) -> Lease:
    task_id = execution_task_id(
        event.namespace,
        "publish",
        event.target,
        revision=event.canonical_rev,
        input_digest=event.digest,
    )
    return leases.claim(task_id, DEADLINE)


def seed_prior(publisher, lab: Lab) -> str:
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    publisher.publish(CTX, event, evidence, expected=None, lease=lease)
    return staged.generation


@pytest.mark.parametrize("receipt_kind", ["self-consistent", "legacy"])
def test_imp3_publish_rejects_receipt_without_durable_authority(lab: Lab, receipt_kind: str) -> None:
    publisher = lab.open(trusted=False)
    event, evidence = inputs(1)
    if receipt_kind == "legacy":
        data = dict(event.receipt.result["data"])
        del data["publication"]
        event = replace(event, receipt=StoredResult(event.receipt.request_digest, {"status": "OK", "data": data}))
    lease = _claim_publish(lab.leases, event)

    rejected, = publisher.process(CTX, [(event, evidence, lease)])

    assert not rejected.swapped
    assert publisher.current(CTX) is None


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm", ""])
@pytest.mark.parametrize("vanishes", [True, False])
def test_imp17_stage_tolerates_only_vanished_sqlite_sidecars(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, suffix: str, vanishes: bool,
) -> None:
    candidate = lab.root / ("publication.sqlite" + suffix)
    candidate.touch(exist_ok=False)
    private = publish._private
    checked = False

    def check(path: Path, *, directory: bool, ancestor: bool = False) -> bool:
        nonlocal checked
        if path == candidate:
            checked = True
            if vanishes:
                path.unlink()
                raise FileNotFoundError
            return False
        return private(path, directory=directory, ancestor=ancestor)

    monkeypatch.setattr(publish, "_private", check)
    publisher = lab.open()
    if suffix and vanishes:
        assert publisher.stage(CTX, *inputs(1)).lexical_path.is_file()
    else:
        with pytest.raises(NotFound):
            publisher.stage(CTX, *inputs(1))
    assert checked


def test_mfx23_repair(lab: Lab) -> None:  # X18
    publisher = lab.open()
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        lexical = LexicalIndex(db)
        unrelated_ids = evidence.unit_ids | {0: "unrelated-only"}
        lexical.stage("unrelated", evidence.batch, evidence.raw, unrelated_ids)
        db.execute("""
            DELETE FROM lexical_fts WHERE rowid IN (
                SELECT row_id FROM lexical_units WHERE generation = ? AND unit_id = 'second'
            )
        """, (staged.generation,))

    before = publisher.publish(CTX, event, evidence, expected=None, lease=lease)
    pointer = publisher.current(CTX)
    def claim_repair(namespace):
        task = execution_task_id(namespace, "repair", event.target, revision=event.canonical_rev,
                                 input_digest=event.digest)
        return lab.leases.claim(task, DEADLINE)

    def reject_repair(foreign):
        with pytest.raises(ValueError, match="STALE_FENCE"):
            publisher.repair(CTX, event, evidence, only=before.missing, lease=foreign)
        with closing(sqlite3.connect(staged.lexical_path)) as db:
            assert LexicalIndex(db).verify(staged.generation, evidence.batch, evidence.unit_ids) == {"second"}

    reject_repair(lease)
    reject_repair(claim_repair("foreign"))
    repair = claim_repair(CTX.namespace)
    publisher.repair(CTX, event, evidence, only=before.missing, lease=repair)
    lab.leases.cancel(repair.task)
    with pytest.raises(ValueError, match="STALE_FENCE"):
        publisher.repair(CTX, event, evidence, only=before.missing, lease=repair)
    after = publisher.publish(CTX, event, evidence, expected=None, lease=lease)
    with closing(sqlite3.connect(staged.lexical_path)) as db:
        unrelated_gaps = LexicalIndex(db).verify("unrelated", evidence.batch, evidence.unit_ids)

    assert (before.missing, before.swapped, pointer, after.missing, after.swapped, unrelated_gaps) == (
        {"second"}, False, None, set(), True, {"first"},
    )


@pytest.mark.parametrize("fault", ["body", "compact", "anchor", "missing", "duplicate", "orphan"])
def test_imp8_mfx23_verifies_trusted_content_before_cas(lab: Lab, monkeypatch, fault: str) -> None:
    publisher = lab.open(sources={1: "A", 2: "B"})
    first, prior = inputs(1, source_id="A")
    parent = publisher.stage(CTX, first, prior)
    assert publisher.publish(CTX, first, prior, expected=None, lease=_claim_publish(lab.leases, first)).swapped
    event, evidence = inputs(2, source_id="B")
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        row, = db.execute("SELECT row_id FROM lexical_units WHERE unit_id='first'").fetchone()
        if fault == "duplicate":
            # Simulate an imported index that lost its uniqueness constraint.
            db.execute("ALTER TABLE lexical_units RENAME TO original_units")
            db.execute("CREATE TABLE lexical_units AS SELECT * FROM original_units")
            db.execute("INSERT INTO lexical_units SELECT * FROM original_units WHERE row_id=?", (row,))
        elif fault == "orphan":
            db.execute("INSERT INTO lexical_fts(rowid, body, compact) VALUES(99, 'extra', 'extra')")
        elif fault == "missing":
            db.execute("DELETE FROM lexical_fts WHERE rowid=?", (row,))
        elif fault == "anchor":
            db.execute("UPDATE lexical_units SET anchor='{}' WHERE row_id=?", (row,))
        else:
            db.execute(f"UPDATE lexical_fts SET {fault}='wrong' WHERE rowid=?", (row,))

    verify = LexicalIndex.verify_content
    findings = []

    def observe(index, generation, batch, raw, unit_ids, *, normalize):
        issues = verify(index, generation, batch, raw, unit_ids, normalize=normalize)
        if generation == staged.generation:
            assert (batch, raw, unit_ids) == (evidence.batch, evidence.raw, evidence.unit_ids)
            findings.append(issues)
        return issues

    monkeypatch.setattr(LexicalIndex, "verify_content", observe)
    result = publisher.publish(CTX, event, evidence, expected=parent.generation, lease=_claim_publish(lab.leases, event))
    assert not result.swapped
    assert publisher.current(CTX) == parent.generation
    if fault in ("missing", "anchor"):
        assert result.missing == {"first"}
    if fault == "orphan":
        assert result.orphans == {"fts-row:99"}
    key = ("fts-row", 99) if fault == "orphan" else "first"
    assert {key: frozenset({fault})} in findings


def test_publish_orphan(lab: Lab) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        orphan_ids = evidence.unit_ids | {0: "orphan"}
        LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, orphan_ids, only={"orphan"})

    result = publisher.publish(CTX, event, evidence, expected=None, lease=_claim_publish(lab.leases, event))

    assert (result.missing, result.orphans, result.swapped, publisher.current(CTX)) == (
        set(), {"orphan"}, False, None,
    )


IMP9_POINTS = ("lexical", "verified", "durable", "superseded")
IMP9_SOURCES = {1: "S1", 2: "S2", 3: "S1"}


@dataclass
class Imp9Observation:
    ack: str = ""
    alive_at_ack: bool | None = None
    returncode: int | None = None


def _run_imp9(lab: Lab, point: str, prior: str, stop: Callable[[str], None]) -> None:
    publisher = lab.open(sources=IMP9_SOURCES)
    event, evidence = inputs(3)
    successor = publish._event_key(event)
    steps: list[str] = []
    stage = LexicalIndex.stage
    inventory = publish._inventory
    manifest = publish._manifest
    carry = publisher._carry

    def observe_stage(index, generation, *args, **kwargs):
        result = stage(index, generation, *args, **kwargs)
        # These units are still uncommitted and disappear on rollback or death.
        if generation == successor and not index.verify(generation, evidence.batch, evidence.unit_ids):
            steps.append("units")
        return result

    def observe_inventory(*args, **kwargs):
        result = inventory(*args, **kwargs)
        if result == publish.PublishResult(successor):
            steps.append("inventory")
        return result

    def observe_manifest(root, staged, receipt):
        result = manifest(root, staged, receipt)
        if staged.generation == successor and result is not None:
            steps.append("manifest")
        return result

    def observe_carry(*args, **kwargs):
        result = carry(*args, **kwargs)
        if isinstance(result, dict) and set(result) == {prior}:
            steps.append("retained S2")
        return result

    def checkpoint(reached: str, swapped: bool | None = None) -> None:
        steps.append(reached)
        if reached == point:
            stop(json.dumps([steps, swapped]))

    # Claim in the publishing worker so its own LeaseStore can enter the guard.
    lease = _claim_publish(lab.leases, event)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LexicalIndex, "stage", observe_stage)
        publisher.stage(CTX, event, evidence, after_lexical_stage=lambda: checkpoint("lexical"))
    if point == "superseded":
        lab.leases = LeaseStore(lab.root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
        lab.leases.recover()
        replacement = _claim_publish(lab.leases, event)
        if replacement.fence > lease.fence:
            steps.append("replaced")
    if point == "durable":
        # The publication transaction commits before the lease guard exits.
        lab.before_guard_exit = lambda: checkpoint("durable")
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(publish, "_inventory", observe_inventory)
            patch.setattr(publish, "_manifest", observe_manifest)
            patch.setattr(publisher, "_carry", observe_carry)
            result = publisher.publish(
                CTX, event, evidence, expected=prior, lease=lease,
                before_cas=lambda: checkpoint("verified"),
            )
    finally:
        lab.before_guard_exit = None
    if point == "superseded":
        checkpoint("superseded", result.swapped)
    raise AssertionError(f"Publication returned without interruption at {point}")


def _interrupt_imp9(lab: Lab, point: str, prior: str, observation: Imp9Observation) -> None:
    def stop(ack: str) -> None:
        observation.ack = ack
        raise Interrupted(ack)

    with pytest.raises(Interrupted):
        _run_imp9(lab, point, prior, stop)


def _assert_imp9_recovery(
    lab: Lab, point: str, interrupt_at: Callable[[Lab, str, str, Imp9Observation], None],
    request: pytest.FixtureRequest, *, live: bool = False,
) -> None:
    publisher = lab.open(sources=IMP9_SOURCES)
    first = seed_prior(publisher, lab)
    second, files = inputs(2, source_id="S2")
    prior = publisher.stage(CTX, second, files).generation
    assert publisher.publish(CTX, second, files, expected=first, lease=_claim_publish(lab.leases, second)).swapped
    event, evidence = inputs(3)
    successor = publish._event_key(event)
    roots = RegisteredRoots({(CTX.namespace, ROOT_ID): lab.root})

    def observe():
        with closing(sqlite3.connect((lab.root / "publication.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            pointers = db.execute("SELECT * FROM publication_pointer").fetchall()
            rows = db.execute("SELECT * FROM publication_generation ORDER BY generation").fetchall()
        return pointers, rows

    def check_inventory(active: str, revisions: dict[str, int]) -> None:
        reader = lab.open(sources=IMP9_SOURCES)
        assert reader.current(CTX) == active
        with closing(sqlite3.connect(lab.root / "publication.sqlite")) as db:
            inventory = snapshot(db, CTX.namespace, active, evidence_view=False)
        assert inventory is not None and set(inventory) == set(revisions)
        with reader.pin(CTX, active) as token:
            for key, revision in revisions.items():
                _, expected = inputs(revision, source_id=IMP9_SOURCES[revision])
                assert inventory[key]["source"] == expected.batch.source
                assert inventory[key]["files"] == {
                    name: [expected.hashes[name], len(body)] for name, body in expected.files.items()
                }
                for name, body in expected.files.items():
                    stored = roots.read(CTX, ROOT_ID, f"projections/{key}/{name}", len(body) + 1)
                    assert (sha256(stored).hexdigest(), len(stored)) == (expected.hashes[name], len(body))
                    if key == active:
                        assert reader.read_pinned(CTX, token, name) == body
            for query in ("revision", "second"):
                hits = reader.lookup_pinned(CTX, token, query)
                assert sorted((key, hit.anchor["source"]["revision"]) for key, hit in hits) == sorted(revisions.items())

    baseline = observe()
    check_inventory(prior, {first: 1, prior: 2})
    observation = Imp9Observation()
    try:
        interrupt_at(lab, point, prior, observation)
    finally:
        request.node.add_report_section("call", "MFX38 worker", repr(observation))
        interrupted = observe()
        request.node.add_report_section("call", "MFX38 before retry", repr(interrupted))
        directory = lab.root / "projections" / successor
        staged = {name: (directory / name).is_file() for name in (publish._LEXICAL, *evidence.files)}
        request.node.add_report_section("call", "MFX38 staging", repr(staged))

    if live:
        assert observation.alive_at_ack is True
        assert observation.returncode is not None and observation.returncode != 0
    steps, swapped = json.loads(observation.ack)
    expected_steps = ["units", "lexical"]
    if point == "superseded":
        expected_steps.append("replaced")
    if point != "lexical":
        expected_steps.extend(["inventory", "manifest", "retained S2", "verified"])
    if point in ("durable", "superseded"):
        expected_steps.append(point)
    assert steps == expected_steps
    assert swapped is (False if point == "superseded" else None)
    assert staged[publish._LEXICAL]
    for name in evidence.files:
        assert staged[name] == (point != "lexical")

    def check_successor(state) -> None:
        pointers, rows = state
        assert pointers == [(CTX.namespace, successor)]
        assert [row for row in rows if row[1] != successor] == baseline[1]
        assert len(rows) == len(baseline[1]) + 1
        check_inventory(successor, {prior: 2, successor: 3})

    if point == "durable":
        check_successor(interrupted)
    else:
        assert interrupted == baseline
        check_inventory(prior, {first: 1, prior: 2})

    lab.leases = LeaseStore(lab.root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    lab.leases.recover()
    fresh = _claim_publish(lab.leases, event)
    restarted = lab.open(sources=IMP9_SOURCES)
    if point == "lexical":
        assert restarted.stage(CTX, event, evidence).generation == successor
    retry = restarted.publish(CTX, event, evidence, expected=prior, lease=fresh)
    assert retry == publish.PublishResult(successor, swapped=point != "durable")
    committed = observe()
    if point == "durable":
        assert committed == interrupted
    check_successor(committed)
    replay = lab.open(sources=IMP9_SOURCES).publish(CTX, event, evidence, expected=prior, lease=fresh)
    assert replay == publish.PublishResult(successor)
    assert observe() == committed
    check_inventory(successor, {prior: 2, successor: 3})


@pytest.mark.parametrize("point", IMP9_POINTS)
def test_imp9_mfx38_recovery(lab: Lab, point: str, request: pytest.FixtureRequest) -> None:
    _assert_imp9_recovery(lab, point, _interrupt_imp9, request)


def test_mfx38_crash(lab: Lab) -> None:  # AT27, X07
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    lease = _claim_publish(lab.leases, event)
    with pytest.raises(Interrupted):
        publisher.stage(CTX, event, evidence, after_lexical_stage=interrupt)
    partial = lab.open().current(CTX)
    publisher.stage(CTX, event, evidence)
    with pytest.raises(Interrupted):
        publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=interrupt)

    assert (partial, lab.open().current(CTX)) == (prior, prior)


def test_mfx38_retry(lab: Lab) -> None:  # AT27, X07
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    staged = publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    with pytest.raises(Interrupted):
        publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=interrupt)

    lab.leases = LeaseStore(lab.root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    lab.leases.recover()
    retry_lease = _claim_publish(lab.leases, event)
    restarted = lab.open()
    dense_path = staged.lexical_path.with_name("dense.bin")
    dense_path.write_bytes(b"corrupted staged bytes")
    corrupt = restarted.publish(CTX, event, evidence, expected=prior, lease=retry_lease)
    after_corruption = restarted.current(CTX)
    dense_path.write_bytes(evidence.files["dense.bin"])
    guarded_pointers = []
    lab.before_guard_exit = lambda: guarded_pointers.append(lab.open().current(CTX))
    retried = restarted.publish(CTX, event, evidence, expected=prior, lease=retry_lease)
    lab.before_guard_exit = None
    replayed = lab.open().publish(CTX, event, evidence, expected=prior, lease=retry_lease)

    assert (corrupt.swapped, after_corruption, retried.swapped, replayed.swapped, guarded_pointers,
            lab.open().current(CTX)) == (False, prior, True, False, [staged.generation], staged.generation)


def test_mfx38_fence(lab: Lab) -> None:  # X20
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    wrong_pointer = publisher.publish(CTX, event, evidence, expected="wrong-pointer", lease=lease)
    wrong_fence = publisher.publish(CTX, event, evidence, expected=prior, lease=replace(lease, fence=0))
    wrong_epoch = publisher.publish(CTX, event, evidence, expected=prior, lease=replace(lease, epoch=0))

    def advance_policy() -> None:
        lab.epoch += 1

    stale_policy = publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=advance_policy)

    active = lab.open().current(replace(CTX, policy_epoch=lab.epoch))
    assert (wrong_pointer.swapped, wrong_fence.swapped, wrong_epoch.swapped, stale_policy.swapped,
            lab.epoch, active) == (False, False, False, False, CTX.policy_epoch + 1, prior)


def test_publish_cancel(lab: Lab) -> None:
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    cancelled = []

    def cancel_before_guard() -> None:
        lab.leases.cancel(lease.task)
        cancelled.append(lease.task)

    result = publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=cancel_before_guard)

    assert (cancelled, result.swapped, lab.open().current(CTX)) == ([lease.task], False, prior)


def test_publish_pin(lab: Lab) -> None:  # AT27, X20
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    staged = publisher.stage(CTX, event, evidence)
    with publisher.pin(CTX, prior) as pin:
        publisher.publish(CTX, event, evidence, expected=prior, lease=_claim_publish(lab.leases, event))
        active = lab.open().current(CTX)
        old = publisher.read_pinned(CTX, pin, "wiki.md")
        lab.advance_ledger()
        blocked = publisher.read_pinned(CTX, pin, "wiki.md")

    assert (active, old, blocked) == (staged.generation, b"# Revision 1\n", None)


@pytest.fixture
def lexical_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    # Exercise publication, SQLite and pins without qualifying the M2 ACL boundary.
    monkeypatch.setattr(publish, "_private", lambda *args, **kwargs: True)
    (tmp_path / ".cognia-root").write_bytes(b"synthetic lexical root\n")
    leases = LeaseStore(tmp_path / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    return Lab(tmp_path, leases)


def test_mfx17_pinned_lookup_returns_0012_first(lexical_lab: Lab) -> None:
    parts = (("12", "가 0012\r\n".encode()), ("0012", b"archive\r\n"))
    event, evidence = inputs(1, parts=parts)
    writer = lexical_lab.open(parts={1: parts})
    staged = writer.stage(CTX, event, evidence)
    lease = _claim_publish(lexical_lab.leases, event)
    assert writer.publish(CTX, event, evidence, expected=None, lease=lease).swapped

    # Publisher operations close their connections. This reader starts with no writer state.
    reader = lexical_lab.open(trusted=False)
    assert reader.current(CTX) == staged.generation
    with reader.pin(CTX, staged.generation) as token:
        hits = reader.lookup_pinned(CTX, token, "0012")

    assert [(generation, hit.unit_id) for generation, hit in hits] == [
        (staged.generation, "0012"), (staged.generation, "12"),
    ]
    assert {hit.unit_id: resolve_anchor(hit.anchor, evidence.raw, PARSER) for _, hit in hits} == dict(parts)


def test_pinned_lookup_observes_one_generation_across_pointer_swap(lexical_lab: Lab) -> None:
    writer = lexical_lab.open()
    prior = seed_prior(writer, lexical_lab)
    event, evidence = inputs(2)
    successor = writer.stage(CTX, event, evidence).generation
    lease = _claim_publish(lexical_lab.leases, event)
    ready_to_swap, may_swap = Event(), Event()

    def before_cas() -> None:
        ready_to_swap.set()
        assert may_swap.wait(timeout=15), "reader did not release the pointer swap"

    on_clock_read: Callable[[], None] | None = None

    def read_clock() -> datetime:
        if on_clock_read is not None:
            on_clock_read()
        return NOW

    reader = lexical_lab.open(trusted=False, now=read_clock)

    def trace(token: str) -> list[tuple[str, int]]:
        return [(key, hit.anchor["source"]["revision"]) for key, hit in reader.lookup_pinned(CTX, token, "revision")]

    with reader.pin(CTX, prior) as old_token, ThreadPoolExecutor(max_workers=1) as pool:
        transition = pool.submit(writer.publish, CTX, event, evidence, expected=prior, lease=lease, before_cas=before_cas)

        def complete_swap() -> None:
            nonlocal on_clock_read
            on_clock_read = None
            may_swap.set()
            assert transition.result(timeout=15).swapped

        try:
            assert ready_to_swap.wait(timeout=15), "writer did not reach the pointer swap"
            before = [trace(old_token) for _ in range(49)]
            on_clock_read = complete_swap
            across_swap = trace(old_token)
            assert on_clock_read is None
        finally:
            may_swap.set()
        assert transition.result(timeout=15).swapped
        assert reader.current(CTX) == successor
        with reader.pin(CTX, successor) as new_token:
            after = [trace(new_token) for _ in range(50)]

    assert before + [across_swap] + after == [[(prior, 1)]] * 50 + [[(successor, 2)]] * 50


@pytest.mark.parametrize("invalid", ["expiry", "context", "epoch", "released"])
def test_pinned_lookup_rejects_invalid_pin(lexical_lab: Lab, invalid: str) -> None:
    now = NOW
    reader = lexical_lab.open(now=lambda: now)
    generation = seed_prior(reader, lexical_lab)
    with reader.pin(CTX, generation) as token:
        assert reader.lookup_pinned(CTX, token, "revision")
        context = CTX
        if invalid == "expiry":
            now += publish._PIN_TTL
        elif invalid == "context":
            context = replace(CTX, actor_ref="other")
        elif invalid == "epoch":
            lexical_lab.epoch += 1
        if invalid != "released":
            assert reader.lookup_pinned(context, token, "revision") == []
    if invalid == "released":
        assert reader.lookup_pinned(CTX, token, "revision") == []


@pytest.mark.parametrize("source_id", ["S1", "S2"])
def test_pinned_lookup_rejects_snapshot_for_another_generation(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, source_id: str,
) -> None:
    writer = lexical_lab.open(sources={1: "S1", 2: source_id})
    prior = seed_prior(writer, lexical_lab)
    event, evidence = inputs(2, source_id=source_id)
    successor = writer.stage(CTX, event, evidence).generation
    lease = _claim_publish(lexical_lab.leases, event)
    with writer.pin(CTX, prior) as token:
        assert writer.publish(CTX, event, evidence, expected=prior, lease=lease).swapped
        assert [key for key, _ in writer.lookup_pinned(CTX, token, "revision")] == [prior]
        with writer.pin(CTX, successor) as successor_token:
            expected = {successor} if source_id == "S1" else {prior, successor}
            assert {key for key, _ in writer.lookup_pinned(CTX, successor_token, "revision")} == expected
        resolve_artifact = publish.RegisteredRoots
        reads: list[Path] = []

        class ObservedRoots:
            def __init__(self, roots):
                self.roots = resolve_artifact(roots)

            def read(self, ctx, root_id, path, limit):
                reads.append(Path(path))
                return self.roots.read(ctx, root_id, path, limit)

        monkeypatch.setattr(publish, "RegisteredRoots", ObservedRoots)
        body = writer.read_pinned(CTX, token, "wiki.md")
        assert body == b"# Revision 1\n"
        assert len(reads) == 1
        reads.clear()
        # Simulate a snapshot resolver returning the current publication for an old pin.
        resolve = publish._snapshot_manifest

        def wrong_snapshot(db, namespace, generation, *, evidence_view):
            return resolve(db, namespace, successor, evidence_view=evidence_view)

        monkeypatch.setattr(publish, "_snapshot_manifest", wrong_snapshot)
        assert writer.lookup_pinned(CTX, token, "revision") == []
        assert writer.read_pinned(CTX, token, "wiki.md") is None
        assert reads == []


def test_pinned_lookup_executes_no_schema_statements(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    writer = lexical_lab.open()
    generation = seed_prior(writer, lexical_lab)
    reader = lexical_lab.open(trusted=False)
    sqlite_connect = sqlite3.connect
    statements: list[str] = []

    def trace_connect(database, *args, **kwargs):
        db = sqlite_connect(database, *args, **kwargs)
        if str(database).partition("?")[0].endswith(f"/{publish._LEXICAL}"):
            db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace_connect)
    with reader.pin(CTX, generation) as token:
        assert reader.lookup_pinned(CTX, token, "revision")

    assert statements, "the lexical connection was not observed"
    assert any(sql.lstrip().upper().startswith("PRAGMA") for sql in statements), (
        "the SQLite factory trace did not observe lexical connection setup"
    )
    assert any(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    assert any("lexical_fts" in sql.lower() or "lexical_units" in sql.lower() for sql in statements)
    assert [sql for sql in statements if sql.lstrip().upper().startswith(("CREATE", "ALTER", "DROP"))] == []


_LEGACY_DDL = "CREATE VIRTUAL TABLE IF NOT EXISTS lexical_fts USING fts5(body, compact)"


@contextmanager
def legacy_capture(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Captures made inside this block get the pre-Korean two-column lexical table."""
    real = publish.LexicalIndex

    class LegacyIndex(real):
        def __init__(self, db, *, initialize_schema=True):
            if initialize_schema:
                db.execute(_LEGACY_DDL)
            super().__init__(db, initialize_schema=initialize_schema)

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_LEXICAL_INDEX_VERSION", 1)
        patch.setattr(publish, "LexicalIndex", LegacyIndex)
        yield


def _publish_source(publisher, lab: Lab, number: int, source_id: str, expected: str | None, *,
                    index: int = 1) -> tuple[publish.PublishResult, RefV1]:
    _, evidence = inputs(number, source_id=source_id)
    digest = sha256(f"capture-{source_id}-{number}-{index}".encode()).hexdigest()
    request = publish._Publication(digest, number, f"capture-{source_id}", digest, evidence_view=True)
    root = publisher._root(CTX, writer=True)
    publisher._stage(root, CTX, request, evidence)
    lease = lab.leases.claim(
        execution_task_id(CTX.namespace, "publish", request.target, revision=number, input_digest=digest), DEADLINE,
    )
    return publisher._publish(root, CTX, request, evidence, expected, lease), evidence.batch.source


def _capture_source(publisher, lab: Lab, number: int, source_id: str, expected: str | None) -> tuple[str, RefV1]:
    result, source = _publish_source(publisher, lab, number, source_id, expected)
    assert result.swapped
    return result.generation, source


def test_fu17_evidence_order_is_per_source(lexical_lab: Lab) -> None:
    publisher = lexical_lab.open()
    current = _capture_source(publisher, lexical_lab, 2, "A", None)[0]
    current = _capture_source(publisher, lexical_lab, 1, "B", current)[0]  # an earlier event of another source

    older, _ = _publish_source(publisher, lexical_lab, 1, "A", current)
    assert (older.swapped, older.reason) == (False, "superseded")
    assert publisher.current(CTX, view="evidence") == current

    again, _ = _publish_source(publisher, lexical_lab, 2, "A", current, index=2)  # same event, new index format
    assert again.swapped and publisher.current(CTX, view="evidence") == again.generation


def test_legacy_sources_lists_two_column_sources(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = lexical_lab.open()
    with legacy_capture(monkeypatch):
        first, ref_a = _capture_source(publisher, lexical_lab, 1, "A", None)
    _, ref_b = _capture_source(publisher, lexical_lab, 2, "B", first)

    generation = publisher.current(CTX, view="evidence")
    with publisher.pin(CTX, generation, view="evidence") as token:
        assert publisher.legacy_sources(CTX, token) == (ref_a,)

    monkeypatch.setattr(lexical_lab, "visible", lambda ctx, refs: tuple(r for r in refs if r["id"] != "A"))
    hidden = lexical_lab.open()
    with hidden.pin(CTX, generation, view="evidence") as token:
        assert hidden.legacy_sources(CTX, token) == ()


def _two_legacy_sources(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, **open_args):
    writer = lexical_lab.open()
    with legacy_capture(monkeypatch):
        first, ref_a = _capture_source(writer, lexical_lab, 1, "A", None)
        second, ref_b = _capture_source(writer, lexical_lab, 2, "B", first)
    return lexical_lab.open(**open_args), second, (ref_a, ref_b)


def test_legacy_sources_scan_longer_than_a_pin_finishes(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [NOW]
    reader, generation, refs = _two_legacy_sources(lexical_lab, monkeypatch, now=lambda: clock[0])
    staged = reader._staged

    def slow(root, key):
        clock[0] += timedelta(seconds=40)
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", slow)
    with reader.pin(CTX, generation, view="evidence") as token:
        found = reader.legacy_sources(CTX, token)
    assert clock[0] - NOW > publish._PIN_TTL
    assert set(r["id"] for r in found) == {"A", "B"}


def test_legacy_sources_pin_expiring_inside_an_artifact_is_unavailable(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [NOW]
    reader, generation, _ = _two_legacy_sources(lexical_lab, monkeypatch, now=lambda: clock[0])
    staged = reader._staged

    def jump(root, key):
        clock[0] += publish._PIN_TTL + timedelta(seconds=1)
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", jump)
    with reader.pin(CTX, generation, view="evidence") as token:
        with pytest.raises(TimeoutError, match="UNAVAILABLE"):
            reader.legacy_sources(CTX, token)


def test_legacy_sources_unknown_or_released_token_is_unavailable(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reader, generation, _ = _two_legacy_sources(lexical_lab, monkeypatch)
    with pytest.raises(TimeoutError, match="UNAVAILABLE"):
        reader.legacy_sources(CTX, "unknown-token")
    with reader.pin(CTX, generation, view="evidence") as token:
        pass
    with pytest.raises(TimeoutError, match="UNAVAILABLE"):
        reader.legacy_sources(CTX, token)


def test_evidence_publication_order_follows_the_highest_row(lexical_lab: Lab) -> None:
    publisher = lexical_lab.open()
    current = _capture_source(publisher, lexical_lab, 1, "A", None)[0]
    with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as db, db:
        db.execute("UPDATE evidence_generation SET event_id = 7 WHERE namespace = ?", (CTX.namespace,))
        db.execute(
            "INSERT INTO evidence_generation SELECT namespace, 'older-row', 1, policy_epoch, scheduler_epoch, "
            "fence, manifest FROM evidence_generation WHERE event_id = 7"
        )
    result, _ = _publish_source(publisher, lexical_lab, 2, "B", current)
    assert result.swapped and publisher.current(CTX, view="evidence") == result.generation
    with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as db:
        assert db.execute(
            "SELECT event_id FROM evidence_generation WHERE generation = ?", (result.generation,),
        ).fetchone() == (8,)


def test_search_pinned_ranks_per_source(lexical_lab: Lab) -> None:
    parts = {
        1: tuple((unit, b"watermark\n") for unit in ("a1", "a2", "a3")),
        2: (("b1", b"watermark\n"),),
    }
    writer = lexical_lab.open(sources={1: "S1", 2: "S2"}, parts=parts)
    generations = []
    for revision, expected in ((1, None), (2, None)):
        event, evidence = inputs(revision, source_id=f"S{revision}", parts=parts[revision])
        generations.append(writer.stage(CTX, event, evidence).generation)
        lease = _claim_publish(lexical_lab.leases, event)
        expected = generations[-2] if revision == 2 else None
        assert writer.publish(CTX, event, evidence, expected=expected, lease=lease).swapped
    first, second = generations

    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, second) as token:
        found = reader.search_pinned(CTX, token, "watermark")
        legacy = reader.lookup_pinned(CTX, token, "watermark")

    assert (found.stale, found.missing, found.legacy) == (False, (), ())
    by_key: dict[str, list[tuple[str, int]]] = {}
    for key, hit, rank in found.hits:
        by_key.setdefault(key, []).append((hit.unit_id, rank))
    assert by_key == {first: [("a1", 1), ("a2", 2), ("a3", 3)], second: [("b1", 1)]}
    assert legacy == [(key, hit) for key, hit, _ in found.hits]


@pytest.fixture(params=[True, False], ids=["applied-at-once", "applied-late"])
def revocation_schedule(request, lab: Lab, tmp_path: Path):
    """Both moments at which the committed policy can follow the revocation, each with its own stores."""
    ctx = a5._CTX
    event, evidence = inputs(1, source_id=a5._SOURCE["id"], namespace=ctx.namespace)
    path = tmp_path / "authority.sqlite3"
    a5._seed(path, raw=evidence.raw)
    checks = []
    commits = []
    entries = []
    lease_held = False

    class Scheduler:
        @contextmanager
        def guard(self, lease):
            nonlocal lease_held
            assert not lab.ledger_guard.locked(), "visibility acquired before lease"
            with lab.guard(lease):
                lease_held = True
                try:
                    yield
                finally:
                    lease_held = False
                    assert not lab.ledger_guard.locked(), "visibility outlived lease guard"

    class Ledger(a5.FakeLedger):
        @contextmanager
        def visibility_guard(self):
            assert lab.ledger_guard.acquire(timeout=2), "visibility guard deadlock"
            try:
                yield
            finally:
                lab.ledger_guard.release()

    ledger = Ledger()

    def connect():
        return a5._connect(path)

    def epoch():
        with closing(connect()) as conn:
            return conn.execute(
                "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (ctx.namespace,)
            ).fetchone()[0]

    def visible(reader, refs):
        checks.append((lease_held, lab.ledger_guard.locked()))
        return deny.filter_visible(reader, refs, ledger=ledger, connect=connect)

    def resolve(reader, revision):
        if revision != event.canonical_rev or reader.namespace != event.namespace:
            raise NotFound("Unknown revision")
        return publish.CanonicalPublication(event, event.receipt.result["data"]["publication"])

    publisher = publish.Publisher(
        registered_roots={(ctx.namespace, ROOT_ID): lab.root}, root_id=ROOT_ID,
        lease_guard=Scheduler(), current_epoch=epoch, visible_refs=visible,
        visibility_guard=ledger.visibility_guard, now=lambda: NOW, canonical_authority=resolve,
    )
    lease = _claim_publish(lab.leases, event)
    refs = (evidence.batch.source,)
    assert visible(ctx, refs) == refs

    def revoke():
        with ledger.visibility_guard():
            entries.append(a5._revocation(ledger))
        assert visible(ctx, refs) == ()
        # Alternate CAS/read against the unapplied head and the committed policy.
        if request.param:
            apply()

    def apply():
        def trace(sql):
            if sql == "COMMIT":
                commits.append(lab.ledger_guard.locked())

        def writer():
            conn = connect()
            conn.set_trace_callback(trace)
            return conn

        entry, = entries
        deny.apply_revocation(ctx, entry, ledger=ledger, connect=writer)
        assert epoch() == ctx.policy_epoch + 1
        assert visible(a5._fresh_context(), refs) == ()
        assert visible(a5._fresh_context(), (a5._CONTROL,)) == (a5._CONTROL,)

    def finish():
        if not request.param:
            apply()
        assert commits == [True], "policy commit outside shared visibility guard"
        assert not lab.ledger_guard.locked()

    return publisher, event, evidence, lease, revoke, finish, checks


def test_at27_revoke_before_verification(revocation_schedule):
    publisher, event, evidence, _, revoke, finish, _ = revocation_schedule
    revoke()
    with pytest.raises(NotFound):
        publisher.stage(a5._CTX, event, evidence)
    finish()
    assert publisher.current(a5._fresh_context()) is None


def test_at27_revoke_between_verification_and_swap(revocation_schedule):
    publisher, event, evidence, lease, revoke, finish, _ = revocation_schedule
    publisher.stage(a5._CTX, event, evidence)
    result = publisher.publish(a5._CTX, event, evidence, expected=None, lease=lease, before_cas=revoke)
    assert not result.swapped
    finish()
    assert publisher.current(a5._fresh_context()) is None
    assert publisher.canonical_watermark(a5._fresh_context()) == 0


def test_at27_revoke_after_swap_before_read(revocation_schedule):
    publisher, event, evidence, lease, revoke, finish, checks = revocation_schedule
    publisher.stage(a5._CTX, event, evidence)
    result = publisher.publish(a5._CTX, event, evidence, expected=None, lease=lease)
    assert result.swapped and checks[-1] == (True, True)
    revoke()
    for reader in (a5._CTX, a5._fresh_context()):
        try:
            with publisher.pin(reader, result.generation) as token:
                assert publisher.read_pinned(reader, token, "wiki.md") is None
        except NotFound:
            pass  # The reader may already have lost its epoch.
    finish()


def test_at27_revocation_invalidates_pinned_read(revocation_schedule):
    publisher, event, evidence, lease, revoke, finish, checks = revocation_schedule
    staged = publisher.stage(a5._CTX, event, evidence)
    result = publisher.publish(a5._CTX, event, evidence, expected=None, lease=lease)
    assert result.swapped and checks[-1] == (True, True)
    with publisher.pin(a5._CTX, result.generation) as token:
        checks.clear()
        assert publisher.read_pinned(a5._CTX, token, "wiki.md") == evidence.files["wiki.md"]
        _, guarded = checks[-1]
        revoke()
        assert publisher.read_pinned(a5._CTX, token, "wiki.md") is None
        assert staged.lexical_path.with_name("wiki.md").read_bytes() == evidence.files["wiki.md"]
        assert guarded, "last successful pin authorization outside shared visibility guard"
        finish()
        assert publisher.read_pinned(a5._CTX, token, "wiki.md") is None


def _stub_capture_store(monkeypatch, connect):
    def initialize(instance, path):
        instance.path = path
        instance._connect = lambda: connect(instance)

    monkeypatch.setattr(publish.SQLiteCaptureStore, "__init__", initialize)
    return publish.SQLiteCaptureStore(Path("capture.sqlite"))


@pytest.mark.parametrize("fault", ["replay", "substitute", "raw"])
def test_imp3_capture_authority_and_replay(monkeypatch, fault):
    publisher = Lab(Path("."), Mock()).open()
    _, evidence = inputs(1)
    event = CaptureEvent("job", evidence.batch.source)

    def connect(instance):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE outbox(event_id, event_type, job_id, source_id, source_revision)")
        db.execute("CREATE TABLE source_version(source_id, revision, namespace, scope_ids, raw_hash)")
        db.execute("CREATE TABLE raw_object(namespace, scope_ids, sha256, content)")
        job = "other" if instance is not store and fault == "substitute" else "job"
        db.execute("INSERT INTO outbox VALUES(1, 'SOURCE_CAPTURED', ?, 'S1', 1)", (job,))
        key = (*publish._scope(CTX), sha256(evidence.raw).hexdigest())
        db.execute("INSERT INTO source_version VALUES('S1', 1, ?, ?, ?)", key)
        db.execute("INSERT INTO raw_object VALUES(?, ?, ?, ?)", (*key, b"changed" if fault == "raw" else evidence.raw))
        return closing(db)

    store = _stub_capture_store(monkeypatch, connect)
    monkeypatch.setattr(publisher, "_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(publish, "_qualified_path", lambda *a, **kw: nullcontext())
    trusted = Mock(return_value=evidence)
    monkeypatch.setattr(publisher, "_capture_pipelines", {PARSER: trusted})
    current = Mock(return_value=None)
    monkeypatch.setattr(publisher, "current", current)
    stage, claim = Mock(), Mock()
    monkeypatch.setattr(publisher, "_stage", stage)
    monkeypatch.setattr(EvidenceWorkflow, "_claim", claim)
    monkeypatch.setattr(publisher, "_publish", lambda root, ctx, req, *a: publish.PublishResult(req.generation, True))
    parse = Mock(side_effect=AssertionError("caller parser invoked"))
    workflow = EvidenceWorkflow(Mock(), DEADLINE, max_approval_ttl_seconds=None)

    def deliver():
        return workflow.publish_capture(CTX, event, store=store, publisher=publisher, parser_fp=PARSER,
                                        parse=parse, unit_ids=evidence.unit_ids, views=evidence.files)

    if fault != "replay":
        with pytest.raises(NotFound if fault == "substitute" else ValueError):
            deliver()
        claim.assert_not_called()
        stage.assert_not_called()
        return
    first = deliver()
    current.return_value = first.generation
    replay = deliver()
    assert first.swapped and replay == publish.PublishResult(first.generation)
    claim.assert_called_once()
    stage.assert_called_once()
    parse.assert_not_called()
    assert trusted.called
    assert all(call.args[2] is not store for call in trusted.call_args_list)


@pytest.mark.parametrize("fault", ["unregistered", "units", "views", "parser"])
def test_imp3_untrusted_capture_cannot_claim(monkeypatch, fault) -> None:
    publisher = Lab(Path("."), Mock()).open()
    _, evidence = inputs(1)
    event = CaptureEvent("job", evidence.batch.source)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE outbox(event_id, event_type, job_id, source_id, source_revision)")
    db.execute("CREATE TABLE source_version(source_id, revision, namespace, scope_ids, raw_hash)")
    db.execute("INSERT INTO outbox VALUES(1, 'SOURCE_CAPTURED', 'job', 'S1', 1)")
    db.execute("INSERT INTO source_version VALUES('S1', 1, ?, ?, ?)",
               (*publish._scope(CTX), sha256(evidence.raw).hexdigest()))
    db.execute("CREATE TABLE raw_object(namespace, scope_ids, sha256, content)")
    db.execute("INSERT INTO raw_object VALUES(?, ?, ?, ?)",
               (*publish._scope(CTX), sha256(evidence.raw).hexdigest(), evidence.raw))
    store = _stub_capture_store(monkeypatch, lambda _: nullcontext(db))
    monkeypatch.setattr(publisher, "_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(publish, "_qualified_path", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(publisher, "current", lambda *a, **kw: None)
    trusted = Mock(return_value=evidence)
    if fault != "unregistered":
        monkeypatch.setattr(publisher, "_capture_pipelines", {PARSER: trusted})
    files = {**evidence.files, "wiki.md": b"other"}
    altered = {
        "unregistered": evidence,
        "units": replace(evidence, unit_ids={**evidence.unit_ids, 0: "other"}),
        "views": replace(evidence, files=files, hashes={k: sha256(v).hexdigest() for k, v in files.items()}),
        "parser": replace(evidence, batch=replace(evidence.batch, primary=()), unit_ids={}),
    }[fault]
    claim = Mock(side_effect=Interrupted("claim reached"))
    with closing(db):
        with pytest.raises(ValueError, match="Capture mismatch"):
            publisher.publish_capture(CTX, event, store=store, parser_fp=PARSER,
                                      batch=altered.batch, unit_ids=altered.unit_ids, views=altered.files, claim=claim)
    claim.assert_not_called()


def test_imp3_no_projection_advances_without_pointer(monkeypatch) -> None:
    publisher = Lab(Path("."), Mock()).open()
    event, _ = inputs(1)
    del event.receipt.result["data"]["publication"]

    def resolve(ctx, revision):
        if revision != 1:
            raise NotFound("end")
        return publish.CanonicalPublication(event, None)

    monkeypatch.setattr(publisher, "_canonical_authority", resolve)
    monkeypatch.setattr(publisher, "current", lambda *a, **kw: None)
    assert publisher.canonical_watermark(CTX) == 1


def test_imp3_late_revision_closes_gap(lab: Lab) -> None:
    publisher = lab.open()
    deliveries = []
    for revision in (2, 1):
        event, evidence = inputs(revision)
        deliveries.append((event, evidence, _claim_publish(lab.leases, event)))
    high, = publisher.process(CTX, deliveries[:1])
    assert high.swapped and publisher.canonical_watermark(CTX) == 0
    late, = publisher.process(CTX, deliveries[1:])
    assert not late.swapped
    assert lab.open().current(CTX) == high.generation
    assert lab.open().canonical_watermark(CTX) == 2


@pytest.mark.parametrize("mismatch", [True, False])
def test_imp3_gap_completion_keeps_newer_pointer(monkeypatch, mismatch) -> None:
    # Exercise the transaction body against an in-memory publication ledger.
    publisher = Lab(Path("."), Mock()).open()
    with closing(sqlite3.connect(":memory:")) as db:
        migrate(db, MIGRATIONS)
        monkeypatch.setattr(publisher, "_fenced_writer", lambda root, lease: nullcontext(db))
        lease = Mock(epoch=1, fence=1)
        second = publish._canonical_request(inputs(2)[0])
        for rev, expected in ((2, None), (1, second.generation)):
            request = publish._canonical_request(inputs(rev)[0])
            if mismatch and rev == 1:
                request = replace(request, generation="unrelated")
            assert publisher._swap(Path("."), CTX, request, (), "{}", expected, lease) == (rev == 2)
        assert publish._active(db, CTX.namespace) == (second.generation, 2)
        assert db.execute("SELECT canonical_rev FROM publication_generation ORDER BY 1").fetchall() == [(1,), (2,)]
        monkeypatch.setattr(publisher, "current", lambda ctx: second.generation)
        monkeypatch.setattr(publisher, "_root", lambda ctx: Path("."))
        monkeypatch.setattr(publish, "_connect", lambda *a, **kw: nullcontext(db))
        assert publisher.canonical_watermark(CTX) == (0 if mismatch else 2)


@pytest.mark.parametrize("verification", ["verified", "legacy", "unverified"])
def test_imp3_pin_selects_evidence_pointer(monkeypatch, verification: str) -> None:
    publisher = Lab(Path("."), Mock()).open()
    generation = sha256(b"evidence").hexdigest()
    monkeypatch.setattr(publisher, "current", lambda ctx, *, view="canonical": generation if view == "evidence" else None)
    with pytest.raises(NotFound):
        with publisher.pin(CTX, generation):
            pytest.fail("Canonical pin accepted evidence")
    _, evidence = inputs(1)
    body = evidence.files["wiki.md"]
    files = {**evidence.files, publish._LEXICAL: b"synthetic lexical index"}
    staged = publish.StagedGeneration(generation, Path(publish._LEXICAL))
    monkeypatch.setattr(publisher, "_staged", lambda root, key: staged)
    monkeypatch.setattr(publish, "_file", lambda path, *, writable: BytesIO(files[path.name]))
    digest = sha256(files[publish._LEXICAL]).hexdigest()
    manifest_data = {
        "source": evidence.batch.source,
        "lexical_hash": digest,
        "files": {name: [value, len(evidence.files[name])] for name, value in evidence.hashes.items()},
    }
    if verification == "verified":
        manifest_data["verified_lexical_hash"] = digest
    elif verification == "legacy":
        manifest_data = {"source": evidence.batch.source, "files": {"wiki.md": [sha256(body).hexdigest(), len(body)]}}
    manifest = json.dumps(manifest_data)
    with closing(sqlite3.connect(":memory:")) as db:
        migrate(db, MIGRATIONS)
        db.execute("INSERT INTO evidence_generation VALUES (?, ?, 1, 7, 1, 1, ?)", (CTX.namespace, generation, manifest))
        monkeypatch.setattr(publisher, "_root", lambda ctx: Path("."))
        monkeypatch.setattr(publish, "_connect", lambda *a, **kw: nullcontext(db))
        reader = Mock()
        reader.read.return_value = body
        monkeypatch.setattr(publish, "RegisteredRoots", lambda roots: reader)
        with publisher.pin(CTX, generation, view="evidence") as token:
            if verification != "verified":
                with pytest.raises(RuntimeError, match="^rebuild required: re-ingest from source$"):
                    publisher.read_pinned(CTX, token, "wiki.md")
                with pytest.raises(RuntimeError, match="^rebuild required: re-ingest from source$"):
                    publisher.lookup_pinned(CTX, token, "revision")
                reader.read.assert_not_called()
                return
            assert publisher.read_pinned(CTX, token, "wiki.md") == body
            reader.read.return_value = b"changed"
            assert publisher.read_pinned(CTX, token, "wiki.md") is None


def test_imp3_process_revocation_after_stage(monkeypatch):
    publisher = Lab(Path("."), Mock()).open()
    monkeypatch.setattr(publisher, "_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(publisher, "_initialize", lambda root: None)
    monkeypatch.setattr(publisher, "current", lambda ctx: None)
    resolve = publisher._canonical_authority
    staged = []

    def authority(ctx, revision):
        if revision == 2 and len(staged) == 2:
            raise NotFound("revoked")
        return resolve(ctx, revision)

    monkeypatch.setattr(publisher, "_canonical_authority", authority)
    monkeypatch.setattr(publisher, "_stage", lambda root, ctx, req, evidence, hook: staged.append(req.revision))
    swap = Mock(side_effect=lambda root, ctx, req, *a: publish.PublishResult(req.generation, swapped=True))
    monkeypatch.setattr(publisher, "_publish", swap)
    leases = Mock()
    leases.claim.side_effect = lambda task, deadline: Mock(task=task)
    batch = [(event, evidence, _claim_publish(leases, event)) for event, evidence in map(inputs, (1, 2, 3))]
    with closing(sqlite3.connect(":memory:")) as db:
        migrate(db, MIGRATIONS)
        monkeypatch.setattr(publish, "_connect", lambda *a, **kw: nullcontext(db))
        results = publisher.process(CTX, batch)
        assert [result.swapped for result in results] == [True, False, True]
        assert results[1].generation == publish._event_key(batch[1][0])
        assert [call.args[2].revision for call in swap.call_args_list] == [1, 3]
        assert db.execute("SELECT count(*) FROM publication_quarantine").fetchone() == (0,)
        retry, = publisher.process(CTX, batch[1:2])
        assert retry.swapped


@pytest.fixture
def imp3_batch(monkeypatch):
    leases = Mock()
    leases.claim.side_effect = lambda task, deadline: Mock(task=task)
    leases.guard.side_effect = lambda lease: nullcontext()
    publisher = Lab(Path("."), leases).open()
    staged = []
    swaps = []

    def swap(root, ctx, request, evidence, expected, lease, before_cas):
        swaps.append((request.generation, lease))
        return publish.PublishResult(request.generation, swapped=True)

    monkeypatch.setattr(publisher, "_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(publisher, "_initialize", lambda root: None)
    monkeypatch.setattr(publisher, "current", lambda ctx: swaps[-1][0] if swaps else None)
    monkeypatch.setattr(publisher, "_stage", lambda root, ctx, req, evidence, hook: staged.append(req.generation))
    monkeypatch.setattr(publisher, "_publish", swap)
    with closing(sqlite3.connect(":memory:")) as db:
        migrate(db, MIGRATIONS)
        monkeypatch.setattr(publish, "_connect", lambda *a, **kw: nullcontext(db))
        yield publisher, leases, staged, swaps, db


def _mixed_offsets(evidence: publish.EvidenceReceipt) -> publish.EvidenceReceipt:
    first, second = evidence.batch.primary
    return replace(evidence, unit_ids={
        first.start_byte: evidence.unit_ids[first.start_byte],
        str(second.start_byte): evidence.unit_ids[second.start_byte],
    })


def test_imp3_malformed_offset_does_not_abort_publish_batch(imp3_batch) -> None:
    publisher, leases, staged, swaps, db = imp3_batch
    event, evidence = inputs(1)
    successor, valid = inputs(2)
    first_lease = _claim_publish(leases, event)
    second_lease = _claim_publish(leases, successor)
    results = publisher.process(CTX, [
        (event, _mixed_offsets(evidence), first_lease),
        (successor, valid, second_lease),
    ])

    generation = publish._event_key(successor)
    assert [result.swapped for result in results] == [False, True]
    assert [result.generation for result in results] == [publish._event_key(event), generation]
    assert staged == [generation]
    assert swaps == [(generation, second_lease)]
    assert publisher.current(CTX) == generation
    assert db.execute("SELECT count(*) FROM publication_quarantine").fetchone() == (0,)


def test_imp3_corrected_delivery_can_publish(imp3_batch) -> None:
    publisher, leases, staged, swaps, db = imp3_batch
    event, evidence = inputs(1)
    lease = _claim_publish(leases, event)
    rejected, = publisher.process(CTX, [(event, _mixed_offsets(evidence), lease)])
    assert not rejected.swapped
    assert publisher.current(CTX) is None
    assert db.execute("SELECT count(*) FROM publication_quarantine").fetchone() == (0,)

    corrected, = publisher.process(CTX, [(event, evidence, lease)])
    assert corrected.swapped
    assert corrected.generation == rejected.generation == publish._event_key(event)
    assert staged == [corrected.generation]
    assert swaps == [(corrected.generation, lease)]


def test_publish_poison(lab: Lab) -> None:
    publisher = lab.open()
    poison, invalid = inputs(1, poison=True)
    healthy, evidence = inputs(2)
    poison_lease = _claim_publish(lab.leases, poison)
    healthy_lease = _claim_publish(lab.leases, healthy)

    results = publisher.process(CTX, [(poison, invalid, poison_lease), (healthy, evidence, healthy_lease)])
    restarted = lab.open()
    active = restarted.current(CTX)
    with restarted.pin(CTX, active) as pin:
        wiki = restarted.read_pinned(CTX, pin, "wiki.md")

    assert ([result.swapped for result in results], restarted.quarantined(CTX), wiki) == (
        [False, True], (poison.canonical_rev,), b"# Revision 2\n",
    )


def test_publish_migration_preserves_v4_state(lab: Lab) -> None:
    with closing(sqlite3.connect(lab.root / "publication.sqlite", isolation_level=None)) as conn:
        migrate(conn, MIGRATIONS[:4])
        conn.execute("INSERT INTO namespace_policy VALUES (?, ?)", (CTX.namespace, CTX.policy_epoch))
        before = conn.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall()

    publisher = lab.open()
    event, evidence = inputs(1)
    publisher.stage(CTX, event, evidence)
    publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as conn:
        after = conn.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall()
        policy = conn.execute("SELECT namespace, policy_epoch FROM namespace_policy").fetchall()
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()

    assert (after[:4], [version for version, _ in after[4:]], policy, violations) == (
        before, [version for version, _, _ in MIGRATIONS[4:]], [(CTX.namespace, CTX.policy_epoch)], [],
    )


def test_publish_rejects_receipt_and_evidence_from_another_event(lab: Lab) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    other_event, other_evidence = inputs(1, source_id="S2")
    lab.open(source_id="S2").stage(CTX, other_event, other_evidence)
    lease = _claim_publish(lab.leases, event)
    body = b"different but self-consistent projection"
    changed_view = replace(evidence, files={**evidence.files, "wiki.md": body},
                           hashes={**evidence.hashes, "wiki.md": sha256(body).hexdigest()})
    rejected = []
    for candidate, receipt in (
        (event, other_evidence), (replace(event, receipt=other_event.receipt), other_evidence), (event, changed_view),
    ):
        try:
            publisher.stage(CTX, candidate, receipt)
            rejected.append(not publisher.publish(CTX, candidate, receipt, expected=None, lease=lease).swapped)
        except ValueError:
            rejected.append(True)
    pointer = publisher.current(CTX)
    publisher.stage(CTX, event, evidence)
    valid = publisher.publish(CTX, event, evidence, expected=None, lease=lease)

    assert (rejected, pointer, valid.swapped) == ([True, True, True], None, True)


def test_publish_rechecks_a5_checkpoint_after_hook(lab: Lab) -> None:
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    publisher.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)

    result = publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=lab.advance_ledger)

    assert (lab.epoch, lab.ledger_checkpoint, result.swapped, publisher.current(CTX)) == (CTX.policy_epoch, 1, False, prior)


def test_publish_stale_or_cancelled_lease_cannot_quarantine(lab: Lab) -> None:
    publisher = lab.open()
    event, valid = inputs(1)
    _, invalid = inputs(1, poison=True)
    fresh = _claim_publish(lab.leases, event)
    stale = replace(fresh, fence=fresh.fence - 1)
    cancelled_event, cancelled_evidence = inputs(2, poison=True)
    cancelled = _claim_publish(lab.leases, cancelled_event)
    lab.leases.cancel(cancelled.task)

    publisher.process(CTX, [(event, invalid, stale), (cancelled_event, cancelled_evidence, cancelled)])
    replay, = publisher.process(CTX, [(event, valid, fresh)])

    assert (publisher.quarantined(CTX), replay.swapped, publisher.current(CTX)) == ((), True, replay.generation)


def test_publish_empty_inventory_requires_lexical_schema(lab: Lab) -> None:
    publisher = lab.open(pending=True)
    event, evidence = inputs(1, pending=True)
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        db.execute("DROP TABLE lexical_fts")
        db.execute("DROP TABLE lexical_units")

    result = publisher.publish(CTX, event, evidence, expected=None, lease=_claim_publish(lab.leases, event))

    assert (result.swapped, publisher.current(CTX)) == (False, None)


def test_inventory_grams_corruption_blocks_swap(lab: Lab) -> None:
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        db.execute("UPDATE lexical_fts SET grams = 'altered grams'")

    result = publisher.publish(CTX, event, evidence, expected=prior, lease=_claim_publish(lab.leases, event))

    assert (result.swapped, lab.open().current(CTX)) == (False, prior)


def test_publish_write_refuses_replaced_directory(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    outside = tmp_path / "outside"
    outside.mkdir()
    probe = tmp_path / "junction-probe"
    if os.name == "nt":
        from _winapi import CreateJunction

        def link(path: Path) -> None:
            CreateJunction(str(outside), str(path))

        unlink = Path.rmdir
    else:
        def link(path: Path) -> None:
            path.symlink_to(outside, target_is_directory=True)

        unlink = Path.unlink
    try:
        link(probe)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Directory links unavailable on this OS/account: {exc}")
    unlink(probe)
    original = publish._managed
    replaced = []

    def replace_after_check(path: Path, *, directory: bool = False) -> Path:
        checked = original(path, directory=directory)
        if directory and path.parent.name == "projections" and not replaced:
            link(path)
            replaced.append(path)
        return checked

    monkeypatch.setattr(publish, "_managed", replace_after_check)
    try:
        publisher.stage(CTX, event, evidence)
    except NotFound:
        pass
    finally:
        for path in replaced:
            unlink(path)

    assert (len(replaced), list(outside.iterdir())) == (1, [])


def test_imp17_publish_rejects_raw_proposal_id_lease(lab: Lab) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    publisher.stage(CTX, event, evidence)
    raw_lease = lab.leases.claim(event.target, DEADLINE)

    direct = publisher.publish(CTX, event, evidence, expected=None, lease=raw_lease)
    batched, = publisher.process(CTX, [(event, evidence, raw_lease)])

    assert (direct.swapped, batched.swapped, publisher.current(CTX), publisher.quarantined(CTX)) == (
        False, False, None, (),
    )


@pytest.mark.parametrize("foreign", ["commit-stage", "repair-stage", "other-namespace", "other-revision", "other-digest"])
def test_imp17_publish_rejects_foreign_stage_and_namespace_leases(lab: Lab, foreign: str) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    publisher.stage(CTX, event, evidence)
    if foreign == "commit-stage":
        task_id = execution_task_id(CTX.namespace, "commit", event.target, input_digest=event.digest)
    elif foreign == "repair-stage":
        task_id = execution_task_id(CTX.namespace, "repair", event.target, revision=event.canonical_rev, input_digest=event.digest)
    elif foreign == "other-namespace":
        task_id = execution_task_id("other-ns", "publish", event.target, revision=event.canonical_rev, input_digest=event.digest)
    elif foreign == "other-revision":
        task_id = execution_task_id(CTX.namespace, "publish", event.target, revision=event.canonical_rev + 1, input_digest=event.digest)
    else:
        task_id = execution_task_id(CTX.namespace, "publish", event.target, revision=event.canonical_rev, input_digest=sha256(b"other").hexdigest())
    foreign_lease = lab.leases.claim(task_id, DEADLINE)

    direct = publisher.publish(CTX, event, evidence, expected=None, lease=foreign_lease)
    batched, = publisher.process(CTX, [(event, evidence, foreign_lease)])

    assert (direct.swapped, batched.swapped, publisher.current(CTX), publisher.quarantined(CTX)) == (
        False, False, None, (),
    )


def test_imp17_publish_independent_from_commit_and_repair_with_mfx13_mfx14(lab: Lab) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)

    commit_lease = lab.leases.claim(
        execution_task_id(CTX.namespace, "commit", event.target, input_digest=event.digest), DEADLINE,
    )
    publish_lease = _claim_publish(lab.leases, event)
    repair_lease = lab.leases.claim(
        execution_task_id(CTX.namespace, "repair", event.target, revision=event.canonical_rev, input_digest=event.digest),
        DEADLINE,
    )

    # MFX13: stale/late publish lease rejected without affecting commit/repair leases.
    stale_publish = replace(publish_lease, fence=publish_lease.fence - 1)
    late = publisher.publish(CTX, event, evidence, expected=None, lease=stale_publish)
    after_late = publisher.current(CTX)

    # Valid publish succeeds; MFX14 replay produces one logical effect.
    first = publisher.publish(CTX, event, evidence, expected=None, lease=publish_lease)
    replay = publisher.publish(CTX, event, evidence, expected=None, lease=publish_lease)

    with lab.leases.guard(commit_lease):
        commit_guarded = True
    with lab.leases.guard(repair_lease):
        repair_guarded = True

    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as conn:
        generations = conn.execute(
            "SELECT generation FROM publication_generation WHERE namespace = ?", (CTX.namespace,),
        ).fetchall()

    assert (
        late.swapped, after_late, first.swapped, replay.swapped,
        publisher.current(CTX), generations, commit_guarded, repair_guarded,
    ) == (False, None, True, False, staged.generation, [(staged.generation,)], True, True)


def test_publish_capture_published_generation_skips_claim(monkeypatch) -> None:
    """T-A2: a published, non-current generation needs no lease claim and no staging write."""
    publisher = Lab(Path("."), Mock()).open()
    _, evidence = inputs(1)
    event = CaptureEvent("job", evidence.batch.source)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE outbox(event_id, event_type, job_id, source_id, source_revision)")
    db.execute("CREATE TABLE source_version(source_id, revision, namespace, scope_ids, raw_hash)")
    db.execute("CREATE TABLE raw_object(namespace, scope_ids, sha256, content)")
    db.execute("INSERT INTO outbox VALUES(1, 'SOURCE_CAPTURED', 'job', 'S1', 1)")
    key = (*publish._scope(CTX), sha256(evidence.raw).hexdigest())
    db.execute("INSERT INTO source_version VALUES('S1', 1, ?, ?, ?)", key)
    db.execute("INSERT INTO raw_object VALUES(?, ?, ?, ?)", (*key, evidence.raw))
    store = _stub_capture_store(monkeypatch, lambda _: nullcontext(db))
    monkeypatch.setattr(publisher, "_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(publish, "_qualified_path", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(publisher, "_capture_pipelines", {PARSER: Mock(return_value=evidence)})
    stage = Mock()
    monkeypatch.setattr(publisher, "_stage", stage)
    monkeypatch.setattr(publisher, "_publish", lambda root, ctx, req, *a: publish.PublishResult(req.generation, True))
    current = Mock(return_value=None)
    monkeypatch.setattr(publisher, "current", current)
    monkeypatch.setattr(publisher, "_published", lambda *a, **kw: True)

    def capture(claim):
        return publisher.publish_capture(
            CTX, event, store=store, parser_fp=PARSER, unit_ids=evidence.unit_ids, views=evidence.files, claim=claim,
        )

    with closing(db):
        first = capture(Mock())
        assert first.swapped
        stage.reset_mock()

        def refuse(*args):
            pytest.fail("claim")

        current.return_value = "b" * 64  # the pointer moved on to another capture
        republished = capture(refuse)
        assert republished.generation == first.generation
        assert not republished.swapped and republished.reason == "published"
        current.return_value = first.generation
        again = capture(refuse)
        assert again.generation == first.generation
        assert not again.swapped and again.reason == "current"
        stage.assert_not_called()


def test_published_in_returns_the_pinned_generation_event(lexical_lab: Lab) -> None:
    """A source carried into a later generation is published at that generation's event."""
    publisher = lexical_lab.open()
    first, source = _capture_source(publisher, lexical_lab, 7, "A", None)
    second = _capture_source(publisher, lexical_lab, 3, "B", first)[0]

    # The event is the evidence view's publication order (2), not the capture number or revision.
    with publisher.pin(CTX, second, view="evidence") as token:
        assert publisher.published_in(CTX, token, source) == 2
        assert publisher.published_in(CTX, token, {**source, "revision": 1}) == 2


def test_published_in_older_published_revision_is_none(lexical_lab: Lab) -> None:
    publisher = lexical_lab.open()
    generation, source = _capture_source(publisher, lexical_lab, 7, "A", None)

    with publisher.pin(CTX, generation, view="evidence") as token:
        assert publisher.published_in(CTX, token, {**source, "revision": 8}) is None
        assert publisher.published_in(CTX, token, {**source, "id": "B"}) is None


def test_published_in_after_the_pointer_moved_is_not_found(lexical_lab: Lab) -> None:
    publisher = lexical_lab.open()
    first, source = _capture_source(publisher, lexical_lab, 7, "A", None)
    with publisher.pin(CTX, first, view="evidence") as token:
        assert publisher.published_in(CTX, token, source) == 1
    _capture_source(publisher, lexical_lab, 3, "B", first)

    with pytest.raises(NotFound):
        with publisher.pin(CTX, first, view="evidence") as token:
            publisher.published_in(CTX, token, source)


def _evidence_manifest(lab: Lab, generation: str) -> str:
    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as conn:
        return conn.execute(
            "SELECT manifest FROM evidence_generation WHERE namespace = ? AND generation = ?",
            (CTX.namespace, generation),
        ).fetchone()[0]


def test_manifest_without_removed_sources_is_unchanged(lexical_lab: Lab) -> None:
    """With nothing removed the manifest has no `removed` key: its bytes are the artifact plus `carried`."""
    publisher = lexical_lab.open()
    first = _capture_source(publisher, lexical_lab, 7, "A", None)[0]
    second = _capture_source(publisher, lexical_lab, 3, "B", first)[0]

    parent = json.loads(_evidence_manifest(lexical_lab, first))
    del parent["carried"]
    root = publisher._root(CTX, writer=True)
    own = publish._manifest(root, publisher._staged(root, second), inputs(3, source_id="B")[1])

    assert _evidence_manifest(lexical_lab, second) == publish._json(own | {"carried": {first: parent}})


def test_removal_generation_is_not_an_artifact(lexical_lab: Lab) -> None:
    """A removal generation holds no source of its own, so snapshots and pins list only what it carries."""
    publisher = lexical_lab.open()
    first, kept = _capture_source(publisher, lexical_lab, 7, "A", None)
    _, gone = _capture_source(publisher, lexical_lab, 3, "B", first)

    def claim(target: str, number: int, digest: str) -> Lease:
        task_id = execution_task_id(CTX.namespace, "publish", target, revision=number, input_digest=digest)
        return lexical_lab.leases.claim(task_id, DEADLINE)

    removal = publisher.unpublish_source(CTX, gone, claim=claim)

    assert removal.swapped and publisher.current(CTX, view="evidence") == removal.generation
    with closing(sqlite3.connect(lexical_lab.root / "publication.sqlite")) as conn:
        assert list(snapshot(conn, CTX.namespace, removal.generation, evidence_view=True)) == [first]
    with publisher.pin(CTX, removal.generation, view="evidence") as token:
        assert list(publisher._pinned(CTX, token)[2]) == [first]
        assert publisher.published_in(CTX, token, gone) is None
        assert publisher.published_in(CTX, token, kept) == 3
        assert publisher.removed_in(CTX, token, gone) == 2
        assert publisher.removed_in(CTX, token, kept) is None


def test_lookup_removed_reads_the_generation_that_served_each_source(lexical_lab: Lab) -> None:
    publisher = lexical_lab.open()

    def claim(target: str, number: int, digest: str) -> Lease:
        task_id = execution_task_id(CTX.namespace, "publish", target, revision=number, input_digest=digest)
        return lexical_lab.leases.claim(task_id, DEADLINE)

    removed, current = [], None
    for number, source_id in ((7, "A"), (3, "B")):
        current, source = _capture_source(publisher, lexical_lab, number, source_id, current)
        current = publisher.unpublish_source(CTX, source, claim=claim).generation
        unit_id = next(iter(inputs(number, source_id=source_id)[1].unit_ids.values()))
        removed.append((source, unit_id))

    with publisher.pin(CTX, current, view="evidence") as token:
        for source, unit_id in removed:
            hit = publisher.lookup_removed(CTX, token, source, unit_id)
            assert hit is not None and (hit.unit_id, hit.anchor["source"]) == (unit_id, source)


@pytest.mark.parametrize("ledger", ["merged", "shm", "no-shm"])
@pytest.mark.parametrize("entry", ["stage", "process"])
def test_publisher_newer_ledger_propagates(lab: Lab, entry, ledger) -> None:
    """The refusal keeps the bytes of the ledger, also while its WAL is not merged yet."""
    state = lab.root / "publication.sqlite"
    publisher = lab.open()
    publisher.stage(CTX, *inputs(1))
    if ledger == "merged":
        add_newer_step(state)
    else:
        crash_after_newer_step(state, shm=ledger == "shm")
    before = ledger_files(state)
    event, evidence = inputs(2)

    with pytest.raises(ValueError) as refused:
        if entry == "stage":
            publisher.stage(CTX, event, evidence)
        else:
            publisher.process(CTX, [(event, evidence, _claim_publish(lab.leases, event))])

    assert (type(refused.value).__name__, refused.value.args) == ("SchemaNewer", ("SCHEMA_NEWER",))
    assert ledger_files(state) == before


@pytest.mark.parametrize("known", [True, False], ids=["known-format", "newer-format"])
def test_connection_merges_a_wal_only_of_a_known_format(lab: Lab, known) -> None:
    """The upgrade may come while the connection is open. Its close decides on the format then in the ledger."""
    from cognia.storage import publish as module

    state = lab.root / "publication.sqlite"
    lab.open().stage(CTX, *inputs(1))
    with module._connect(state, create=False) as db:
        db.execute("SELECT * FROM schema_migration").fetchall()
        if known:
            db.execute("CREATE TABLE written (id INTEGER)")
            before = None
        else:
            crash_after_newer_step(state, shm=True)
            before = ledger_files(state)
        assert state.with_name(state.name + "-wal").stat().st_size
        rows = committed(state)

    if known:
        assert set(ledger_files(state)) == {state.name}
    else:
        assert ledger_files(state) == before
    assert committed(state) == rows


def test_late_upgrade_is_refused_without_merging_its_wal(lab: Lab, monkeypatch) -> None:
    """Another program upgrades the ledger after the early check and before the migration."""
    from cognia.storage import publish as module

    state = lab.root / "publication.sqlite"
    publisher = lab.open()
    publisher.stage(CTX, *inputs(1))
    migrate, before = module.migrate, []

    def upgraded(conn, steps):
        crash_after_newer_step(state, shm=True)
        before.append(ledger_files(state))
        return migrate(conn, steps)

    monkeypatch.setattr(module, "migrate", upgraded)
    with pytest.raises(ValueError, match="^SCHEMA_NEWER$"):
        publisher.stage(CTX, *inputs(2))

    assert [ledger_files(state)] == before
