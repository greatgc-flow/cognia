from hashlib import sha256
from unittest.mock import create_autospec

import pytest

from cognia.compiler import atoms
from cognia.compiler.spans import parse_spans
from cognia.contracts.ports import (
    AuthorityPort,
    CaptureContext,
    RawStorePort,
    RefV1,
    SourceOrigin,
    SourceVersion,
)
from cognia.domain.anchors import resolve_anchor


SOURCE: RefV1 = {
    "namespace": "fixture", "kind": "source_version", "id": "release-policy", "revision": 1,
}
PARSER_FP = sha256(b"release-policy-parser").hexdigest()
HEADING = "Déploiement\r\n".encode("utf-8")
APPROVAL = b"Do not merge main without approval."
ROLLBACK = b"Emergency rollback requires owner AND ticket; "
REVIEW = b"read-only review requires A OR B."
RETENTION = b"Archive release logs within 8h unless emergency."


def proposal_inputs(quotes, generated):
    raw = b"".join((HEADING, *quotes))
    ranges = []
    end = 0
    for chunk in (HEADING, *quotes):
        start, end = end, end + len(chunk)
        ranges.append((start, end))

    ctx = CaptureContext("fixture-actor", "fixture", ("fixture-scope",), "fixture-snapshot")
    raw_ref: RefV1 = {**SOURCE, "kind": "raw", "id": sha256(raw).hexdigest()}
    authority = create_autospec(AuthorityPort, instance=True, spec_set=True)
    authority.resolve_source.return_value = SourceVersion(
        SOURCE, SourceOrigin("path", "fixture-root", "policies/release.md"), raw_ref,
    )
    raw_store = create_autospec(RawStorePort, instance=True, spec_set=True)
    raw_store.get.return_value = raw

    def parse(captured):
        assert captured == raw
        return ranges

    batch = parse_spans(
        ctx, SOURCE, authority=authority, raw_store=raw_store, parser_fp=PARSER_FP, parse=parse,
    )
    calls = []

    def generate(captured, primary):
        calls.append((captured, primary))
        return generated

    return raw, batch, generate, calls


def compile_fixture(quotes, generated):
    raw, batch, generate, calls = proposal_inputs(quotes, generated)
    proposal = atoms.compile_proposal(raw, batch, generate=generate)
    assert calls == [(raw, batch.primary)]
    return proposal, raw, batch


def assert_evidence(atom, raw, batch, index, quote):
    span = batch.primary[index]
    assert atom.evidence == span.anchor
    assert (atom.evidence["start_byte"], atom.evidence["end_byte"]) == (
        span.start_byte, span.end_byte,
    )
    assert resolve_anchor(atom.evidence, raw, batch.parser_fp) == quote


def test_mfx03_necessary():
    generated = ({
        "action": "merge", "scope": "main", "polarity": "negative", "modality": "prohibition",
        "conditions": [{"term": "approval", "relation": "necessary"}], "span_index": 1,
    },)
    proposal, raw, batch = compile_fixture((APPROVAL,), generated)

    assert proposal.eligible
    (rule,) = proposal.atoms
    assert isinstance(rule, atoms.Atom)
    assert (rule.action, rule.scope, rule.polarity, rule.modality) == (
        "merge", "main", "negative", "prohibition",
    )
    approval_relations = [
        condition.relation for atom in proposal.atoms for condition in atom.conditions
        if condition.term == "approval"
    ]
    unconditional_bans = [
        atom for atom in proposal.atoms if atom.modality == "prohibition" and not atom.conditions
    ]
    assert approval_relations.count("necessary") == 1
    assert approval_relations.count("sufficient") == 0
    assert len(unconditional_bans) == 0
    assert_evidence(rule, raw, batch, 1, APPROVAL)
    assert rule.evidence["start_byte"] == len(HEADING)


def test_mfx03_leading_condition_prohibition_is_eligible():
    quote = b"If approval is missing, do not merge main."
    generated = ({
        "action": "merge", "scope": "main", "polarity": "negative", "modality": "prohibition",
        "conditions": [{"term": "approval is missing", "relation": "sufficient"}],
        "span_index": 1,
    },)
    proposal, raw, batch = compile_fixture((quote,), generated)

    assert proposal.eligible
    (rule,) = proposal.atoms
    assert_evidence(rule, raw, batch, 1, quote)


