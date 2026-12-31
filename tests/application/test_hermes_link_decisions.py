"""Invented decision and recovery fixtures for Hermes export HE3."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from cognia.application import hermes_link_select as selector
from cognia.application.hermes_link_source import parse_forms

_COMMIT = "a" * 40
_NEXT_COMMIT = "b" * 40
_GRADES = ("general", "internal", "personal", "sensitive")
_FIRST_PART = b"First invented note\n"
_FORM = {
    "name": "companion",
    "header": [],
    "close": None,
    "split": False,
    "original": "none",
    "not_first": [],
    "nowhere": [],
}


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rules(order=_GRADES, *, ineligible=("sensitive",)) -> bytes:
    return _json({
        "rules_version": "gr-1",
        "grades": [{"name": name, "eligible": name not in ineligible} for name in order],
    })


def _policy(
    decisions,
    grade="general",
    *,
    commit=_COMMIT,
    rule_revision=1,
    rule_data=None,
    confirmed=True,
    supplied_part=_FIRST_PART,
):
    if rule_data is None:
        rule_data = _rules()
    forms = parse_forms(_json({"forms_version": "sf-1", "forms": [_FORM]}))
    second = b"Second invented note\n"
    items = [
        {
            "id": ident,
            "role": "content",
            "form": "companion",
            "grade": item_grade,
            "confirmed": checked,
            "cited": [f"{ident}.txt"],
            "parts": [{"key": f"notes/{ident}.txt", "sha256": _digest(raw)}],
            "original": None,
            "original_name": None,
        }
        for ident, item_grade, checked, raw in (
            ("demo-a", grade, confirmed, _FIRST_PART),
            ("demo-b", "general", True, second),
        )
    ]
    inventory = selector.parse_inventory(
        _json({"inventory_version": "si-1", "commit": commit, "synthetic": True, "items": items}),
        forms,
    )
    selection = selector.select(
        inventory,
        forms,
        selector.parse_grade_rules(rule_data),
        {"demo-a": {"notes/demo-a.txt": supplied_part}, "demo-b": {"notes/demo-b.txt": second}},
    )
    return decisions.PolicyInput(
        inventory=inventory, selection=selection, rule_revision=rule_revision, rule_data=rule_data
    )


def _pair(root: Path) -> tuple[Path, Path]:
    store = root / "backup-domain" / "decisions.json"
    marker = root / "independent-domain" / "high-water.json"
    store.parent.mkdir(parents=True)
    marker.parent.mkdir(parents=True)
    counters = {"export_number": 4, "policy_revision": 0}
    store.write_bytes(_json({"store_version": "hd-1", **counters, "history": []}))
    marker.write_bytes(_json({"marker_version": "hw-1", **counters}))
    return store, marker


def _files(paths: tuple[Path, Path]) -> tuple[bytes, bytes]:
    store, marker = paths
    return store.read_bytes(), marker.read_bytes()


def _ids(items) -> tuple[str, ...]:
    return tuple(item.id for item in items)


def _refusal(decisions, call, *args, **kwargs):
    with pytest.raises(decisions.DecisionRefused) as caught:
        call(*args, **kwargs)
    error = caught.value
    assert isinstance(error.code, str) and error.code.strip()
    assert isinstance(error.detail, str) and error.detail.strip()
    for private in ("demo-a", "demo-b", "decisions.json", "high-water.json", "invented-private"):
        assert private not in str(error)
        assert private not in repr(error)
    assert error.__cause__ is None and error.__context__ is None
    return error


def _decision(grade: str, *, withdrawn: bool = False, eligible: bool = True) -> dict:
    return {"grade": grade, "withdrawn": withdrawn, "eligible": eligible and not withdrawn}


def _approval(policy_revision, before, after, old_policy, new_policy=None, *, ident="demo-a"):
    if new_policy is None:
        new_policy = old_policy
    return _json({
        "approval_version": "ha-1",
        "id": ident,
        "policy_revision": policy_revision,
        "previous": before,
        "proposed": after,
        "previous_rule": {"revision": old_policy.rule_revision, "digest": _digest(old_policy.rule_data)},
        "proposed_rule": {"revision": new_policy.rule_revision, "digest": _digest(new_policy.rule_data)},
    })


def test_store_must_be_current_and_readable(tmp_path: Path) -> None:
    """HE3-1 (fault 10)."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    old_store, _ = _files(paths)
    initial = lane.evaluate(policy)
    assert _ids(initial.items) == ("demo-a", "demo-b")
    assert (initial.export_number, initial.policy_revision) == (4, 0)
    lane.set_decision(policy, "demo-a", grade="internal")
    current = _files(paths)
    assert lane.evaluate(policy).policy_revision == 1

    store.unlink()
    _refusal(decisions, lane.evaluate, policy)
    store.mkdir()  # An existing directory cannot be read as a state file on either platform.
    _refusal(decisions, lane.evaluate, policy)
    store.rmdir()
    store.write_bytes(old_store)
    _refusal(decisions, lane.evaluate, policy)
    assert marker.read_bytes() == current[1]

    for path, valid, version in zip(paths, current, ("store_version", "marker_version"), strict=True):
        decoded = json.loads(valid)
        malformed_records = (
            b'{"invented-private":',
            _json({key: value for key, value in decoded.items() if key != version}),
            _json({**decoded, version: "unknown-version"}),
            _json({**decoded, "invented-private": 1}),
            _json({**decoded, "export_number": True}),
            _json({**decoded, "policy_revision": True}),
            valid[:-1] + b', "export_number": 4}',
        )
        for malformed in malformed_records:
            path.write_bytes(malformed)
            _refusal(decisions, lane.evaluate, policy)
        path.write_bytes(valid)
    assert (lane.evaluate(policy).export_number, lane.evaluate(policy).policy_revision) == (4, 1)


