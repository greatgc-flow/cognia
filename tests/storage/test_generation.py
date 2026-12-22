"""IMP-8 namespace coverage through the storage publisher and its reader pins."""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import pytest

from cognia.contracts.ports import CaptureEvent
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.storage import publish
from cognia.storage.generation import snapshot

from .test_publish import CTX, DEADLINE, PARSER, Interrupted, Lab, _claim_publish, _stub_capture_store, inputs, interrupt
from .test_publish import lab as lab


def _commit(store, publisher, revision, source):
    event, evidence = inputs(revision, source_id=source)
    parent = publisher.current(CTX)
    staged = publisher.stage(CTX, event, evidence)
    result = publisher.publish(CTX, event, evidence, expected=parent, lease=_claim_publish(store.leases, event))
    assert result.swapped and result.generation == staged.generation
    return staged


def _check_pin(publisher, token, expected):
    # Unit IDs deliberately repeat across sources. Compare complete lineage and
    # immutable artifact identities, including multiplicity, for both FTS terms.
    for query, offset in (("revision", 0), ("second", 1)):
        actual = sorted(
            (hit.anchor["source"]["id"], artifact, hit.unit_id, hit.anchor)
            for artifact, hit in publisher.lookup_pinned(CTX, token, query)
        )
        reference = []
        for source, (revision, artifact) in sorted(expected.items()):
            _, receipt = inputs(revision, source_id=source)
            span = receipt.batch.primary[offset]
            reference.append((source, artifact, receipt.unit_ids[span.start_byte], span.anchor))
        assert actual == reference


def _check_current(publisher, expected, *, view="canonical"):
    with publisher.pin(CTX, publisher.current(CTX, view=view), view=view) as token:
        _check_pin(publisher, token, expected)


def test_imp8_mfx01_capture_restart_preserves_both_origins_separately(lab: Lab, monkeypatch) -> None:
    writer = lab.open(source_id="canonical")
    canonical = _commit(lab, writer, 1, "canonical")
    receipts = {source: inputs(i, source_id=source)[1] for i, source in enumerate("AB", 1)}
    path = lab.root / "capture.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE outbox(event_id, event_type, job_id, source_id, source_revision)")
        db.execute("CREATE TABLE source_version(source_id, revision, namespace, scope_ids, raw_hash)")
        db.execute("CREATE TABLE raw_object(namespace, scope_ids, sha256, content)")
        for i, (source, receipt) in enumerate(receipts.items(), 1):
            key = (*publish._scope(CTX), sha256(receipt.raw).hexdigest())
            db.execute("INSERT INTO outbox VALUES(?, 'SOURCE_CAPTURED', ?, ?, ?)", (i, f"job-{i}", source, i))
            db.execute("INSERT INTO source_version VALUES(?, ?, ?, ?, ?)", (source, i, *key))
            db.execute("INSERT INTO raw_object VALUES(?, ?, ?, ?)", (*key, receipt.raw))

    _stub_capture_store(monkeypatch, lambda instance: closing(sqlite3.connect(instance.path)))
    store = publish.SQLiteCaptureStore(path)
    monkeypatch.setattr(writer, "_capture_pipelines", {PARSER: lambda ctx, ref, authority: receipts[ref["id"]]})

    def claim(job, revision, digest):
        task = execution_task_id(CTX.namespace, "publish", job, revision=revision, input_digest=digest)
        return lab.leases.claim(task, DEADLINE)

    expected = {}
    for i, (source, receipt) in enumerate(receipts.items(), 1):
        event = CaptureEvent(f"job-{i}", receipt.batch.source)
        result = writer.publish_capture(CTX, event, store=store, parser_fp=PARSER, unit_ids=receipt.unit_ids,
                                        views=receipt.files, claim=claim)
        assert result.swapped
        expected[source] = i, result.generation
    reopened = lab.open(source_id="canonical")
    assert reopened.current(CTX) == canonical.generation
    _check_current(reopened, expected, view="evidence")
    _check_current(reopened, {"canonical": (1, canonical.generation)})


@pytest.mark.parametrize("order", ["ABC", "CAB", "BCA"])
def test_imp8_mfx01_every_successor_matches_reference_after_restart(lab: Lab, order: str) -> None:
    sources = dict(enumerate(order, 1))
    expected = {}
    for revision, source in sources.items():
        staged = _commit(lab, lab.open(sources=sources), revision, source)
        expected[source] = revision, staged.generation
        _check_current(lab.open(sources=sources), expected)


