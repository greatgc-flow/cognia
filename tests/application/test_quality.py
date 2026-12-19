import json
from hashlib import sha256

import pytest

from cognia.application.quality import evaluate_quality


def _case(case_id, family_id, split, expected, *, critical=False):
    return {
        "case_id": case_id,
        "family_id": family_id,
        "split": split,
        "provenance": {"source_id": family_id, "revision": "synthetic-v1"},
        "adjudication_status": "resolved",
        "expected": expected,
        "critical": critical,
    }


def _answered(label):
    return {"status": "answered", "label": label}


def _abstained():
    return {"status": "abstained"}


def _freeze(manifest):
    manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    return manifest_bytes, sha256(manifest_bytes).hexdigest()


@pytest.fixture
def synthetic_manifest():
    return {
        "adjudicator_id": "synthetic-adjudicator",
        "starter_case_ids": ["synthetic-starter"],
        "denominators": {
            "abstention_precision": {
                "population": "holdout observations",
                "abstentions": "all observed abstentions",
            },
            "abstention_recall": {
                "population": "holdout labels",
                "abstentions": "all expected abstentions, including pending cases",
            },
        },
        "cases": [
            _case("dev", "synthetic-dev", "development", _answered("dev"), critical=True),
            _case("val", "synthetic-val", "validation", _answered("val"), critical=True),
            _case("critical-answer", "synthetic-a", "holdout", _answered("A"), critical=True),
            _case("other-answer", "synthetic-b", "holdout", _answered("근거")),
            _case("matched-abstention", "synthetic-c", "holdout", _abstained()),
            _case("answered-abstention", "synthetic-c", "holdout", _abstained()),
            _case("pending-abstention", "synthetic-d", "holdout", _abstained()),
        ],
    }


@pytest.fixture
def complete_observations():
    return {
        "critical-answer": _answered("A"),
        "other-answer": _answered("근거"),
        "matched-abstention": _abstained(),
        "answered-abstention": _abstained(),
        "pending-abstention": _abstained(),
    }


def _assert_unscored_error(report, code):
    assert [error["code"] for error in report["errors"]] == [code]
    assert report["scored_cases"] == 0
    assert report["actual_quality"] == "NOT_RUN"


def test_at21_leak(synthetic_manifest, complete_observations):
    observations = complete_observations | {"dev": _abstained(), "val": _abstained()}
    control = evaluate_quality(*_freeze(synthetic_manifest), observations)
    assert control["errors"] == []
    assert control["excluded_counts"] == {"development": 1, "validation": 1}
    assert control["holdout_total"] == control["scored_cases"] == 5
    assert control["critical_misses"] == 0

    development, _, holdout, *_ = synthetic_manifest["cases"]
    holdout["family_id"] = development["family_id"]
    leaky = evaluate_quality(*_freeze(synthetic_manifest), observations)
    _assert_unscored_error(leaky, "overlapping_families")


def test_at21_rejects_source_shared_across_splits(synthetic_manifest):
    development = synthetic_manifest["cases"][0]
    holdout = synthetic_manifest["cases"][2]
    development["provenance"]["source_id"] = "shared-synthetic-source"
    development["provenance"]["revision"] = "synthetic-r1"
    holdout["provenance"]["source_id"] = "shared-synthetic-source"
    holdout["provenance"]["revision"] = "synthetic-r2"

    leaky = evaluate_quality(
        *_freeze(synthetic_manifest), {"critical-answer": _answered("A")}
    )

    assert [error["code"] for error in leaky["errors"]] == ["overlapping_sources"]
    assert leaky["scored_cases"] == 0
    assert leaky["answered"] == 0
    assert leaky["critical_gate"] == "NOT_RUN"
    assert leaky["actual_quality"] == "NOT_RUN"

    distinct_sources = {
        **synthetic_manifest,
        "cases": [dict(case, provenance=dict(case["provenance"])) for case in synthetic_manifest["cases"]],
    }
    distinct_sources["cases"][2]["provenance"]["source_id"] = "independent-synthetic-source"
    control = evaluate_quality(
        *_freeze(distinct_sources), {"critical-answer": _answered("A")}
    )
    assert control["errors"] == []
    assert control["scored_cases"] == 1

    same_split = {
        **synthetic_manifest,
        "cases": [dict(case, provenance=dict(case["provenance"])) for case in synthetic_manifest["cases"]],
    }
    same_split["cases"][0]["split"] = "holdout"
    same_split["cases"][0]["expected"] = _answered("development label")
    same_split["cases"][0]["critical"] = False
    same_split["cases"][2]["provenance"]["source_id"] = "shared-synthetic-source"
    same_split["cases"][0]["provenance"]["source_id"] = "shared-synthetic-source"
    same_split["cases"][2]["provenance"]["revision"] = "synthetic-r2"
    same_split["cases"][0]["provenance"]["revision"] = "synthetic-r1"
    same_split_report = evaluate_quality(
        *_freeze(same_split),
        {"critical-answer": _answered("A"), "dev": _answered("development label")},
    )
    assert same_split_report["errors"] == []
    assert same_split_report["scored_cases"] == 2