def test_current_withdrawal_overrides_old_inventory(tmp_path: Path) -> None:
    """HE3-2 (faults 9, 10)."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    lane = decisions.DecisionStore(*paths)
    old = _policy(decisions, "internal")
    latest = _policy(decisions, "internal", commit=_NEXT_COMMIT)
    assert _ids(lane.evaluate(old).items) == ("demo-a", "demo-b")
    lane.set_decision(latest, "demo-a", grade="internal", withdrawn=True)

    result = decisions.DecisionStore(*paths).evaluate(old)
    assert _ids(old.selection.items) == ("demo-a", "demo-b")
    assert _ids(result.items) == ("demo-b",)
    assert result.withdrawn_ids == frozenset({"demo-a"})
    assert result.refused_ids == frozenset({"demo-a"})
    assert "demo-a" not in repr(result)
    assert "demo-b" not in repr(result.effective_grades)
    with pytest.raises(TypeError):
        result.effective_grades["demo-b"] = "general"
    _refusal(decisions, result.check_candidate_set, _ids(old.selection.items))
    # Both audit passes must receive the filtered set. HE6A owns the audits themselves.
    for audit_phase in ("pre-render", "post-render"):
        result.check_candidate_set(_ids(result.items))
        assert result.items == (old.selection.items[1],), audit_phase


def test_effective_grade_uses_the_stricter_rank(tmp_path: Path) -> None:
    """HE3-3."""
    import cognia.application.hermes_link_decisions as decisions

    order = ("general", "umber", "amber", "azure")
    renamed = _rules(order, ineligible=("azure",))
    cases = (
        (None, "internal", "personal", "personal", True),
        (None, "personal", "internal", "personal", True),
        (None, "sensitive", "personal", "sensitive", False),
        (None, "personal", "sensitive", "sensitive", False),
        (_rules(("general", "personal", "internal", "sensitive")), "personal", "internal", "internal", True),
        (renamed, "amber", "umber", "amber", True),
        (renamed, "umber", "amber", "amber", True),
        (renamed, "amber", "azure", "azure", False),
    )
    for index, (rules, inventory, stored, effective, eligible) in enumerate(cases):
        lane = decisions.DecisionStore(*_pair(tmp_path / str(index)))
        lane.set_decision(_policy(decisions, rule_data=rules), "demo-a", grade=stored)
        result = lane.evaluate(_policy(decisions, inventory, rule_data=rules))
        assert result.effective_grades["demo-a"] == effective
        assert _ids(result.items) == (("demo-a", "demo-b") if eligible else ("demo-b",))
        assert ("demo-a" in result.refused_ids) is not eligible

    paths = _pair(tmp_path / "prior-refusals")
    lane = decisions.DecisionStore(*paths)
    baseline = _policy(decisions)
    lane.set_decision(baseline, "demo-a", grade="personal")
    for policy, code in (
        (_policy(decisions, None), "GRADE_MISSING"),
        (_policy(decisions, "unknown"), "GRADE_UNKNOWN"),
        (_policy(decisions, confirmed=False), "GRADE_UNCONFIRMED"),
        (_policy(decisions, "sensitive"), "GRADE_INELIGIBLE"),
        (_policy(decisions, supplied_part=b"Edited invented note\n"), "PART_CHANGED"),
    ):
        assert tuple(row.code for row in policy.selection.withheld) == (code,)
        result = lane.evaluate(policy)
        assert _ids(result.items) == ("demo-b",)
        assert result.refused_ids == frozenset({"demo-a"})
        assert result.withheld == policy.selection.withheld

    _refusal(decisions, lane.set_decision, baseline, "demo-a", grade="invented-private")
    store, _ = paths
    valid = store.read_bytes()
    assert b'"personal"' in valid
    store.write_bytes(valid.replace(b'"personal"', b'"invented-private"'))
    _refusal(decisions, lane.evaluate, baseline)


def test_explicit_decision_matching_inventory_grade_persists(tmp_path: Path) -> None:
    """HE3-3, HE3-4, HE3-5."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    lane = decisions.DecisionStore(*paths)
    current = _policy(decisions, "sensitive", commit=_NEXT_COMMIT)
    lane.set_decision(current, "demo-a", grade="sensitive")
    older = decisions.DecisionStore(*paths).evaluate(_policy(decisions))
    assert older.policy_revision == 1
    assert older.effective_grades["demo-a"] == "sensitive"
    assert older.refused_ids == frozenset({"demo-a"})
    assert _ids(older.items) == ("demo-b",)

    committed = _files(paths)
    lane.set_decision(current, "demo-a", grade="sensitive")
    assert _files(paths) == committed


