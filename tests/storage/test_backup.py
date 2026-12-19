import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

from cognia.storage import backup


def test_at19_wal(tmp_path: Path) -> None:
    source_path = tmp_path / "source.sqlite3"
    main_only_path = tmp_path / "main-only.sqlite3"
    destination_path = tmp_path / "destination.sqlite3"

    with (
        closing(sqlite3.connect(source_path)) as source,
        closing(sqlite3.connect(destination_path)) as destination,
    ):
        source.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)")
        source.commit()
        assert source.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        assert source.execute("PRAGMA wal_autocheckpoint = 0").fetchone() == (0,)
        source.execute("INSERT INTO records VALUES (?, ?)", (1, "committed to WAL"))
        source.commit()

        copyfile(source_path, main_only_path)
        with closing(sqlite3.connect(main_only_path)) as main_only:
            assert main_only.execute("SELECT COUNT(*) FROM records").fetchone() == (0,)

        backup.copy_sqlite_snapshot(source, destination)

        rows = "SELECT id, value FROM records ORDER BY id"
        assert destination.execute(rows).fetchall() == [(1, "committed to WAL")]
        assert destination.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

        destination.execute("INSERT INTO records VALUES (?, ?)", (2, "destination only"))
        destination.commit()
        assert destination.execute(rows).fetchall() == [
            (1, "committed to WAL"),
            (2, "destination only"),
        ]
        assert source.execute(rows).fetchall() == [(1, "committed to WAL")]


# --- NN1: restored-copy deny-ledger replay ---------------------------------

from dataclasses import replace  # noqa: E402

import pytest  # noqa: E402

from cognia.contracts.ports import RefV1  # noqa: E402
from cognia.storage import deny  # noqa: E402
from tests.storage.test_deny import _CTX, _SOURCE, FakeLedger, _connect, _revocation, _seed  # noqa: E402

_SOURCE_B = RefV1(namespace=_CTX.namespace, kind="source_version", id="source-b", revision=1)


def _copy(live: Path, restored: Path) -> None:
    with closing(_connect(live)) as source, closing(_connect(restored)) as destination:
        backup.copy_sqlite_snapshot(source, destination)


def _count(path: Path, table: str) -> int:
    with closing(_connect(path)) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def _epoch(path: Path) -> int:
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT policy_epoch FROM namespace_policy WHERE namespace = ?", (_CTX.namespace,),
        ).fetchone()[0]


def _candidates():
    return tuple(
        RefV1(namespace=_CTX.namespace, kind=kind, id=ref_id, revision=1)
        for kind, ref_id in (("wiki_section", "wiki-a"), ("index_unit", "index-a"), ("span", "span-b"))
    )


def test_mfx26_old(tmp_path: Path) -> None:
    live, restored = tmp_path / "live.sqlite3", tmp_path / "restored.sqlite3"
    _seed(live)
    ledger = FakeLedger()
    _copy(live, restored)
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=lambda: _connect(live))

    def connect():
        return _connect(restored)

    refs = _candidates()
    assert deny.filter_visible(_CTX, refs, ledger=ledger, connect=connect) == ()

    receipts = backup.replay_deny_ledger(_CTX, ledger=ledger, connect=connect)
    assert receipts == (deny.DenyReceipt(entry.event_id, 1, _CTX.policy_epoch + 1),)

    fresh = replace(_CTX, policy_epoch=receipts[0].policy_epoch)
    assert deny.filter_visible(fresh, refs, ledger=ledger, connect=connect) == (
        RefV1(namespace=_CTX.namespace, kind="span", id="span-b", revision=1),
    )
    assert _count(restored, "purge_intent") == 1

    assert backup.replay_deny_ledger(fresh, ledger=ledger, connect=connect) == ()
    assert _epoch(restored) == receipts[0].policy_epoch


def test_backup_replay_partial_lag(tmp_path: Path) -> None:
    live, restored = tmp_path / "live.sqlite3", tmp_path / "restored.sqlite3"
    _seed(live)
    ledger = FakeLedger()
    first = _revocation(ledger)
    deny.apply_revocation(_CTX, first, ledger=ledger, connect=lambda: _connect(live))
    _copy(live, restored)
    second = _revocation(ledger, checkpoint=2, target=_SOURCE_B)

    restored_ctx = replace(_CTX, policy_epoch=_CTX.policy_epoch + 1)
    receipts = backup.replay_deny_ledger(restored_ctx, ledger=ledger, connect=lambda: _connect(restored))
    assert receipts == (deny.DenyReceipt(second.event_id, 2, restored_ctx.policy_epoch + 1),)
    assert _count(restored, "deny_event") == 2


