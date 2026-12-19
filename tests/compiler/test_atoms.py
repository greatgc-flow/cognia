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


@pytest.mark.parametrize(
    "sentence,action,scope,quantities,conditions",
    [
        ("Orders placed by noon must be shipped.", "be shipped", "orders placed by noon", [], []),
        ("Orders placed after noon must be shipped.", "be shipped", "orders placed after noon", [], []),
        ("Archive and index logs by noon.", "archive", "and index logs by noon", [], []),
        ("Staff must inspect and must sign by noon.", "inspect and must sign by noon", "staff", [], []),
        ("Archive logs when storage must close by noon.", "close by noon",
         "archive logs when storage", [], []),
        ("Archive the \u201cBy Noon\u201d report.", "archive", "the \u201cby noon\u201d report", [], []),
        ('Archive the "By Noon" report.', "archive", 'the "by noon" report', [], []),
        ("Archive the 'By Noon' report.", "archive", "the 'by noon' report", [], []),
        ("Archive the \u2018By Noon\u2019 report.", "archive", "the \u2018by noon\u2019 report", [], []),
        (
            "Orders placed by noon must be shipped within 2 hours.",
            "be shipped", "orders placed by noon", [{"value": 2, "unit": "hours"}], [],
        ),
        (
            "Orders placed by noon must be shipped within 2 hours of receipt.",
            "be shipped", "orders placed by noon", [{"value": 2, "unit": "hours"}],
            [{"term": "within 2 hours of receipt", "relation": "necessary"}],
        ),
        (
            "The backup must remain available by noon.", "remain available", "the backup", [],
            [{"term": "by noon", "relation": "necessary"}],
        ),
    ],
    ids=["subject-calendar", "subject-after", "two-imperatives", "two-modals", "subordinate",
         "curly-double", "straight-double", "straight-single",
         "curly-single", "subject-calendar-with-trailing-deadline", "subject-calendar-with-anchor",
         "availability-main-predicate"],
)
def test_nw3_deadline_cues_preserve_action_and_scope(sentence, action, scope, quantities, conditions):
    quote = sentence.encode("utf-8")
    generated = ({
        "action": action, "scope": scope, "polarity": "positive", "modality": "requirement",
        "quantities": quantities, "conditions": conditions, "span_index": 1,
    },)
    proposal, raw, batch = compile_fixture((quote,), generated)

    assert proposal.coverage_gaps == ()
    assert proposal.eligible
    (rule,) = proposal.atoms
    assert (rule.action, rule.scope) == (action, scope)
    assert rule.conditions == tuple(atoms.Condition(**condition) for condition in conditions)
    assert rule.groups == ()
    assert rule.quantities == tuple(atoms.Quantity(**quantity) for quantity in quantities)
    assert_evidence(rule, raw, batch, 1, quote)


def test_nw3_rejects_deadline_absorbed_into_availability_action():
    quote = b"The backup must remain available by noon."
    generated = ({
        "action": "remain available by noon", "scope": "the backup",
        "polarity": "positive", "modality": "requirement", "span_index": 1,
    },)
    proposal, _, _ = compile_fixture((quote,), generated)

    assert [gap.kind for gap in proposal.coverage_gaps] == ["unsupported_claim", "omitted_rule"]


def test_nw3_non_temporal_within_keeps_modal_in_qualifier():
    quote = b"Archive logs within folders that must stay accessible."
    generated = ({
        "action": "archive", "scope": "logs", "polarity": "positive", "modality": "requirement",
        "conditions": [{"term": "within folders that must stay accessible", "relation": "necessary"}],
        "span_index": 1,
    },)
    proposal, _, _ = compile_fixture((quote,), generated)

    assert proposal.coverage_gaps == ()
    assert proposal.eligible


@pytest.mark.parametrize("subject", ["when the backup", "the backup"])
def test_nw3_rejects_requirement_from_subordinate_deadline_modal(subject):
    quote = f"Archive logs within 2 hours or {subject} must start.".encode()
    generated = ({
        "action": "start", "scope": f"archive logs within 2 hours or {subject}",
        "polarity": "positive", "modality": "requirement", "span_index": 1,
        "quantities": [{"value": 2, "unit": "hours"}],
    },)
    proposal, _, _ = compile_fixture((quote,), generated)

    assert [gap.kind for gap in proposal.coverage_gaps] == ["unsupported_claim", "omitted_rule"]


@pytest.mark.parametrize("alternative", ["when the backup must start", "the backup must start"])
def test_nw3_preserves_base_or_group_for_modal_alternative(alternative):
    quote = f"Archive logs within 2 hours or {alternative}.".encode()
    generated = ({
        "action": "archive", "scope": "logs", "span_index": 1,
        "polarity": "positive", "modality": "requirement",
        "groups": [{"operator": "OR", "terms": ["within 2 hours", alternative]}],
        "quantities": [{"value": 2, "unit": "hours"}],
    },)
    proposal, _, _ = compile_fixture((quote,), generated)
    assert proposal.coverage_gaps == ()


