"""Accept or refuse lesson notes that Hermes wrote for the knowledge base (no model, no network).

usage: check_note.py NOTE_OR_FOLDER... [--log SESSION.jsonl] [--base KB_FOLDER]
--log   the stream-json log of the run that wrote the note: names the entries the session read
--base  folder of the base: every id in based_on must exist there, and copied text needs its id
Prints one line per note, "ACCEPT name" or "REFUSE name: reason; reason". Exit code 1 if any is refused.
"""
import argparse, datetime, json, re, sys
from pathlib import Path

KINDS = ("own-run", "received-text")
LEVELS = ("low", "medium", "high")
MARKS = ("by", "date", "kind", "evidence", "based_on", "confidence")
COPIED = 40          # a shared line this long is a copy, not a coincidence
READ_TOOL = re.compile(r"kb_(?:search|read)\b")


def parse(text):
    """Front matter of `key: value` lines -> (marks, body); None when there is none."""
    m = re.match(r"---\n(.*?)\n---\n(.*)\Z", text.replace("\r\n", "\n"), re.S)
    if not m:
        return None, text
    pairs = (line.partition(":") for line in m[1].split("\n") if line.strip())
    return {k.strip(): v.strip() for k, _, v in pairs}, m[2]


def ids(value):
    return [p.strip().strip("'\"") for p in value.strip("[]").split(",") if p.strip()]


def base_calls(log):
    """The calls of the base's tools and their results. The rest of the log, such as the call that wrote the note, is no evidence of reading."""
    return "\n".join(l for l in log.splitlines() if l.strip() and READ_TOOL.search(json.loads(l).get("name") or ""))


def seen(name, calls):
    return re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w-])", calls)


def long_lines(text):
    return {s for s in (" ".join(l.split()) for l in text.splitlines()) if len(s) >= COPIED}


def reasons(text, log="", base=None):
    marks, body = parse(text)
    if marks is None:
        return ["no front matter"]
    out = [f"mark missing: {k}" for k in MARKS if not marks.get(k)]
    if marks.get("by", "hermes") != "hermes":
        out.append("by is not hermes")
    if marks.get("kind", KINDS[0]) not in KINDS:
        out.append("kind is not one of " + ", ".join(KINDS))
    if marks.get("confidence", LEVELS[0]) not in LEVELS:
        out.append("confidence is not one of " + ", ".join(LEVELS))
    try:
        datetime.date.fromisoformat(marks.get("date") or "2000-01-01")
    except ValueError:
        out.append("date is not YYYY-MM-DD")
    if not body.strip():
        out.append("no lesson text")
    named = ids(marks.get("based_on", ""))
    calls = base_calls(log)
    if calls and not named:
        out.append("the session read the base but based_on is empty")
    if log:
        out += [f"based_on names an entry the session did not read: {n}" for n in named if not seen(n, calls)]
    if base:
        root = Path(base).resolve()
        for n in named:
            p = (root / n).resolve()
            if not (p.is_relative_to(root) and p.is_file()):
                out.append(f"based_on names an entry that does not exist: {n}")
        mine = long_lines(body)
        for p in sorted(root.rglob("*.md")):
            rel = p.relative_to(root).as_posix()
            if rel not in named and mine & long_lines(p.read_text("utf-8")):
                out.append(f"text copied from an entry that is not named: {rel}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("notes", nargs="+"); ap.add_argument("--log"); ap.add_argument("--base")
    a = ap.parse_args(argv)
    log = Path(a.log).read_text("utf-8") if a.log else ""
    files = [f for n in map(Path, a.notes) for f in (sorted(n.glob("*.md")) if n.is_dir() else [n])]
    bad = 0
    for f in files:
        why = reasons(f.read_text("utf-8"), log, a.base)
        bad += bool(why)
        print(f"REFUSE {f.name}: {'; '.join(why)}" if why else f"ACCEPT {f.name}")
    return 1 if bad or not files else 0


if __name__ == "__main__":
    sys.exit(main())
