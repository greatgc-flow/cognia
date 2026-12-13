"""Phase 1 oracles for reconciliation of synthetic package evidence."""

import json
from pathlib import Path
import subprocess

import pytest

from . import evidence_inventory


@pytest.fixture
def evidence():
    fixture = Path(__file__).parent / "fixtures" / "evidence_inventory.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def assert_rejected(evidence, package_id, code, classification="evidence-gap"):
    report = evidence_inventory.reconcile(evidence)

    assert report["packages"][package_id]["qualification"] == "FAIL"
    assert (package_id, code, classification) in {
        (finding["package"], finding["code"], finding["classification"])
        for finding in report["findings"]
    }


def test_maps_both_plan_sources_and_keeps_five_states_separate(evidence):
    report = evidence_inventory.reconcile(evidence)

    assert report["findings"] == []
    assert set(report["packages"]) == {"A4", "IMP-12"}
    original_states = {
        "source": "original",
        "merge": "MERGED",
        "review": "PASS",
        "provisional": True,
        "integration": "NOT_RUN",
        "qualification": "PASS",
    }
    improvement_states = {
        "source": "improvement",
        "merge": "UNMERGED",
        "review": "REVIEW_PENDING",
        "provisional": None,
        "integration": "NOT_RUN",
        "qualification": "NOT_RUN",
    }
    assert {key: report["packages"]["A4"][key] for key in original_states} == original_states
    assert {
        key: report["packages"]["IMP-12"][key] for key in improvement_states
    } == improvement_states


def test_rejects_missing_red_evidence(evidence):
    del evidence["receipts"][0]["red"]

    assert_rejected(evidence, "A4", "missing_red_evidence")


def test_rejects_duplicated_mfx14_disposition(evidence):
    dispositions = evidence["receipts"][0]["dispositions"]
    dispositions.append(dispositions[0].copy())

    assert_rejected(evidence, "A4", "duplicate_mfx_id", "duplicate")


def test_rejects_unjustified_at01_skip(evidence):
    del evidence["receipts"][0]["dispositions"][1]["reason"]

    assert_rejected(evidence, "A4", "unjustified_skip")


def test_rejects_review_of_a_stale_sha(evidence):
    evidence["receipts"][0]["reviews"][0]["sha"] = "2222222222222222222222222222222222222222"

    assert_rejected(evidence, "A4", "stale_sha")


def test_rejects_missing_independent_verdict(evidence):
    receipt = evidence["receipts"][0]
    receipt["reviews"][0]["reviewer"] = receipt["implementer"]

    assert_rejected(evidence, "A4", "missing_independent_verdict")


def test_rejects_unmet_predecessor(evidence):
    original, improvement = evidence["packages"]
    evidence["packages"] = [improvement, original]
    receipt = evidence["receipts"][0]
    receipt["package"] = improvement["id"]
    receipt["dispositions"] = []
    receipt["reviews"].append({**receipt["reviews"][0], "reviewer": "second-synthetic-reviewer"})
    evidence["dev_merges"][0]["package"] = improvement["id"]

    assert_rejected(evidence, "IMP-12", "unmet_predecessor", "integration-pending")


def test_cli_maps_plan_rows_and_keeps_unbound_evidence_unqualified(monkeypatch, capsys):
    fixture = Path(__file__).parent / "fixtures" / "evidence_sources"
    merge = "1" * 40
    candidate = "2" * 40

    def git_log(command, **options):
        assert command == [
            "git", "-C", str(fixture), "log", "--first-parent", "--merges",
            "--format=%H%x09%P%x09%s", "dev", "--",
        ]
        return subprocess.CompletedProcess(command, 0, (
            f"{merge}\t{'3' * 40} {candidate}\tMerge lane/a4-commit (fixture)\n"
        ))

    monkeypatch.setattr(subprocess, "run", git_log)
    evidence_inventory.main([
        "--plan", str(fixture / "PLAN_DETAILED.md"),
        "--briefs", str(fixture / "briefs"), "--repo", str(fixture),
    ])
    report = json.loads(capsys.readouterr().out)

    assert report["counts"] == {"original": 1, "improvement": 1}
    assert report["packages"]["IMP-12"]["predecessors"] == ["A4"]
    state = report["packages"]["A4"]
    assert state["candidate_sha"] == candidate
    assert state["merge_sha"] == merge
    assert state["review"] == "PASS"
    assert state["provisional"] is True
    assert state["integration"] == "PASS"
    assert state["qualification"] == "FAIL"
    findings = {
        (item["code"], item["classification"])
        for item in report["findings"] if item["package"] == "A4"
    }
    assert ("unbound_green_evidence", "evidence-gap") in findings
    assert ("missing_red_evidence", "evidence-gap") not in findings
    assert ("missing_disposition", "evidence-gap") not in findings
