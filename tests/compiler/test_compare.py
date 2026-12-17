"""S2 comparison oracles using synthetic, preauthorized overlay candidates."""

from hashlib import sha256
from typing import Literal, NotRequired, TypedDict

import pytest

from cognia.compiler import compare
from cognia.compiler.atoms import Atom, Condition
from cognia.domain.anchors import make_anchor


class Candidate(TypedDict):
    id: str
    atom: Atom
    effective_interval: tuple[str, str]
    origin_id: str
    mandatory: bool
    entity_label: NotRequired[str]
    turn_id: NotRequired[str]


class Overlay(TypedDict):
    candidates: tuple[Candidate, ...]
    entity_ids_by_label: dict[str, tuple[str, ...]]


_PARSER_FP = sha256(b"s2-fixture-parser").hexdigest()


def _candidate(
    candidate_id: str,
    text: str,
    *,
    modality: str = "requirement",
    condition: str | None = "approval",
    action: str = "merge",
    origin_id: str | None = None,
    mandatory: bool = False,
    exception: str | None = None,
) -> Candidate:
    raw = text.encode("utf-8")
    evidence = make_anchor(
        {"namespace": "fixture", "kind": "source_version", "id": candidate_id, "revision": 1},
        raw, 0, len(raw), _PARSER_FP,
    )
    return {
        "id": candidate_id,
        "atom": Atom(
            action=action, scope="main", polarity="positive", modality=modality,
            evidence=evidence,
            conditions=(Condition(condition, "necessary"),) if condition else (),
            exceptions=(exception,) if exception else (),
        ),
        "effective_interval": ("2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z"),
        "origin_id": origin_id if origin_id is not None else candidate_id,
        "mandatory": mandatory,
    }


def _overlay(*candidates: Candidate) -> Overlay:
    return {"candidates": candidates, "entity_ids_by_label": {}}


@pytest.fixture
def approval_rule() -> Candidate:
    return _candidate("approval-policy", "Approval required to merge main")


@pytest.fixture
def optional_rivals() -> tuple[Candidate, ...]:
    return tuple(
        _candidate(f"optional-{index}", f"Approval required to audit main checklist {index}",
                   action=f"audit checklist {index}")
        for index in range(40)
    )


def _exceptions(count: int) -> tuple[Candidate, ...]:
    return tuple(
        _candidate(f"exception-{index}", f"Approval required to merge main unless incident INC-{index} is active",
                   mandatory=True, exception=f"incident INC-{index} is active")
        for index in range(count)
    )


def test_mfx05_pair(approval_rule: Candidate) -> None:
    a = approval_rule
    b = _candidate("merge-policy", "Merge main only with approval", modality="permission")
    c = _candidate("conflicting-policy", "Merge main without approval is allowed",
                   modality="permission", condition="no approval")
    later = _candidate("later-policy", "Approval required to merge main")
    later["effective_interval"] = ("2027-01-01T00:00:00Z", "2028-01-01T00:00:00Z")
    pairs = ((a, b), (a, c), (b, c), (a, later))
    directions: tuple[Literal["forward", "reverse"], ...] = ("forward", "reverse")
    expected = ("equivalent", "contradicts", "contradicts", "unrelated")
    comparator = compare.Comparator()
    direct = tuple(tuple(comparator.compare(pair, direction) for direction in directions) for pair in pairs)
    against_a = comparator.compare_overlay(a, _overlay(b, c, later))
    against_b = comparator.compare_overlay(b, _overlay(c))
    expected_matrix = {
        (source["id"], target["id"]): relation
        for (left, right), relation in zip(pairs, expected, strict=True)
        for source, target in ((left, right), (right, left))
    }
    assert (direct, against_a.relations | against_b.relations,
            against_a.transitive_merges, against_b.transitive_merges) == (
        tuple((relation, relation) for relation in expected), expected_matrix, (), (),
    )


def test_mfx28_quote(approval_rule: Candidate) -> None:
    text = "Approval required to merge main"
    first = _candidate("release-handbook", text, origin_id="ai-output-4")
    second = _candidate("review-notes", text, origin_id="ai-output-4")
    independent = _candidate("maintainer-policy", text, origin_id="maintainer-decision")
    comparator = compare.Comparator()
    quotes = comparator.compare_overlay(approval_rule, _overlay(first, second))
    mixed = comparator.compare_overlay(approval_rule, _overlay(first, second, independent))
    assert (sorted(quotes.corroborating_origin_ids), sorted(mixed.corroborating_origin_ids)) == (
        ["ai-output-4"], ["ai-output-4", "maintainer-decision"],
    )


def test_mfx29_kim(approval_rule: Candidate) -> None:
    candidate = _candidate("kim-approval", "Kim approval required to merge main", condition="Kim approval")
    candidate["entity_label"] = "Kim"
    overlay = _overlay(approval_rule)
    overlay["entity_ids_by_label"]["Kim"] = ("person-kim-min", "person-kim-jin")
    result = compare.Comparator().compare_overlay(candidate, overlay)
    assert (result.status, frozenset(result.pending_entity_ids["Kim"]), result.irreversible_merges) == (
        "pending", {"person-kim-min", "person-kim-jin"}, (),
    )


def test_at32_bound(approval_rule: Candidate, optional_rivals: tuple[Candidate, ...]) -> None:
    result = compare.Comparator().compare_overlay(approval_rule, _overlay(*optional_rivals))
    compared = {target for source, target in result.relations if source == approval_rule["id"]}
    assert 0 < len(compared) <= 32 and compared <= {rival["id"] for rival in optional_rivals}