@pytest.fixture
def grouped_policy():
    generated = (
        {"action": "rollback", "scope": "emergency", "polarity": "positive",
         "modality": "requirement", "groups": [{"operator": "AND", "terms": ["owner", "ticket"]}],
         "span_index": 1},
        {"action": "review", "scope": "read-only", "polarity": "positive",
         "modality": "requirement", "groups": [{"operator": "OR", "terms": ["A", "B"]}],
         "span_index": 2},
    )
    return proposal_inputs((ROLLBACK, REVIEW), generated)


def test_mfx04_and(grouped_policy):
    raw, batch, generate, calls = grouped_policy
    proposal = atoms.compile_proposal(raw, batch, generate=generate)
    assert calls == [(raw, batch.primary)]
    assert proposal.eligible
    rollback, _ = proposal.atoms
    (group,) = rollback.groups

    assert isinstance(group, atoms.ConditionGroup)
    assert (rollback.action, rollback.scope) == ("rollback", "emergency")
    assert group.operator == "AND"
    assert sorted(group.terms) == ["owner", "ticket"]
    assert not group.is_satisfied({"owner"})
    assert not group.is_satisfied({"ticket"})
    assert group.is_satisfied({"owner", "ticket"})
    assert_evidence(rollback, raw, batch, 1, ROLLBACK)


def test_mfx04_or(grouped_policy):
    raw, batch, generate, calls = grouped_policy
    proposal = atoms.compile_proposal(raw, batch, generate=generate)
    assert calls == [(raw, batch.primary)]
    assert proposal.eligible
    _, review = proposal.atoms
    (group,) = review.groups

    assert isinstance(group, atoms.ConditionGroup)
    assert (review.action, review.scope) == ("review", "read-only")
    assert group.operator == "OR"
    assert sorted(group.terms) == ["A", "B"]
    assert not group.is_satisfied(set())
    assert group.is_satisfied({"A"})
    assert group.is_satisfied({"B"})
    assert_evidence(review, raw, batch, 2, REVIEW)


def retention_policy(*, include_exception, add_unsupported_quantity):
    quantities = [{"value": 8, "unit": "h"}]
    if add_unsupported_quantity:
        quantities.append({"value": 24, "unit": "h"})
    generated = ({
        "action": "archive", "scope": "release logs", "polarity": "positive",
        "modality": "requirement", "quantities": quantities, "span_index": 1,
        "exceptions": ["emergency"] if include_exception else [],
    },)
    return compile_fixture((RETENTION,), generated)


@pytest.mark.parametrize(
    ("include_exception", "add_unsupported_quantity", "expected_gaps"),
    [
        (False, True, [("omitted_exception", "emergency"), ("unsupported_claim", "24h")]),
        (False, False, [("omitted_exception", "emergency")]),
        (True, True, [("unsupported_claim", "24h")]),
    ],
    ids=["both-gaps", "forward-only", "reverse-only"],
)
def test_mfx09_gap(include_exception, add_unsupported_quantity, expected_gaps):
    proposal, raw, batch = retention_policy(
        include_exception=include_exception, add_unsupported_quantity=add_unsupported_quantity,
    )

    assert proposal.eligible is False
    assert sorted((gap.kind, gap.detail) for gap in proposal.coverage_gaps) == expected_gaps
    for gap in proposal.coverage_gaps:
        assert_evidence(gap, raw, batch, 1, RETENTION)


def test_mfx09_complete_proposal_is_eligible_with_zero_coverage_gaps():
    proposal, raw, batch = retention_policy(include_exception=True, add_unsupported_quantity=False)

    assert proposal.eligible is True
    assert len(proposal.coverage_gaps) == 0
    (rule,) = proposal.atoms
    (limit,) = rule.quantities
    assert isinstance(limit, atoms.Quantity)
    assert (limit.value, limit.unit) == (8, "h")
    assert tuple(rule.exceptions) == ("emergency",)
    assert_evidence(rule, raw, batch, 1, RETENTION)


