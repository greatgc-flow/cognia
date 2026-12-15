"""Reconcile work-package qualification evidence without changing its sources."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess


PACKAGE_ID = r"(?:IMP-\d+|[A-Z]+\d+[a-z]?)(?:-[PF])?"
SHA = r"[0-9a-f]{7,40}"
FILE_CITATION = re.compile(rf"`{SHA}:[^`]+`|\b{SHA}:[^\s`,)\]]+")
RESOLVED_RANGE = re.compile(
    rf"(?<![^\s`'\"(\[]) {SHA} \.{{2,3}} ({SHA}) (?=\.? (?:$|[\s`'\")\],:;]))", re.X
)
DEPENDENCY = rf"(?:X-[A-Z-]+|{PACKAGE_ID})"
SEPARATOR = r"(?:\s*[,/+&]\s*|\s+and\s+)"
PYTEST_DURATION = re.compile(r"\bin \d+\.\d+s(?: \(\d+:\d{2}:\d{2}\))?[ =\t]*$")
VERDICT = re.compile(
    r"^[ \t]*\**VERDICT\**[ \t]*:?[ \t]*\**[ \t]*"
    r"(approve\b|changes(?:_required)?\b|reject\b|object\b)[^\r\n]*",
    re.I | re.M,
)


def reconcile(evidence):
    """Inventory normalized plan, merge and receipt records."""
    packages = {}
    findings = list(evidence.get("findings", []))
    parser_codes = defaultdict(set)
    for finding in findings:
        parser_codes[finding["package"]].add(finding["code"])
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
        if receipt.get("green", {}).get("status") != "PASS" and "failed_green_evidence" not in parser_codes.get(name, ()):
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
        state["qualification"] = "FAIL" if name in parser_codes or len(findings) > before else "PASS"

    accepted = set(evidence.get("accepted_predecessors", [])).difference(parser_codes)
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

    heading = re.search(r"^### 7\.2 Explicit predecessor graph[ \t]*$", improvements, re.M)
    if not heading:
        raise ValueError("Missing explicit predecessor graph")
    graph = re.split(r"^#{1,3} ", improvements[heading.end():], maxsplit=1, flags=re.M)[0]
    for consumer, condition in re.findall(r"^\|[ \t]*([^|\n]+?)[ \t]*\|[ \t]*([^|\n]*?)[ \t]*\|", graph, re.M):
        package = by_name.get(consumer)
        if package is None:
            continue
        package["dependency_condition"] = condition
        expanded = re.sub(r"IMP-\d+(?:[,/]\s*\d+)+",
                          lambda match: re.sub(r"([,/])\s*", r"\1IMP-", match[0]), condition)
        dependencies = set(package["predecessors"])
        if re.fullmatch(rf"{DEPENDENCY}(?:{SEPARATOR}{DEPENDENCY})*", expanded):
            dependencies.update(re.split(SEPARATOR, expanded))
        elif condition.casefold() not in {"none", "—", "-"}:
            package["unresolved_condition"] = True
        if consumer == "E2" and "E2a-F" in dependencies:
            dependencies.discard("E2a")
        package["predecessors"] = sorted(dependencies)
    if not any("dependency_condition" in by_name[name] for name, _ in improvement_rows):
        raise ValueError("Empty explicit predecessor graph")
    for name, _ in improvement_rows:
        if "dependency_condition" not in by_name[name]:
            by_name[name]["unresolved_condition"] = True
    return packages


def package_tags(names):
    """Prefer complete registered IDs over shorter prefixes, including compact lane aliases."""
    aliases = {}
    for name in names:
        aliases[name.lower()] = name
        aliases[name.lower().replace("-", "")] = name
    tags = "|".join(re.escape(tag) for tag in sorted(aliases, key=len, reverse=True))
    return aliases, tags


def read_dev(repo, package_ids):
    result = subprocess.run(
        ["git", "-C", str(repo), "log", "--first-parent", "--merges",
         "--format=%H%x09%P%x09%s", "dev", "--"],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    lanes, tags = package_tags([*package_ids, "W1-A"])
    merges = {}
    for line in result.stdout.splitlines():
        merge_sha, parents, subject = line.split("\t", 2)
        tag = re.match(rf"merge(?::\s*|\s+lane[/ ])({tags})(?=\W|$)", subject, re.I)
        if tag:
            name = lanes.get(tag[1].lower())
            if name and name not in merges:
                merges[name] = {
                    "package": name, "sha": parents.split()[1], "merge_sha": merge_sha,
                    "provisional": True if re.search(r"\bprovisional\b", subject, re.I) else None,
                }
    return merges


def read_briefs(briefs, packages, merges):
    aliases, tags = package_tags({p["id"] for p in packages} | merges.keys())
    receipts = {}
    findings = []
    unmatched = []
    implementer_claims = defaultdict(set)
    paths = {*briefs.glob("rev-*.out.md"), *briefs.glob("*.red.log"), *briefs.glob("*.green.log")}
    if not paths:
        raise ValueError(f"No review or test evidence files in {briefs}")
    for path in sorted(paths):
        tag = re.match(rf"(?:rev-)?(?:w\d+-)?({tags})(?=[.\-])", path.name, re.I)
        name = aliases.get(tag[1].lower()) if tag else None

        def file_gap(code):
            findings.append({
                "package": name, "code": code, "classification": "evidence-gap", "file": path.name,
            })

        if name is None:
            unmatched.append(path.name)
            file_gap("unmatched_evidence_file")
            continue

        merge = merges.get(name, {})
        candidate = merge.get("sha")
        receipt = receipts.setdefault(name, {
            "package": name, "sha": candidate, "provisional": merge.get("provisional"),
            "evidence_files": [], "reviews": [],
        })
        receipt["evidence_files"].append(path.name)
        content = path.read_text(encoding="utf-8-sig", errors="replace")
        entries = re.findall(
            r"^(Candidate SHA|Reviewer|Implementer|Red oracle|Provisional|Integration):[ \t]*(\S[^\r\n]*)",
            content, re.M,
        )
        fields = dict(entries)
        prefixes = [value.strip().lower() for key, value in entries if key == "Candidate SHA"]
        if path.name.startswith("rev-"):
            verdict = VERDICT.search(content)
            if not verdict:
                file_gap("unreadable_review_verdict")
                continue
            citation, file_citations = FILE_CITATION.subn(" ", verdict[0].lower())
            # Only fully resolved ranges identify a reviewed tip.
            citation = RESOLVED_RANGE.sub(r"\1", citation)
            if ".." in citation or re.search(rf"\b{SHA}(?:[~^]\d*)+", citation):
                file_gap("unbound_review_evidence")
                continue
            prefixes.extend(re.findall(rf"\b{SHA}\b", citation))
        prefix = max(prefixes, key=len, default="")
        if any(not prefix.startswith(value) for value in prefixes):
            file_gap("contradictory_candidate_sha")
            continue
        bound = bool(candidate and re.fullmatch(SHA, prefix, re.I) and candidate.startswith(prefix.lower()))
        if bound:
            if fields.get("Implementer"):
                implementer_claims[name].add(fields["Implementer"].strip().casefold())
            apply_bound_dispositions(receipt, fields, content)
        if path.name.startswith("rev-"):
            if file_citations and not prefix:
                file_gap("unbound_review_evidence")
            else:
                receipt["reviews"].append({
                    "sha": candidate if bound else prefix or None,
                    "reviewer": fields.get("Reviewer", "").strip().casefold(),
                    "verdict": "PASS" if verdict[1].lower() == "approve" else "FAIL",
                    "file": path.name,
                })
            continue

        stage = "red" if path.name.endswith(".red.log") else "green"
        summary = next((line for line in reversed(content.splitlines())
                        if PYTEST_DURATION.search(line)), "")
        if not bound:
            code = f"unbound_{stage}_evidence" if not prefix else "stale_sha"
            file_gap(code)
        elif not re.search(r"\b\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b", summary):
            file_gap(f"unreadable_{stage}_evidence")
        elif stage == "red" and re.search(r"\b[1-9]\d* failed\b", summary) and fields.get("Red oracle"):
            receipt["red"] = {"status": "FAIL", "expected_failure": fields["Red oracle"]}
        elif stage == "green":
            if re.search(r"\b[1-9]\d* (?:failed|errors?)\b", summary):
                receipt["green"] = {"status": "FAIL"}
                file_gap("failed_green_evidence")
            elif re.search(r"\b[1-9]\d* passed\b", summary):
                receipt.setdefault("green", {"status": "PASS"})
        if re.search(r"\b[1-9]\d* skipped\b", summary):
            file_gap("unattributed_skip")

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


def negative_controls_rejected():
    """Exercise the six historical receipt defects against a clean synthetic baseline."""
    fixture = Path(__file__).parent / "fixtures" / "evidence_inventory.json"
    baseline = json.loads(fixture.read_text(encoding="utf-8"))
    if reconcile(baseline)["findings"]:
        raise ValueError("Negative control baseline has findings")
    rejected = 0
    for code in ("missing_red_evidence", "duplicate_mfx_id", "unjustified_skip",
                 "stale_sha", "missing_independent_verdict", "unmet_predecessor"):
        sample = deepcopy(baseline)
        receipt = sample["receipts"][0]
        review = receipt["reviews"][0]
        dispositions = receipt["dispositions"]
        if code == "missing_red_evidence":
            del receipt["red"]
        elif code == "duplicate_mfx_id":
            dispositions.append(dispositions[0].copy())
        elif code == "unjustified_skip":
            del dispositions[1]["reason"]
        elif code == "stale_sha":
            review["sha"] = "2" * 40
        elif code == "missing_independent_verdict":
            review["reviewer"] = receipt["implementer"]
        else:
            sample["packages"][0]["predecessors"] = ["IMP-12"]
        result = reconcile(sample)
        if result["packages"]["A4"]["qualification"] == "FAIL" and any(
            f["package"] == "A4" and f["code"] == code for f in result["findings"]
        ):
            rejected += 1
    return rejected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--briefs", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args(argv)

    improvement_path = args.plan.with_name("IMPROVE_PLAN.r3.md.out.md")
    try:
        rejected = negative_controls_rejected()
        plan = args.plan.read_text(encoding="utf-8-sig")
        improvements = improvement_path.read_text(encoding="utf-8-sig")
        packages = read_plan(plan, improvements)
        merges = read_dev(args.repo, [package["id"] for package in packages])
        receipts, findings, unmatched = read_briefs(args.briefs, packages, merges)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Evidence inventory input error: {error}\n")
    for package in packages:
        if package.get("unresolved_condition"):
            findings.append({"package": package["id"], "code": "unresolved_dependency_condition",
                             "classification": "evidence-gap", "file": improvement_path.name})
    report = reconcile({"packages": packages, "dev_merges": merges.values(),
                        "receipts": receipts.values(), "findings": findings})
    report["counts"] = dict(Counter(package["source"] for package in packages))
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
    summary = {
        "original_mapped": f"{report['counts']['original']}/72",
        "imp_mapped": f"{report['counts']['improvement']}/20",
        "negative_controls_rejected": f"{rejected}/6",
        "gaps_by_class": dict(Counter(f["classification"] for f in report["findings"])),
    }
    print(json.dumps({"summary": summary, **report}, indent=2))


if __name__ == "__main__":
    main()
