#!/usr/bin/env python
"""Write a cleanup plan for archive_plan.py: files and subfolders older than N days that nothing current names.

archive_age.py --root WORKSPACE --folder REL... --days N --refs PATH... --out plan.tsv --kept kept.txt

An entry is one file, or one direct subfolder as a whole. A subfolder is as old as its newest file, because
the date of a folder does not change when a file deeper inside is written. An entry stays when its name occurs
in a reference text (files, or folders read recursively), in a younger text file of the same folder, or in a
text file that itself stays (so a script that a live script calls stays too). Nothing is changed.
"""
import argparse
import re
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--root", type=Path, required=True)
ap.add_argument("--folder", nargs="+", required=True)
ap.add_argument("--days", type=float, required=True)
ap.add_argument("--refs", type=Path, nargs="+", required=True)
ap.add_argument("--out", type=Path, required=True)
ap.add_argument("--kept", type=Path, required=True)
a = ap.parse_args()
TEXT = {".md", ".txt", ".sh", ".py", ".ps1", ".conf", ".toml", ".json", ".tsv", ".list"}
limit = time.time() - a.days * 86400


def words(path):
    try:
        if path.suffix not in TEXT or path.stat().st_size > 2_000_000:
            return set()
        return {w.strip(".") for w in re.findall(r"[\w.\-]+", path.read_text("utf-8", "replace"))}
    except OSError:
        return set()  # a running job renamed it or holds it


def stats(entry):
    found = {}
    for f in [entry] if entry.is_file() else entry.rglob("*"):
        try:
            if f.is_file():
                found[f] = f.stat()
        except OSError:
            continue
    return found


named = set()
for r in a.refs:
    for f in [r] if r.is_file() else [f for f in r.rglob("*") if f.is_file()]:
        named |= words(f)
rows, kept_all = [], []
for folder in a.folder:
    old, seen = {}, set(named)
    for entry in (a.root / folder).iterdir():
        found = stats(entry)
        if found and max(s.st_mtime for s in found.values()) < limit:
            old[entry.name] = found
        elif entry.is_file():
            seen |= words(entry)
    kept = set()
    while new := (old.keys() & seen) - kept:
        kept |= new
        for name in new:
            for f in old[name]:
                seen |= words(f)
    bundle = f"{Path(folder).name}-{time.strftime('%Y%m%d-%H%M')}"
    gone = sorted(old.keys() - kept)
    rows += [(f.relative_to(a.root).as_posix(), bundle, s.st_size) for n in gone for f, s in old[n].items()]
    kept_all += [f"{folder}/{n}" for n in sorted(kept)]
    print(f"{folder}: old {len(old)}, still named {len(kept)}, to archive {len(gone)}")
a.out.write_text("action\tpath\treason\n" + "".join(
    f"archive\t{p}\tbundle={b}; older than {a.days:g} days, no current reference\n" for p, b, _ in rows), "utf-8")
a.kept.write_text("\n".join(kept_all) + "\n", "utf-8")
print(f"files {len(rows)}, {sum(r[2] for r in rows) / 1e6:.1f} MB")