def test_policy_relaxations_require_matching_approval_on_write_and_read(tmp_path: Path) -> None:
    """HE3-4."""
    import cognia.application.hermes_link_decisions as decisions

    policy = _policy(decisions)
    for previous, proposed in itertools.product(_GRADES, repeat=2):
        paths = _pair(tmp_path / f"{previous}-to-{proposed}")
        lane = decisions.DecisionStore(*paths)
        lane.set_decision(policy, "demo-a", grade=previous)
        before = lane.evaluate(policy).policy_revision
        before_files = _files(paths)
        approvals = ()
        refused_approvals = ()
        if _GRADES.index(proposed) < _GRADES.index(previous):
            old = _decision(previous, eligible=previous != "sensitive")
            new = _decision(proposed)
            right = _approval(before, old, new, policy)
            wrong = (
                _approval(before, old, new, policy, ident="demo-b"),
                _approval(before + 1, old, new, policy),
                _approval(before, _decision("general"), new, policy),
                _approval(before, old, {**new, "withdrawn": True}, policy),
                _approval(before, old, new, policy, _policy(decisions, rule_revision=2)),
                _approval(before, old, new, policy, _policy(decisions, rule_data=_rules(ineligible=()))),
                _json({**json.loads(right), "approval_version": "unknown-version"}),
                _json({**json.loads(right), "invented-private": 1}),
                right[:-1] + b', "id": "demo-a"}',
            )
            refused_approvals = ((), *((record,) for record in wrong))
            for records in refused_approvals:
                _refusal(decisions, lane.set_decision, policy, "demo-a", grade=proposed, approvals=records)
                assert _files(paths) == before_files
            approvals = (right,)
        lane.set_decision(policy, "demo-a", grade=proposed, approvals=approvals)
        reopened = decisions.DecisionStore(*paths)
        after = reopened.evaluate(policy, approvals=approvals)
        assert after.effective_grades["demo-a"] == proposed
        assert after.policy_revision == before + (previous != proposed)
        if previous == proposed:
            assert _files(paths) == before_files
        for records in refused_approvals:
            _refusal(decisions, reopened.evaluate, policy, approvals=records)

    paths = _pair(tmp_path / "reinstatement")
    lane = decisions.DecisionStore(*paths)
    lane.set_decision(policy, "demo-a", grade="personal")
    lane.set_decision(policy, "demo-a", grade="personal", withdrawn=True)
    withdrawn = lane.evaluate(policy)
    assert withdrawn.withdrawn_ids == frozenset({"demo-a"})
    _refusal(decisions, lane.set_decision, policy, "demo-a", grade="personal", withdrawn=False)
    reinstate = _approval(
        withdrawn.policy_revision, _decision("personal", withdrawn=True), _decision("personal"), policy
    )
    lane.set_decision(policy, "demo-a", grade="personal", withdrawn=False, approvals=(reinstate,))
    assert _ids(lane.evaluate(policy, approvals=(reinstate,)).items) == ("demo-a", "demo-b")
    _refusal(decisions, lane.evaluate, policy)

    paths = _pair(tmp_path / "manual-history")
    lane = decisions.DecisionStore(*paths)
    lane.set_decision(policy, "demo-a", grade="personal")
    before = lane.evaluate(policy).policy_revision
    approved = _approval(before, _decision("personal"), _decision("internal"), policy)
    lane.set_decision(policy, "demo-a", grade="internal", approvals=(approved,))
    store, marker = paths
    valid, independent = _files(paths)
    assert lane.evaluate(policy, approvals=(approved,)).effective_grades["demo-a"] == "internal"
    history = json.loads(valid)
    assert len(history["history"]) == 2
    # Hand-edit the last proposal to a different, valid relaxation with the same counters.
    last = _json(history["history"][-1])
    assert b'"internal"' in last
    history["history"][-1] = json.loads(last.replace(b'"internal"', b'"general"'))
    store.write_bytes(_json(history))
    _refusal(decisions, lane.evaluate, policy, approvals=(approved,))
    _refusal(decisions, lane.evaluate, policy)
    assert marker.read_bytes() == independent
    history = json.loads(valid)
    history["history"][-1]["invented-private"] = True
    store.write_bytes(_json(history))
    _refusal(decisions, lane.evaluate, policy, approvals=(approved,))
    store.write_bytes(valid)
    assert lane.evaluate(policy, approvals=(approved,)).effective_grades["demo-a"] == "internal"
    rebound = _policy(decisions, rule_data=_rules(ineligible=()))
    _refusal(decisions, lane.evaluate, rebound, approvals=(approved,))

    for label, old, new, before_fact, after_fact in (
        (
            "rule-eligibility",
            _policy(decisions, "internal", rule_data=_rules(ineligible=("internal", "sensitive"))),
            _policy(decisions, "internal", rule_revision=2),
            _decision("internal", eligible=False),
            _decision("internal"),
        ),
        (
            "inventory-refresh",
            _policy(decisions, "personal"),
            _policy(decisions, "general", commit=_NEXT_COMMIT),
            _decision("personal"),
            _decision("general"),
        ),
    ):
        paths = _pair(tmp_path / label)
        lane = decisions.DecisionStore(*paths)
        lane.record_policy(old)
        prior = lane.evaluate(old).policy_revision
        unchanged = _files(paths)
        _refusal(decisions, lane.record_policy, new)
        _refusal(decisions, lane.evaluate, new)
        assert _files(paths) == unchanged
        match = _approval(prior, before_fact, after_fact, old, new)
        lane.record_policy(new, approvals=(match,))
        assert lane.evaluate(new, approvals=(match,)).effective_grades["demo-a"] == after_fact["grade"]
        _refusal(decisions, decisions.DecisionStore(*paths).evaluate, new)