def test_imp8_restart_retains_100_and_replacement_reuses_99(lab: Lab) -> None:
    sources = {i: f"source-{i}" for i in range(1, 101)}
    publisher = lab.open(sources=sources)
    expected = {}
    for revision, source in sources.items():
        staged = _commit(lab, publisher, revision, source)
        expected[source] = revision, staged.generation
    reopened = lab.open(sources=sources)
    _check_current(reopened, expected)
    sources[101] = sources[50]
    replacement = _commit(lab, reopened, 101, sources[50])
    expected[sources[50]] = 101, replacement.generation
    _check_current(lab.open(sources=sources), expected)


def test_imp8_at27_narrow_replacement_preserves_wide_reader(lab: Lab, monkeypatch) -> None:
    narrow = replace(CTX, actor_ref="writer-b", effective_scope_ids=("B",))
    revoked = set()
    visible = lab.visible

    def authorized(ctx, refs):
        return tuple(ref for ref in visible(ctx, refs) if ref["id"] not in revoked
                     and (ctx != narrow or ref["id"] == "B"))

    monkeypatch.setattr(lab, "visible", authorized)
    sources = {1: "A", 2: "B", 3: "B"}
    reader = lab.open(sources=sources)
    a = _commit(lab, reader, 1, "A")
    b = _commit(lab, reader, 2, "B")
    writer = lab.open(sources=sources)
    event, evidence = inputs(3, source_id="B")
    new = writer.stage(narrow, event, evidence)
    assert writer.publish(narrow, event, evidence, expected=b.generation,
                          lease=_claim_publish(lab.leases, event)).swapped
    with writer.pin(narrow, new.generation) as token:
        assert [key for key, _ in writer.lookup_pinned(narrow, token, "revision")] == [new.generation]
    with reader.pin(CTX, new.generation) as token:
        _check_pin(reader, token, {"A": (1, a.generation), "B": (3, new.generation)})
        with lab.freeze_visibility():
            revoked.add("A")
        _check_pin(reader, token, {"B": (3, new.generation)})


def _legacy_parent(lab: Lab, *, wrong_body: bool):
    sources = {1: "A", 2: "B"}
    a = _commit(lab, lab.open(sources=sources), 1, "A")
    _, prior = inputs(1, source_id="A")
    if wrong_body:
        # Model a pre-IMP-5 installation that hashed an already incorrect FTS body.
        with closing(sqlite3.connect(a.lexical_path)) as db, db:
            db.execute("UPDATE lexical_fts SET body='wrong' WHERE rowid IN "
                       "(SELECT row_id FROM lexical_units WHERE unit_id='first')")
    digest = sha256(a.lexical_path.read_bytes()).hexdigest()
    legacy = {"source": prior.batch.source, "lexical_hash": digest,
              "files": {name: [prior.hashes[name], len(body)] for name, body in prior.files.items()}}
    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as db, db:
        db.execute("UPDATE publication_generation SET manifest=? WHERE generation=?",
                   (json.dumps(legacy), a.generation))
    return lab.open(sources=sources), a, digest


@pytest.mark.parametrize("wrong_body", [False, True], ids=["clean", "digest-matching-wrong-body"])
def test_imp8_mfx23_legacy_parent_requires_rebuild_before_cas(lab: Lab, wrong_body: bool) -> None:
    writer, a, digest = _legacy_parent(lab, wrong_body=wrong_body)
    event, evidence = inputs(2, source_id="B")
    writer.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    with pytest.raises(RuntimeError, match="^rebuild required: re-ingest from source$"):
        writer.publish(CTX, event, evidence, expected=a.generation, lease=lease, before_cas=interrupt)
    assert writer.current(CTX) == a.generation
    assert sha256(a.lexical_path.read_bytes()).hexdigest() == digest


def test_imp8_mfx23_pinned_legacy_digest_matching_wrong_body_requires_rebuild(lab: Lab) -> None:
    reader, a, _ = _legacy_parent(lab, wrong_body=True)
    with reader.pin(CTX, a.generation) as token:
        with pytest.raises(RuntimeError, match="^rebuild required: re-ingest from source$"):
            reader.lookup_pinned(CTX, token, "wrong")


