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


@pytest.fixture
def inventory_cli(tmp_path, monkeypatch, capsys, request):
    first, second = getattr(request, "param", ("A4", "A5"))
    plan = tmp_path / "PLAN_DETAILED.md"
    plan.write_text(
        f"|1 · **{first}** · E|—|||14||1|\n|2 · **{second}** · E|IMP-12|||14||1|\n",
        encoding="utf-8",
    )
    graph = tmp_path / "IMPROVE_PLAN.r3.md.out.md"
    graph.write_text(
        f"### IMP-12 — Test\n**R=1**\n### 7.2 Explicit predecessor graph\n| IMP-12 | {first} |\n",
        encoding="utf-8",
    )
    merges = []
    for digit, tag in enumerate((first.lower(), second.lower(), "imp12"), 1):
        sha = str(digit) * 40
        merges.append(f"{'a' * 40}\t{'b' * 40} {sha}\tMerge lane/{tag}-work\n")
        binding = f"Candidate SHA: {sha}\n"
        (tmp_path / f"rev-{tag}-work.out.md").write_text(
            binding + "VERDICT approve\nReviewer: r\nImplementer: i\nDisposition: MFX14 PASS\n",
            encoding="utf-8",
        )
        (tmp_path / f"{tag}-work.red.log").write_text(
            binding + "Red oracle: missing capture\n1 failed in 0.10s\n", encoding="utf-8",
        )
        (tmp_path / f"{tag}-work.green.log").write_text(
            binding + "1 passed in 0.10s\n", encoding="utf-8",
        )
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(
        command, 0, "".join(merges),
    ))

    def run():
        evidence_inventory.main(["--plan", str(plan), "--briefs", str(tmp_path), "--repo", str(tmp_path)])
        return json.loads(capsys.readouterr().out)

    return run


@pytest.mark.parametrize("inventory_cli", [("A4", "A5"), ("E2a", "E2a-F")], indirect=True)
def test_cli_attributes_suffixed_package_separately(inventory_cli):
    report = inventory_cli()
    expected = ("E2a", "E2a-F", "IMP-12") if "E2a" in report["packages"] else ("A4", "A5", "IMP-12")
    assert set(report["packages"]) == set(expected)
    for digit, name in enumerate(expected, 1):
        state = report["packages"][name]
        assert state["candidate_sha"] == str(digit) * 40
        assert len(state["evidence_files"]) == 3
        assert state["qualification"] == "PASS"
    assert report["findings"] == []


def test_cli_skip_blocks_qualification_and_predecessor_acceptance(tmp_path, inventory_cli):
    (tmp_path / "imp12-work.green.log").write_text(
        "Candidate SHA: 3333333\n1 passed, 1 skipped in 0.10s\n", encoding="utf-8",
    )
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert report["packages"]["A5"]["qualification"] == "FAIL"
    assert any(f["code"] == "unattributed_skip" for f in report["findings"])
    assert any(f.get("predecessor") == "IMP-12" for f in report["findings"])


@pytest.mark.parametrize("order", ["aaa", "zzz"])
@pytest.mark.parametrize("border", ["", "===="])
def test_cli_preserves_bound_green_failure_in_both_orders(tmp_path, inventory_cli, order, border):
    log = tmp_path / f"imp12-{order}.green.log"
    log.write_text(f"Candidate SHA: 3333333\n{border} 1 failed, 1 passed in 0.10s {border}\n", encoding="utf-8")
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert any(f["code"] == "failed_green_evidence" and f["file"] == log.name
               for f in report["findings"])


