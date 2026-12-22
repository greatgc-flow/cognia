"""Validate the inventory for a proposed gold manifest."""

from collections.abc import Mapping
from typing import TypeGuard


def _has_text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _has_revision(value: object) -> bool:
    return _has_text(value) or (type(value) is int and value >= 0)


def _has_text_fields(value: object, *fields: str) -> bool:
    return isinstance(value, Mapping) and all(_has_text(value.get(field)) for field in fields)


def validate_gold_manifest(manifest: Mapping[str, object]) -> list[dict[str, str]]:
    """Return structured errors for a decoded manifest and its declared inventory."""
    errors: list[dict[str, str]] = []

    if not _has_text(manifest.get("adjudicator_id")):
        errors.append({"code": "missing_adjudicator_identity"})

    denominators = manifest.get("denominators")
    if not isinstance(denominators, Mapping) or not denominators or any(
        not _has_text_fields(definition, "population", "abstentions")
        for definition in denominators.values()
    ):
        errors.append({"code": "undefined_denominator"})

    starters = manifest.get("starter_case_ids")
    if not isinstance(starters, list) or not all(_has_text(case_id) for case_id in starters):
        errors.append({"code": "invalid_starter_inventory"})
        starters = []
    starter_case_ids = set(starters)

    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        errors.append({"code": "invalid_case_inventory"})
        return errors

    family_splits: dict[str, str] = {}
    source_splits: dict[str, dict[str, set[str]]] = {}
    for case in cases:
        if not isinstance(case, Mapping):
            errors.append({"code": "invalid_case_inventory"})
            continue

        provenance = case.get("provenance")
        valid_provenance = (
            isinstance(provenance, Mapping)
            and _has_text(provenance.get("source_id"))
            and _has_revision(provenance.get("revision"))
        )
        if not valid_provenance:
            errors.append({"code": "missing_provenance"})

        case_id = case.get("case_id")
        family_id = case.get("family_id")
        split = case.get("split")
        if not (_has_text(case_id) and _has_text(family_id) and _has_text(split)):
            errors.append({"code": "invalid_case_inventory"})
            continue

        if case_id in starter_case_ids:
            errors.append({"code": "starter_contamination"})
        overlapping_family = family_splits.setdefault(family_id, split) != split
        if overlapping_family:
            errors.append({"code": "overlapping_families"})
        if valid_provenance:
            source_id = provenance["source_id"]
            families_by_split = source_splits.setdefault(source_id, {})
            if any(
                other_split != split and (len(families) > 1 or family_id not in families)
                for other_split, families in families_by_split.items()
            ):
                errors.append({"code": "overlapping_sources"})
            families_by_split.setdefault(split, set()).add(family_id)

    return errors
