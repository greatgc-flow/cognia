"""Apply or check exact text edits from a JSON list."""
import json, os, sys, tempfile
from pathlib import Path

ALLOWED = (
    Path("D:/Engram2/workspace/_pkg").resolve(),
    Path("D:/Engram2/workspace/cognia/.worktrees").resolve(),
)


def main(argv: list[str]) -> int:
    check = len(argv) == 4 and argv[3] == "--check"
    if len(argv) not in (3, 4) or (len(argv) == 4 and not check):
        print("usage: apply_edits.py EDITS.json SAVE.md [--check]", file=sys.stderr)
        return 2
    edits = json.loads(Path(argv[1]).read_bytes().decode("utf-8"))
    buffers: dict[Path, bytes] = {}
    errors: list[str] = []
    for i, e in enumerate(edits):
        p = Path(e["file"])
        if not any(p.resolve().is_relative_to(r) for r in ALLOWED):
            errors.append(f"#{i} refused path: {p}")
            continue
        if not p.is_file():
            errors.append(f"#{i} missing file: {p}")
            continue
        data = buffers.setdefault(p, p.read_bytes())
        eol = b"\r\n" if b"\r\n" in data else b"\n"
        old = e["old"].replace("\r\n", "\n").encode("utf-8").replace(b"\n", eol)
        new = e["new"].replace("\r\n", "\n").encode("utf-8").replace(b"\n", eol)
        found = data.count(old)
        if found != e["count"]:
            errors.append(f"#{i} {p}: expected {e['count']}, found {found}")
        else:
            buffers[p] = data.replace(old, new)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if check:
        print(f"checked {len(edits)} edits in {len(buffers)} files")
        return 0
    with Path(argv[2]).open("a", encoding="utf-8", newline="\n") as out:
        for e in edits:
            out.write(f"## {e['file']}\n\n```text\n{e['old']}\n```\n\n")
    for p, data in buffers.items():
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".edit-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    print(f"applied {len(edits)} edits in {len(buffers)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