@pytest.mark.parametrize("heading", ["", "### Renamed graph", "### 7.2 Explicit predecessor graph OLD"])
def test_cli_requires_predecessor_graph(tmp_path, inventory_cli, capsys, heading):
    graph = tmp_path / "IMPROVE_PLAN.r3.md.out.md"
    graph.write_text(f"### IMP-12 — Test\n**R=1**\n{heading}\n| IMP-12 | A4 |\n", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        inventory_cli()
    assert error.value.code == 2
    assert "predecessor graph" in capsys.readouterr().err


@pytest.mark.parametrize("row", ["| IMP-12 | pending |", "| IMP-13 | A4 |", "| IMP-12 | A4 and pending |"])
def test_cli_rejects_unresolved_dependency_condition(tmp_path, inventory_cli, row):
    graph = tmp_path / "IMPROVE_PLAN.r3.md.out.md"
    graph.write_text(
        f"### IMP-12 — Test\n**R=1**\n### IMP-13 — Extra\n**R=1**\n"
        f"### 7.2 Explicit predecessor graph\n{row}\n", encoding="utf-8",
    )
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert any(f["package"] == "IMP-12" and f["code"] == "unresolved_dependency_condition"
               and f["classification"] == "evidence-gap"
               for f in report["findings"])


@pytest.mark.parametrize("citation", [
    "approve `abcdef0..2222222`", "approve candidate 2222222",
    "approve\nCandidate SHA: 2222222\nCandidate SHA: 3333333",
    "approve 2222222 (see 3333333:src/cognia/storage/commit.py)\nCandidate SHA: 3333333",
    "approve `3333333:src/cognia/storage/commit.py`,`2222222`\nCandidate SHA: 3333333",
    "approve 3333333:src/cognia/storage/commit.py,2222222\nCandidate SHA: 3333333",
])
def test_cli_rejects_contradictory_review_sha(tmp_path, inventory_cli, citation):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(review.read_text(encoding="utf-8").replace("approve", citation),
                      encoding="utf-8")
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["review"] == "REVIEW_PENDING"
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert any(f["code"] == "contradictory_candidate_sha" and f["file"] == review.name
               for f in report["findings"])


def test_cli_classifies_each_unmatched_file(tmp_path, inventory_cli):
    files = {"unknown.green.log", "rev-unknown.out.md"}
    for name in files:
        (tmp_path / name).write_text("", encoding="utf-8")
    report = inventory_cli()
    assert set(report["unmatched_evidence_files"]) == files
    assert {f["file"] for f in report["findings"]
            if f["code"] == "unmatched_evidence_file" and f["classification"] == "evidence-gap"} == files


@pytest.mark.parametrize("order", ["aaa", "zzz"])
@pytest.mark.parametrize(("result", "code"), [
    ("1 failed", "failed_green_evidence"),
    ("1 passed, 1 skipped", "unattributed_skip"),
    ("truncated", "unreadable_green_evidence"),
])
def test_cli_blocks_adverse_or_unreadable_rerun(tmp_path, inventory_cli, order, result, code):
    log = tmp_path / f"imp12-{order}.green.log"
    log.write_text(f"Candidate SHA: 3333333\n=== {result} in 69.69s (0:01:09) ===\n", encoding="utf-8")
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert report["packages"]["A5"]["qualification"] == "FAIL"
    assert any(f["code"] == code and f["file"] == log.name for f in report["findings"])


def test_cli_accepts_elapsed_red_and_green(tmp_path, inventory_cli):
    for stage in ("red", "green"):
        log = tmp_path / f"imp12-work.{stage}.log"
        log.write_text(log.read_text().replace("0.10s", "69.69s (0:01:09)"), encoding="utf-8")
    assert inventory_cli()["findings"] == []


@pytest.mark.parametrize("citation", [
    "3333333..HEAD", "HEAD...3333333", "3333333..dev", "abcdef0..3333333~1",
])
def test_cli_symbolic_range_cannot_bind_candidate(tmp_path, inventory_cli, citation):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(f"VERDICT approve `{citation}`\nReviewer: r\nImplementer: i\n", encoding="utf-8")
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["review"] == "REVIEW_PENDING"
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert any(f["code"] == "unbound_review_evidence" for f in report["findings"])


@pytest.mark.parametrize("suffix", ["~1", "^1"])
def test_cli_ancestry_expression_cannot_bind_candidate(tmp_path, inventory_cli, suffix):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(
        f"VERDICT approve `3333333{suffix}`\nReviewer: r\nImplementer: i\n",
        encoding="utf-8",
    )

    report = inventory_cli()

    assert report["packages"]["IMP-12"]["review"] == "REVIEW_PENDING"
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert sum(
        finding["code"] == "unbound_review_evidence"
        and finding.get("file") == review.name
        for finding in report["findings"]
    ) == 1
    assert sum(
        observation["reviewer"] == "r"
        for observation in report["packages"]["IMP-12"]["review_observations"]
    ) == 0
    assert report["packages"]["A5"]["qualification"] == "FAIL"


def test_cli_plain_abbreviated_verdict_sha_binds_candidate(tmp_path, inventory_cli):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(
        "VERDICT approve 3333333\nReviewer: r\nImplementer: i\n",
        encoding="utf-8",
    )

    report = inventory_cli()

    assert report["packages"]["IMP-12"]["review"] == "PASS"
    assert report["packages"]["IMP-12"]["qualification"] == "PASS"
    assert report["packages"]["A5"]["qualification"] == "PASS"
    assert report["packages"]["IMP-12"]["review_observations"] == [{
        "sha": "3" * 40,
        "reviewer": "r",
        "verdict": "PASS",
        "file": review.name,
    }]


def test_cli_standalone_verdict_sha_binds_candidate_alongside_file_citation(tmp_path, inventory_cli):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(
        "VERDICT approve 3333333 (see 3333333:src/cognia/storage/commit.py)\n"
        "Reviewer: r\nImplementer: i\n",
        encoding="utf-8",
    )

    report = inventory_cli()

    assert report["packages"]["IMP-12"]["review_observations"] == [{
        "sha": "3" * 40,
        "reviewer": "r",
        "verdict": "PASS",
        "file": review.name,
    }]
    assert report["packages"]["IMP-12"]["review"] == "PASS"
    assert report["packages"]["IMP-12"]["qualification"] == "PASS"
    assert report["packages"]["A5"]["qualification"] == "PASS"


def test_cli_explicit_candidate_sha_binds_review_with_only_file_citation(tmp_path, inventory_cli):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(
        "VERDICT approve 3333333:src/cognia/storage/commit.py\n"
        "Candidate SHA: 3333333\nReviewer: r\nImplementer: i\n",
        encoding="utf-8",
    )

    report = inventory_cli()

    assert report["packages"]["IMP-12"]["review"] == "PASS"
    assert report["packages"]["IMP-12"]["review_observations"] == [{
        "sha": "3" * 40,
        "reviewer": "r",
        "verdict": "PASS",
        "file": review.name,
    }]
    assert report["packages"]["IMP-12"]["qualification"] == "PASS"
    assert report["packages"]["A5"]["qualification"] == "PASS"


@pytest.mark.parametrize("citation", [
    "3333333:src/cognia/storage/commit.py",
    "`3333333:docs/Release Notes/3333333.md`",
])
def test_cli_file_citation_cannot_bind_candidate(tmp_path, inventory_cli, citation):
    review = tmp_path / "rev-imp12-work.out.md"
    review.write_text(
        f"VERDICT approve {citation}\n"
        "Reviewer: r\nImplementer: i\n",
        encoding="utf-8",
    )

    report = inventory_cli()

    assert sum(
        observation["reviewer"] == "r"
        for observation in report["packages"]["IMP-12"]["review_observations"]
    ) == 0
    assert sum(
        finding["code"] == "unbound_review_evidence"
        and finding.get("file") == review.name
        and finding["classification"] == "evidence-gap"
        for finding in report["findings"]
    ) == 1
    assert report["packages"]["IMP-12"]["review"] == "REVIEW_PENDING"
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert report["packages"]["A5"]["qualification"] == "FAIL"


def test_cli_classifies_truncated_bound_red(tmp_path, inventory_cli):
    log = tmp_path / "imp12-extra.red.log"
    log.write_text("Candidate SHA: 3333333\ninterrupted\n", encoding="utf-8")
    report = inventory_cli()
    assert report["packages"]["IMP-12"]["qualification"] == "FAIL"
    assert any(f["code"] == "unreadable_red_evidence" and f["file"] == log.name
               for f in report["findings"])


def test_cli_summary_first_counts_actual_mapping_controls_and_gaps(tmp_path, inventory_cli):
    (tmp_path / "unknown.green.log").write_text("", encoding="utf-8")
    report = inventory_cli()
    assert next(iter(report)) == "summary"
    assert report["summary"] == {
        "original_mapped": "2/72", "imp_mapped": "1/20",
        "negative_controls_rejected": "6/6", "gaps_by_class": {"evidence-gap": 1},
    }