def test_nw3_preserves_base_and_group_for_independent_predicate():
    quote = b"Archive logs within 1 hour and 30 minutes and 2 days of history are available."
    generated = ({
        "action": "archive", "scope": "logs", "span_index": 1,
        "polarity": "positive", "modality": "requirement",
        "groups": [{"operator": "AND", "terms": [
            "within 1 hour", "30 minutes", "2 days of history are available",
        ]}],
        "quantities": [{"value": 1, "unit": "hour"}, {"value": 30, "unit": "minutes"},
                       {"value": 2, "unit": "days"}],
    },)
    proposal, _, _ = compile_fixture((quote,), generated)
    assert proposal.coverage_gaps == ()


_ARCHIVE = ("Archive release logs", "archive", "release logs")
_NOTIFY = ("Notify staff", "notify", "staff")
_SUBMIT = ("Submit the report", "submit", "the report")
_RESTORE = ("The archive must be restored", "be restored", "the archive")
_COMPOUND = "within 1 hour and 30 minutes"
_RECEIPT = _COMPOUND + " of receipt"
_HM = ((1, "hour"), (30, "minutes"))
_DH = ((2, "days"), (12, "hours"))
_TWO = ((2, "hours"),)
_TWO_FIFTEEN = (*_TWO, (15, "minutes"))


def _deadline_case(
    row, kind, quantities, *terms, subject=_ARCHIVE, separator=" or ", tail="",
    exceptions=(), extra_conditions=(), sibling=False,
):
    prefix, action, scope = subject
    deadline = separator.join(terms)
    quote = f"{prefix} {deadline}{tail}.".encode("utf-8")
    return pytest.param(
        row, quote, action, scope, deadline, kind, terms, quantities, exceptions,
        extra_conditions, sibling, id=f"NW3-{row}-{kind}",
    )