def test_rule_relaxation_requires_approval_without_affected_items(tmp_path: Path) -> None:
    """HE3-4."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path / "unused-grade")
    lane = decisions.DecisionStore(*paths)
    old = _policy(decisions)
    relaxed_data = _rules(ineligible=())
    relaxed = _policy(decisions, rule_revision=2, rule_data=relaxed_data)
    lane.record_policy(old)
    before = _files(paths)
    _refusal(decisions, lane.record_policy, relaxed)
    _refusal(decisions, lane.reserve_export, relaxed, 5)
    assert _files(paths) == before

    affected = _policy(decisions, "sensitive", commit=_NEXT_COMMIT)
    affected_relaxed = _policy(
        decisions, "sensitive", commit=_NEXT_COMMIT, rule_revision=2, rule_data=relaxed_data
    )
    lane.record_policy(affected)
    before = _files(paths)
    _refusal(decisions, lane.reserve_export, affected_relaxed, 5)
    assert _files(paths) == before
    approval = _approval(
        lane.evaluate(affected).policy_revision,
        _decision("sensitive", eligible=False), _decision("sensitive"), affected, affected_relaxed,
    )
    lane.record_policy(affected_relaxed, approvals=(approval,))
    assert _ids(lane.reserve_export(affected_relaxed, 5, approvals=(approval,)).items) == (
        "demo-a", "demo-b"
    )

    paths = _pair(tmp_path / "no-eligible-originals")
    lane = decisions.DecisionStore(*paths)
    closed_data = _rules(ineligible=_GRADES)
    closed = _policy(decisions, rule_data=closed_data)
    relaxed_original = _policy(decisions, rule_revision=2, rule_data=_json({
        **json.loads(closed_data), "equal_original": "allow_if_audited",
    }))
    lane.record_policy(closed)
    before = _files(paths)
    _refusal(decisions, lane.record_policy, relaxed_original)
    _refusal(decisions, lane.reserve_export, relaxed_original, 5)
    assert _files(paths) == before


def test_export_number_and_policy_revision_are_monotone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HE3-5 (fault 9)."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    original = _files(paths)
    for number in (3, 4, True):
        _refusal(decisions, lane.reserve_export, policy, number)
        assert _files(paths) == original

    def failing_build() -> None:
        reservation = lane.reserve_export(policy, 5)
        assert (reservation.export_number, reservation.policy_revision) == (5, 0)
        persistent = decisions.DecisionStore(*paths).evaluate(policy)
        assert (persistent.export_number, persistent.policy_revision) == (5, 0)
        raise RuntimeError("invented build failure")

    with pytest.raises(RuntimeError, match="invented build failure"):
        failing_build()
    _refusal(decisions, decisions.DecisionStore(*paths).reserve_export, policy, 5)
    lane.set_decision(policy, "demo-a", grade="personal")
    committed = _files(paths)
    lane.set_decision(policy, "demo-a", grade="personal")
    assert _files(paths) == committed
    assert (lane.evaluate(policy).export_number, lane.evaluate(policy).policy_revision) == (5, 1)

    checkout = tmp_path / "checkout"
    output = checkout / "output"
    output.mkdir(parents=True)
    for directory in (checkout, output):
        for path, data in zip(paths, original, strict=True):
            (directory / path.name).write_bytes(data)
    monkeypatch.chdir(checkout)
    result = lane.reserve_export(_policy(decisions, commit=_NEXT_COMMIT), 6)
    assert (result.export_number, result.policy_revision) == (6, 1)
    for directory in (checkout, output):
        for path, data in zip(paths, original, strict=True):
            assert (directory / path.name).read_bytes() == data

    current_store, current_marker = _files(paths)
    paths[1].write_bytes(committed[1])
    _refusal(decisions, lane.reserve_export, policy, 7)
    assert paths[0].read_bytes() == current_store
    paths[1].write_bytes(current_marker)


def test_restore_requires_independent_high_water_and_confirmation(tmp_path: Path) -> None:
    """HE3-6."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    old = store.read_bytes()
    lane.set_decision(policy, "demo-a", grade="internal")
    lane.reserve_export(policy, 7)
    current, current_marker = _files(paths)
    digest = json.loads(current_marker)["history_digest"]

    store.write_bytes(old)
    _refusal(decisions, lane.reserve_export, policy, 8)
    store.write_bytes(current)
    marker.unlink()
    _refusal(decisions, lane.reserve_export, policy, 8)
    store.unlink()
    _refusal(decisions, lane.reserve_export, policy, 8)
    _refusal(decisions, lane.confirm_restore, policy, export_number=7, policy_revision=1)
    assert not store.exists() and not marker.exists()

    store.write_bytes(current)
    for number, revision in ((6, 1), (8, 1), (7, 0), (7, 2), (7, True)):
        _refusal(
            decisions, lane.confirm_restore, policy, export_number=number, policy_revision=revision,
            history_digest=digest,
        )
        _refusal(decisions, lane.reserve_export, policy, 8)
        assert not marker.exists()
    lane.confirm_restore(policy, export_number=7, policy_revision=1, history_digest=digest)
    assert marker.is_file()
    reopened = decisions.DecisionStore(*paths)
    _refusal(decisions, reopened.reserve_export, policy, 7)
    fresh = reopened.reserve_export(policy, 8)
    assert (fresh.export_number, fresh.policy_revision) == (8, 1)


