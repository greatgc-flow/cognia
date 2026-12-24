#!/usr/bin/env python
"""Archive the due rows of a cleanup plan (action<TAB>path<TAB>reason) into one zip per bundle.

archive_plan.py --root WORKSPACE --plan plan.tsv --dest ARCHIVE_DIR [--keep NAME]... [--apply]

Default is a dry run. An original is removed only after its zip was closed, reopened and every
member's SHA-256 matched. Skipped: rows not due yet, missing paths, files changed after the plan was
written, --keep names, and existing destination zips. `delete` rows are only listed, never executed.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

INDEX = "_index.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_zip(path, sums):
    with zipfile.ZipFile(path) as archive:
        return sorted(archive.namelist()) == sorted(sums) and all(
            digest(archive.read(name)) == expected for name, expected in sums.items()
        )


def read_index(path):
    with zipfile.ZipFile(path) as archive:
        sums = json.loads(archive.read(INDEX))
        checksums = {**sums, INDEX: digest(archive.read(INDEX))}
    if INDEX in sums or not verify_zip(path, checksums):
        raise ValueError(f"invalid archive index in {path}")
    return sums


def archive_month(target, sources):
    """Merge named source files into a verified monthly ZIP, then publish it."""
    sums = read_index(target) if target.exists() else {}
    if INDEX in sources:
        raise ValueError(f"reserved archive member {INDEX}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".zip", delete=False) as f:
        staged = Path(f.name)
    try:
        with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as archive:
            if sums:
                with zipfile.ZipFile(target) as previous:
                    for name in sums:
                        archive.writestr(previous.getinfo(name), previous.read(name))
            for name, path in sources.items():
                data = path.read_bytes()
                checksum = digest(data)
                if name in sums:
                    if sums[name] != checksum:
                        raise ValueError(f"archive member has different content: {name}")
                    continue
                archive.writestr(name, data)
                sums[name] = checksum
            archive.writestr(INDEX, json.dumps(sums, indent=2, sort_keys=True) + "\n")
        if read_index(staged) != sums:
            raise ValueError(f"archive verification failed: {target}")
        os.replace(staged, target)
        return sums
    finally:
        staged.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--dest", type=Path, required=True)
    ap.add_argument("--keep", action="append", default=[])
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    root, now, written = a.root.resolve(), datetime.now(timezone.utc), a.plan.stat().st_mtime
    count, bundles = Counter(), defaultdict(list)
    for row in a.plan.read_text(encoding="utf-8").splitlines()[1:]:
        action, rel, reason = (row.split("\t") + ["", ""])[:3]
        path = (root / rel).resolve()
        bundle = re.search(r"bundle=([\w.-]+)", reason)
        due = re.search(r"eligible=([^;\s]+)", reason)
        if action == "delete":
            print(f"DELETE_ROW (not executed) {rel}")
        elif action != "archive" or not bundle or root not in path.parents:
            count["bad row"] += 1
        elif due and datetime.fromisoformat(due[1]) > now:
            count["not due"] += 1
        elif not path.is_file() or path.is_symlink():
            count["missing"] += 1
        elif path.stat().st_mtime > written:
            count["changed since plan"] += 1
            print(f"CHANGED {rel}")
        elif path.name in a.keep:
            count["kept by name"] += 1
        else:
            bundles[bundle[1]].append((rel, path))
    failed = 0
    for name, rows in sorted(bundles.items()):
        target = a.dest / f"{name}.zip"
        if target.exists():
            count["zip exists"] += len(rows)
            print(f"SKIP {target} exists")
            continue
        count["due"] += len(rows)
        if not a.apply:
            continue
        a.dest.mkdir(parents=True, exist_ok=True)
        sums = {}
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
            for rel, path in rows:
                data = path.read_bytes()
                sums[rel] = digest(data)
                z.writestr(zipfile.ZipInfo.from_file(path, rel), data, zipfile.ZIP_DEFLATED)
        if not verify_zip(target, sums):
            failed += 1
            print(f"VERIFY_FAIL {target}; originals kept")
            continue
        for rel, path in rows:
            if digest(path.read_bytes()) == sums[rel]:
                path.unlink()
                count["archived"] += 1
                # Only a folder this run emptied goes: other empty folders can be live locks (.lane-*.lock).
                if path.parent != root and not any(path.parent.iterdir()):
                    path.parent.rmdir()
                    count["empty folders"] += 1
            else:
                count["changed while archiving"] += 1
                print(f"CHANGED {rel}; original kept")
    print(("APPLIED " if a.apply else "DRY_RUN ") + f"bundles={len(bundles)} " + ", ".join(f"{k}={v}" for k, v in sorted(count.items())))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
