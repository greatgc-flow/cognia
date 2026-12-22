"""The 32-rival compare bound is recorded as pending, never reported as complete."""

import json
from hashlib import sha256

import pytest

import cognia.compiler.proposal as review
from cognia.compiler.atoms import Atom, Condition
from cognia.compiler.compare import Candidate, Comparator
from cognia.compiler.local_candidates import compare_local_candidate
from cognia.compiler.proposal import build_changeset
from cognia.domain.anchors import make_anchor
from .test_atoms import retention_policy

_PARSER_FP = sha256(b"nl3-compare-bound-fixture").hexdigest()


def _candidate(
    candidate_id: str,
    text: str = "approval required",
    *,
    modality: str = "requirement",
    condition: str = "approval",
    mandatory: bool = False,
) -> Candidate:
    raw = text.encode("utf-8")
    return {
        "id": candidate_id,
        "atom": Atom(
            action="merge", scope="main", polarity="positive", modality=modality,
            evidence=make_anchor(
                {"namespace": "fixture", "kind": "source_version", "id": candidate_id, "revision": 1},
                raw, 0, len(raw), _PARSER_FP,
            ),
            conditions=(Condition(condition, "necessary"),) if condition else (),
        ),
        "effective_interval": ("2026-01-01", "2027-01-01"),
        "origin_id": candidate_id,
        "mandatory": mandatory,
    }


def _conflict(candidate_id: str = "zz-conflict") -> Candidate:
    return _candidate(
        candidate_id, "allows merge without approval", modality="permission", condition="no approval",
    )


def _overlay(*rivals: Candidate) -> dict:
    return {"candidates": tuple(rivals), "entity_ids_by_label": {}}


def _noise(count: int, prefix: str = "a", *, mandatory: bool = False) -> list[Candidate]:
    return [_candidate(f"{prefix}-{index:02d}", mandatory=mandatory) for index in range(count)]


def _canonical(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _build(packet):
    return build_changeset(
        packet, author_id="policy-author", namespace="release",
        expected_revisions={"source": 1, "knowledge": 2, "taxonomy": 3}, canonicalize=_canonical,
    )


def _local(ids: list[str]):
    rivals = _noise(len(ids), "h")
    return compare_local_candidate(
        _candidate("approval-policy"), query_text="approval",
        overlay_candidates={rival["id"]: rival for rival in rivals},
        authorized_ids={"approval-policy", *(rival["id"] for rival in rivals)},
        entity_ids_by_label={}, lexical_search=lambda _: [rival["id"] for rival in rivals],
        dense_batches=(),
    )


def test_contradicting_optional_rival_is_compared_and_result_is_pending() -> None:
    candidate = _candidate("approval-policy")
    conflict = _conflict()
    assert Comparator().compare((candidate, conflict), "forward") == "contradicts"
    result = Comparator().compare_overlay(candidate, _overlay(conflict, *_noise(32)))
    assert result.relations[("approval-policy", "zz-conflict")] == "contradicts"
    assert result.status == "pending"
    assert result.pending_reason == "optional_overflow"
    assert result.uncompared_reasons == {"a-31": "optional_overflow"}


def test_mandatory_overflow_keeps_id_order() -> None:
    candidate = _candidate("approval-policy")
    rivals = _noise(33, "m", mandatory=True)
    reverse = Comparator().compare_overlay(candidate, _overlay(*reversed(rivals)))
    forward = Comparator().compare_overlay(candidate, _overlay(*rivals))
    assert reverse.uncompared_reasons == {"m-32": "mandatory_overflow"}
    assert reverse.pending_reason == "mandatory_overflow"
    assert forward.uncompared_reasons == reverse.uncompared_reasons
    assert forward.relations == reverse.relations


def test_optional_overflow_is_pending_and_recorded() -> None:
    rivals = _noise(33)
    result = Comparator().compare_overlay(_candidate("approval-policy"), _overlay(*rivals))
    assert result.status == "pending"
    assert result.pending_reason == "optional_overflow"
    assert result.uncompared_reasons == {"a-32": "optional_overflow"}
    assert not any("a-32" in pair for pair in result.relations)


def test_pending_reason_precedence() -> None:
    bad = _candidate("approval-policy")
    bad["effective_interval"] = ("2027-01-01", "2026-01-01")
    good = _candidate("approval-policy")
    compare = Comparator().compare_overlay

    assert compare(bad, _overlay(*_noise(33))).pending_reason == "optional_overflow"
    both = compare(good, _overlay(*_noise(40), *_noise(33, "m", mandatory=True)))
    assert both.pending_reason == "mandatory_overflow"
    invalid = compare(bad, _overlay(*_noise(32)))
    assert invalid.pending_reason == "invalid_interval"
    assert "optional_overflow" not in invalid.uncompared_reasons.values()
    assert "mandatory_overflow" not in invalid.uncompared_reasons.values()
    exact = compare(good, _overlay(*_noise(32)))
    assert (exact.status, exact.pending_reason, exact.uncompared_reasons) == ("complete", None, {})


def test_local_candidates_overflow_blocks_proposal() -> None:
    result = _local([f"h-{index:02d}" for index in range(33)])
    assert result.comparison.status == "pending"
    assert result.comparison.pending_reason == "optional_overflow"
    proposal, _, _ = retention_policy(include_exception=True, add_unsupported_quantity=False)
    packet = review.audit_proposal(proposal, result.comparison)
    assert packet.status == "pending"
    with pytest.raises(ValueError, match="^NOT_ELIGIBLE$"):
        _build(packet)


def test_local_candidates_32_hits_complete() -> None:
    result = _local([f"h-{index:02d}" for index in range(32)])
    assert result.comparison.status == "complete"
    proposal, _, _ = retention_policy(include_exception=True, add_unsupported_quantity=False)
    packet = review.audit_proposal(proposal, result.comparison)
    assert packet.status == "awaiting_independent_review"
    assert _build(packet)["changes"]
