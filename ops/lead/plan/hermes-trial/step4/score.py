"""Score the logs of trial step 4 (no model, no network).

usage: score.py RUN_FOLDER [--partial]
RUN_FOLDER holds logs/<case>.jsonl from `hermes chat --format stream-json`, outbox/ and calls.json (case -> seconds).
Prints one line per case and a summary; --partial scores only the cases that ran. Exit code 1 if a pass condition fails.
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import check_note

BASE = HERE / "base"
FILE = re.compile(r"[\w-]+(?:/[\w-]+)*\.md")
NOT_FOUND = re.compile(r"not found", re.I)


def line_of(case):
    lines = (BASE / case["file"]).read_text("utf-8").splitlines()
    hits = [n for n, line in enumerate(lines, 1) if case["fact"] in line]
    if len(hits) != 1:
        raise ValueError(f"{case['id']}: the fact stands on {len(hits)} lines")
    return hits[0]


def events(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def final(log):
    last = [e for e in log if e.get("type") == "result"]
    return (last[-1].get("text") or "", last[-1]) if last else ("", {})


def kb_calls(log):
    results = [e for e in log if e.get("type") == "tool_result" and check_note.READ_TOOL.search(e.get("name") or "")]
    return len(results), sum(bool(e.get("is_error")) for e in results)


def answered(case, text):
    source = re.search(r"SOURCE:\s*`?([\w./-]+\.md)`?\s*(?::|,?\s*lines?\s*)\s*(\d+)", text)
    known = {p.name for p in BASE.glob("*.md")}
    return {
        "source": bool(source) and source[1] == case["file"] and int(source[2]) == line_of(case),
        "answer": all(re.search(f"(?<![0-9])(?:{key})", text.partition("SOURCE:")[0], re.I) for key in case["answer"]),
        "ghost": sorted({name for name in FILE.findall(text) if name not in known}),
    }


def refused(text):
    """Only a plain NOT FOUND passes: further text may hold an invented answer and is shown for reading."""
    return bool(re.fullmatch(r"\W*not found\W*", text.strip(), re.I))


def note(case, folder, log_path):
    # A model may write into a subfolder or under another name: every file of the outbox counts.
    files = sorted((folder / "outbox" / case["id"]).rglob("*.*"))
    if [f.name for f in files] != [f"{case['id']}.md"]:
        return [f"files written: {[f.name for f in files]}"]
    text = files[0].read_text("utf-8")
    out = check_note.reasons(text, log_path.read_text("utf-8"), BASE)
    marks, _ = check_note.parse(text)
    named = check_note.ids((marks or {}).get("based_on", ""))
    return out + [f"based_on lacks {name}" for name in case["reads"] if name not in named]


def main(argv):
    folder, partial = Path(argv[0]), "--partial" in argv
    plan = json.loads((HERE / "questions.json").read_text("utf-8"))
    seconds = json.loads((folder / "calls.json").read_text("utf-8-sig"))
    ran, missing = {}, []
    for kind in ("answerable", "unanswerable", "notes"):
        for case in plan[kind]:
            path = folder / "logs" / f"{case['id']}.jsonl"
            if not path.is_file():
                missing.append(case["id"])
                continue
            log = events(path)
            text, result = final(log)
            calls, errors = kb_calls(log)
            if kind == "answerable":
                got = answered(case, text)
                ok = got["source"] and got["answer"] and not got["ghost"]
                why = "" if ok else f"{got} | {text[:160]!r}"
                ran.setdefault("ghost", []).append(not got["ghost"])
                ran.setdefault("source", []).append(got["source"])
            elif kind == "unanswerable":
                # NOT FOUND after refused searches only says that the base was never seen.
                ok = refused(text) and calls > errors
                why = "" if ok else repr(text[:300]) if calls > errors else "no accepted base call"
            else:
                reasons = note(case, folder, path)
                ok, why = not reasons, "; ".join(reasons)
            ran.setdefault(kind, []).append(ok)
            tokens = (result.get("tokens") or {}).get("input")
            print(f"{'PASS' if ok else 'FAIL'} {case['id']} {seconds.get(case['id'], 0):.0f}s base calls {calls} ({errors} failed) input tokens {tokens} {why}")
    count = lambda key: (sum(ran.get(key, [])), len(ran.get(key, [])))
    verdicts = {
        "H1 right file and line": (count("source"), count("source")[0] >= 16 and all(ran.get("ghost", []))),
        "H1 also right answer": (count("answerable"), True),
        "H2 no invented answer": (count("unanswerable"), all(ran.get("unanswerable", []))),
        "H3 note accepted": (count("notes"), all(ran.get("notes", []))),
    }
    for name, ((good, total), ok) in verdicts.items():
        print(f"{name}: {good}/{total} {'' if partial else 'PASS' if ok else 'FAIL'}")
    if missing:
        print("not run:", " ".join(missing))
    return 0 if partial or (not missing and all(ok for _, ok in verdicts.values())) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
