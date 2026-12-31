#!/usr/bin/env python
"""Run pytest over test files in parallel shards and write one merged log.

pt_shards.py --root DIR --log FILE [--py PYTHON] [--shards N] PATH... [-- PYTEST_ARGS...]

PATHs are files, directories or node ids (file::test), relative to --root or absolute. A file named whole covers its node ids. Every test file goes to exactly one
shard, balanced by the durations of earlier runs (pt_durations.json next to this script; file size is
the fallback for unknown files). The last log line is a pytest-style summary, so `tail -n1` works as with one pytest run.
Exit 0 only if every shard passed and at least one test ran.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

TIMES = Path(__file__).with_name("pt_durations.json")
COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?)")


def collect(root, paths):
    """Files to run with their sizes, and the node ids of the files of which only some tests run."""
    files, picked = {}, {}
    for raw in paths:
        name, sep, node = raw.partition("::")
        path = root / name
        if path.is_dir() and not sep:
            found = [f for pat in ("test_*.py", "*_test.py") for f in path.rglob(pat)]
        elif path.is_file():
            found = [path]
        else:
            sys.exit(f"pt_shards: no such test path: {path}")
        for f in found:
            if sep:
                picked.setdefault(f.resolve(), []).append(node)
            else:
                files[f.resolve()] = f.stat().st_size
    only = {f: nodes for f, nodes in picked.items() if f not in files}
    files.update((f, f.stat().st_size) for f in only)
    if not files:
        sys.exit("pt_shards: no test files")
    return files, only


def load_times():
    try:
        return json.loads(TIMES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def weigh(files, root, times):
    """Seconds per file: measured when known, else estimated from size at the known average rate."""
    known = {f: times[k] for f in files if (k := f.relative_to(root).as_posix()) in times}
    size = sum(files[f] for f in known)
    rate = sum(known.values()) / size if size else 1.0
    return {f: known.get(f, files[f] * rate) for f in files}


def record(root, names, report, times):
    """Add per-file seconds from a junit report; missing or partial reports are ignored."""
    try:
        cases = list(ET.parse(report).iter("testcase"))
    except (OSError, ET.ParseError):
        return
    mods = {Path(n).relative_to(root).with_suffix("").as_posix().replace("/", "."): n for n in names}
    seen = Counter()
    for case in cases:
        name = case.get("classname", "")
        while name and name not in mods:
            name = name.rpartition(".")[0]
        if name:
            seen[Path(mods[name]).relative_to(root).as_posix()] += float(case.get("time") or 0)
    times.update({k: round(v, 2) for k, v in seen.items()})


def split(files, count):
    shards = [[0, []] for _ in range(min(count, len(files)))]
    for f, size in sorted(files.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        # The file count breaks ties: with zero weights a shard must not stay empty (pytest would then collect the working folder).
        shard = min(shards, key=lambda s: (s[0], len(s[1])))
        shard[0] += size
        shard[1].append(str(f))
    return [sorted(names) for _, names in shards]


def main():
    argv, extra = sys.argv[1:], []
    if "--" in argv:
        cut = argv.index("--")
        argv, extra = argv[:cut], argv[cut + 1:]
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--py", default=sys.executable)
    ap.add_argument("--shards", type=int, default=int(os.environ.get("PT_SHARDS", "3")))
    ap.add_argument("paths", nargs="+")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    env.pop("PYTEST_ADDOPTS", None)
    start, runs = time.time(), []
    times = load_times()
    files, only = collect(root, a.paths)
    for i, names in enumerate(split(weigh(files, root, times), max(1, a.shards)), 1):
        part = a.log.with_name(f"{a.log.name}.shard{i}")
        cmd = [a.py, "-m", "pytest", "-q", "-m", "not live", "-o", "addopts=", "-p", "no:cacheprovider",
               "--rootdir", str(root), f"--junitxml={part}.xml", *extra,
               *(arg for n in names for arg in ([f"{n}::{node}" for node in only[Path(n)]] if Path(n) in only else [n]))]
        out = part.open("wb")
        runs.append((i, part, names, out, subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env)))
    total, codes = Counter(), []
    with a.log.open("w", encoding="utf-8", newline="\n") as log:
        for i, part, names, out, proc in runs:
            codes.append(proc.wait())
            out.close()
            text = part.read_text(encoding="utf-8", errors="replace").rstrip()
            last = text.splitlines()[-1] if text else ""
            for n, kind in COUNT.findall(last):
                total[kind.rstrip("s") if kind.startswith(("error", "warning")) else kind] += int(n)
            log.write(f"== shard {i} rc={codes[-1]}\n{text}\n")
            part.unlink()
            report = Path(f"{part}.xml")
            record(root, [n for n in names if Path(n) not in only], report, times)  # a part of a file says nothing about its duration
            report.unlink(missing_ok=True)
        # rc 5 = this shard had only deselected tests; fine when other shards ran tests.
        ok = all(c in (0, 5) for c in codes) and total["passed"] > 0
        order = ("failed", "passed", "skipped", "deselected", "xfailed", "xpassed", "warning", "error")
        counts = ", ".join(f"{total[k]} {k}" for k in order if total[k]) or "no tests ran"
        line = f"{counts} in {time.time() - start:.2f}s ({len(runs)} shards, rc={','.join(map(str, codes))})"
        log.write(line + "\n")
    if ok:
        TIMES.write_text(json.dumps(times, indent=0, sort_keys=True), encoding="utf-8", newline="\n")
    print(line)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
