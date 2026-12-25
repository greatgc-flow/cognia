"""link_check.py FILE_OR_DIR... : list references to files that do not exist (moved, deleted or renamed).

Reads .md, .txt, .sh, .ps1, .py, .conf, .json. A reference is a path with a known root (docs/, src/, tests/, static/, tools/, _pkg/,
{{HOST_HOME}}/...) or a markdown link. Paths with variables, wildcards or placeholders are skipped. Exit 1 when something is missing.

link_check.py --tree NEW --against OLD: compare two checkouts of the repository (tracked .md and .txt files) and report only the
references that are missing in NEW and were not missing in the same file of OLD.
"""
import re
import subprocess
import sys
from pathlib import Path

WORK = Path("{{WORKSPACE}}")
BASES = (WORK, WORK / "cognia", WORK / "_pkg")
TEXT = {".md", ".txt", ".sh", ".ps1", ".py", ".conf", ".json"}
REF = re.compile(r"(?<![\w/.:-])((?:{{HOST_HOME}}/|_pkg/|cognia/|docs/|src/|tests/|static/|tools/)[\w./+-]*[\w+-])"
                 r"|\]\((?!https?:|#|mailto:)([^)#\s]+)")


def files(args):
    for arg in map(Path, args):
        yield from (p for p in ([arg] if arg.is_file() else sorted(arg.rglob("*"))) if p.is_file() and p.suffix in TEXT)


def missing(path, bases=BASES):
    for number, line in enumerate(path.read_text("utf-8", "replace").splitlines(), 1):
        for match in REF.finditer(line):
            if match.group(2) and path.suffix != ".md":
                continue
            ref = match.group(1) or match.group(2)
            after = line[match.end():match.end() + 1]
            if after in "*{$<%" and after or re.search(r"[A-Z]{4,}(?:/|$)|NNN|XXXX", ref):
                continue
            if not any((base / ref).exists() for base in (path.parent, *bases)):
                yield number, ref


def broken(tree):
    """(file, reference) for every missing reference of a checkout; the checkout stands for cognia/."""
    listed = subprocess.run(["git", "-C", str(tree), "ls-files", "-z", "--", "*.md", "*.txt"],
                            capture_output=True, encoding="utf-8", check=True).stdout
    bases = (WORK, tree, WORK / "_pkg")
    return {(name, ref) for name in filter(None, listed.split("\0")) if (tree / name).is_file()
            for _, ref in missing(tree / name, bases)}


def main(args):
    if args[:1] == ["--tree"] and len(args) == 4 and args[2] == "--against":
        new = sorted(broken(Path(args[1])) - broken(Path(args[3])))
        for name, ref in new:
            print(f"{name}: {ref}")
        print(f"{len(new)} newly missing")
        return int(bool(new))
    bad = 0
    paths = list(files(args))
    if not paths:
        print("NO_FILES: name at least one file or folder")
        return 2
    for path in paths:
        for number, ref in missing(path):
            bad += 1
            print(f"{path.as_posix()}:{number}: {ref}")
    print(f"{bad} missing in {len(paths)} files")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
