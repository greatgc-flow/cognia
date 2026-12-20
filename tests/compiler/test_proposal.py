from dataclasses import replace

import pytest

import cognia.compiler.proposal as review
from cognia.compiler.atoms import Atom, Quantity
from cognia.compiler.compare import Candidate, Comparator, ComparisonResult
from .test_atoms import RETENTION, assert_evidence, compile_fixture, retention_policy


INTERVAL = ("2026-01-01", "2027-01-01")


def compare_with_rival(
    atom: Atom, rival: Atom, *, rival_interval: tuple[str, str] = INTERVAL,
) -> ComparisonResult:
    candidate: Candidate = {
        "id": "release-policy",
        "atom": atom,
        "effective_interval": INTERVAL,
        "origin_id": "policy-origin",
        "mandatory": True,
    }
    other: Candidate = {
        "id": "retention-rival",
        "atom": rival,
        "effective_interval": rival_interval,
        "origin_id": "rival-origin",
        "mandatory": True,
    }
    return Comparator().compare_overlay(
        candidate, {"candidates": (other,), "entity_ids_by_label": {}},
    )


@pytest.mark.parametrize(
    ("hours", "exceptions", "expected_forward", "expected_reverse"),
    [
        ([8, 24], [], [("omitted_exception", "emergency")], [("unsupported_claim", "24h")]),
        ([], ["emergency"], [("omitted_rule", "Archive release logs within 8h unless emergency")], []),
    ],
    ids=["mfx09", "omitted-rule"],
)
def test_mfx09_audit(hours, exceptions, expected_forward, expected_reverse):
    proposal, raw, batch = compile_fixture((RETENTION,), ({
        "span_index": 1,
        "action": "archive",
        "scope": "release logs",
        "polarity": "positive",
        "modality": "requirement",
        "quantities": [{"value": value, "unit": "h"} for value in hours],
        "exceptions": exceptions,
    },))

    (rule,) = proposal.atoms
    comparison = compare_with_rival(
        rule, replace(rule, polarity="negative", modality="prohibition"),
    )
    assert comparison.status == "complete"

    packet = review.audit_proposal(proposal, comparison)

    assert packet.atoms == proposal.atoms
    assert_evidence(packet.atoms[0], raw, batch, 1, RETENTION)
    assert [(gap.kind, gap.detail) for gap in packet.raw_to_ir] == expected_forward
    assert [(gap.kind, gap.detail) for gap in packet.ir_to_raw] == expected_reverse
    assert (*packet.raw_to_ir, *packet.ir_to_raw) == proposal.coverage_gaps
    for gap in (*packet.raw_to_ir, *packet.ir_to_raw):
        assert_evidence(gap, raw, batch, 1, RETENTION)
    assert packet.comparison == comparison
    assert packet.comparison.relations == {
        ("release-policy", "retention-rival"): "contradicts",
        ("retention-rival", "release-policy"): "contradicts",
    }
    assert packet.status == "blocked"
    assert len(packet.eligible_changes) == 0
    assert len(packet.approved_changes) == 0


def test_proposal_audit_clean():
    proposal, raw, batch = retention_policy(
        include_exception=True, add_unsupported_quantity=False,
    )
    (rule,) = proposal.atoms
    completed = compare_with_rival(rule, rule)
    assert completed.status == "complete"

    packet = review.audit_proposal(proposal, completed)

    assert packet.status == "awaiting_independent_review"
    assert packet.atoms == proposal.atoms
    (preserved_rule,) = packet.atoms
    assert preserved_rule.quantities == (Quantity(8, "h"),)
    assert preserved_rule.exceptions == ("emergency",)
    assert_evidence(preserved_rule, raw, batch, 1, RETENTION)
    assert len(packet.raw_to_ir) == len(packet.ir_to_raw) == 0
    assert packet.comparison == completed
    assert len(packet.approved_changes) == 0

    pending = compare_with_rival(rule, rule, rival_interval=(INTERVAL[0], INTERVAL[0]))
    assert pending.status == "pending"

    packet = review.audit_proposal(proposal, pending)

    assert packet.status == "pending"
    assert len(packet.raw_to_ir) == len(packet.ir_to_raw) == 0
    assert packet.comparison == pending
    assert packet.comparison.pending_reason == "invalid_interval"
    assert packet.comparison.uncompared_reasons == {"retention-rival": "invalid_interval"}
    assert len(packet.approved_changes) == 0
