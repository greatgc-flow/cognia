"""Copy the lead's working files into the git project, so that git alone is enough to resume.

git_copy.py            refresh TREE/ops/lead from _pkg (files that left the list are removed)
git_copy.py --check    exit 1 and name the files when the copy is stale
git_copy.py --restore DIR  copy ops/lead to DIR (the new _pkg); files that exist there are kept
Options: --tree PATH (git working tree, default workspace/cognia), --list FILE (default git_copy.list).

The list has one glob per line, relative to _pkg; "!glob" leaves files out, the last match wins.
A copy keeps its _pkg path. Private data stops the run: nothing is written. The names in _pkg/private/git_copy.names
("regex => public text" per line; never copied) are replaced in the copy; without that file a copy is refused.
"""
import argparse
import fnmatch
import re
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
PRIVATE = [
    ("mail address", re.compile(r"\b[\w.+-]+@(?!anthropic\.com)[\w-]+\.(?:com|net|org|kr|io)\b")),
    ("key", re.compile(r"\b(?:sk-|gh[pousr]_|github_pat_|hf_|xox[abp]-)[A-Za-z0-9_-]{16,}")),
    ("phone number", re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b")),
    ("resident number", re.compile(r"\b\d{6}-[1-4]\d{6}\b")),
    ("user folder", re.compile(r"(?i)[A-Z]:[\\/]Users[\\/](?!(?:<|%|\$|Public\b|x\b|me\b|you\b|name\b))[\w.-]+")),
]
SESSION = re.compile(r"\b(?:bridge:)?session_[A-Za-z0-9]{12,}")


def wanted(rules: list[str]) -> list[str]:
    files = [p.relative_to(PKG).as_posix() for top in sorted({r.lstrip("!").split("/")[0] for r in rules})
             for p in sorted((PKG / top).rglob("*")) if p.is_file()]
    chosen = []
    for name in files:
        keep = False
        for rule in rules:
            if fnmatch.fnmatchcase(name, rule.lstrip("!")):
                keep = not rule.startswith("!")
        if keep:
            chosen.append(name)
    return chosen


def names(path: Path) -> list[tuple[re.Pattern, str]]:
    lines = [s for s in path.read_text("utf-8").splitlines() if " => " in s and not s.startswith("#")]
    return [(re.compile(old), new) for old, new in (s.split(" => ", 1) for s in lines)]


def content(path: Path, renames: list[tuple[re.Pattern, str]]) -> str:
    text = SESSION.sub("session_SET_ME", path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n"))
    for old, new in renames:
        text = old.sub(lambda _, new=new: new, text)
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--restore", type=Path, metavar="PKG_FOLDER")
    ap.add_argument("--tree", type=Path, default=PKG.parents[1] if PKG.name == "lead" else PKG.parent / "cognia")
    ap.add_argument("--list", type=Path, default=PKG / "tools/git_copy.list")
    ap.add_argument("--names", type=Path, default=PKG / "private/git_copy.names")
    a = ap.parse_args()
    dest = a.tree / "ops/lead"
    present = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()} - {"README.md"}
    if a.restore:
        for name in sorted(present):
            to = a.restore / name
            if to.exists():
                print("KEPT", name)
                continue
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes((dest / name).read_bytes())
            print("RESTORED", name)
        return 0
    rules = [s for line in a.list.read_text("utf-8").splitlines() if (s := line.split("#")[0].strip())]
    renames = names(a.names)
    texts = {name: content(PKG / name, renames) for name in wanted(rules)}
    found = [f"{name}:{text.count(chr(10), 0, m.start()) + 1} {kind}" for name, text in texts.items()
             for kind, rx in PRIVATE for m in rx.finditer(text)]
    if found:
        print("PRIVATE_DATA", *found, sep="\n  ")
        return 1
    stale = sorted(n for n, t in texts.items()
                   if n not in present or (dest / n).read_bytes().decode("utf-8").replace("\r\n", "\n") != t)
    gone = sorted(present - set(texts))
    if a.check:
        for name in stale + gone:
            print("STALE", name)
        return int(bool(stale or gone))
    for name in stale:
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        (dest / name).write_bytes(texts[name].encode("utf-8"))
    for name in gone:
        (dest / name).unlink()
    print(f"COPIED {len(stale)} REMOVED {len(gone)} OF {len(texts)} FILES, {sum(map(len, texts.values()))} characters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