def test_restore_replays_missing_withdrawal_before_confirmation(tmp_path: Path) -> None:
    """HE3-7."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    reserved = lane.reserve_export(policy, 7)
    stale_store = store.read_bytes()
    lane.set_decision(policy, "demo-a", grade="general", withdrawn=True)
    current_store, current_marker = _files(paths)
    withdrawn = lane.evaluate(policy)
    assert withdrawn.export_number == reserved.export_number == 7
    assert withdrawn.policy_revision == reserved.policy_revision + 1
    assert _ids(withdrawn.items) == ("demo-b",)

    store.write_bytes(stale_store)
    # The surviving marker agrees on export number and disagrees on policy revision.
    _refusal(decisions, lane.reserve_export, policy, 8)
    _refusal(decisions, lane.confirm_restore, policy, export_number=7)
    _refusal(
        decisions, lane.confirm_restore, policy, export_number=7, policy_revision=reserved.policy_revision
    )
    _refusal(
        decisions, lane.confirm_restore, policy, export_number=7, policy_revision=withdrawn.policy_revision
    )
    assert _files(paths) == (stale_store, current_marker)

    # Restore the missing history from the newer backup, then confirm against independent evidence.
    digest = json.loads(current_marker)["history_digest"]
    marker.unlink()
    _refusal(
        decisions, lane.confirm_restore, policy, export_number=7, policy_revision=withdrawn.policy_revision,
        history_digest=digest,
    )
    assert not marker.exists()
    store.write_bytes(current_store)
    _refusal(decisions, lane.reserve_export, policy, 8)
    lane.confirm_restore(
        policy, export_number=7, policy_revision=withdrawn.policy_revision, history_digest=digest,
    )
    resumed = decisions.DecisionStore(*paths)
    _refusal(decisions, resumed.reserve_export, policy, 7)
    result = resumed.reserve_export(policy, 8)
    assert (result.export_number, result.policy_revision) == (8, withdrawn.policy_revision)
    assert result.withdrawn_ids == frozenset({"demo-a"})
    _refusal(decisions, result.check_candidate_set, _ids(policy.selection.items))
    assert _ids(result.items) == ("demo-b",)


def test_lost_marker_recovery_requires_unedited_withdrawal_history(tmp_path: Path) -> None:
    """HE3-7."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    lane.reserve_export(policy, 7)
    lane.set_decision(policy, "demo-a", grade="general", withdrawn=True)
    current_store, independent_marker = _files(paths)
    evidence = json.loads(independent_marker)
    coordinates = {key: evidence[key] for key in ("export_number", "policy_revision")}
    marker.unlink()

    for altered_decision in (None, {"id": "demo-b", "grade": "general", "withdrawn": True}):
        edited = json.loads(current_store)
        edited["history"][-1]["decision"] = altered_decision
        store.write_bytes(_json(edited))
        _refusal(decisions, lane.confirm_restore, policy, **coordinates)
        error = _refusal(
            decisions, lane.confirm_restore, policy, **coordinates, history_digest=evidence["history_digest"],
        )
        assert error.code == "CONFIRMATION_MISMATCH"
        assert not marker.exists()
        _refusal(decisions, lane.reserve_export, policy, 8)

    store.write_bytes(current_store)
    lane.confirm_restore(policy, **coordinates, history_digest=evidence["history_digest"])
    assert marker.read_bytes() == independent_marker
    assert _ids(lane.reserve_export(policy, 8).items) == ("demo-b",)


