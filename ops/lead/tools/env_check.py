"""Data-driven environment health check. The checks are in env_checks.toml; see ENV-CHECK.md.

Read-only toward everything it checks. The only file it writes is tmp/env-check/last.txt.
Exit: 0 nothing HIGH or MED, 1 otherwise, 2 the tool itself failed.
"""
import argparse
import ctypes
import datetime as dt
import fnmatch
import glob
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
import retention as retention_tool
from retention import config_variables, substitute

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "tmp" / "env-check" / "last.txt"
SEVERITIES = {"HIGH": 0, "MED": 1, "LOW": 2}
SKIP_DIRS = {".git", ".venv", ".worktrees", "node_modules", "__pycache__", ".pytest_cache"}
ABS_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:(?:\\|/(?!/))[^\s\"'`*?<>|(){}\[\],;]*")
KINDS = {}


def kind(fn):
    KINDS[fn.__name__] = fn
    return fn


# --- shared helpers -------------------------------------------------------

def forbidden(path):
    """Secrets and private data are never opened, listed or tested, whatever the data file says."""
    parts = os.path.normpath(str(path)).replace("\\", "/").lower().split("/")
    if "keys" in parts or parts[-1] == ".claude.json" or "credential" in parts[-1]:
        return True
    return any(a == "_pkg" and b == "private" for a, b in zip(parts, parts[1:]))


def expand(patterns, exclude=()):
    """Glob patterns (or plain paths) to existing paths, without forbidden or excluded ones."""
    out = []
    for pattern in patterns:
        if forbidden(pattern):
            continue
        if glob.has_magic(pattern):
            found = sorted(glob.glob(pattern, recursive=True, include_hidden=True))
        else:
            found = [pattern] if os.path.exists(pattern) else []
        for p in found:
            p = p.replace("\\", "/")
            if not forbidden(p) and not excluded(p, exclude):
                out.append(p)
    return out


def excluded(path, exclude):
    return any(fnmatch.fnmatch(path, x) or fnmatch.fnmatch(os.path.basename(path), x) for x in exclude)


def targets(check):
    """Files named by `targets`. A plain (non-glob) path that is missing is a finding unless `optional`."""
    missing = [] if check.get("optional") else [
        f"missing target {p}" for p in check["targets"]
        if not glob.has_magic(p) and not forbidden(p) and not os.path.exists(p)]
    return expand(check["targets"], check.get("exclude", ())), missing


def read(path):
    if forbidden(path):
        raise PermissionError(f"refused to open {path}")
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return f.read()


def walk(root):
    """(relative path, stat) of every file below root; links and forbidden entries are not followed."""
    stack = [str(root)]
    while stack:
        here = stack.pop()
        try:
            entries = list(os.scandir(here))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for e in entries:
            if forbidden(e.path) or e.is_symlink() or e.is_junction():
                continue
            if e.is_dir(follow_symlinks=False):
                stack.append(e.path)
            else:
                try:
                    yield os.path.relpath(e.path, root).replace("\\", "/"), e.stat(follow_symlinks=False)
                except FileNotFoundError:
                    pass


def age_minutes(path, now):
    return (now - os.stat(path).st_mtime) / 60


def short(path):
    parts = str(path).replace("\\", "/").rstrip("/").split("/")
    return "/".join(parts[-2:])


def hours(seconds):
    h = abs(seconds) / 3600
    return f"{h:.1f} h" if h < 48 else f"{h / 24:.1f} d"


def run(args, timeout=10):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError(f"{os.path.basename(args[0])} exit {r.returncode}: {r.stderr.strip()[:120]}")
    return r.stdout


def git(repo, *args):
    return run(["git", "--no-optional-locks", "-C", repo, *args])


