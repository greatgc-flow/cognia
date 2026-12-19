"""Evaluate frozen synthetic hand labels."""

import json
from collections.abc import Mapping
from hashlib import sha256

from cognia.application.gold_inventory import validate_gold_manifest


def _ratio(numerator: int, denominator: int) -> dict[str, int | float | str]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator if denominator else "NOT_RUN",
    }


def _unscored_report(errors: list[dict[str, str]]) -> dict[str, object]:
    return {
        "errors": errors,
        "evidence": "synthetic",
        "actual_quality": "NOT_RUN",
        "excluded_counts": {"development": 0, "validation": 0},
        "holdout_total": 0,
        "scored_cases": 0,
        "answered": 0,
        "answered_ids": [],
        "abstained": 0,
        "abstained_ids": [],
        "pending": 0,
        "pending_reasons": {},
        "critical_misses": 0,
        "critical_miss_ids": [],
        "critical_gate": "NOT_RUN",
        "abstention_precision": _ratio(0, 0),
        "abstention_recall": _ratio(0, 0),
    }


def _valid_outcome(outcome: object, *, allow_pending: bool = False) -> bool:
    if not isinstance(outcome, Mapping):
        return False
    status = outcome.get("status")
    if status == "answered":
        label = outcome.get("label")
        return isinstance(label, str) and bool(label.strip())
    if status == "pending" and allow_pending:
        reason = outcome.get("reason")
        return isinstance(reason, str) and bool(reason.strip())
    return status == "abstained"


def evaluate_quality(
    manifest_bytes: bytes,
    pinned_sha256: str,
    observations: Mapping[str, Mapping[str, str]],
) -> dict[str, object]:
    """Score precomputed holdout observations against a separately pinned manifest."""
    if sha256(manifest_bytes).hexdigest() != pinned_sha256:
        return _unscored_report([{"code": "digest_mismatch"}])

    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (ValueError, RecursionError):
        return _unscored_report([{"code": "invalid_manifest"}])
    if not isinstance(manifest, dict):
        return _unscored_report([{"code": "invalid_manifest"}])

    errors = validate_gold_manifest(manifest)
    if errors:
        return _unscored_report(errors)

    excluded_counts = {"development": 0, "validation": 0}
    case_ids: set[str] = set()
    holdout = {}
    for case in manifest["cases"]:
        case_id = case["case_id"]
        if case_id in case_ids:
            return _unscored_report([{"code": "duplicate_case_id"}])
        case_ids.add(case_id)
        split = case["split"]
        if split in excluded_counts:
            excluded_counts[split] += 1
        elif split == "holdout":
            if not (
                _valid_outcome(case.get("expected")) and isinstance(case.get("critical"), bool)
            ):
                return _unscored_report([{"code": "invalid_holdout_label"}])
            holdout[case_id] = case
        else:
            return _unscored_report([{"code": "unknown_split"}])

    if not isinstance(observations, Mapping):
        return _unscored_report([{"code": "invalid_observation"}])

    if not case_ids.issuperset(observations):
        return _unscored_report([{"code": "unknown_observation_id"}])
    for case_id, observation in observations.items():
        if case_id in holdout and not _valid_outcome(observation, allow_pending=True):
            return _unscored_report([{"code": "invalid_observation"}])

    answered_ids = []
    abstained_ids = []
    pending_reasons = {}
    critical_miss_ids = []
    expected_abstentions = 0
    matched_abstentions = 0
    missing = {"status": "pending", "reason": "missing_observation"}
    for case_id, case in holdout.items():
        expected = case["expected"]
        observation = observations.get(case_id, missing)
        expected_abstention = expected["status"] == "abstained"
        expected_abstentions += expected_abstention
        matched = False
        if observation["status"] == "pending":
            pending_reasons[case_id] = observation["reason"]
        elif observation["status"] == "abstained":
            abstained_ids.append(case_id)
            matched = expected_abstention
            matched_abstentions += matched
        else:
            answered_ids.append(case_id)
            matched = expected["status"] == "answered" and observation["label"] == expected["label"]
        if case["critical"] and not matched:
            critical_miss_ids.append(case_id)

    report = _unscored_report([])
    report.update(
        excluded_counts=excluded_counts,
        holdout_total=len(holdout),
        scored_cases=len(answered_ids) + len(abstained_ids),
        answered=len(answered_ids),
        answered_ids=answered_ids,
        abstained=len(abstained_ids),
        abstained_ids=abstained_ids,
        pending=len(pending_reasons),
        pending_reasons=pending_reasons,
        critical_misses=len(critical_miss_ids),
        critical_miss_ids=critical_miss_ids,
        abstention_precision=_ratio(matched_abstentions, len(abstained_ids)),
        abstention_recall=_ratio(matched_abstentions, expected_abstentions),
    )
    if holdout:
        report["critical_gate"] = "FAIL" if critical_miss_ids else "PASS"
    return report
