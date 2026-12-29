"""Preview workspace retention from env_checks.toml. Use --apply to execute it."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import tomllib
from zipfile import BadZipFile

sys.dont_write_bytecode = True
from archive_plan import archive_month, digest


ROOT = Path(__file__).resolve().parent.parent
DAY_NS = 86_400 * 10**9
REPORT_DIR = "tmp/env-check"
PROTECTED = ("plan", "archive", "briefs/archive", "tmp/mergeq",
             REPORT_DIR, "*.lock", "briefs/resume.txt",
             "briefs/queue.txt", "briefs/*.block.txt", "briefs/*.gate.sh")
AGE_PROTECTED = (*PROTECTED, "tmp/rev", "tmp/user-path*", "tmp/lane-scratch")
PRIVATE_NAMES = {"private", "keys", ".git", ".agents", ".aws", ".codex"}
AGE_KEYS = {"id", "policy", "path", "mode", "action", "max_age_days", "match", "keep",
            "directory_match", "archive_target", "max_mb", "max_files"}
MERGED_KEYS = {"id", "policy", "action", "max_age_days", "archive_target", "source", "artifacts"}
LANE = re.compile(r"[a-z0-9][a-z0-9_-]*")



def matches(value, patterns):
    return any(fnmatchcase(value.casefold(), p.casefold()) for p in patterns)


def blocked(path, root, patterns):
    """True if a pattern names the path or a folder on the way to it, below root."""
    rel = path.relative_to(root)
    # The last parent is "." (no parts): root itself, not an entry that a pattern can name.
    return any(matches(p.as_posix(), patterns) for p in (rel, *rel.parents) if p.parts)


def safe_path(root, name):
    """Validate lexically before touching the filesystem, then refuse redirected paths."""
    rel = Path(name)
    if rel.anchor or ".." in rel.parts or any(
        p.casefold().rstrip(" .") in PRIVATE_NAMES or p.endswith((" ", ".")) or ":" in p
        for p in rel.parts
    ):
        raise ValueError(f"unsafe workspace path: {name}")
    path = root
    for part in rel.parts:
        path /= part
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"redirected workspace path: {path}")
    return path


def validate_keys(row, allowed):
    unknown = set(row) - allowed
    if unknown:
        raise ValueError(f"unknown retention fields: {', '.join(sorted(unknown))}")


def lane_regex(pattern):
    compiled = re.compile(pattern)
    if set(compiled.groupindex) != {"lane"}:
        raise ValueError("lane pattern requires one named 'lane' group")
    return compiled


def merged_config(root, rule):
    validate_keys(rule, MERGED_KEYS)
    if (rule["action"] != "archive" or type(rule["max_age_days"]) is not int
            or rule["max_age_days"] < 0):
        raise ValueError("invalid merged-lane retention threshold or action")
    target = safe_path(root, rule["archive_target"])
    if not target.is_relative_to(safe_path(root, "briefs/archive")):
        raise ValueError("merged archives must be under the protected briefs/archive folder")
    source = rule["source"]
    validate_keys(source, {"kind", "repo", "base", "ref_prefix", "merge_subject"})
    if (source["kind"] != "git" or not source["base"].startswith("refs/heads/")
            or not source["ref_prefix"].startswith("refs/heads/")
            or not source["ref_prefix"].endswith("/")):
        raise ValueError("merged-lane state requires a local Git branch and lane ref prefix")
    repo = Path(source["repo"])
    if not repo.is_absolute() or any(part.casefold() in PRIVATE_NAMES for part in repo.parts):
        raise ValueError("unsafe lane-state repository")
    merge_subject = lane_regex(source["merge_subject"]) if "merge_subject" in source else None
    artifacts = []
    if not isinstance(rule["artifacts"], list) or not rule["artifacts"]:
        raise ValueError("merged retention needs artifact rules")
    briefs = safe_path(root, "briefs")
    scratch = safe_path(root, "tmp")
    for item in rule["artifacts"]:
        validate_keys(item, {"path", "action", "pattern"})
        folder = safe_path(root, item["path"])
        if ((item["action"] == "archive" and folder == briefs)
                or (item["action"] == "delete" and folder != scratch
                    and folder.is_relative_to(scratch) and not blocked(folder, root, PROTECTED))):
            artifacts.append((folder, item["action"], lane_regex(item["pattern"])))
        else:
            raise ValueError(f"unsafe merged-lane artifact rule: {item['path']}")
    return target, source, repo, merge_subject, artifacts


def git_lines(repo, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15,
    )
    if result.returncode:
        raise ValueError(f"lane-state git {args[0]} failed (exit {result.returncode}): {result.stderr.strip()}")
    return result.stdout.splitlines()


def merged_lanes(source, repo, merge_subject):
    base = git_lines(repo, "rev-parse", "--verify", "--end-of-options", source["base"] + "^{commit}")[0]
    prefix = source["ref_prefix"]
    fmt = "--format=%(refname)"
    refs = {line.removeprefix(prefix) for line in git_lines(repo, "for-each-ref", fmt, prefix)}
    merged_refs = {line.removeprefix(prefix) for line in git_lines(
        repo, "for-each-ref", f"--merged={base}", fmt, prefix)}
    merged = set(merged_refs)
    if merge_subject:
        for subject in git_lines(repo, "log", "--first-parent", "--merges", "--format=%s", base, "--"):
            match = merge_subject.fullmatch(subject)
            if match:
                merged.add(match["lane"])
    active = refs - merged_refs
    active.update(line.removeprefix("branch " + prefix)
                  for line in git_lines(repo, "worktree", "list", "--porcelain")
                  if line.startswith("branch " + prefix))
    return {lane for lane in merged - active if LANE.fullmatch(lane)}


def lane_busy(root, lane):
    return any((root / rel).exists() for rel in (
        f"briefs/.lane-{lane}.lock", f"tmp/mergeq/{lane}.req", f"tmp/mergeq/{lane}.deps",
    ))


def scan_merged(root, rule, now_ns):
    _, source, repo, merge_subject, artifacts = merged_config(root, rule)
    lanes = {lane for lane in merged_lanes(source, repo, merge_subject) if not lane_busy(root, lane)}
    groups = defaultdict(list)
    skip_lanes = set()
    errors = []
    seen = {}
    cutoff = now_ns - rule["max_age_days"] * DAY_NS

    def protected(path):
        return blocked(path, root, PROTECTED)

    for folder, action, pattern in artifacts:
        if not folder.exists():
            continue
        for path, info in children(folder, errors):
            match = pattern.fullmatch(path.name)
            if not match or match["lane"] not in lanes or protected(path):
                continue
            lane = match["lane"]
            if (info is None or (action == "archive" and not stat.S_ISREG(info.st_mode))):
                skip_lanes.add(lane)
                errors.append(f"unsafe lane artifact: {path}")
                continue
            if path in seen:
                if seen[path] != (lane, action):
                    skip_lanes.update((lane, seen[path][0]))
                    errors.append(f"ambiguous lane artifact: {path}")
                continue
            seen[path] = (lane, action)
            nodes = snapshot(path, info, errors, protected)
            if not nodes or max(s.st_mtime_ns for s in nodes.values()) >= cutoff:
                skip_lanes.add(lane)
                continue
            groups[lane].append((action, Candidate(path, nodes)))
    # A shallow scratch root can accidentally overlap a more specific rule.
    for path, (lane, _) in seen.items():
        for parent in path.parents:
            if parent in seen:
                skip_lanes.update((lane, seen[parent][0]))
                errors.append(f"overlapping lane artifacts: {parent} and {path}")
    return {lane: items for lane, items in groups.items() if lane not in skip_lanes}, errors


def paths(root, rule):
    validate_keys(rule, AGE_KEYS)
    for key in ("match", "keep", "directory_match"):
        if key in rule and (not isinstance(rule[key], list)
                            or not all(isinstance(pattern, str) and pattern for pattern in rule[key])):
            raise ValueError(f"{key} must be a list of nonempty patterns")
    folder = safe_path(root, rule["path"])
    target = None
    if (rule["mode"] not in {"entries", "files", "tree"}
            or rule["action"] not in {"delete", "archive"}
            or type(rule["max_age_days"]) is not int
            or rule["max_age_days"] < 0
            or blocked(folder, root, AGE_PROTECTED)):
        raise ValueError(f"invalid retention rule: {rule['id']}")
    if rule["action"] == "archive":
        target = safe_path(root, rule["archive_target"])
        if not target.is_relative_to(folder) or target == folder:
            raise ValueError(f"invalid archive target: {target}")
        if rule["mode"] != "files":
            raise ValueError("archiving requires files mode")
    return folder, target


def listing(path, errors):
    try:
        return sorted(path.iterdir())
    except OSError as e:
        errors.append(str(e))
        return []


def metadata(path):
    info = path.lstat()
    # Windows junctions and other reparse points are skipped even when not symlinks.
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return info if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) else None


def children(folder, errors):
    for path in listing(folder, errors):
        if path.name.casefold() in PRIVATE_NAMES:
            yield path, None
            continue
        try:
            yield path, metadata(path)
        except OSError as e:
            errors.append(str(e))
            yield path, None


@dataclass
class Candidate:
    path: Path
    nodes: dict

    @property
    def files(self):
        return {p: s for p, s in self.nodes.items() if stat.S_ISREG(s.st_mode)}


def snapshot(path, info, errors, skip):
    """Return a complete tree or an empty mapping if any descendant is unsafe."""
    nodes = {path: info}
    if stat.S_ISDIR(info.st_mode):
        before = len(errors)
        for child, child_info in children(path, errors):
            if child_info is None or skip(child):
                return {}
            subtree = snapshot(child, child_info, errors, skip)
            if not subtree:
                return {}
            nodes.update(subtree)
        if len(errors) != before:
            return {}
    return nodes


def scan(root, rule, now_ns):
    folder, target = paths(root, rule)
    cutoff = now_ns - rule["max_age_days"] * DAY_NS
    errors = []

    def skip(path):
        return (blocked(path, root, AGE_PROTECTED)
                or blocked(path, folder, rule.get("keep", ()))
                or (target is not None and path.is_relative_to(target)))

    def walk(directory):
        for path, info in children(directory, errors):
            if info is None or skip(path):
                continue
            is_dir = stat.S_ISDIR(info.st_mode)
            eligible_type = rule["mode"] != "files" or not is_dir
            patterns = rule.get("directory_match", rule["match"]) if is_dir else rule["match"]
            if eligible_type and matches(path.name, patterns):
                if info.st_mtime_ns < cutoff:
                    nodes = snapshot(path, info, errors, skip)
                    if nodes and max(s.st_mtime_ns for s in nodes.values()) < cutoff:
                        yield Candidate(path, nodes)
                # A matching directory is always assessed as a whole.
            elif is_dir and rule["mode"] != "entries":
                yield from walk(path)

    candidates = list(walk(folder)) if folder.exists() else []
    return candidates, errors


def usage(root, rule):
    folder, target = paths(root, rule)
    errors = []

    def files(path):
        for child, info in children(path, errors):
            if info is None or child == target:
                continue
            if stat.S_ISDIR(info.st_mode):
                yield from files(child)
            else:
                yield info.st_size

    sizes = list(files(folder)) if folder.exists() else []
    return len(sizes), sum(sizes), errors


def signature(info):
    return info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def unchanged(root, path, info):
    current = metadata(safe_path(root, path.relative_to(root)))
    return current is not None and signature(current) == signature(info)


def delete_candidate(root, candidate):
    if not all(unchanged(root, p, s) for p, s in candidate.nodes.items()):
        raise ValueError(f"changed since scan: {candidate.path}")
    for path in reversed(candidate.nodes):
        safe_path(root, path.relative_to(root))
        info = candidate.nodes[path]
        if stat.S_ISDIR(info.st_mode):
            path.rmdir()
        else:
            if not unchanged(root, path, info):
                raise ValueError(f"changed since scan: {path}")
            path.unlink()
            yield path, info


def apply_archives(root, target, candidates, tz):
    months = defaultdict(list)
    for item in candidates:
        info = item.nodes[item.path]
        month = datetime.fromtimestamp(info.st_mtime, tz).strftime("%Y-%m")
        months[month].append(item)
    for month, items in sorted(months.items()):
        archive = safe_path(root, (target / f"{month}.zip").relative_to(root))
        sources = {}
        for item in items:
            if not unchanged(root, item.path, item.nodes[item.path]):
                yield "error", item.path, f"changed since scan: {item.path}"
                continue
            sources[item.path.relative_to(root).as_posix()] = item
        if not sources:
            continue
        try:
            checksums = archive_month(archive, {name: item.path for name, item in sources.items()})
        except (OSError, ValueError, RuntimeError, BadZipFile, KeyError) as e:
            yield "error", archive, str(e)
            continue
        for name, item in sources.items():
            info = item.nodes[item.path]
            try:
                if (not unchanged(root, item.path, info)
                        or digest(item.path.read_bytes()) != checksums[name]
                        or not unchanged(root, item.path, info)):
                    raise ValueError(f"changed while archiving: {item.path}")
                item.path.unlink()
                yield "archived", item.path, {"bytes": info.st_size, "zip": str(archive)}
            except (OSError, ValueError) as e:
                yield "error", item.path, str(e)


def apply_merged(root, rule, groups):
    target, source, repo, merge_subject, _ = merged_config(root, rule)
    confirmed = merged_lanes(source, repo, merge_subject)
    for lane, items in sorted(groups.items()):
        archive = safe_path(root, (target / f"{lane}.zip").relative_to(root))
        sources = {item.path.relative_to(root).as_posix(): item
                   for action, item in items if action == "archive"}
        try:
            if lane not in confirmed or lane_busy(root, lane):
                raise ValueError(f"lane state changed since preview: {lane}")
            if not all(unchanged(root, item.path, item.nodes[item.path]) for item in sources.values()):
                raise ValueError(f"brief changed since scan: {lane}")
            checksums = archive_month(archive, {name: item.path for name, item in sources.items()})
            for name, item in sources.items():
                info = item.nodes[item.path]
                if (not unchanged(root, item.path, info)
                        or digest(item.path.read_bytes()) != checksums[name]
                        or not unchanged(root, item.path, info)):
                    raise ValueError(f"brief changed while archiving: {item.path}")
            if lane not in merged_lanes(source, repo, merge_subject) or lane_busy(root, lane):
                raise ValueError(f"lane state changed while archiving: {lane}")
        except (OSError, ValueError, RuntimeError, BadZipFile, KeyError) as error:
            yield "error", archive, str(error)
            continue
        for action, item in items:
            try:
                for path, info in delete_candidate(root, item):
                    detail = {"bytes": info.st_size}
                    if action == "archive":
                        detail["zip"] = str(archive)
                    yield ("archived" if action == "archive" else "deleted"), path, detail
            except (OSError, ValueError) as error:
                yield "error", item.path, str(error)


def describe(root, candidate):
    return {
        "files": len(candidate.files),
        "bytes": sum(s.st_size for s in candidate.files.values()),
        "newest": datetime.fromtimestamp(
            max(s.st_mtime for s in candidate.nodes.values()), timezone.utc
        ).isoformat(),
        "members": [p.relative_to(root).as_posix() for p in candidate.nodes],
    }


def run(root, data, apply=False, now_ns=None, report_override=None):
    now_ns = time.time_ns() if now_ns is None else now_ns
    rule_list = data["retention"]
    ids = [rule["id"] for rule in rule_list]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("retention requires nonempty, unique rule IDs")
    for rule in rule_list:
        policy = rule.get("policy", "age")
        if policy == "age":
            paths(root, rule)
        elif policy == "merged_lane":
            merged_config(root, rule)
        else:
            raise ValueError(f"unknown retention policy: {policy}")
    if report_override is not None:
        if apply:
            raise ValueError("--report is for dry runs")
        report = report_override.absolute()
        if report.exists():
            raise ValueError("--report must be a new file")
        return execute(root, rule_list, False, now_ns,
                       timezone(timedelta(hours=data.get("utc_offset_hours", 9))), report, create=True)
    tz = timezone(timedelta(hours=data.get("utc_offset_hours", 9)))
    mode = "apply" if apply else "dry-run"
    report = safe_path(root, f"{REPORT_DIR}/retention-{mode}.jsonl")
    lock = safe_path(root, f"{REPORT_DIR}/retention.lock")
    report.parent.mkdir(parents=True, exist_ok=True)
    lock.touch(exist_ok=False)
    try:
        return execute(root, rule_list, apply, now_ns, tz, report)
    finally:
        lock.unlink()


def execute(root, rule_list, apply, now_ns, tz, report, create=False):
    lines = []
    total_errors = 0
    with report.open("x" if create else "w", encoding="utf-8") as log:
        for rule in rule_list:
            def record(event, path, detail):
                log.write(json.dumps({"rule": rule["id"], "event": event,
                                      "path": str(path), "detail": detail}) + "\n")

            merged = rule.get("policy") == "merged_lane"
            groups = {}
            if merged:
                groups, scan_errors = scan_merged(root, rule, now_ns)
                candidates = [item for items in groups.values() for _, item in items]
            else:
                candidates, scan_errors = scan(root, rule, now_ns)
            for error in scan_errors:
                record("error", rule.get("path", rule["id"]), error)
            for item in candidates:
                record("matched", item.path, describe(root, item))
            log.flush()
            count = sum(len(item.files) for item in candidates)
            size = sum(s.st_size for item in candidates for s in item.files.values())
            errors = len(scan_errors)
            affected = 0
            if apply and merged:
                if not scan_errors:
                    for event, path, detail in apply_merged(root, rule, groups):
                        record(event, path, detail)
                        affected += event != "error"
                        errors += event == "error"
            elif apply and rule["action"] == "archive":
                _, target = paths(root, rule)
                for event, path, detail in apply_archives(root, target, candidates, tz):
                    record(event, path, detail)
                    affected += event == "archived"
                    errors += event == "error"
            elif apply:
                for item in candidates:
                    try:
                        for path, info in delete_candidate(root, item):
                            record("deleted", path, {"bytes": info.st_size})
                            affected += 1
                        if item.path not in item.files:
                            record("removed directory tree", item.path, {})
                    except (OSError, ValueError) as e:
                        record("error", item.path, str(e))
                        errors += 1
            total_errors += errors
            lane_count = f" lanes={len(groups)}" if merged else ""
            lines.append(f"{rule['id']} {rule['action']}: matched={len(candidates)}{lane_count} files={count} "
                         f"bytes={size} {'processed=' + str(affected) if apply else 'preview'} errors={errors}")
    summary = f"{'Applied' if apply else 'Dry run'} · {report.as_posix()} · errors={total_errors}"
    print("\n".join([*lines, summary]))
    return int(bool(total_errors))


def substitute(node, variables):
    """Replace {NAME}, and {NAME:dashed} with the path as one folder name (each character that is not a letter or digit becomes a dash)."""
    if isinstance(node, str):
        for name, value in variables.items():
            node = node.replace("{" + name + "}", value)
            node = node.replace("{" + name + ":dashed}", re.sub(r"[^A-Za-z0-9]", "-", value))
        return node
    if isinstance(node, list):
        return [substitute(v, variables) for v in node]
    if isinstance(node, dict):
        return {substitute(k, variables): substitute(v, variables) for k, v in node.items()}
    return node


def config_variables(data):
    """[vars] of env_checks.toml in file order, after the built-in LOCALAPPDATA; env_check.py uses these two functions as well."""
    variables = {"LOCALAPPDATA": os.environ.get("LOCALAPPDATA", "~/AppData/Local").replace("\\", "/")}
    for name, value in data.get("vars", {}).items():
        variables[name] = substitute(value, variables)
    return variables


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path, help="write a dry-run report to a new file")
    args = parser.parse_args(argv)
    try:
        config = safe_path(ROOT, "tools/env_checks.toml")
        with config.open("rb") as f:
            data = tomllib.load(f)
        data["retention"] = substitute(data["retention"], config_variables(data))
        return run(ROOT, data, args.apply, report_override=args.report)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        print(f"Retention error: {e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
