"""Reconcile work-package qualification evidence without changing its sources."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess


PACKAGE_ID = r"(?:IMP-\d+|[A-Z]+\d+[a-z]?)(?:-[PF])?"
SHA = r"[0-9a-f]{7,40}"
VERDICT = re.compile(
    r"^[ \t]*\**VERDICT\**[ \t]*:?[ \t]*\**[ \t]*"
    r"(approve\b|changes(?:_required)?\b|reject\b|object\b)[^\r\n]*",
    re.I | re.M,
)


def reconcile(evidence):
    """Inventory normalized plan, merge and receipt records."""
    packages = {}
    findings = []
    predecessors = {}
    merges = {record["package"]: record for record in evidence["dev_merges"]}
    receipts = {record["package"]: record for record in evidence["receipts"]}

    def add_finding(package, code, classification="evidence-gap", **details):
        findings.append({"package": package, "code": code, "classification": classification, **details})

    for package in evidence["packages"]:
        name = package["id"]
        merge = merges.get(name)
        receipt = receipts.get(name)
        state = packages[name] = {
            "source": package["source"],
            "merge": "MERGED" if merge else "UNMERGED",
            "review": "REVIEW_PENDING",
            "provisional": receipt.get("provisional") if receipt else None,
            "integration": (receipt or {}).get("integration", "NOT_RUN"),
            "qualification": "NOT_RUN",
        }
        if receipt is None and merge is None:
            continue
        predecessors[name] = package["predecessors"]
        before = len(findings)
        receipt = receipt or {}
        sha = receipt.get("sha")
        if not sha and not merge:
            add_finding(name, "missing_candidate_sha")
        elif sha and merge and sha != merge["sha"]:
            add_finding(name, "stale_sha", evidence="receipt")

        red = receipt.get("red", {})
        if red.get("status") != "FAIL" or not red.get("expected_failure", "").strip():
            add_finding(name, "missing_red_evidence")
        if receipt.get("green", {}).get("status") != "PASS":
            add_finding(name, "missing_green_evidence")

        reviews = {}
        for review in receipt.get("reviews", []):
            reviewer = review.get("reviewer")
            provenance = {"reviewer": reviewer, "file": review.get("file")}
            if not review.get("sha"):
                add_finding(name, "unbound_review_evidence", **provenance)
            elif not sha or review["sha"] != sha:
                add_finding(name, "stale_sha", evidence="review", sha=review["sha"], **provenance)
            elif reviewer and receipt.get("implementer") and reviewer != receipt["implementer"]:
                if review.get("verdict") in {"PASS", "FAIL"} and reviews.get(reviewer) != "FAIL":
                    reviews[reviewer] = review["verdict"]
        if "FAIL" in reviews.values():
            state["review"] = "FAIL"
            add_finding(name, "independent_review_failed")
        if len(reviews) < package["reviews_required"]:
            add_finding(name, "missing_independent_verdict")
        elif state["review"] != "FAIL":
            state["review"] = "PASS"

        dispositions = receipt.get("dispositions", [])
        counts = Counter(disposition["id"] for disposition in dispositions)
        for test_id, count in sorted(counts.items()):
            if test_id.startswith("MFX") and count > 1:
                add_finding(name, "duplicate_mfx_id", "duplicate", id=test_id)
        for disposition in dispositions:
            test_id = disposition["id"]
            status = disposition.get("status")
            if status in {"SKIP", "SKIPPED", "NOT_APPLICABLE"}:
                if not disposition.get("reason", "").strip():
                    add_finding(name, "unjustified_skip", id=test_id)
            elif status != "PASS":
                add_finding(name, "unqualified_disposition", id=test_id, status=status)
        for test_id in sorted(set(package["required_test_ids"]) - counts.keys()):
            add_finding(name, "missing_disposition", id=test_id)
        state["qualification"] = "FAIL" if len(findings) > before else "PASS"

    accepted = set(evidence.get("accepted_predecessors", []))
    remaining = set(predecessors)
    while True:
        ready = {
            name for name in remaining
            if packages[name]["merge"] == "MERGED"
            and packages[name]["qualification"] == "PASS"
            and packages[name]["provisional"] is not True
            and set(predecessors[name]) <= accepted
        }
        if not ready:
            break
        accepted.update(ready)
        remaining.difference_update(ready)
    for name in predecessors:
        for dependency in sorted(set(predecessors[name]) - accepted):
            add_finding(name, "unmet_predecessor", "integration-pending", predecessor=dependency)
            packages[name]["qualification"] = "FAIL"

    return {"packages": packages, "findings": findings}


def read_plan(original, improvements):
    packages = []
    for line in original.splitlines():
        match = re.match(r"\|\d+ · \*\*([^*]+)\*\* · ", line)
        if match:
            _, _, dependencies, _, _, mfx, tests, reviews, *_ = line.split("|")
            test_ids = {f"MFX{number}" for number in re.findall(r"\b\d{2}\b", mfx)}
            test_ids.update(test.upper() for test in re.findall(r"\btest_((?:at|x)\d{2})_", tests))
            packages.append({
                "id": match[1], "source": "original", "reviews_required": int(reviews),
                "predecessors": re.findall(r"[A-Za-z0-9-]+", dependencies),
                "required_test_ids": sorted(test_ids),
            })

    improvement_rows = re.findall(
        r"^### (IMP-\d+) — [^\n]+\n\s*\*\*[^\n]*?\bR=(\d+)", improvements, re.M
    )
    for name, reviews in improvement_rows:
        packages.append({
            "id": name, "source": "improvement", "reviews_required": int(reviews),
            "predecessors": [], "required_test_ids": [],
        })

    by_name = {package["id"]: package for package in packages}
    if len(by_name) != len(packages) or not improvement_rows or len(packages) == len(improvement_rows):
        raise ValueError("Missing or duplicate package rows in the plan inputs")

    graph = improvements.partition("### 7.2 Explicit predecessor graph")[2].partition("### ")[0]
    for consumer, condition in re.findall(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", graph, re.M):
        package = by_name.get(consumer)
        if package is None:
            continue
        package["dependency_condition"] = condition
        expanded = re.sub(r"IMP-\d+(?:[,/]\d+)+", lambda match: re.sub(r"[,/]", " IMP-", match[0]), condition)
        references = re.findall(rf"\b(?:X-[A-Z-]+|{PACKAGE_ID})\b", expanded)
        dependencies = set(references)
        dependencies.update(package["predecessors"])
        if consumer == "E2" and "E2a-F" in dependencies:
            dependencies.discard("E2a")
        package["predecessors"] = sorted(dependencies)
    return packages


def read_dev(repo, package_ids):
    result = subprocess.run(
        ["git", "-C", str(repo), "log", "--first-parent", "--merges",
         "--format=%H%x09%P%x09%s", "dev", "--"],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    lanes = {name.lower().replace("-", ""): name for name in package_ids}
    lanes["w1a"] = "W1-A"
    merges = {}
    for line in result.stdout.splitlines():
        merge_sha, parents, subject = line.split("\t", 2)
        tag = re.match(r"merge(?::\s*|\s+lane[/ ])(imp-?\d+|[a-z]+\d+[a-z]?)(?=\W|$)", subject, re.I)
        if tag:
            name = lanes.get(tag[1].lower().replace("-", ""))
            if name and name not in merges:
                merges[name] = {
                    "package": name, "sha": parents.split()[1], "merge_sha": merge_sha,
                    "provisional": True if re.search(r"\bprovisional\b", subject, re.I) else None,
                }
    return merges


def read_briefs(briefs, packages, merges):
    aliases = {name.replace("-", "").lower(): name for name in {p["id"] for p in packages} | merges.keys()}
    receipts = {}
    findings = []
    unmatched = []
    implementer_claims = defaultdict(set)
    paths = {*briefs.glob("rev-*.out.md"), *briefs.glob("*.red.log"), *briefs.glob("*.green.log")}
    if not paths:
        raise ValueError(f"No review or test evidence files in {briefs}")
    for path in sorted(paths):
        tag = re.match(r"(?:rev-)?(?:w\d+-)?(imp-?\d+|[a-z]+\d+[a-z]?)(?=[.\-])", path.name, re.I)
        name = aliases.get(tag[1].replace("-", "").lower()) if tag else None
        if name is None:
            unmatched.append(path.name)
            continue

        merge = merges.get(name, {})
        candidate = merge.get("sha")
        receipt = receipts.setdefault(name, {
            "package": name, "sha": candidate, "provisional": merge.get("provisional"),
            "evidence_files": [], "reviews": [],
        })
        receipt["evidence_files"].append(path.name)
        content = path.read_text(encoding="utf-8-sig", errors="replace")
        fields = dict(re.findall(
            r"^(Candidate SHA|Reviewer|Implementer|Red oracle|Provisional|Integration):[ \t]*(\S[^\r\n]*)",
            content, re.M,
        ))
        prefix = fields.get("Candidate SHA", "").strip()
        if path.name.startswith("rev-"):
            verdict = VERDICT.search(content)
            if not verdict:
                findings.append({"package": name, "code": "unreadable_review_verdict", "classification": "evidence-gap", "file": path.name})
                continue
            cited_sha = re.search(rf"`(?:{SHA}\.{{2,3}})?({SHA})`", verdict[0], re.I)
            prefix = prefix or (cited_sha[1] if cited_sha else "")
        bound = bool(candidate and re.fullmatch(SHA, prefix, re.I) and candidate.startswith(prefix.lower()))
        if bound:
            if fields.get("Implementer"):
                implementer_claims[name].add(fields["Implementer"].strip().casefold())
            apply_bound_dispositions(receipt, fields, content)
        if path.name.startswith("rev-"):
            receipt["reviews"].append({
                "sha": candidate if bound else prefix or None,
                "reviewer": fields.get("Reviewer", "").strip().casefold(),
                "verdict": "PASS" if verdict[1].lower() == "approve" else "FAIL",
                "file": path.name,
            })
            continue

        stage = "red" if path.name.endswith(".red.log") else "green"
        summary = next((line for line in reversed(content.splitlines())
                        if re.search(r"\bin \d+\.\d+s\s*$", line)), "")
        if not bound:
            code = f"unbound_{stage}_evidence" if not prefix else "stale_sha"
            findings.append({"package": name, "code": code, "classification": "evidence-gap", "file": path.name})
        elif stage == "red" and re.search(r"\b[1-9]\d* failed\b", summary) and fields.get("Red oracle"):
            receipt["red"] = {"status": "FAIL", "expected_failure": fields["Red oracle"]}
        elif stage == "green" and re.search(r"\b[1-9]\d* passed\b", summary) and not re.search(r"\b[1-9]\d* (?:failed|errors?)\b", summary):
            receipt["green"] = {"status": "PASS"}
        if re.search(r"\b[1-9]\d* skipped\b", summary):
            findings.append({"package": name, "code": "unattributed_skip", "classification": "evidence-gap", "file": path.name})

    for name, implementers in implementer_claims.items():
        if len(implementers) == 1:
            receipts[name]["implementer"] = next(iter(implementers))
    return receipts, findings, unmatched


def apply_bound_dispositions(receipt, fields, content):
    provisional = fields.get("Provisional", "").strip().casefold()
    if provisional in {"true", "false"} and receipt.get("provisional") is not True:
        receipt["provisional"] = provisional == "true"
    integration = fields.get("Integration", "").strip()
    if integration == "FAIL" or integration == "PASS" and receipt.get("integration") != "FAIL":
        receipt["integration"] = integration
    dispositions = re.findall(
        r"^Disposition:[ \t]+(\S+)[ \t]+(\S+)(?:[ \t]+([^\r\n]+))?$", content, re.M,
    )
    receipt.setdefault("dispositions", []).extend(
        {"id": test_id, "status": status, "reason": reason}
        for test_id, status, reason in dispositions
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--briefs", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args(argv)

    improvement_path = args.plan.with_name("IMPROVE_PLAN.r3.md.out.md")
    try:
        plan = args.plan.read_text(encoding="utf-8-sig")
        improvements = improvement_path.read_text(encoding="utf-8-sig")
        packages = read_plan(plan, improvements)
        merges = read_dev(args.repo, [package["id"] for package in packages])
        receipts, findings, unmatched = read_briefs(args.briefs, packages, merges)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Evidence inventory input error: {error}\n")
    report = reconcile({"packages": packages, "dev_merges": merges.values(), "receipts": receipts.values()})
    report["counts"] = dict(Counter(package["source"] for package in packages))
    report["findings"].extend(findings)
    report["unmatched_evidence_files"] = unmatched
    for package in packages:
        name = package["id"]
        state = report["packages"][name]
        state["predecessors"] = package["predecessors"]
        state["reviews_required"] = package["reviews_required"]
        state["required_test_ids"] = package["required_test_ids"]
        if "dependency_condition" in package:
            state["dependency_condition"] = package["dependency_condition"]
        state["candidate_sha"] = merges.get(name, {}).get("sha")
        state["merge_sha"] = merges.get(name, {}).get("merge_sha")
        receipt = receipts.get(name, {})
        state["evidence_files"] = receipt.get("evidence_files", [])
        state["review_observations"] = receipt.get("reviews", [])
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