@pytest.mark.parametrize("legacy", [True, False], ids=["clean-legacy", "verified"])
def test_imp8_mfx23_pinned_projection_requires_verification_record(lab: Lab, legacy: bool) -> None:
    if legacy:
        reader, a, _ = _legacy_parent(lab, wrong_body=False)
    else:
        reader = lab.open(sources={1: "A"})
        a = _commit(lab, reader, 1, "A")
    with reader.pin(CTX, a.generation) as token:
        if legacy:
            with pytest.raises(RuntimeError, match="^rebuild required: re-ingest from source$"):
                reader.read_pinned(CTX, token, "wiki.md")
        else:
            _, evidence = inputs(1, source_id="A")
            assert reader.read_pinned(CTX, token, "wiki.md") == evidence.files["wiki.md"]


def test_imp8_at27_pinned_replacement_and_source_revocation(lab: Lab, monkeypatch) -> None:
    sources = {1: "A", 2: "B", 3: "B", 4: "C"}
    denied = set()
    visible = lab.visible

    def authorized(ctx, refs):
        return tuple(ref for ref in visible(ctx, refs) if ref["id"] not in denied)

    monkeypatch.setattr(lab, "visible", authorized)
    publisher = lab.open(sources=sources)
    a = _commit(lab, publisher, 1, "A")
    b = _commit(lab, publisher, 2, "B")
    with publisher.pin(CTX, b.generation) as old:
        new = _commit(lab, publisher, 3, "B")
        _check_pin(publisher, old, {"A": (1, a.generation), "B": (2, b.generation)})
        _check_current(publisher, {"A": (1, a.generation), "B": (3, new.generation)})
        with lab.freeze_visibility():
            denied.add("A")
        _check_pin(publisher, old, {"B": (2, b.generation)})
        _check_current(publisher, {"B": (3, new.generation)})
        c = _commit(lab, publisher, 4, "C")
    _check_current(lab.open(sources=sources), {"B": (3, new.generation), "C": (4, c.generation)})
    assert a.lexical_path.is_file() and b.lexical_path.is_file()


def test_imp8_mfx38_competing_successors_leave_one_complete_winner(lab: Lab) -> None:
    sources = {1: "A", 2: "B", 3: "C", 4: "D"}
    writer = lab.open(sources=sources)
    a = _commit(lab, writer, 1, "A")
    b = _commit(lab, writer, 2, "B")
    event, evidence = inputs(3, source_id="C")
    c = writer.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    with pytest.raises(Interrupted):
        writer.publish(CTX, event, evidence, expected=b.generation, lease=lease, before_cas=interrupt)
    rival = lab.open(sources=sources)
    assert rival.current(CTX) == b.generation
    parent = {"A": (1, a.generation), "B": (2, b.generation)}
    _check_current(rival, parent)
    other, receipt = inputs(4, source_id="D")
    rival.stage(CTX, other, receipt)
    winner = writer.publish(CTX, event, evidence, expected=b.generation, lease=lease)
    loser = rival.publish(CTX, other, receipt, expected=b.generation, lease=_claim_publish(lab.leases, other))
    assert winner.swapped and not loser.swapped and rival.current(CTX) == c.generation
    _check_current(rival, {**parent, "C": (3, c.generation)})


def test_imp8_mfx23_damaged_carried_placement_reported_missing(lab: Lab) -> None:
    # D1: carry reads metadata only; a damaged carried placement is caught by search, not by publish.
    sources = {1: "A", 2: "B", 3: "C"}
    writer = lab.open(sources=sources)
    a = _commit(lab, writer, 1, "A")
    b = _commit(lab, writer, 2, "B")
    event, evidence = inputs(3, source_id="C")
    c = writer.stage(CTX, event, evidence)
    with closing(sqlite3.connect(a.lexical_path)) as db, db:
        db.execute("DELETE FROM lexical_fts WHERE rowid IN (SELECT row_id FROM lexical_units WHERE unit_id='first')")
        assert db.execute("SELECT count(*) FROM lexical_fts").fetchone() == (1,)
    result = writer.publish(CTX, event, evidence, expected=b.generation, lease=_claim_publish(lab.leases, event))
    assert result.swapped
    reader = lab.open(sources=sources)
    assert reader.current(CTX) == c.generation
    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as db:
        carried = snapshot(db, CTX.namespace, c.generation, evidence_view=False)[a.generation]
    info = os.stat(a.lexical_path)
    # F17 guard: the damage must be visible to a stat check, or this test proves nothing about it.
    assert [info.st_size, info.st_mtime_ns] != carried["lexical_stat"]
    with reader.pin(CTX, c.generation) as token:
        found = reader.search_pinned(CTX, token, "revision")
    assert not found.stale
    assert [ref["id"] for ref in found.missing] == ["A"]
    assert {hit.anchor["source"]["id"] for _, hit, _ in found.hits} == {"B", "C"}