def test_mfx09_rejects_dropped_rule():
    proposal, raw, batch = compile_fixture((APPROVAL,), ())

    assert proposal.eligible is False
    (gap,) = proposal.coverage_gaps
    assert gap.kind == "omitted_rule"
    assert_evidence(gap, raw, batch, 1, APPROVAL)


@pytest.mark.parametrize(
    "changes",
    [
        {"polarity": "positive", "modality": "permission"},
        {"conditions": [{"term": "approval", "relation": "sufficient"}]},
        {"conditions": []},
        {"action": "main", "scope": "merge"},
    ],
    ids=["permission", "sufficient-condition", "missing-condition", "swapped-action-scope"],
)
def test_mfx03_rejects_changed_prohibition(changes):
    generated = ({
        "action": "merge", "scope": "main", "polarity": "negative", "modality": "prohibition",
        "conditions": [{"term": "approval", "relation": "necessary"}], "span_index": 1,
        **changes,
    },)
    proposal, raw, batch = compile_fixture((APPROVAL,), generated)

    assert proposal.eligible is False
    gap = next(gap for gap in proposal.coverage_gaps if gap.kind == "unsupported_claim")
    assert_evidence(gap, raw, batch, 1, APPROVAL)


def test_mfx04_rejects_and_changed_to_or():
    generated = ({
        "action": "rollback", "scope": "emergency", "polarity": "positive",
        "modality": "requirement", "groups": [{"operator": "OR", "terms": ["owner", "ticket"]}],
        "span_index": 1,
    },)
    proposal, raw, batch = compile_fixture((ROLLBACK,), generated)

    assert proposal.eligible is False
    gap = next(gap for gap in proposal.coverage_gaps if gap.kind == "unsupported_claim")
    assert_evidence(gap, raw, batch, 1, ROLLBACK)


@pytest.mark.parametrize(
    ("qualifier", "relation", "eligible"),
    [
        ("only if", "necessary", True),
        ("only if", "sufficient", False),
        ("if", "sufficient", True),
        ("if", "necessary", False),
    ],
    ids=["necessary", "necessary-to-sufficient", "sufficient", "sufficient-to-necessary"],
)
def test_mfx04_requires_matching_group_relation(qualifier, relation, eligible):
    quote = f"Deploy {qualifier} QA and security approve.".encode("utf-8")
    generated = ({
        "action": "deploy", "scope": "", "polarity": "positive", "modality": "requirement",
        "groups": [{"operator": "AND", "terms": ["QA", "security approve"], "relation": relation}],
        "span_index": 1,
    },)
    proposal, raw, batch = compile_fixture((quote,), generated)

    assert proposal.eligible is eligible
    if not eligible:
        gap = next(gap for gap in proposal.coverage_gaps if gap.kind == "unsupported_claim")
        assert_evidence(gap, raw, batch, 1, quote)


@pytest.mark.parametrize("archive_has_exception", [False, True], ids=["missing", "complete"])
def test_mfx09_exception_must_qualify_its_own_rule(archive_has_exception):
    quote = RETENTION + b" Verify release logs unless emergency."
    generated = (
        {"action": "archive", "scope": "release logs", "polarity": "positive",
         "modality": "requirement", "quantities": [{"value": 8, "unit": "h"}],
         "exceptions": ["emergency"] if archive_has_exception else [], "span_index": 1},
        {"action": "verify", "scope": "release logs", "polarity": "positive",
         "modality": "requirement", "exceptions": ["emergency"], "span_index": 1},
    )
    proposal, raw, batch = compile_fixture((quote,), generated)

    assert proposal.eligible is archive_has_exception
    if not archive_has_exception:
        (gap,) = proposal.coverage_gaps
        assert (gap.kind, gap.detail) == ("omitted_exception", "emergency")
        assert_evidence(gap, raw, batch, 1, quote)


def test_mfx09_rejects_quantity_borrowed_from_sibling_rule():
    quote = RETENTION + b" Verify release logs within 24h."
    generated = (
        {"action": "archive", "scope": "release logs", "polarity": "positive",
         "modality": "requirement",
         "quantities": [{"value": 8, "unit": "h"}, {"value": 24, "unit": "h"}],
         "exceptions": ["emergency"], "span_index": 1},
        {"action": "verify", "scope": "release logs", "polarity": "positive",
         "modality": "requirement", "quantities": [{"value": 24, "unit": "h"}],
         "span_index": 1},
    )
    proposal, raw, batch = compile_fixture((quote,), generated)

    assert proposal.eligible is False
    (gap,) = proposal.coverage_gaps
    assert (gap.kind, gap.detail) == ("unsupported_claim", "24h")
    assert_evidence(gap, raw, batch, 1, quote)


