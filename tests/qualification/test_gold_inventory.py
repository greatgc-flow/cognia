import pytest

from cognia.application import gold_inventory


@pytest.fixture
def complete_manifest():
    return {
        "adjudicator_id": "synthetic-adjudicator",
        "starter_case_ids": ["synthetic-starter"],
        "denominators": {
            "recall_at_20": {
                "population": "all held-out queries with relevant items",
                "abstentions": "include in denominator",
            },
        },
        "cases": [
            {
                "case_id": f"synthetic-{split}-case",
                "family_id": f"synthetic-{split}-family",
                "split": split,
                "provenance": {
                    "source_id": f"synthetic-{split}-source",
                    "revision": "synthetic-v1",
                },
                "adjudication_status": "resolved",
            }
            for split in ("development", "validation", "holdout")
        ],
    }


def test_imp2_accepts_complete_synthetic_manifest(complete_manifest):
    assert gold_inventory.validate_gold_manifest(complete_manifest) == []


def test_imp2_accepts_integer_revision(complete_manifest):
    complete_manifest["cases"][0]["provenance"]["revision"] = 1
    complete_manifest["cases"][1]["provenance"]["revision"] = 0

    assert gold_inventory.validate_gold_manifest(complete_manifest) == []


@pytest.mark.parametrize("revision", [True, -1, "", None])
def test_imp2_rejects_bad_revision_types(complete_manifest, revision):
    complete_manifest["cases"][0]["provenance"]["revision"] = revision

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["missing_provenance"]


def test_imp2_rejects_missing_case_provenance(complete_manifest):
    del complete_manifest["cases"][2]["provenance"]

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["missing_provenance"]


def test_imp2_rejects_family_shared_across_splits(complete_manifest):
    development_case, _, holdout_case = complete_manifest["cases"]
    holdout_case["family_id"] = development_case["family_id"]

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["overlapping_families"]


def test_imp2_rejects_starter_case_in_gold(complete_manifest):
    complete_manifest["cases"][2]["case_id"] = complete_manifest["starter_case_ids"][0]

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["starter_contamination"]


def test_imp2_rejects_undefined_metric_denominator(complete_manifest):
    del complete_manifest["denominators"]["recall_at_20"]["population"]

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["undefined_denominator"]


def test_imp2_rejects_missing_adjudicator_identity(complete_manifest):
    del complete_manifest["adjudicator_id"]

    errors = gold_inventory.validate_gold_manifest(complete_manifest)

    assert [error["code"] for error in errors] == ["missing_adjudicator_identity"]
