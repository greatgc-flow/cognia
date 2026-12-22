from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest

import cognia.compiler.proposal as review
from cognia.compiler.atoms import Atom, Quantity
from cognia.compiler.compare import Candidate, Comparator, ComparisonResult
from cognia.compiler.proposal import build_changeset, evaluate_review
from cognia.domain.review import _review_digest, validate_review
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


NOW = datetime(2026, 6, 1, tzinfo=UTC)
PARENTS = {"release-policy": None}


def assemble(packet, expected_revisions=None):
    return build_changeset(
        packet,
        author_id="policy-author",
        namespace="release",
        expected_revisions=(
            {"source": 1, "knowledge": 2, "taxonomy": 3}
            if expected_revisions is None else expected_revisions
        ),
        canonicalize=canonical_json,
    )


def canonical_json(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def fake_signature(reviewer_id: str, digest: bytes) -> bytes:
    return reviewer_id.encode("utf-8") + b":" + digest


def verify_vote(reviewer_id: str, digest: bytes, signature: bytes) -> bool:
    return signature == fake_signature(reviewer_id, digest)


def signed_vote(changeset, reviewer_id, decision="APPROVE", *, expires_at="2026-07-01T00:00:00Z", issued_at=None):
    payload = {
        key: changeset[key] for key in ("author_id", "namespace", "changes", "expected_revisions")
    }
    vote = {
        "proposal_digest": _review_digest(canonical_json(payload)).hex(),
        "reviewer_id": reviewer_id,
        "decision": decision,
        "expires_at": expires_at,
        "policy_epoch": 1,
    }
    tag = b"cognia.approval.v1\n"
    if issued_at is not None:
        vote["issued_at"] = issued_at
        tag = b"cognia.approval.v2\n"
    digest = sha256(tag + canonical_json(vote)).digest()
    return {**vote, "signature": fake_signature(reviewer_id, digest)}


@pytest.fixture
def review_proposal():
    proposal, _, _ = retention_policy(include_exception=True, add_unsupported_quantity=False)
    return proposal


@pytest.mark.parametrize("issued_at", [None, "2026-11-01T00:00:00Z"], ids=["v1", "overlong-v2"])
def test_ttl_cap_keeps_signed_dissent(review_proposal, issued_at):
    (rule,) = review_proposal.atoms
    changeset = assemble(review.audit_proposal(review_proposal, compare_with_rival(rule, rule)))
    approval = signed_vote(
        changeset, "reviewer-one", issued_at="2026-12-12T00:00:00Z", expires_at="2026-12-14T00:00:00Z",
    )
    dissent = signed_vote(
        changeset, "reviewer-two", "REJECT", issued_at=issued_at, expires_at="2026-12-14T00:00:00Z",
    )
    options = dict(
        now=datetime(2026, 12, 13, tzinfo=UTC),
        canonicalize=canonical_json, verify=verify_vote, max_approval_ttl_seconds=7 * 86400,
    )

    assert evaluate_review(changeset, (approval,), PARENTS, **options).committed
    decision = evaluate_review(changeset, (approval, dissent), PARENTS, **options)
    assert decision.status == "dissent"
    assert not decision.committed
    assert decision.approved_changes == ()
    assert decision.dissent == (dissent,)
    if issued_at is not None:
        tampered = {**dissent, "issued_at": "2026-11-02T00:00:00Z"}
        verifier = Mock(side_effect=verify_vote)
        decision = evaluate_review(
            changeset, (approval, tampered), PARENTS, **{**options, "verify": verifier},
        )
        assert decision.committed
        assert decision.dissent == ()
        assert [call.args[0] for call in verifier.call_args_list] == ["reviewer-one", "reviewer-two"]

    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        evaluate_review(
            changeset, (approval,), PARENTS,
            now=options["now"], canonicalize=canonical_json, verify=verify_vote,
        )


def test_mfx10_edit(review_proposal):
    (rule,) = review_proposal.atoms
    comparison = compare_with_rival(rule, rule)
    # The ordering check uses distinct in-memory atoms derived from the retention rule.
    second_rule = replace(rule, scope="deployment logs")
    packet = review.audit_proposal(replace(review_proposal, atoms=(rule, second_rule)), comparison)
    changeset = assemble(packet)
    permuted = assemble(
        replace(packet, atoms=(second_rule, rule)), {"taxonomy": 3, "knowledge": 2, "source": 1},
    )
    assert len(changeset["changes"]) == 2
    assert permuted["changes"] == changeset["changes"]

    approval = signed_vote(changeset, "reviewer-one")
    original_digest = validate_review(
        permuted, approval, PARENTS, now=NOW, canonicalize=canonical_json, verify=verify_vote,
    )
    decision = evaluate_review(
        changeset, (approval,), PARENTS, now=NOW, canonicalize=canonical_json, verify=verify_vote,
        max_approval_ttl_seconds=None,
    )
    assert decision.proposal_digest == original_digest == approval["proposal_digest"]
    assert tuple(changeset["changes"]) == decision.approved_changes

    first_change, second_change = changeset["changes"]
    edited_changesets = (
        {**changeset, "changes": [{**first_change, "review_note": "Edited"}, second_change]},
        {**changeset, "expected_revisions": {**changeset["expected_revisions"], "knowledge": 3}},
    )
    verifier = Mock(side_effect=verify_vote)
    for edited in edited_changesets:
        assert signed_vote(edited, "reviewer-one")["proposal_digest"] != original_digest
        with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
            evaluate_review(
                edited, (approval,), PARENTS, now=NOW, canonicalize=canonical_json, verify=verifier,
                max_approval_ttl_seconds=None,
            )
    verifier.assert_not_called()
    assert packet.approved_changes == ()

    invalid_votes = (
        (signed_vote(changeset, "policy-author"), "SELF_REVIEW"),
        (signed_vote(changeset, "reviewer-two", expires_at="2026-06-01T00:00:00Z"), "EXPIRED"),
        ({**signed_vote(changeset, "reviewer-two"), "signature": b"forged"}, "INVALID_SIGNATURE"),
    )
    for invalid_vote, code in invalid_votes:
        with pytest.raises(ValueError, match=f"^{code}$"):
            evaluate_review(
                changeset, (approval, invalid_vote), PARENTS,
                now=NOW, canonicalize=canonical_json, verify=verify_vote,
                max_approval_ttl_seconds=None,
            )


@pytest.mark.parametrize(
    "rejection",
    ["stale", "malformed", "bad-signature", "valid", "reject", "  "],
    ids=["stale", "malformed", "bad-signature", "valid", "lowercase", "whitespace"],
)
def test_at12_dissent(review_proposal, rejection):
    (rule,) = review_proposal.atoms
    packet = review.audit_proposal(review_proposal, compare_with_rival(rule, rule))
    changeset = assemble(packet)
    reviewers = ("reviewer-one", "reviewer-two", "reviewer-three")
    approvals = tuple(signed_vote(changeset, reviewer) for reviewer in reviewers)
    dissent = signed_vote(changeset, "reviewer-four", "REJECT")
    if rejection == "stale":
        stale_changeset = assemble(packet, {"source": 1, "knowledge": 1, "taxonomy": 3})
        dissent = signed_vote(stale_changeset, "reviewer-four", "REJECT")
    elif rejection == "malformed":
        del dissent["signature"]
    elif rejection == "bad-signature":
        dissent["signature"] = b"forged"
    elif rejection in {"reject", "  "}:
        dissent = signed_vote(changeset, "reviewer-four", rejection)
    votes = (*approvals, dissent)

    verifier = Mock(side_effect=verify_vote)
    decision = evaluate_review(
        changeset, votes, PARENTS, now=NOW, canonicalize=canonical_json, verify=verifier,
        max_approval_ttl_seconds=None,
    )
    assert decision.proposal_digest == changeset["proposal_digest"]
    assert decision.votes == votes
    if rejection == "valid":
        assert decision.committed is False
        assert decision.status == "dissent"
        assert decision.approved_changes == ()
        assert decision.dissent == (dissent,)
    else:
        assert decision.committed is True
        assert decision.status == "approved"
        assert decision.approved_changes == tuple(changeset["changes"])
        assert decision.dissent == ()
    expected_reviewers = set(reviewers)
    if rejection in {"bad-signature", "valid"}:
        expected_reviewers.add("reviewer-four")
    assert {call.args[0] for call in verifier.call_args_list} == expected_reviewers
    with pytest.raises(AttributeError):
        setattr(decision, "committed", True)

    with pytest.raises(ValueError):
        evaluate_review(
            changeset, (), PARENTS, now=NOW, canonicalize=canonical_json, verify=verify_vote,
            max_approval_ttl_seconds=None,
        )


def test_mfx12_overlay(review_proposal):
    (rule,) = review_proposal.atoms
    candidate: Candidate = {
        "id": "release-policy", "atom": rule, "effective_interval": INTERVAL,
        "origin_id": "policy-origin", "mandatory": True,
    }
    unpublished: Candidate = {
        **candidate, "id": "unpublished-rival", "origin_id": "unpublished-origin",
    }
    comparator = Comparator()
    comparison = comparator.compare_overlay(
        candidate, {"candidates": (unpublished,), "entity_ids_by_label": {}},
    )
    packet = review.audit_proposal(review_proposal, comparison)
    assert packet.comparison.relations == {
        ("release-policy", "unpublished-rival"): "equivalent",
        ("unpublished-rival", "release-policy"): "equivalent",
    }
    assert packet.comparison.corroborating_origin_ids == ("unpublished-origin",)
    assert packet.comparison.uncompared_reasons == {}
    assert assemble(packet)["comparison"] == packet.comparison

    mandatory_rivals: tuple[Candidate, ...] = tuple(
        {**unpublished, "id": f"mandatory-rival-{index:02d}"} for index in range(32)
    )
    overflow = comparator.compare_overlay(
        candidate, {"candidates": (*mandatory_rivals, unpublished), "entity_ids_by_label": {}},
    )
    pending = review.audit_proposal(review_proposal, overflow)
    assert pending.status == "pending"
    assert pending.comparison.pending_reason == "mandatory_overflow"
    assert pending.comparison.uncompared_reasons == {"unpublished-rival": "mandatory_overflow"}
    assert pending.eligible_changes == ()
    with pytest.raises(ValueError, match="^NOT_ELIGIBLE$"):
        assemble(pending)


def test_mfx28_mfx29_review(review_proposal):
    (rule,) = review_proposal.atoms
    candidate: Candidate = {
        "id": "release-policy", "atom": rule, "effective_interval": INTERVAL,
        "origin_id": "policy-origin", "mandatory": True, "entity_label": "Kim",
    }
    first_quote: Candidate = {
        **candidate, "id": "quote-a", "origin_id": "document-a", "turn_id": "assistant-turn-7",
    }
    second_quote: Candidate = {**first_quote, "id": "quote-b", "origin_id": "document-b"}
    comparator = Comparator()
    complete = comparator.compare_overlay(candidate, {
        "candidates": (second_quote, first_quote), "entity_ids_by_label": {"Kim": ("kim-1",)},
    })
    packet = review.audit_proposal(review_proposal, complete)
    assert packet.status == "awaiting_independent_review"
    assert packet.comparison.corroborating_origin_ids == ("document-a",)
    assert assemble(packet)["comparison"].corroborating_origin_ids == ("document-a",)

    ambiguous = comparator.compare_overlay(candidate, {
        "candidates": (first_quote, second_quote), "entity_ids_by_label": {"Kim": ("kim-2", "kim-1")},
    })
    pending = review.audit_proposal(review_proposal, ambiguous)
    assert pending.status == "pending"
    assert pending.comparison.pending_reason == "ambiguous_entity"
    assert pending.comparison.pending_entity_ids == {"Kim": ("kim-1", "kim-2")}
    assert pending.comparison.irreversible_merges == ()
    assert pending.eligible_changes == ()
    with pytest.raises(ValueError, match="^NOT_ELIGIBLE$"):
        assemble(pending)

    incomplete_proposal, _, _ = retention_policy(
        include_exception=False, add_unsupported_quantity=False,
    )
    blocked = review.audit_proposal(incomplete_proposal, ambiguous)
    assert blocked.raw_to_ir == incomplete_proposal.coverage_gaps
    assert len(blocked.raw_to_ir) == 1
    assert blocked.status == "blocked"
    assert blocked.comparison.pending_reason == "ambiguous_entity"
    assert blocked.eligible_changes == ()
    with pytest.raises(ValueError, match="^NOT_ELIGIBLE$"):
        assemble(blocked)
