"""The quality gate never passes without a critical case, and says why."""

import json
from hashlib import sha256

import pytest

from cognia.application.quality import evaluate_quality


def _case(case_id, split, expected, *, critical=False):
    return {
        "case_id": case_id,
        "family_id": f"family-{case_id}",
        "split": split,
        "provenance": {"source_id": f"source-{case_id}", "revision": "synthetic-v1"},
        "adjudication_status": "resolved",
        "expected": expected,
        "critical": critical,
    }


def _answered(label):
    return {"status": "answered", "label": label}


def _abstained():
    return {"status": "abstained"}


def _manifest(cases):
    return {
        "adjudicator_id": "synthetic-adjudicator",
        "starter_case_ids": ["synthetic-starter"],
        "denominators": {
            "abstention_precision": {"population": "p", "abstentions": "a"},
        },
        "cases": cases,
    }


def _evaluate(cases, observations):
    data = json.dumps(_manifest(cases), ensure_ascii=False).encode("utf-8")
    return evaluate_quality(data, sha256(data).hexdigest(), observations)


def _two_holdout():
    return [_case("h1", "holdout", _answered("A")), _case("h2", "holdout", _answered("B"))]


def test_r_wrong_answers_without_critical_case_not_pass():
    report = _evaluate(_two_holdout(), {"h1": _answered("X"), "h2": _answered("Y")})

    assert report["critical_gate"] == "NOT_RUN"


def test_r_no_observations_without_critical_case_not_pass():
    report = _evaluate(_two_holdout(), {})

    assert report["critical_gate"] == "NOT_RUN"


def test_gate_reports_critical_total_and_reason_not_scored():
    data = json.dumps(_manifest(_two_holdout())).encode("utf-8")
    report = evaluate_quality(data, "0" * 64, {})

    assert report["critical_total"] == 0
    assert report["critical_gate"] == "NOT_RUN"
    assert report["critical_gate_reason"] == "not_scored"


@pytest.mark.parametrize(
    ("cases", "observations", "total", "gate", "reason"),
    [
        (
            [_case("d", "development", _answered("A")), _case("v", "validation", _answered("A"))],
            {},
            0,
            "NOT_RUN",
            "no_holdout",
        ),
        (_two_holdout(), {}, 0, "NOT_RUN", "no_critical_cases"),
        (
            [_case("c", "holdout", _answered("A"), critical=True)],
            {"c": _answered("X")},
            1,
            "FAIL",
            "critical_miss",
        ),
        (
            [_case("c", "holdout", _answered("A"), critical=True)],
            {},
            1,
            "FAIL",
            "critical_miss",
        ),
        (
            [_case("c", "holdout", _answered("A"), critical=True)],
            {"c": _answered("A")},
            1,
            "PASS",
            "all_critical_matched",
        ),
    ],
)
def test_gate_reports_critical_total_and_reason(cases, observations, total, gate, reason):
    report = _evaluate(cases, observations)

    assert report["critical_total"] == total
    assert report["critical_gate"] == gate
    assert report["critical_gate_reason"] == reason


def test_answer_accuracy_counts_wrong_and_missing():
    wrong = _evaluate(_two_holdout(), {"h1": _answered("X"), "h2": _answered("Y")})
    missing = _evaluate(_two_holdout(), {})

    assert wrong["answer_accuracy"] == {
        "numerator": 0,
        "denominator": 2,
        "observed": 2,
        "value": 0.0,
    }
    assert missing["answer_accuracy"] == {
        "numerator": 0,
        "denominator": 2,
        "observed": 0,
        "value": "NOT_RUN",
    }


def test_answer_accuracy_abstention_on_expected_answer_is_wrong():
    report = _evaluate(_two_holdout(), {"h1": _answered("A"), "h2": _abstained()})

    assert report["answer_accuracy"] == {
        "numerator": 1,
        "denominator": 2,
        "observed": 2,
        "value": 0.5,
    }


def test_answer_accuracy_correct_abstention_not_in_denominator():
    mixed = _evaluate(
        [_case("a", "holdout", _answered("A")), _case("b", "holdout", _abstained())],
        {"a": _answered("A"), "b": _abstained()},
    )
    only_abstained = _evaluate([_case("b", "holdout", _abstained())], {"b": _abstained()})

    assert mixed["answer_accuracy"] == {
        "numerator": 1,
        "denominator": 1,
        "observed": 1,
        "value": 1.0,
    }
    assert only_abstained["answer_accuracy"] == {
        "numerator": 0,
        "denominator": 0,
        "observed": 0,
        "value": "NOT_RUN",
    }