def test_backup_replay_fails_closed(tmp_path: Path) -> None:
    live, restored = tmp_path / "live.sqlite3", tmp_path / "restored.sqlite3"
    _seed(live)
    _copy(live, restored)
    ledger = FakeLedger()
    _revocation(ledger)

    class MissingEvent(FakeLedger):
        def event_at(self, namespace, scope_ids, checkpoint):
            return None

    missing = MissingEvent()
    missing._heads = dict(ledger._heads)
    missing._events = dict(ledger._events)

    def connect():
        return _connect(restored)

    with pytest.raises(ValueError, match="^DENIED$"):
        backup.replay_deny_ledger(_CTX, ledger=missing, connect=connect)
    assert _count(restored, "deny_event") == 0
    assert deny.filter_visible(_CTX, _candidates(), ledger=missing, connect=connect) == ()

    # Copy ahead of the ledger.
    ahead, ahead_copy = tmp_path / "ahead.sqlite3", tmp_path / "ahead-copy.sqlite3"
    _seed(ahead)
    source_ledger = FakeLedger()
    entry = _revocation(source_ledger)
    deny.apply_revocation(_CTX, entry, ledger=source_ledger, connect=lambda: _connect(ahead))
    _copy(ahead, ahead_copy)
    ahead_ctx = replace(_CTX, policy_epoch=_CTX.policy_epoch + 1)
    with pytest.raises(ValueError, match="^CONFLICT$"):
        backup.replay_deny_ledger(ahead_ctx, ledger=FakeLedger(), connect=lambda: _connect(ahead_copy))
    assert _count(ahead_copy, "deny_event") == 1


# --- NN4: restore rebuild request -------------------------------------------

from cognia.storage.reference import StageOutput  # noqa: E402
from cognia.storage.dependencies import LineageEdge  # noqa: E402

_VERIFIED = {"verified": True, "quarantined": False, "activated": False}
_VISIBLE_SPAN = RefV1(namespace=_CTX.namespace, kind="span", id="span-b", revision=1)


def _seeded_copy(live: Path, restored: Path) -> FakeLedger:
    _seed(live)
    _copy(live, restored)
    return FakeLedger()


def _lagging_copy(tmp_path: Path) -> tuple[Path, FakeLedger]:
    live, restored = tmp_path / "live.sqlite3", tmp_path / "restored.sqlite3"
    ledger = _seeded_copy(live, restored)
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=lambda: _connect(live))
    return restored, ledger


def _recording_builder(calls: list[str]):
    def build_stage(ref, *, use_cache: bool) -> StageOutput:
        assert use_cache is False
        calls.append(ref["id"])
        return StageOutput(ref=ref, owner="owner-a", edges=())

    return build_stage