def test_at32_recall(approval_rule: Candidate, optional_rivals: tuple[Candidate, ...]) -> None:
    exceptions = _exceptions(3)
    result = compare.Comparator().compare_overlay(approval_rule, _overlay(*optional_rivals, *exceptions))
    assert {
        (source, target)
        for rival in exceptions
        for source, target in ((approval_rule["id"], rival["id"]), (rival["id"], approval_rule["id"]))
    } <= result.relations.keys()


def test_x14_turn(approval_rule: Candidate) -> None:
    text = "Approval required to merge main"
    original = _candidate("review-turn-original", text, origin_id="review-output-original")
    original["turn_id"] = "review-session-7/turn-12"
    replay = _candidate("review-turn-replay", text, origin_id="review-output-replay")
    replay["turn_id"] = original["turn_id"]
    comparator = compare.Comparator()
    first = comparator.compare_overlay(approval_rule, _overlay(original))
    repeated = comparator.compare_overlay(approval_rule, _overlay(original, replay))
    assert (tuple(first.corroborating_origin_ids), len(repeated.corroborating_origin_ids)) == (
        ("review-output-original",), 1,
    )


def test_compare_overflow(approval_rule: Candidate) -> None:
    result = compare.Comparator().compare_overlay(approval_rule, _overlay(*_exceptions(33)))
    assert result.status == "pending"


def test_at32_pending(approval_rule: Candidate) -> None:
    mandatory = _exceptions(33)
    result = compare.Comparator().compare_overlay(approval_rule, _overlay(*mandatory))
    missing_reasons = {
        rival["id"] for rival in mandatory
        if (
            (approval_rule["id"], rival["id"]) not in result.relations
            or (rival["id"], approval_rule["id"]) not in result.relations
        ) and not result.uncompared_reasons.get(rival["id"], "").strip()
    }
    assert (result.pending_reason, missing_reasons) == ("mandatory_overflow", set())


def test_mfx28_linked_origins_count_once_in_both_candidate_id_orders(approval_rule: Candidate) -> None:
    text = "Approval required to merge main"
    comparator = compare.Comparator()
    counts = []
    for second_id, bridge_id in (("rival-2", "rival-3"), ("rival-3", "rival-2")):
        first = _candidate("rival-1", text, origin_id="A")
        second = _candidate(second_id, text, origin_id="B")
        bridge = _candidate(bridge_id, text, origin_id="A")
        first["turn_id"] = "turn-1"
        second["turn_id"] = bridge["turn_id"] = "turn-2"
        result = comparator.compare_overlay(approval_rule, _overlay(first, second, bridge))
        counts.append(len(result.corroborating_origin_ids))

    assert counts == [1, 1]


def test_mfx05_mixed_intervals_keep_mandatory_comparisons(approval_rule: Candidate) -> None:
    text = "Approval required to merge main"
    date_only = _candidate("a-date-only", text, mandatory=True)
    date_only["effective_interval"] = ("2026-01-01", "2027-01-01")
    offset_free = _candidate("b-offset-free", text)
    offset_free["effective_interval"] = ("2026-01-01T00:00:00", "2027-01-01T00:00:00")
    offset = _candidate("c-offset", text)
    offset["effective_interval"] = ("2026-01-01T09:00:00+09:00", "2027-01-01T09:00:00+09:00")
    malformed = _candidate("d-malformed", text, mandatory=True)
    malformed["effective_interval"] = ("invalid", "2027-01-01")
    reversed_interval = _candidate("e-reversed", text)
    reversed_interval["effective_interval"] = ("2027-01-01", "2026-01-01")
    mandatory_conflict = _candidate("f-conflict", "Merge without approval", condition="no approval", mandatory=True)

    result = compare.Comparator().compare_overlay(
        approval_rule, _overlay(date_only, offset_free, offset, malformed, reversed_interval, mandatory_conflict),
    )

    assert result.relations == {
        (source, target): relation
        for rival, relation in (
            (date_only, "equivalent"), (offset_free, "equivalent"),
            (offset, "equivalent"), (mandatory_conflict, "contradicts"),
        )
        for source, target in ((approval_rule["id"], rival["id"]), (rival["id"], approval_rule["id"]))
    }
    assert (result.status, result.pending_reason, result.uncompared_reasons) == (
        "pending", "invalid_interval", {malformed["id"]: "invalid_interval", reversed_interval["id"]: "invalid_interval"},
    )


def test_mfx05_invalid_source_interval_names_blocked_mandatory_rivals(approval_rule: Candidate) -> None:
    approval_rule["effective_interval"] = ("invalid", "2027-01-01")
    (mandatory,) = _exceptions(1)
    result = compare.Comparator().compare_overlay(approval_rule, _overlay(mandatory))

    assert result.relations == {}
    assert (result.status, result.pending_reason, result.uncompared_reasons) == (
        "pending", "invalid_interval", {approval_rule["id"]: "invalid_interval", mandatory["id"]: "invalid_interval"},
    )


def test_mfx29_pending_entity_labels_are_sorted(approval_rule: Candidate) -> None:
    labels = ("Zhang", "Park", "Kim", "Choi", "Ahn")
    rivals = tuple(_candidate(f"review-{index}", "Approval required to merge main") for index in range(len(labels)))
    for rival, label in zip(rivals, labels, strict=True):
        rival["entity_label"] = label
    overlay = _overlay(*rivals)
    overlay["entity_ids_by_label"] = {label: (f"{label}-2", f"{label}-1") for label in labels}

    result = compare.Comparator().compare_overlay(approval_rule, overlay)

    assert list(result.pending_entity_ids) == ["Ahn", "Choi", "Kim", "Park", "Zhang"]