def test_locked_admits_one_holder_to_every_write(tmp_path: Path) -> None:
    """The holder re-enters; another holder cannot write, and reading takes no lock."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    holder, other = decisions.DecisionStore(*paths), decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    writes = (
        (other.reserve_export, (policy, 7), {}),
        (other.set_decision, (policy, "demo-a"), {"grade": "general", "withdrawn": True}),
        (other.record_policy, (policy,), {}),
        (other.confirm_restore, (policy,), {"export_number": 4, "policy_revision": 0}),
    )
    before = _files(paths)
    with holder.locked():
        for call, args, kwargs in writes:
            assert _refusal(decisions, call, *args, **kwargs).code == "DECISION_BUSY"
        assert _files(paths) == before
        assert other.evaluate(policy).export_number == 4
        with holder.locked():
            holder.reserve_export(policy, 5)
        assert _refusal(decisions, other.reserve_export, policy, 6).code == "DECISION_BUSY"
    assert other.reserve_export(policy, 6).export_number == 6


def test_locked_is_held_by_one_thread_of_an_instance(tmp_path: Path) -> None:
    """A second thread using the same instance is another holder."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    before, answers = _files(paths), []

    def second_thread():
        try:
            store.reserve_export(policy, 6)
        except decisions.DecisionRefused as error:
            answers.append(error.code)
        else:
            answers.append("written")

    with store.locked():
        thread = threading.Thread(target=second_thread)
        thread.start()
        thread.join()
        assert answers == ["DECISION_BUSY"] and _files(paths) == before
        store.reserve_export(policy, 5)
    second_thread()
    assert answers == ["DECISION_BUSY", "written"]