def archive_with_outage_exception(*action_hours):
    quote = b"Archive release logs within 8h unless an outage lasts 24h."
    generated = ({
        "action": "archive", "scope": "release logs", "polarity": "positive",
        "modality": "requirement", "span_index": 1,
        "quantities": [{"value": hours, "unit": "h"} for hours in action_hours],
        "exceptions": ["an outage lasts 24h"],
    },)
    proposal, raw, batch = compile_fixture((quote,), generated)
    return proposal, raw, batch, quote


def test_s1_quantity_exception_boundary():
    proposal, raw, batch, quote = archive_with_outage_exception(8, 24)

    assert [(gap.kind, gap.detail) for gap in proposal.coverage_gaps] == [
        ("unsupported_claim", "24h"),
    ]
    assert proposal.eligible is False
    (gap,) = proposal.coverage_gaps
    assert_evidence(gap, raw, batch, 1, quote)


def test_s1_quantity_action_only():
    proposal, raw, batch, quote = archive_with_outage_exception(8)

    assert proposal.coverage_gaps == ()
    assert proposal.eligible is True
    (rule,) = proposal.atoms
    assert rule.quantities == (atoms.Quantity(8, "h"),)
    assert rule.exceptions == ("an outage lasts 24h",)
    assert_evidence(rule, raw, batch, 1, quote)


@pytest.mark.parametrize(
    ("deadline", "action_quantities", "qualifier"),
    [
        ("within 8 hours of receipt", [(8, "hours")], "unless"),
        ("within 8h of publication", [(8, "h")], ""),
        ("within 1 hour 30 minutes of receipt", [(1, "hour"), (30, "minutes")], "unless"),
        ("within the first 8 hours after receipt", [(8, "hours")], "unless"),
        ("within 8 hours of receipt", [(8, "hours")], "except"),
        ("within 8 hours of receipt", [(8, "hours")], "provided that"),
    ],
    ids=["receipt-with-exception", "publication", "compound-duration", "qualified-duration",
         "except", "provided-that"],
)
@pytest.mark.parametrize("include_unsupported", [False, True], ids=["supported", "unsupported"])
def test_s1_quantity_deadline_context(deadline, action_quantities, qualifier, include_unsupported):
    outage = "an outage lasts 24 hours"
    qualifier_clause = f" {qualifier} {outage}" if qualifier else ""
    quote = f"Archive release logs {deadline}{qualifier_clause}.".encode("utf-8")
    exceptions = [outage] if qualifier in {"unless", "except"} else []
    conditions = [{"term": deadline, "relation": "necessary"}]
    if qualifier == "provided that":
        conditions.append({"term": outage, "relation": "necessary"})
    quantities = [{"value": value, "unit": unit} for value, unit in action_quantities]
    unit = "hours" if qualifier else "h"
    if include_unsupported:
        quantities.append({"value": 24, "unit": unit})
    generated = ({
        "action": "archive", "scope": "release logs", "polarity": "positive",
        "modality": "requirement", "span_index": 1, "quantities": quantities,
        "conditions": conditions,
        "exceptions": exceptions,
    },)
    proposal, raw, batch = compile_fixture((quote,), generated)

    expected_gaps = [("unsupported_claim", f"24{unit}")] if include_unsupported else []
    assert [(gap.kind, gap.detail) for gap in proposal.coverage_gaps] == expected_gaps
    assert proposal.eligible is not include_unsupported
    if include_unsupported:
        (gap,) = proposal.coverage_gaps
        assert_evidence(gap, raw, batch, 1, quote)
    else:
        (rule,) = proposal.atoms
        assert rule.quantities == tuple(atoms.Quantity(*item) for item in action_quantities)
        assert rule.conditions == tuple(atoms.Condition(**condition) for condition in conditions)
        assert rule.exceptions == tuple(exceptions)
        assert_evidence(rule, raw, batch, 1, quote)