@pytest.mark.parametrize(
    "row,quote,action,scope,deadline,kind,terms,quantities,exceptions,extra_conditions,sibling",
    [
        _deadline_case("01", "D", _HM, _COMPOUND),
        _deadline_case("02", "OR", _HM + _TWO_FIFTEEN, _RECEIPT, "2 hours 15 minutes of dispatch"),
        _deadline_case("03", "OR", _HM + _TWO, _COMPOUND, "2 hours"),
        _deadline_case("04", "OR", _HM + _TWO_FIFTEEN, _COMPOUND,
                       "2 hours 15 minutes after dispatch"),
        _deadline_case("05", "OR", _HM, _RECEIPT, "the next business day"),
        _deadline_case("06", "OR", _HM + _TWO, _COMPOUND, "2 hours from receipt"),
        _deadline_case("07", "OR", _HM, _RECEIPT, "the next business day", separator=", or "),
        _deadline_case("08", "F", _DH, "within 2 days and 12 hours or more of footage "
                       "from the affected cameras remain available"),
        _deadline_case("09", "OR", _HM, _RECEIPT, "by close of business"),
        _deadline_case("10", "OR", _HM, _RECEIPT, "the next business day at noon"),
        _deadline_case("11", "Q", ((8, "h"),), "within 8h", tail=" unless emergency",
                       exceptions=("emergency",)),
        _deadline_case("12", "D", ((8, "hours"),), "within 8 hours of receipt"),
        _deadline_case("13", "D", _TWO_FIFTEEN, "within 2 hours 15 minutes"),
        _deadline_case("14", "D", _HM, _RECEIPT, tail=" unless an outage lasts 24 hours",
                       exceptions=("an outage lasts 24 hours",)),
        _deadline_case("15", "D", _HM, _COMPOUND + " of ticket receipt"),
        _deadline_case("16", "D", _HM, _COMPOUND + " after the request was received"),
        _deadline_case("17", "D", _DH, "within 2 days and 12 hours of the initial request"),
        _deadline_case("18", "OR", _HM + _TWO_FIFTEEN, _RECEIPT,
                       "2 hours and 15 minutes of dispatch"),
        _deadline_case("19", "OR", ((1, "hour"), *_TWO_FIFTEEN), "within 1 hour of receipt",
                       "2 hours and 15 minutes of dispatch"),
        _deadline_case("20", "OR", _HM + _TWO, _COMPOUND, "2 hours before dispatch"),
        _deadline_case("21", "OR", _HM + _TWO, _COMPOUND, "the first 2 hours after receipt"),
        _deadline_case("22", "D", _HM, _COMPOUND, tail=", provided that storage is available",
                       extra_conditions=("storage is available",)),
        _deadline_case("23", "D", _HM, _COMPOUND, tail="; archive incident logs", sibling=True),
        _deadline_case("24", "AND", ((1, "hour"), (30, "days")), "within 1 hour",
                       "30 days of audit history are available", separator=" and "),
        _deadline_case("25", "AND", _DH, "within 2 days",
                       "12 hours of footage from the affected cameras remain available",
                       separator=" and "),
        _deadline_case("26", "D", (), "by close of business"),
        _deadline_case("27", "D", (), "by the next business day at noon", subject=_SUBMIT),
        _deadline_case("28", "OR", ((30, "minutes"), (1, "hour")), "within 30 minutes of approval",
                       "within 1 hour of publication", subject=_NOTIFY),
        _deadline_case("29", "D", _TWO_FIFTEEN, "within 2 hours and 15 minutes from receipt",
                       subject=_SUBMIT),
        _deadline_case("30", "P-OR", (*_TWO, (24, "hours")), "within 2 hours",
                       "24 hours of backup coverage must remain available", subject=_RESTORE),
        _deadline_case("31", "F", _DH, "within 2 days and 12 hours of footage"),
        _deadline_case("32", "F", _HM + _TWO, _COMPOUND + " or 2 hours of footage"),
        _deadline_case("33", "OR", ((1, "hour"),), "within 1 hour of approval", "by noon",
                       "by close of business", separator=", or ", subject=_NOTIFY),
        _deadline_case("34", "F", _HM, _COMPOUND + " or by noon, whichever comes first",
                       subject=_NOTIFY),
        _deadline_case("35", "D", _TWO_FIFTEEN, "within 2 hours and 15 minutes before dispatch"),
        _deadline_case("36", "OR", _HM, _COMPOUND, "the next business day at noon", subject=_NOTIFY),
    ],
)
def test_nw3_deadline_grammar(
    row, quote, action, scope, deadline, kind, terms, quantities, exceptions, extra_conditions, sibling,
):
    base = {
        "action": action, "scope": scope, "polarity": "positive", "modality": "requirement",
        "span_index": 1, "exceptions": list(exceptions),
        "quantities": [{"value": value, "unit": unit} for value, unit in quantities],
    }
    siblings = ()
    if sibling:
        siblings = ({**base, "scope": "incident logs", "quantities": []},)

    def candidate(conditions=(), operator=None, arms=()):
        return {
            **base,
            "conditions": [{"term": term, "relation": "necessary"}
                           for term in (*conditions, *extra_conditions)],
            "groups": [{"operator": operator, "terms": list(arms), "relation": "necessary"}]
                      if operator else [],
        }

    def reject(record):
        result, raw, batch = compile_fixture((quote,), (record, *siblings))
        assert not result.eligible, record
        assert [gap.kind for gap in result.coverage_gaps] == ["unsupported_claim", "omitted_rule"]
        for gap in result.coverage_gaps:
            assert_evidence(gap, raw, batch, 1, quote)

    if kind == "F":
        reject(candidate((deadline,)))
        partitions = {tuple(deadline.replace(" or ", " and ").split(" and "))}
        for connective in (" and ", " or "):
            if connective in deadline:
                partitions.add(tuple(deadline.split(connective)))
        if row == "34":
            partitions.add((_COMPOUND, "by noon"))
        for arms in sorted(partitions):
            for operator in ("AND", "OR"):
                reject(candidate(operator=operator, arms=arms))
        return

    conditions = terms if kind == "D" else ()
    operator = {"AND": "AND", "OR": "OR", "P-OR": "OR"}.get(kind)
    record = candidate(conditions, operator, terms)
    proposal, raw, batch = compile_fixture((quote,), (record, *siblings))
    assert proposal.coverage_gaps == ()
    assert proposal.eligible
    rule, *others = proposal.atoms
    assert_evidence(rule, raw, batch, 1, quote)
    assert rule.conditions == tuple(
        atoms.Condition(term, "necessary") for term in (*conditions, *extra_conditions)
    )
    assert rule.groups == ((atoms.ConditionGroup(operator, terms, "necessary"),) if operator else ())
    assert rule.quantities == tuple(atoms.Quantity(*pair) for pair in quantities)
    assert rule.exceptions == exceptions
    assert len(others) == len(siblings)
    if sibling:
        assert others[0] == atoms.Atom("archive", "incident logs", "positive", "requirement",
                                       rule.evidence)
        assert_evidence(others[0], raw, batch, 1, quote)

    if row == "14":
        inflated = {**record, "quantities": [*base["quantities"], {"value": 24, "unit": "hours"}]}
        result, raw, batch = compile_fixture((quote,), (inflated,))
        (gap,) = result.coverage_gaps
        assert (gap.kind, gap.detail) == ("unsupported_claim", "24hours")
        assert_evidence(gap, raw, batch, 1, quote)

    if operator:
        reject(candidate((deadline,)))
        reject(candidate(operator="OR" if operator == "AND" else "AND", arms=terms))

    # Split each compound independently and in combination, including adjacent units.
    partitions = {terms}
    for index, term in reversed(list(enumerate(terms))):
        if " and " in term:
            parts = tuple(term.split(" and "))
        elif "2 hours 15 minutes" in term:
            parts = tuple(term.replace("2 hours 15 minutes", "2 hours|15 minutes").split("|"))
        else:
            continue
        partitions.update({
            arms[:index] + parts + arms[index + 1:] for arms in partitions
        })
    for arms in sorted(partitions - {terms}):
        for split_operator in ("AND", "OR"):
            reject(candidate(operator=split_operator, arms=arms))