@pytest.mark.parametrize("call", ["set_decision", "record_policy", "confirm_restore", "confirm_marker"])
def test_a_decision_write_keeps_a_store_changed_after_it_was_read(call, tmp_path: Path, monkeypatch) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    lane.set_decision(policy, "demo-a", grade="internal")
    record = json.loads(store.read_bytes())
    coordinates = {"export_number": 4, "policy_revision": 1}
    if call == "confirm_restore":
        marker.write_bytes(_json({**json.loads(marker.read_bytes()), "export_number": 5}))
        coordinates["export_number"] = 5
    elif call == "confirm_marker":
        coordinates["history_digest"] = decisions.history_digest(record["history"])
        marker.unlink()
    write = {
        "set_decision": lambda: lane.set_decision(policy, "demo-b", grade="internal"),
        "record_policy": lambda: lane.record_policy(_policy(decisions, rule_revision=2)),
    }.get(call, lambda: lane.confirm_restore(policy, **coordinates))
    independent = marker.read_bytes() if marker.exists() else None
    other = _json({**record, "export_number": 3})
    parse = decisions._policy_input

    def changed_meanwhile(value):
        store.write_bytes(other)
        return parse(value)

    monkeypatch.setattr(decisions, "_policy_input", changed_meanwhile)
    assert _refusal(decisions, write).code == "DECISION_MISMATCH"
    assert store.read_bytes() == other
    assert (marker.read_bytes() if marker.exists() else None) == independent
    assert sorted(path.parent for path in tmp_path.rglob("tmp*") if path.is_file()) == []


@pytest.mark.parametrize("index,place", [(0, "store"), (1, "marker")])
def test_an_inspection_without_bytes_is_unreadable(index, place, tmp_path: Path) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    lane = decisions.DecisionStore(*paths)
    inspection = lane.inspect()
    files = list(inspection.files)
    files[index] = None
    before = _files(paths)
    error = _refusal(
        decisions, lane.reserve_export, _policy(decisions), 5, accepted=replace(inspection, files=tuple(files))
    )
    assert (error.code, error.detail) == ("DECISION_UNREADABLE", place)
    assert _files(paths) == before


def test_a_pair_changed_during_the_last_staging_flush_is_not_replaced(tmp_path: Path, monkeypatch) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    other = _json({**json.loads(store.read_bytes()), "export_number": 3})
    independent = marker.read_bytes()
    flush, flushed = os.fsync, []

    def changed_during_the_last_flush(descriptor):
        flush(descriptor)
        flushed.append(descriptor)
        if len(flushed) == 2:
            store.write_bytes(other)

    monkeypatch.setattr(os, "fsync", changed_during_the_last_flush)
    error = _refusal(decisions, lane.set_decision, _policy(decisions), "demo-a", grade="internal")
    assert (error.code, len(flushed)) == ("DECISION_MISMATCH", 2)
    assert _files(paths) == (other, independent)
    assert [path for path in tmp_path.rglob("tmp*") if path.is_file()] == []


def test_a_dangling_marker_link_is_not_an_absent_marker(tmp_path: Path) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store, marker = paths
    lane = decisions.DecisionStore(*paths)
    policy = _policy(decisions)
    lane.set_decision(policy, "demo-a", grade="internal")
    history = json.loads(store.read_bytes())["history"]
    marker.unlink()
    try:
        marker.symlink_to(tmp_path / "invented-nowhere")
    except OSError:
        pytest.skip("symbolic links unavailable on this platform")
    error = _refusal(
        decisions, lane.confirm_restore, policy, export_number=4, policy_revision=1,
        history_digest=decisions.history_digest(history),
    )
    assert error.code == "DECISION_UNREADABLE"
    assert marker.is_symlink() and not (tmp_path / "invented-nowhere").exists()


def _no_fallback():
    raise AssertionError("the history has rules")


