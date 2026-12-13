import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.ports import AuthorityContext, Lease, RefV1, StoredResult
from cognia.domain.anchors import make_anchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.runtime.leases import LeaseStore
from cognia.storage import publish
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.registered_roots import RegisteredRoots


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

    def open(self):
        return publish.Publisher(
            registered_roots={(CTX.namespace, ROOT_ID): self.root},
            root_id=ROOT_ID,
            lease_guard=self,
            current_epoch=lambda: self.epoch,
            visible_refs=self.visible,
            now=lambda: NOW,
        )


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    root = tmp_path / "registered"
    root.mkdir()
    marker = b"synthetic lab root\n"
    (root / ".cognia-root").write_bytes(marker)
    roots = RegisteredRoots({(CTX.namespace, ROOT_ID): root})
    if roots.read(CTX, ROOT_ID, ".cognia-root", len(marker) + 1) != marker:
        raise RuntimeError("Synthetic root marker could not be verified")
    leases = LeaseStore(root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    return Lab(root, leases)


def inputs(revision: int, *, poison: bool = False):
    proposal = f"proposal-{revision}"
    t3 = StoredResult(
        sha256(f"apply {proposal}".encode()).hexdigest(),
        {"status": "OK", "data": {"canonical_rev": revision, "receipt_ref": {
            "namespace": CTX.namespace, "kind": "receipt", "id": f"receipt-{revision}", "revision": 1,
        }}},
    )
    event = publish.OutboxEvent(
        namespace=CTX.namespace,
        canonical_rev=revision,
        event_type="CANONICAL_COMMITTED",
        target=proposal,
        digest=sha256(proposal.encode()).hexdigest(),
        receipt=t3,
    )
    source: RefV1 = {"namespace": CTX.namespace, "kind": "source_version", "id": "S1", "revision": revision}
    first = f"revision {revision}\n".encode()
    raw = first + b"second unit\n"
    spans = []
    for start, end in ((0, len(first)), (len(first), len(raw))):
        anchor = make_anchor(source, raw, start, end, PARSER)
        spans.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
    wiki = f"# Revision {revision}\n".encode()
    dense = f"synthetic dense view {revision}\n".encode()
    evidence = publish.EvidenceReceipt(
        batch=SpanBatch(source, PARSER, tuple(spans), {}),
        raw=raw,
        unit_ids={0: "first", len(first): "second"},
        files={"wiki.md": wiki, "dense.bin": dense},
        hashes={"wiki.md": sha256(wiki).hexdigest(), "dense.bin": sha256(b"bad" if poison else dense).hexdigest()},
    )
    return event, evidence


def seed_prior(publisher, lab: Lab) -> str:
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    lease = lab.leases.claim(event.target, DEADLINE)
    publisher.publish(CTX, event, evidence, expected=None, lease=lease)
    return staged.generation


def test_mfx23_repair(lab: Lab) -> None:  # X18
    publisher = lab.open()
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    lease = lab.leases.claim(event.target, DEADLINE)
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
    publisher.repair(CTX, event, evidence, only=before.missing)
    after = publisher.publish(CTX, event, evidence, expected=None, lease=lease)
    with closing(sqlite3.connect(staged.lexical_path)) as db:
        unrelated_gaps = LexicalIndex(db).verify("unrelated", evidence.batch, evidence.unit_ids)

    assert (before.missing, before.swapped, pointer, after.missing, after.swapped, unrelated_gaps) == (
        {"second"}, False, None, set(), True, {"first"},
    )


def test_publish_orphan(lab: Lab) -> None:
    publisher = lab.open()
    event, evidence = inputs(1)
    staged = publisher.stage(CTX, event, evidence)
    with closing(sqlite3.connect(staged.lexical_path)) as db, db:
        orphan_ids = evidence.unit_ids | {0: "orphan"}
        LexicalIndex(db).stage(staged.generation, evidence.batch, evidence.raw, orphan_ids, only={"orphan"})

    result = publisher.publish(CTX, event, evidence, expected=None, lease=lab.leases.claim(event.target, DEADLINE))

    assert (result.missing, result.orphans, result.swapped, publisher.current(CTX)) == (
        set(), {"orphan"}, False, None,
    )


def test_mfx38_crash(lab: Lab) -> None:  # AT27, X07
    publisher = lab.open()
    prior = seed_prior(publisher, lab)
    event, evidence = inputs(2)
    lease = lab.leases.claim(event.target, DEADLINE)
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
    lease = lab.leases.claim(event.target, DEADLINE)
    with pytest.raises(Interrupted):
        publisher.publish(CTX, event, evidence, expected=prior, lease=lease, before_cas=interrupt)

    lab.leases = LeaseStore(lab.root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)
    lab.leases.recover()
    retry_lease = lab.leases.claim(event.target, DEADLINE)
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
    lease = lab.leases.claim(event.target, DEADLINE)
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
    lease = lab.leases.claim(event.target, DEADLINE)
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
        publisher.publish(CTX, event, evidence, expected=prior, lease=lab.leases.claim(event.target, DEADLINE))
        active = lab.open().current(CTX)
        old = publisher.read_pinned(CTX, pin, "wiki.md")
        lab.ledger_checkpoint = 1
        blocked = publisher.read_pinned(CTX, pin, "wiki.md")

    assert (active, old, blocked) == (staged.generation, b"# Revision 1\n", None)


def test_publish_poison(lab: Lab) -> None:
    publisher = lab.open()
    poison, invalid = inputs(1, poison=True)
    healthy, evidence = inputs(2)
    poison_lease = lab.leases.claim(poison.target, DEADLINE)
    healthy_lease = lab.leases.claim(healthy.target, DEADLINE)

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

    assert (after[:-1], after[-1][0], policy, violations) == (
        before, 5, [(CTX.namespace, CTX.policy_epoch)], [],
    )