def test_mfx26_isolation(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    refs = _candidates()

    def connect():
        return _connect(restored)

    denied = (
        {"verified": False, "quarantined": False, "activated": False},
        {"verified": True, "quarantined": True, "activated": False},
        {"verified": True, "quarantined": False, "activated": True},
        {"quarantined": False, "activated": False},
    )
    for verification in denied:
        calls: list[str] = []
        with pytest.raises(ValueError, match="^DENIED$"):
            backup.request_restore_rebuild(
                _CTX, verification=verification, ledger=ledger, connect=connect,
                after_revision=0, target_revision=1, deltas={1: refs}, prior_outputs=(),
                inventory=refs, build_stage=_recording_builder(calls),
            )
        assert calls == []
        assert _count(restored, "deny_event") == 0

    calls = []
    result = backup.request_restore_rebuild(
        _CTX, verification=_VERIFIED, ledger=ledger, connect=connect,
        after_revision=0, target_revision=1, deltas={1: refs}, prior_outputs=(),
        inventory=refs, build_stage=_recording_builder(calls),
    )
    assert result.activated is False
    assert len(result.receipts) == 1
    assert result.receipts[0].policy_epoch == _CTX.policy_epoch + 1
    assert result.policy_epoch == _CTX.policy_epoch + 1
    assert result.visible_inventory == (_VISIBLE_SPAN,)
    assert calls == ["span-b"]
    assert [output.ref["id"] for output in result.catch_up.outputs] == ["span-b"]
    assert _count(restored, "deny_event") == 1


def test_restore_rebuild_gap_forces_full_rebuild(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    refs = _candidates()
    calls: list[str] = []
    result = backup.request_restore_rebuild(
        _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
        after_revision=0, target_revision=2, deltas={2: refs}, prior_outputs=(),
        inventory=refs, build_stage=_recording_builder(calls),
    )
    assert result.activated is False
    assert result.visible_inventory == (_VISIBLE_SPAN,)
    assert calls == ["span-b"]
    assert len(result.catch_up.outputs) == len(result.visible_inventory)
    assert result.catch_up.revision == 2


def test_restore_rebuild_drops_prior_outputs_after_revocation(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    refs = _candidates()
    dependent = _SOURCE_B
    prior = StageOutput(
        ref=dependent,
        owner="stale-owner",
        edges=(
            LineageEdge(from_ref=dependent, to_ref=refs[0], relation="derived_from"),
            LineageEdge(from_ref=dependent, to_ref=refs[2], relation="derived_from"),
        ),
    )
    calls: list[str] = []
    result = backup.request_restore_rebuild(
        _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
        after_revision=0, target_revision=1, deltas={1: refs}, prior_outputs=(prior,),
        inventory=(*refs, dependent), build_stage=_recording_builder(calls),
    )
    assert dependent in result.visible_inventory
    # Full rebuild: unchanged visible dependent is rebuilt from current state, not the stale prior.
    assert calls == [ref["id"] for ref in result.visible_inventory]
    assert dependent["id"] in calls
    rebuilt = [output for output in result.catch_up.outputs if output.ref == dependent]
    assert len(rebuilt) == 1 and rebuilt[0].owner == "owner-a" and rebuilt[0].edges == ()


def test_restore_rebuild_zero_receipts_keeps_delta_path(tmp_path: Path) -> None:
    live, restored = tmp_path / "live.sqlite3", tmp_path / "restored.sqlite3"
    ledger = _seeded_copy(live, restored)
    delta_ref = _candidates()[0]
    dependent = _SOURCE_B
    prior = StageOutput(ref=dependent, owner="prior-owner", edges=())
    calls: list[str] = []
    result = backup.request_restore_rebuild(
        _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
        after_revision=0, target_revision=1, deltas={1: (delta_ref,)}, prior_outputs=(prior,),
        inventory=(delta_ref, dependent), build_stage=_recording_builder(calls),
    )
    assert result.receipts == ()
    assert result.visible_inventory == (delta_ref, dependent)
    assert calls == [delta_ref["id"]]
    assert [output for output in result.catch_up.outputs if output.ref == dependent] == [prior]


def test_restore_rebuild_rejects_invalid_range_before_replay_with_empty_inventory(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    calls: list[str] = []
    with pytest.raises(ValueError, match="^target revision precedes the checkpoint$"):
        backup.request_restore_rebuild(
            _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
            after_revision=1, target_revision=0, deltas={}, prior_outputs=(),
            inventory=(), build_stage=_recording_builder(calls),
        )
    assert _count(restored, "deny_event") == 0
    assert _epoch(restored) == _CTX.policy_epoch
    assert calls == []


def test_restore_rebuild_returns_empty_result_when_all_refs_are_revoked(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    refs = _candidates()[:2]
    calls: list[str] = []
    result = backup.request_restore_rebuild(
        _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
        after_revision=0, target_revision=1, deltas={1: refs}, prior_outputs=(),
        inventory=refs, build_stage=_recording_builder(calls),
    )
    assert result.activated is False
    assert len(result.receipts) == 1
    assert result.receipts[0].policy_epoch == result.policy_epoch == _CTX.policy_epoch + 1
    assert result.visible_inventory == ()
    assert result.catch_up.revision == 1
    assert result.catch_up.outputs == ()
    assert _count(restored, "deny_event") == 1
    assert calls == []


def test_restore_rebuild_malformed_delta_is_denied(tmp_path: Path) -> None:
    restored, ledger = _lagging_copy(tmp_path)
    calls: list[str] = []
    with pytest.raises(ValueError, match="^DENIED$"):
        backup.request_restore_rebuild(
            _CTX, verification=_VERIFIED, ledger=ledger, connect=lambda: _connect(restored),
            after_revision=0, target_revision=1, deltas={1: ({"bad": "ref"},)}, prior_outputs=(),
            inventory=_candidates(), build_stage=_recording_builder(calls),
        )
    assert calls == []