@pytest.mark.parametrize(
    "case_order", [(0, 1, 2), (1, 0, 2)], ids=["development-first", "holdout-first"]
)
def test_at21_reports_both_family_and_distinct_family_source_leaks(
    synthetic_manifest, case_order
):
    cases = [
        _case("dev-original", "synthetic-a", "development", _answered("A")),
        _case("holdout-shared", "synthetic-a", "holdout", _answered("B")),
        _case("dev-shared", "synthetic-b", "development", _answered("C")),
    ]
    cases[1]["provenance"]["source_id"] = cases[2]["provenance"]["source_id"]
    synthetic_manifest["cases"] = [cases[index] for index in case_order]

    report = evaluate_quality(
        *_freeze(synthetic_manifest), {"holdout-shared": _answered("B")}
    )

    assert sorted(error["code"] for error in report["errors"]) == [
        "overlapping_families",
        "overlapping_sources",
    ]
    assert report["scored_cases"] == 0


def test_at21_reports_only_family_leak_when_family_and_source_are_shared(
    synthetic_manifest, complete_observations
):
    development, _, holdout, *_ = synthetic_manifest["cases"]
    holdout["family_id"] = development["family_id"]
    holdout["provenance"] = dict(development["provenance"])

    report = evaluate_quality(*_freeze(synthetic_manifest), complete_observations)

    _assert_unscored_error(report, "overlapping_families")


def test_at21_sha(synthetic_manifest, complete_observations):
    manifest_bytes, pinned_sha256 = _freeze(synthetic_manifest)
    changed_bytes = manifest_bytes.replace(b'"label": "A"', b'"label": "B"', 1)
    assert sum(a != b for a, b in zip(manifest_bytes, changed_bytes, strict=True)) == 1

    changed = evaluate_quality(changed_bytes, pinned_sha256, complete_observations)
    _assert_unscored_error(changed, "digest_mismatch")

    undecodable = evaluate_quality(b"\xff", pinned_sha256, complete_observations)
    _assert_unscored_error(undecodable, "digest_mismatch")

    repinned = evaluate_quality(
        changed_bytes, sha256(changed_bytes).hexdigest(), complete_observations
    )
    assert repinned["errors"] == []
    assert set(repinned["critical_miss_ids"]) == {"critical-answer"}

    original = evaluate_quality(manifest_bytes, pinned_sha256, complete_observations)
    assert original["errors"] == []
    assert original["holdout_total"] == original["scored_cases"] == 5
    assert evaluate_quality(manifest_bytes, pinned_sha256, complete_observations) == original


def test_at21_math(synthetic_manifest, complete_observations):
    manifest_bytes, pinned_sha256 = _freeze(synthetic_manifest)
    correct = evaluate_quality(manifest_bytes, pinned_sha256, complete_observations)
    wrong_observations = complete_observations | {"critical-answer": _answered("B")}
    wrong = evaluate_quality(manifest_bytes, pinned_sha256, wrong_observations)

    assert correct["critical_misses"] == 0
    assert not correct["critical_miss_ids"]
    assert correct["critical_gate"] == "PASS"
    assert wrong["critical_misses"] == 1
    assert set(wrong["critical_miss_ids"]) == {"critical-answer"}
    assert wrong["critical_gate"] == "FAIL"
    assert correct["holdout_total"] == wrong["holdout_total"] == 5
    for report in (correct, wrong):
        assert report["evidence"] == "synthetic"
        assert report["actual_quality"] == "NOT_RUN"