def test_withdraw_gives_the_strictest_grade_where_no_ranked_one_is_stored(tmp_path: Path) -> None:
    """A later rule set drops the grade name, and an ID unknown to the pair has no grade at all."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store = decisions.DecisionStore(*paths)
    fallback = (7, _rules())

    store.withdraw("demo-unknown", lambda: fallback)
    history = json.loads(paths[0].read_bytes())["history"]
    assert history[0]["decision"] == {"id": "demo-unknown", "grade": "sensitive", "withdrawn": True}
    assert history[0]["inventory"] == {"demo-unknown": {"grade": "sensitive", "candidate": False}}
    assert (history[0]["rule_revision"], history[0]["reservation"]) == (7, False)



def test_withdraw_regrades_a_stored_fact_that_the_latest_rules_do_not_rank(tmp_path: Path) -> None:
    """A later rule set dropped the grade name; the event still replays, with the strictest grade."""
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    history = [
        {"event_version": "he-1", "reservation": False, "rule_revision": revision, "rule_data": rules.hex(),
         "inventory": inventory, "decision": None}
        for revision, rules, inventory in (
            (1, _rules(), {"demo-old": {"grade": "internal", "candidate": False}}),
            (2, _rules(("general", "sensitive")), {}),
        )
    ]
    paths[0].write_bytes(_json({"store_version": "hd-1", "export_number": 4, "policy_revision": 2,
                                "history": history}))
    paths[1].write_bytes(_json({"marker_version": "hw-1", "export_number": 4, "policy_revision": 2,
                                "history_digest": decisions.history_digest(history)}))
    store = decisions.DecisionStore(*paths)

    store.withdraw("demo-old", _no_fallback)
    event = json.loads(paths[0].read_bytes())["history"][-1]
    assert event["decision"] == {"id": "demo-old", "grade": "sensitive", "withdrawn": True}
    assert store.inspect().state == "OK" and store.inspect().store.held == {"demo-old"}


def test_a_withdrawal_the_history_refuses_is_not_written(tmp_path: Path, monkeypatch) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    before = _files(paths)

    def refused(*args):
        raise decisions.DecisionRefused("DECISION_INVALID", "history event 1")

    store = decisions.DecisionStore(*paths)
    monkeypatch.setattr(decisions, "_parse_event", refused)
    _refusal(decisions, store.withdraw, "demo-a", lambda: (1, _rules()))
    assert _files(paths) == before


def test_adopt_needs_the_marker_numbers_and_the_store_digest(tmp_path: Path) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store = decisions.DecisionStore(*paths)
    store.reserve_export(_policy(decisions), 6)
    before = _files(paths)
    digest = decisions.history_digest(json.loads(before[0])["history"])
    for numbers in ((5, 0, digest), (6, 1, digest), (6, 0, "0" * 64)):
        _refusal(decisions, store.adopt, *numbers, (0, 0), _no_fallback)
        assert _files(paths) == before

    adopted = store.adopt(6, 0, digest, (8, 2), _no_fallback)
    record = json.loads(paths[0].read_bytes())
    assert (record["export_number"], record["policy_revision"]) == (8, 3) == adopted.marker
    event, = record["history"][1:]
    assert (event["reservation"], event["decision"], event["inventory"], event["revision"]) == (False, None, {}, 3)
    assert adopted.files == _files(paths) and store.inspect().state == "OK"


@pytest.mark.parametrize("damage", [
    {"decision": {"id": "demo-a", "grade": "general", "withdrawn": True},
     "inventory": {"demo-a": {"grade": "general", "candidate": False}}},
    {"reservation": True},
    {"revision": 0},
    {"revision": "1"},
    {"revision": 1.0},
    {"revision": True},
    {"revision": 10**18},
], ids=["with-decision", "with-reservation", "not-greater", "text", "fraction", "flag", "above-range"])
def test_a_stated_revision_that_does_not_fit_is_damage(damage, tmp_path: Path) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store = decisions.DecisionStore(*paths)
    store.reserve_export(_policy(decisions), 6)
    digest = decisions.history_digest(json.loads(paths[0].read_bytes())["history"])
    store.adopt(6, 0, digest, (0, 0), _no_fallback)
    record = json.loads(paths[0].read_bytes())
    event = record["history"][-1]
    assert event["revision"] == 1 and store.inspect().state == "OK"

    event.update(damage)
    stated = event["revision"]
    revision = stated if type(stated) is int else 1
    paths[0].write_bytes(_json({**record, "policy_revision": revision}))
    paths[1].write_bytes(_json({"marker_version": "hw-1", "export_number": 6, "policy_revision": revision,
                                "history_digest": decisions.history_digest(record["history"])}))

    inspection = store.inspect()
    assert (inspection.state, inspection.reason, inspection.unusable) == ("BLOCKED", "record", True)


def test_a_store_without_stated_revisions_replays_by_count(tmp_path: Path) -> None:
    import cognia.application.hermes_link_decisions as decisions

    paths = _pair(tmp_path)
    store = decisions.DecisionStore(*paths)
    store.reserve_export(_policy(decisions), 5)
    store.set_decision(_policy(decisions), "demo-a", grade="internal")
    store.set_decision(_policy(decisions), "demo-a", grade="internal", withdrawn=True)
    history = json.loads(paths[0].read_bytes())["history"]

    assert [event.keys() for event in history if "revision" in event] == []
    assert store.inspect().state == "OK" and store.inspect().store.policy_revision == 2
