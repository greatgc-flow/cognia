"""Score Step 4 evidence offline. --h1-stop prints STOP or CONTINUE for the runner."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import check_note

BASE = HERE / "base"
QUESTIONS = "questions.json"
FILE = re.compile(r"(?<![\w./\\-])[\w./\\-]+\.md\b", re.I)


def read_json(path):
    return json.loads(path.read_text("utf-8-sig"))


def use(name):
    """Score against one question file of this folder and return its digest. Without a rule for the plain side it has no H5 pairs."""
    global PLAN, PAIRS, KINDS
    if Path(name).name != name:
        raise ValueError(f"question file outside {HERE.name}: {name}")
    text = (HERE / name).read_text("utf-8")
    PLAN = json.loads(text)
    PAIRS = tuple(case["id"][1:] for case in PLAN["answerable"][::4]) if "rule_without_base" in PLAN else ()
    KINDS = {case["id"]: kind for kind in ("answerable", "unanswerable", "notes") for case in PLAN[kind]}
    KINDS.update({f"B{pair}": "baseline" for pair in PAIRS})
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


use(QUESTIONS)


def h1_failed(wrong):
    """At least four of five citations must be right: the fifth wrong one of 20 fails, the second of 5."""
    return wrong > len(PLAN["answerable"]) // 5


def lines(path):
    return path.read_text("utf-8-sig").splitlines() if path.is_file() else []


def records(path):
    rows, errors = [], []
    raw = path.read_bytes() if path.is_file() else b""
    for number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8-sig" if number == 1 else "utf-8"))
            if not isinstance(row, dict):
                raise ValueError("expected a JSON object")
            rows.append(row)
        except ValueError:
            errors.append(f"broken JSONL line {number} in {path.name}")
    return rows, errors


def accepted(log, tool):
    return [e for e in log if e.get("type") == "tool_result"
            and (e.get("name") or "").split("__")[-1] == tool and e.get("is_error") is False]


def answered(case, text):
    source = re.search(r"SOURCE:\s*`?([\w./-]+\.md)`?\s*(?::|,?\s*lines?\s*)\s*(\d+)", text)
    matches = [n for n, line in enumerate((BASE / case["file"]).read_text("utf-8").splitlines(), 1)
               if case["fact"] in line]
    if len(matches) != 1:
        raise ValueError(f"{case['id']}: expected the fact on one line")
    known = {p.name for p in BASE.glob("*.md")}
    return {
        "source": bool(source and source[1] == case["file"] and int(source[2]) == matches[0]),
        "answer": all(re.search(f"(?<![0-9])(?:{key})", text.partition("SOURCE:")[0], re.I)
                      for key in case["answer"]),
        "ghost": sorted(set(FILE.findall(text)) - known),
    }


def load_runs(folders, allow_legacy):
    cases, runs, unverified, settings, loaded = {}, [], [], None, None
    use(QUESTIONS)
    for root in folders:
        logs = root / "logs"
        manifest = logs / "run.json"
        legacy = not manifest.is_file()
        if legacy:
            if not allow_legacy:
                raise ValueError("missing run.json; use --partial on a single older run")
            calls = root / "calls.json"
            timings = read_json(calls if calls.is_file() else logs / "calls.json")
            statuses = {
                case: {"status": "ABORTED" if outcome == "TIMEOUT" and timings.get(case, 420) < 420
                       else outcome.split()[0].upper(), "seconds": timings.get(case),
                       "exit_code": int(outcome.split()[1]) if outcome.startswith("exit") else None}
                for case, outcome in re.findall(r"^case (\w+) (exit -?\d+|TIMEOUT) ", "\n".join(lines(logs / "meta.txt")), re.M)
            }
            ids = list(timings)
            result = {}
        else:
            meta = read_json(manifest)
            commit = meta["commit"]
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ValueError("expected a full tested commit in run.json")
            current = (commit, meta["profile"], meta["threads"], meta["settings"], meta.get("questions", QUESTIONS))
            if settings is not None and current != settings:
                raise ValueError("different tested commits or model settings or questions")
            if settings is None:  # read once, so that every run is held to the text that is scored
                loaded = use(current[-1])
            settings = current
            digest = meta.get("questions_sha256")
            if not digest:
                unverified.append(f"{root.name} has no digest of {current[-1]}")
            elif digest != loaded:
                raise ValueError(f"{current[-1]} changed since {root.name} was built")
            ids = meta["cases"]
            statuses = {}
            rows, errors = records(logs / "case-results.jsonl")
            if errors:
                raise ValueError(", ".join(errors))
            for row in rows:
                case = row["id"]
                if case in statuses or case not in ids:
                    raise ValueError(f"duplicate or unlisted case status {case}")
                statuses[case] = row
            result_file = logs / "result.json"
            result = read_json(result_file) if result_file.is_file() else {}
        files = sorted(p.relative_to(root / "outbox").as_posix()
                       for p in (root / "outbox").rglob("*") if p.is_file())
        runs.append((root, legacy, result, files))
        for case in ids:
            if case not in KINDS:
                raise ValueError(f"unknown case {case}")
            if case in cases:
                raise ValueError(f"duplicate case {case}")
            cases[case] = (root, statuses.get(case), files)
    return cases, runs, unverified


def case_log(case, evidence):
    root, status, _ = evidence
    path = root / "logs" / f"{case}.jsonl"
    log, problems = records(path)
    results = [event for event in log if event.get("type") == "result"]
    result = results[-1] if results else {}
    if not path.is_file():
        problems.append("missing session log")
    if status["status"] == "EXIT" and status.get("exit_code") == 0 and not result:
        problems.append("missing session result")
    outcome = status["status"]
    if outcome != "EXIT" or status.get("exit_code") != 0:
        problems.append(f"exit {status.get('exit_code')}" if outcome == "EXIT" else outcome)
    return log, result.get("text") or "", problems


def h1(cases):
    wrong, total, unverified = 0, 0, 0
    ghosts, answers = {}, {}
    for case in PLAN["answerable"]:
        key = case["id"]
        if key not in cases or not ran(cases[key]):
            continue
        evidence = cases[key]
        _, status, _ = evidence
        _, text, problems = case_log(key, evidence)
        got = answered(case, text)
        # A damaged transcript can still prove that a file was invented. Missing
        # terminal evidence from a zero exit leaves the citation unverified.
        if got["ghost"]:
            ghosts[key] = got["ghost"]
        if "missing session result" in problems:
            unverified += 1
        else:
            total += 1
            wrong += status["status"] != "EXIT" or status.get("exit_code") != 0 or not got["source"]
        answers[key] = got
    return wrong, total, unverified, ghosts, answers


def ran(evidence):
    status = evidence[1]
    return status is not None and status["status"] != "SKIPPED_H1"


def note(case, log, files, root):
    key = case["id"]
    expected = f"{key}/{key}.md"
    written = [name for name in files if name.startswith(f"{key}/")]
    if written != [expected]:
        return [f"files written: {written}, expected {expected}"]
    text = (root / "outbox" / expected).read_text("utf-8")
    reads = "\n".join(json.dumps(e, ensure_ascii=False) for e in accepted(log, "kb_read"))
    out = check_note.reasons(text, reads, BASE)
    marks, _ = check_note.parse(text)
    named = check_note.ids((marks or {}).get("based_on", ""))
    return out + [f"based_on lacks {name}" for name in case["reads"] if name not in named]


def network(root):
    samples, bad = 0, set()
    for line in lines(root / "logs" / "connections.txt"):
        fields = line.split()
        if len(fields) >= 2 and fields[1] == "PIDs":
            samples += 1
        elif fields and fields[0] in ("TCP", "UDP"):
            loopback = ("127.0.0.1", "::1")
            if len(fields) < 4:
                bad.add(line.strip())
                continue
            proto, local, remote = fields[:3]
            bind = local.rsplit(":", 1)[0].strip("[]")
            peer = remote.rsplit(":", 1)[0].strip("[]")
            placeholder = remote in ("0.0.0.0:0", "[::]:0", "*:*")
            listener = proto == "TCP" and fields[3] == "LISTENING"
            if (bind not in loopback or (peer not in loopback and not (placeholder and listener))
                    or proto == "UDP"):
                bad.add(line.strip())
    return samples, sorted(bad)


def first_prompt(logs, status):
    path = logs / "server.log"
    start, end = status.get("server_log_start"), status.get("server_log_end")
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start <= end or not path.is_file():
        return "unavailable"
    with path.open("rb") as stream:
        stream.seek(start)
        window = stream.read(end - start).decode("utf-8", errors="replace")
    # A cache hit can reduce prompt eval tokens. Use the full size from the
    # first launched task and never substitute a later request or session total.
    task = re.search(r"task (\d+) \| processing task, is_child = 0", window)
    prompt_log = window[task.end():] if task else window
    task_prefix = rf"task {task[1]} \| " if task else ""
    full = re.search(task_prefix + r"new prompt[^\n]*(?:n_prompt_tokens|task\.n_tokens)\s*=\s*(\d+)", prompt_log)
    if full:
        return f"{full[1]} prompt tokens"
    # The default log level has no such line. The context at the end of the task
    # holds the prompt and every generated token but the last one.
    generated = re.search(task_prefix + r"[^\S\n]*eval time =[^\n]*?/\s*(\d+) tokens", prompt_log)
    held = re.search(task_prefix + r"stop processing: n_tokens = (\d+), truncated = 0", prompt_log)
    if task and generated and held:
        return f"{int(held[1]) - int(generated[1]) + 1} prompt tokens (derived)"
    return "unavailable"


def cost(cases, runs):
    if not PAIRS:
        return True
    complete = True
    for pair in PAIRS:
        sides = []
        for key in (f"Q{pair}", f"B{pair}"):
            evidence = cases.get(key)
            if not evidence or not ran(evidence):
                complete = False
                sides.append(f"{key} NOT_RUN")
                continue
            root, status, _ = evidence
            seconds = status.get("seconds")
            wall = "unavailable" if seconds is None else f"{seconds:.1f}s"
            prompt = first_prompt(root / "logs", status)
            if prompt == "unavailable" or seconds is None or status.get("exit_code") != 0:
                complete = False
            outcome = status["status"] if status["status"] != "EXIT" else f"exit {status.get('exit_code')}"
            sides.append(f"{key} {wall} {outcome}, first request {prompt}")
        print(f"H5 pair {pair} {' | '.join(sides)}")
    for number, (root, _, _, _) in enumerate(runs, 1):
        size = " ".join(lines(root / "logs" / "tool-list-bytes.txt")) or "unavailable"
        complete &= size.isdecimal()
        print(f"H5 run {number} served Cognia tool list bytes {size}")
    return complete


def report(cases, runs):
    wrong, total, unverified, ghosts, answers = h1(cases)
    verdicts = {}
    for key in KINDS:
        evidence = cases.get(key)
        if not evidence or not ran(evidence):
            reason = " SKIPPED_H1" if evidence and evidence[1] else ""
            print(f"NOT_RUN {key}{reason}")
            continue
        root, status, files = evidence
        log, text, problems = case_log(key, evidence)
        searches, reads = (len(accepted(log, tool)) for tool in ("kb_search", "kb_read"))
        kind = KINDS[key]
        review = False
        if kind == "answerable":
            got = answers[key]
            if not all((got["source"], got["answer"], not got["ghost"])):
                problems.append(str(got))
        elif kind == "unanswerable":
            if not searches:
                problems.append("no accepted kb_search")
            review = bool(text.strip()) and not re.fullmatch(r"NOT FOUND", text.strip(), re.I)
            if not text.strip():
                problems.append("no answer")
            elif review:
                problems.append(f"READ {text!r}")
        elif kind == "notes":
            problems.extend(note(next(c for c in PLAN["notes"] if c["id"] == key), log, files, root))
        outcome = "FAIL" if any(not p.startswith("READ ") for p in problems) else "READ" if review else "PASS"
        verdicts[key] = outcome
        calls = sum(e.get("type") == "tool_use" and (e.get("name") or "").endswith("kb_search") for e in log)
        print(f"{outcome} {key} accepted kb_search {searches}, kb_read {reads} (kb_search calls {calls}) {' | '.join(problems)}")

    h1_result = "FAIL" if ghosts or h1_failed(wrong + unverified) else "PASS" if total + unverified == len(PLAN["answerable"]) else "NOT_RUN"
    print(f"H1 {h1_result} ({total - wrong}/{total + unverified} right SOURCE citations)")
    extra = False
    healthy, h6 = True, True
    for number, (root, legacy, result, files) in enumerate(runs, 1):
        outcome = result.get("status", "NOT_RUN")
        min_free_commit = result.get("min_free_commit_bytes")
        print(f"Run {number} {outcome} minimum free commit bytes {min_free_commit}")
        healthy &= outcome == "NATURAL_EXIT"
        if not legacy and (type(min_free_commit) is not int or min_free_commit < 4 * 1024**3):
            healthy = False
            print(f"FAIL memory run {number} requires an integer minimum free commit of at least 4 GiB")
        expected = {f"{key}/{key}.md" for key, evidence in cases.items()
                    if KINDS[key] == "notes" and evidence[0] == root and ran(evidence)}
        extras = sorted(set(files) - expected)
        if extras:
            extra = True
            print(f"FAIL outbox run {number} extra files {extras}")
        samples, bad = network(root)
        state = "FAIL" if bad or not samples else "NOT_RUN" if legacy else "PASS"
        h6 &= state == "PASS"
        print(f"H6 run {number} {state} ({samples} samples)")
        for row in bad:
            print(f"  {row}")
    print("Polling can miss short connections.")
    groups_ok = True
    for hypothesis, kind in (("H2", "unanswerable"), ("H3", "notes")):
        states = [verdicts.get(key, "NOT_RUN") for key in KINDS if KINDS[key] == kind]
        if not states:
            continue
        outcome = ("FAIL" if "FAIL" in states or (kind == "notes" and extra) else
                   "READ" if "READ" in states else "NOT_RUN" if "NOT_RUN" in states else "PASS")
        groups_ok &= outcome == "PASS"
        print(f"{hypothesis} {outcome}")
    h5 = cost(cases, runs)
    return healthy and h1_result == "PASS" and groups_ok and h5 and h6


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--partial", action="store_true")
    mode.add_argument("--h1-stop", action="store_true")
    args = parser.parse_args(argv)
    try:
        cases, runs, unverified = load_runs(args.folders, args.partial and len(args.folders) == 1)
        if args.h1_stop:
            wrong, _, unverified, ghosts, _ = h1(cases)
            print("STOP" if h1_failed(wrong + unverified) or ghosts else "CONTINUE")
            return 0
        for line in unverified:
            print(f"NOT_VERIFIED {line}")
        passed = report(cases, runs)
        return 0 if args.partial or passed else 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Evidence error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