def json_strings(node, prefix=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from json_strings(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(node, list):
        for v in node:
            yield from json_strings(v, prefix)
    elif isinstance(node, str):
        yield prefix, node


# --- check kinds: each returns a list of short problem texts --------------

@kind
def epoch(check, ctx):
    """A file holding an epoch second that is past, or closer than warn_hours."""
    paths, out = targets(check)
    for p in paths:
        m = re.search(r"\d{9,11}", read(p))
        if not m:
            out.append(f"{short(p)} holds no epoch second")
            continue
        value = int(m.group())
        left = value - ctx["now"]
        when = dt.datetime.fromtimestamp(value, ctx["tz"]).strftime("%Y-%m-%d %H:%M")
        if left <= 0:
            out.append(f"{short(p)} = {when} passed {hours(left)} ago")
        elif left < check["warn_hours"] * 3600:
            out.append(f"{short(p)} = {when} passes in {hours(left)}")
    return out


@kind
def date(check, ctx):
    """A date matched by `pattern` (group 1; optional group 2 is a zone) that passed or is within warn_days."""
    paths, out = targets(check)
    pattern = re.compile(check["pattern"], re.M | re.I)
    for p in paths:
        seen = set()
        for number, line in enumerate(read(p).splitlines(), 1):
            for m in pattern.finditer(line):
                text = m.group(1)
                zone = m.group(2) if pattern.groups > 1 else None
                if (text, zone) in seen:
                    continue
                seen.add((text, zone))
                try:
                    value = dt.datetime.fromisoformat(text.replace(" ", "T"))
                except ValueError:
                    out.append(f"{short(p)}:{number} unreadable date {text}")
                    continue
                if len(text) == 10:  # a day without a time lasts to its end
                    value = value.replace(hour=23, minute=59)
                zones = ctx["zones"]
                tz = dt.timezone(dt.timedelta(hours=zones[zone.upper()])) if zone and zone.upper() in zones else ctx["tz"]
                left = value.replace(tzinfo=tz).timestamp() - ctx["now"]
                label = f"{short(p)}:{number} {text}{' ' + zone if zone else ''}"
                if left <= 0:
                    out.append(f"{label} passed {hours(left)} ago")
                elif left < check.get("warn_days", 0) * 86400:
                    out.append(f"{label} in {hours(left)}")
    return out


def windows_pid_alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    k = ctypes.windll.kernel32
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return k.GetLastError() == 5  # access denied: the process exists
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(handle, ctypes.byref(code))
    k.CloseHandle(handle)
    return bool(ok) and code.value == 259


def live_pids(check, ctx):
    """For pid_style = "msys" (bash $$): the pids Git's ps lists, read once per run."""
    ps = check["ps"]
    if ps not in ctx["ps"]:
        rows = run([ps, "-e"]).splitlines()[1:]
        ctx["ps"][ps] = {int(f[0]) for f in (r.lstrip(" SIO").split() for r in rows) if f and f[0].isdigit()}
    return ctx["ps"][ps]


@kind
def lock(check, ctx):
    """Lock directories or pid files: owner gone, or older than the limits."""
    out = []
    for p in expand(check["targets"], check.get("exclude", ())):
        try:
            age = age_minutes(p, ctx["now"])
            pid_path = os.path.join(p, check.get("pid_file", "pid")) if os.path.isdir(p) else p
            m = re.match(r"\s*(\d+)", read(pid_path)) if os.path.isfile(pid_path) else None
            if m:
                pid = int(m.group(1))
                msys = check.get("pid_style") == "msys"
                alive = pid in live_pids(check, ctx) if msys else windows_pid_alive(pid)
                if not alive and os.path.exists(p):
                    out.append(f"{short(p)} owner pid {pid} is gone ({age:.0f} min old)")
                elif age > check["max_age_minutes"]:
                    out.append(f"{short(p)} held {age:.0f} min by live pid {pid}")
            elif age > check.get("no_pid_minutes", check["max_age_minutes"]):
                out.append(f"{short(p)} has no pid and is {age:.0f} min old")
        except FileNotFoundError:
            pass  # released while we looked
    return out


@kind
def leftover(check, ctx):
    """Files or folders matching the globs that are older than max_age_hours."""
    out = []
    for p in expand(check["targets"], check.get("exclude", ())):
        try:
            age = age_minutes(p, ctx["now"]) * 60
        except FileNotFoundError:
            continue
        if age > check["max_age_hours"] * 3600:
            out.append(f"{short(p)} ({hours(age)} old)")
    return out


@kind
def size(check, ctx):
    """Total size or file count of each target (folder, or file) over max_kb / max_mb / max_files."""
    out = []
    for p in expand(check["targets"], check.get("exclude", ())):
        stats = [os.stat(p)] if os.path.isfile(p) else [s for _, s in walk(p)]
        byte_count = sum(s.st_size for s in stats)
        mb, count = byte_count / 1048576, len(stats)
        if "max_bytes" in check and byte_count > check["max_bytes"]:
            out.append(f"{short(p)} {byte_count} bytes > {check['max_bytes']} bytes")
        if "max_kb" in check and mb * 1024 > check["max_kb"]:
            out.append(f"{short(p)} {mb * 1024:.1f} KB > {check['max_kb']}")
        if "max_mb" in check and mb > check["max_mb"]:
            out.append(f"{short(p)} {mb:.1f} MB > {check['max_mb']}")
        if "max_files" in check and count > check["max_files"]:
            out.append(f"{short(p)} {count} files > {check['max_files']}")
    return out


@kind
def retention(check, ctx):
    root = ctx["root"]
    check = {key: value for key, value in check.items() if key not in {"kind", "fix", "severity"}}
    problems = []
    if check.get("policy") == "merged_lane":
        groups, errors = retention_tool.scan_merged(root, check, int(ctx["now"] * 10**9))
        if errors:
            problems.append(f"merged retention scan skipped {len(errors)} paths")
        if groups:
            problems.append(f"{len(groups)} merged lanes eligible for retention")
        return problems
    if "max_files" in check or "max_mb" in check:
        count, size, errors = retention_tool.usage(root, check)
        if count > check.get("max_files", float("inf")) or size > check.get("max_mb", float("inf")) * 1e6:
            problems.append(f"{check['path']} has {count:,} files and {size / 1e6:.2f} MB "
                            f"(limits {check.get('max_files', 'none')} files, {check.get('max_mb', 'none')} MB)")
        if errors:
            problems.append(f"{check['path']} totals omit {len(errors)} unreadable or vanished paths")
    candidates, errors = retention_tool.scan(root, check, int(ctx["now"] * 10**9))
    if candidates:
        problems.append(f"{len(candidates)} overdue entries for {check['action']}")
    if errors:
        problems.append(f"retention scan skipped {len(errors)} unreadable or vanished paths")
    return problems


@kind
def parse(check, ctx):
    """JSON and TOML files must parse."""
    paths, out = targets(check)
    for p in paths:
        try:
            (tomllib.loads if p.lower().endswith(".toml") else json.loads)(read(p))
        except (ValueError, OSError) as e:
            out.append(f"{short(p)}: {str(e)[:80]}")
    return out


@kind
def pycompile(check, ctx):
    """Python files must compile (in memory; nothing is written)."""
    paths, out = targets(check)
    for p in paths:
        try:
            compile(read(p), p, "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as e:
            out.append(f"{short(p)}:{getattr(e, 'lineno', '?')} {getattr(e, 'msg', e)}")
    return out


@kind
def config_paths(check, ctx):
    """Absolute paths in the named JSON values must exist (and lie under `under`, if given, unless `outside_ok` names them)."""
    paths, out = targets(check)
    under = check.get("under", "").replace("\\", "/").lower()
    outside_ok = {ntpath.normcase(ntpath.normpath(path)) for path in check.get("outside_ok", ())}
    for p in paths:
        found = {}
        for key, value in json_strings(json.loads(read(p))):
            if any(fnmatch.fnmatch(key, k) or key.startswith(k + ".") for k in check["keys"]):
                for hit in ABS_PATH.findall(value):
                    hit = hit.replace("\\", "/").rstrip(":./")
                    found[hit] = found.get(hit, 0) + 1
        for hit, n in found.items():
            if forbidden(hit) or excluded(hit, check.get("ignore", ())):
                continue
            times = f" (x{n})" if n > 1 else ""
            if not os.path.exists(hit):
                out.append(f"{os.path.basename(p)}: {hit} missing{times}")
            elif (under and not hit.lower().startswith(under.rstrip("/") + "/")
                  and ntpath.normcase(ntpath.normpath(hit)) not in outside_ok):
                out.append(f"{os.path.basename(p)}: {hit} is outside {check['under']}{times}")
    return out


def name_index(dirs):
    names = set()
    for root in dirs:
        for here, subdirs, files in os.walk(root):
            subdirs[:] = [d for d in subdirs if d not in SKIP_DIRS and not forbidden(os.path.join(here, d))]
            names.update(f.lower() for f in files)
            names.update(d.lower() for d in subdirs)
    return names


@kind
def doc_paths(check, ctx):
    """Paths and script names written in the documents must exist."""
    paths, out = targets(check)
    ext = "|".join(check["extensions"])
    # An absolute path, or a relative name ending in one of the extensions.
    token = re.compile(rf"(?<![\w./\\:-])((?:[A-Za-z]:[/\\]|\.{{0,2}}[/\\]?)?[\w.@~+-]+(?:[/\\][\w.@~+-]+)*\.(?:{ext}))(?![\w/\\<{{*-])")
    bare = tuple("." + e for e in check.get("bare_extensions", ()))
    names = name_index(check.get("search_dirs", ()))
    ignore = [re.compile(x) for x in check.get("ignore", ())]
    skip = re.compile(check["skip_lines"], re.I) if "skip_lines" in check else None
    missing = {}
    for doc in paths:
        text = read(doc)
        if skip:
            text = "\n".join(line for line in text.splitlines() if not skip.search(line))
        for m in token.finditer(text):
            t = m.group(1).replace("\\", "/")
            if m.start() and m.string[m.start() - 1] in "<>*{}$%":
                continue  # part of a pattern or placeholder, not a path
            if forbidden(t) or any(x.search(t) for x in ignore):
                continue
            if re.match(r"[A-Za-z]:/", t):
                found = os.path.exists(t)
            elif "/" in t:
                bases = [os.path.dirname(doc), *check.get("bases", ())]
                found = any(os.path.exists(os.path.join(b, t)) for b in bases)
            elif t.lower().endswith(bare):
                found = t.lower() in names or os.path.exists(os.path.join(os.path.dirname(doc), t))
            else:
                continue
            if not found:
                missing.setdefault(t, os.path.basename(doc))
    return out + [f"{t} (in {d})" for t, d in missing.items()]


@kind
def identical(check, ctx):
    """Every file under `a` (the tracked copy) equals its counterpart under `b`; `a` and `b` may be files."""
    out = []
    a, b = check["a"], check["b"]
    if forbidden(a) or forbidden(b):
        raise PermissionError("forbidden target")
    if not os.path.exists(a) or not os.path.exists(b):
        return [f"missing {a if not os.path.exists(a) else b}"]
    exclude = [*check.get("exclude", ()), "*__pycache__*"]
    pairs = [(a, b, short(a))] if os.path.isfile(a) else [
        (os.path.join(a, r), os.path.join(b, r), r) for r, _ in walk(a) if not excluded(r, exclude)]
    for left, right, name in pairs:
        if not os.path.isfile(right):
            out.append(f"{name} has no counterpart")
            continue
        with open(left, "rb") as f, open(right, "rb") as g:
            x, y = f.read(), g.read()
        if check.get("ignore_cr"):
            x, y = x.replace(b"\r", b""), y.replace(b"\r", b"")
        if x != y:
            out.append(f"{name} differs")
    return out


@kind
def git_worktrees(check, ctx):
    """Worktrees (and, with `branches`, branch names) already merged into `base`."""
    repo, base = check["repo"], check["base"]
    tip = git(repo, "rev-parse", base).strip()
    merged = set(git(repo, "branch", "--merged", base, "--format=%(refname:short)").split())
    out, used = [], set()
    blocks = git(repo, "worktree", "list", "--porcelain").strip().split("\n\n")
    for i, block in enumerate(blocks):
        d = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines())
        branch = d.get("branch", "").removeprefix("refs/heads/")
        used.add(branch)
        if i == 0 or branch == base or d.get("HEAD") == tip:
            continue  # the main checkout, or a lane that has not committed yet
        if branch in merged:
            out.append(f"worktree {short(d['worktree'])} ({branch}) is merged")
        elif not branch and git(repo, "rev-list", "--count", f"{base}..{d['HEAD']}").strip() == "0":
            out.append(f"worktree {short(d['worktree'])} (detached {d['HEAD'][:7]}) is merged")
    if check.get("branches"):
        rest = [b for b in sorted(merged - used) if fnmatch.fnmatch(b, check["branches"])]
        out += [f"branch {b} is merged" for b in rest]
    return out


@kind
def git_ahead(check, ctx):
    """Commits on `ref` that `upstream` lacks (a failed push), over max_ahead. No fetch."""
    n = int(git(check["repo"], "rev-list", "--count", f"{check['upstream']}..{check['ref']}"))
    return [f"{check['ref']} is {n} commits ahead of {check['upstream']}"] if n > check.get("max_ahead", 0) else []


@kind
def git_ref_lag(check, ctx):
    """A commit id written in a document (`pattern` group 1) is missing, or more than max_behind first-parent commits behind `ref`."""
    paths, out = targets(check)
    for p in paths:
        m = re.search(check["pattern"], read(p), re.M | re.I)
        if not m:
            out.append(f"{short(p)} names no commit id (pattern not found)")
            continue
        try:
            n = int(git(check["repo"], "rev-list", "--first-parent", "--count", f"{m.group(1)}..{check['ref']}"))
        except RuntimeError:
            out.append(f"{short(p)} names unknown commit {m.group(1)}")
            continue
        if n > check["max_behind"]:
            out.append(f"{short(p)} names {m.group(1)}, {n} commits behind {check['ref']}")
    return out


@kind
def memory_index(check, ctx):
    """Index entries without a file, and files without an entry."""
    out = []
    folder, index = check["folder"], check.get("index", "MEMORY.md")
    path = os.path.join(folder, index)
    if not os.path.isfile(path):
        return [f"missing {path}"]
    listed = {m for m in re.findall(r"\]\(([^)#]+\.md)\)", read(path))}
    files = {os.path.basename(p) for p in expand([os.path.join(folder, "*.md")])} - {index}
    out += [f"{index} entry without a file: {n}" for n in sorted(listed - files)]
    out += [f"file without an entry: {n}" for n in sorted(files - listed)]
    return out


@kind
def forbid(check, ctx):
    """Text that must not appear in the targets."""
    paths, out = targets(check)
    pattern = re.compile(check["pattern"], re.M)
    for p in paths:
        text = read(p)
        m = pattern.search(text)
        if m:
            out.append(f"{short(p)}:{text.count(chr(10), 0, m.start()) + 1}")
    return out


@kind
def compare(check, ctx):
    """Values taken from files: `equal` (numbers, or the names both take their number from), or `below_product` (first < product of the others times factor)."""
    values = []
    for v in check["values"]:
        m = re.search(v["pattern"], read(v["file"]), re.M)
        if not m:
            return [f"no value for /{v['pattern']}/ in {short(v['file'])}"]
        text = m.group(1)
        try:
            values.append(float(text.replace("_", "")))
        except ValueError:
            if check["relation"] != "equal":
                raise
            values.append(text)
    shown = ", ".join(f"{short(v['file'])}={n if isinstance(n, str) else format(n, 'g')}" for v, n in zip(check["values"], values))
    if check["relation"] == "equal":
        return [] if len(set(values)) == 1 else [f"values differ: {shown}"]
    if check["relation"] == "below_product":
        limit = check.get("factor", 1)
        for n in values[1:]:
            limit *= n
        return [] if values[0] < limit else [f"{values[0]:g} is not below {limit:g} ({shown})"]
    raise ValueError(f"unknown relation {check['relation']}")


@kind
def exists(check, ctx):
    """The paths must exist. Never opens them, so a private file may be named here."""
    return [f"missing {p}" for p in check["targets"] if not os.path.exists(p)]


@kind
def quota(check, ctx):
    """peerhub pools (JSON plan) with less left than the threshold of the first matching pool regex."""
    exe = shutil.which(check["command"][0]) or check["command"][0]
    plan = json.loads(run([exe, *check["command"][1:]], timeout=check.get("timeout", 60)))
    if str(plan.get("v", "")).split(".")[0] != check["version"]:
        raise RuntimeError(f"plan format v={plan.get('v')}, expected {check['version']}.x")
    out, seen = [], 0
    for row in plan["pools"]:
        pool = dict(zip(plan["pool_cols"], row))
        left = pool["left_pct"]
        if left is None:
            continue
        seen += 1
        for pattern, minimum in check["min_left"].items():
            if re.search(pattern, pool["ref"]):
                if left < minimum:
                    out.append(f"{pool['ref'].removeprefix('quota:')} {left:.3g}% left < {minimum}% ({pool['state']})")
                break
    if not seen:
        raise RuntimeError("no pool rows in the plan")
    return out


# --- loading, running, printing -------------------------------------------

def load(path):
    with open(path, "rb") as f:
        data = tomllib.load(f)
    variables = config_variables(data)
    data["retention"] = substitute(data.get("retention", []), variables)
    checks = [substitute(c, variables) for c in data.get("check", [])]
    marketplace = next((c for c in checks if c.get("id") == "marketplace-paths"), None)
    if marketplace is not None:
        local = Path(path).with_name("env_checks.local.toml")
        try:
            with local.open("rb") as f:
                exception = tomllib.load(f).get("marketplace_outside_path")
        except FileNotFoundError:
            exception = None
        if exception is not None:
            if (not isinstance(exception, str) or not ntpath.splitdrive(exception)[0]
                    or not ntpath.isabs(exception) or glob.has_magic(exception)):
                raise ValueError("marketplace_outside_path must be a single absolute path")
            marketplace["outside_ok"] = [exception]
    checks.extend({**r, "kind": "retention", "severity": "LOW",
                   "fix": "Preview retention with python -B tools/retention.py."}
                  for r in data.get("retention", []))
    checks.extend({"id": budget["id"], "kind": "size", "severity": "MED",
                   "targets": [substitute(budget["path"], variables)], "max_bytes": budget["bytes"],
                   "fix": "Move completed or reference material out of the startup reading set."}
                  for budget in data.get("start_budget", []))
    ids = [c.get("id") for c in checks]
    if None in ids or len(set(ids)) != len(ids):
        raise ValueError("env_checks.toml needs unique check ids")
    return data, checks


def make_context(data=None, now=None):
    data = data or {}
    return {"now": time.time() if now is None else now, "root": HERE.parent,
            "tz": dt.timezone(dt.timedelta(hours=data.get("utc_offset_hours", 9))),
            "zones": data.get("zones", {"KST": 9, "UTC": 0}),
            "ps": {}}


def run_checks(checks, ctx):
    """[(severity, id, problems, fix)] for the checks that found something, worst first."""
    findings = []
    for check in checks:
        try:
            severity = check["severity"]
            if severity not in SEVERITIES:
                severity = "MED"
                raise ValueError(f"unknown severity {check['severity']}")
            problems = KINDS[check["kind"]](check, ctx)
            fix = check["fix"]
        except Exception as e:  # one broken check must not stop the others
            severity = "HIGH" if check.get("severity") == "HIGH" else "MED"
            problems = [f"check broken: {type(e).__name__}: {e}"]
            fix = "repair this check in env_checks.toml or env_check.py"
        if problems:
            findings.append((severity, check["id"], problems, fix))
    return sorted(findings, key=lambda f: SEVERITIES[f[0]])


def clip(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def summary(problems, limit=170):
    if len(problems) == 1:
        return clip(problems[0], limit)
    text = f"{len(problems)}x: "
    for i, p in enumerate(problems):
        piece = ("; " if i else "") + p
        if i and len(text) + len(piece) > limit:
            return f"{text}; +{len(problems) - i} more"
        text += piece
    return clip(text, limit)


def short_report(findings, total, ms, cap, report):
    if not findings:
        return [f"ENV OK ({total} checks, {ms} ms) · {report}"]
    findings = sorted(findings, key=lambda finding: SEVERITIES[finding[0]])
    shown = findings[:cap - 1]
    lines = [f"{s} {i}: {summary(p)} -> {clip(fix, 150)}" for s, i, p, fix in shown]
    cut = findings[len(shown):]
    counts = " ".join(f"{level}={sum(f[0] == level for f in findings)}" for level in SEVERITIES)
    prefix = f"... {len(cut)} more cut · " if cut else ""
    lines.append(f"{prefix}{counts} · {report}")
    return lines


def full_report(findings, total, ms):
    lines = [f"env_check {dt.datetime.now():%Y-%m-%d %H:%M:%S}: {total} checks, {len(findings)} with findings, {ms} ms"]
    for severity, ident, problems, fix in findings:
        lines.append(f"\n{severity} {ident} -> {fix}")
        lines += [f"  - {p}" for p in problems]
    return "\n".join(lines) + "\n"


@kind
def git_copy(check, ctx):
    result = subprocess.run(
        [sys.executable, "-B", str(HERE / "git_copy.py"), "--check", "--tree", check["repo"]],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    if result.returncode:
        return (result.stdout or result.stderr).splitlines() or ["git_copy.py failed without output"]
    return []


def version_tuple(value):
    parts = [int(part) for part in value.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def prerequisites(data, presence_only_optional=False):
    rows = data.get("prerequisite", [])
    if not rows:
        raise ValueError("no prerequisites configured")
    failed = False
    for item in rows:
        status = None
        if "paths" in item:
            available = all(not forbidden(path) and Path(path).is_file() for path in item["paths"])
            if not available:
                status = "missing"
        else:
            command = item["command"]
            executable = sys.executable if command[0] == "{python}" else shutil.which(command[0])
            if not executable:
                status = "missing"
            elif item["required"] or not presence_only_optional:
                try:
                    result = subprocess.run([executable, *command[1:]], capture_output=True,
                                            encoding="utf-8", errors="replace", timeout=10)
                    output = result.stdout + result.stderr
                    version = re.search(item.get("version_pattern", r"(?<!\d)(\d+(?:\.\d+)+)"), output)
                    if result.returncode or not version:
                        status = "version unavailable"
                    elif version_tuple(version[1]) < version_tuple(item["minimum"]):
                        status = f"old ({version[1]} < {item['minimum']})"
                except (OSError, subprocess.TimeoutExpired):
                    status = "version unavailable"
        if status:
            importance = "required" if item["required"] else "optional"
            print(f"PREREQ {item['id']} {status} ({importance}) · {item['hint']}")
            failed |= item["required"]
    return int(failed)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated check ids")
    ap.add_argument("--list", action="store_true", help="list the checks and stop")
    ap.add_argument("--prereq", action="store_true", help="report missing or old prerequisites")
    ap.add_argument("--presence-only-optional", action="store_true",
                    help="check optional executables on PATH without starting them")
    ap.add_argument("--quota", action="store_true", help="also run the slow quota checks")
    ap.add_argument("--config", default=str(HERE / "env_checks.toml"))
    args = ap.parse_args(argv)
    start = time.perf_counter()
    try:
        sys.stdout.reconfigure(errors="replace")
        data, checks = load(args.config)
        if args.prereq:
            return prerequisites(substitute(data, config_variables(data)), args.presence_only_optional)
        if not checks:
            raise ValueError("no environment checks configured")
        if args.list:
            for c in checks:
                print(f"{c.get('severity', '?'):4} {c['id']} ({c.get('kind', '?')}{', --quota' if c.get('kind') == 'quota' else ''})")
            return 0
        if args.only:
            wanted = [x.strip() for x in args.only.split(",") if x.strip()]
            unknown = sorted(set(wanted) - {c["id"] for c in checks})
            if unknown:
                raise ValueError(f"unknown check id: {', '.join(unknown)}")
            checks = [c for c in checks if c["id"] in wanted]
        else:
            checks = [c for c in checks if args.quota or c.get("kind") != "quota"]
        findings = run_checks(checks, make_context(data))
        ms = int((time.perf_counter() - start) * 1000)
        cap = data.get("line_cap", 12)
        if type(cap) is not int or cap < 2:
            raise ValueError("line_cap must be an integer of at least two")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(full_report(findings, len(checks), ms), encoding="utf-8")
        print("\n".join(short_report(findings, len(checks), ms, cap, OUT)))
        return 1 if any(f[0] != "LOW" for f in findings) else 0
    except Exception as e:
        print(f"env_check error: {type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