@pytest.mark.parametrize(
    ("pending_observation", "expected_reason"),
    [
        ({"status": "pending", "reason": "synthetic review pending"}, "synthetic review pending"),
        (None, "missing_observation"),
    ],
    ids=["explicit", "missing"],
)
def test_at21_abstention(synthetic_manifest, pending_observation, expected_reason):
    pending_id = "pending-abstention"
    pending_case = next(
        case for case in synthetic_manifest["cases"] if case["case_id"] == pending_id
    )
    pending_case["critical"] = True
    observations = {
        "critical-answer": _answered("A"),
        "other-answer": _abstained(),
        "matched-abstention": _abstained(),
        "answered-abstention": _answered("unexpected"),
    }
    if pending_observation is not None:
        observations[pending_id] = pending_observation

    report = evaluate_quality(*_freeze(synthetic_manifest), observations)

    assert report["errors"] == []
    dispositions = report["answered"] + report["abstained"] + report["pending"]
    assert report["holdout_total"] == dispositions == 5
    assert (report["answered"], report["abstained"], report["pending"]) == (2, 2, 1)
    assert set(report["answered_ids"]) == {"critical-answer", "answered-abstention"}
    assert set(report["abstained_ids"]) == {"other-answer", "matched-abstention"}
    assert report["pending_reasons"] == {pending_id: expected_reason}
    assert report["critical_misses"] == 1
    assert set(report["critical_miss_ids"]) == {pending_id}
    assert report["critical_gate"] == "FAIL"

    precision = report["abstention_precision"]
    recall = report["abstention_recall"]
    assert (precision["numerator"], precision["denominator"]) == (1, 2)
    assert (recall["numerator"], recall["denominator"]) == (1, 3)
    assert precision["value"] == pytest.approx(1 / 2)
    assert recall["value"] == pytest.approx(1 / 3)


def test_at21_abstention_reports_undefined_ratios(synthetic_manifest):
    observations = {}
    for case in synthetic_manifest["cases"]:
        if case["split"] == "holdout":
            case["expected"] = _answered("expected")
            observations[case["case_id"]] = _answered("expected")

    report = evaluate_quality(*_freeze(synthetic_manifest), observations)

    assert report["errors"] == []
    assert report["holdout_total"] == report["answered"] == 5
    assert report["abstained"] == report["pending"] == 0
    for metric in ("abstention_precision", "abstention_recall"):
        ratio = report[metric]
        assert (ratio["numerator"], ratio["denominator"], ratio["value"]) == (0, 0, "NOT_RUN")


@pytest.mark.parametrize(
    "error_code",
    ["duplicate_case_id", "unknown_split", "unknown_observation_id", "missing_provenance"],
)
def test_at21_rejects_invalid_inventory_before_scoring(
    synthetic_manifest, complete_observations, error_code
):
    cases = synthetic_manifest["cases"]
    validation, last_holdout = cases[1], cases[-1]
    if error_code == "duplicate_case_id":
        validation["case_id"] = "dev"
    elif error_code == "unknown_split":
        last_holdout["split"] = "test"
    elif error_code == "unknown_observation_id":
        complete_observations["unlisted"] = _answered("unexpected")
    else:
        del last_holdout["provenance"]

    report = evaluate_quality(*_freeze(synthetic_manifest), complete_observations)

    _assert_unscored_error(report, error_code)


def test_at21_rejects_pinned_invalid_manifest_before_scoring(complete_observations):
    manifest_bytes = b"{"
    report = evaluate_quality(
        manifest_bytes, sha256(manifest_bytes).hexdigest(), complete_observations
    )

    _assert_unscored_error(report, "invalid_manifest")


def test_at21_rejects_malformed_observation_batch(synthetic_manifest):
    manifest_bytes, pinned_sha256 = _freeze(synthetic_manifest)
    for observations in (None, []):
        report = evaluate_quality(manifest_bytes, pinned_sha256, observations)

        assert [error["code"] for error in report["errors"]] == ["invalid_observation"]
        assert report["scored_cases"] == 0
        assert report["answered"] == report["abstained"] == report["pending"] == 0
        assert report["critical_gate"] == "NOT_RUN"
        assert report["actual_quality"] == "NOT_RUN"

    valid_manifest = {
        **synthetic_manifest,
        "cases": [synthetic_manifest["cases"][2]],
        "starter_case_ids": ["synthetic-starter"],
    }
    report = evaluate_quality(
        *_freeze(valid_manifest), {"critical-answer": _answered("A")}
    )
    assert report["errors"] == []
    assert report["scored_cases"] == 1
    assert report["critical_gate"] == "PASS"


def test_at21_rejects_malformed_holdout_entries(synthetic_manifest):
    blank_expected = {
        **synthetic_manifest,
        "cases": [dict(case) for case in synthetic_manifest["cases"]],
    }
    blank_expected["cases"][2]["expected"] = _answered(" ")
    report = evaluate_quality(
        *_freeze(blank_expected), {"critical-answer": _answered("A")}
    )
    assert [error["code"] for error in report["errors"]] == ["invalid_holdout_label"]
    assert report["scored_cases"] == 0

    observations = {case["case_id"]: _answered("A") for case in synthetic_manifest["cases"] if case["split"] == "holdout"}
    observations["critical-answer"] = {"status": "pending"}
    report = evaluate_quality(*_freeze(synthetic_manifest), observations)
    assert [error["code"] for error in report["errors"]] == ["invalid_observation"]
    assert report["scored_cases"] == 0
