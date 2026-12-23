"""Check quotes, unread lines and changed sources of a gathering run; reads only, writes nothing."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterator

LIMIT = 64 * 1024 * 1024
SHOWN = 50
FIRST_PASS = "1"
KEYS = ("code", "source_id", "line_start", "line_end", "card_id", "pass", "subject", "file",
        "record_line", "field", "now_start", "now_end", "places")
HASH = re.compile(r"[0-9a-fA-F]{64}")
ITEM = re.compile(r"[ \t]*([0-9]+)(?:[ \t]*-[ \t]*([0-9]+))?[ \t]*")
LIMITS = ("It does not judge whether a fact is true or a line was understood. "
          "A source without a recorded hash cannot be seen as changed. "
          "The first pass must be named 1.")

Record = dict[str, Any]
Finding = dict[str, Any]


class Refused(Exception):
    """Input that is not checked; the message names file, line and field, never a value."""

    def __init__(self, file: Path, line: int | None, field: str, why: str) -> None:
        where = str(file) if line is None else f"{file}:{line}"
        super().__init__(f"{where} {field}: {why}" if field else f"{where}: {why}")


# ---- parse and refuse -------------------------------------------------------------------------
def _read_limited(path: Path) -> bytes:
    """At most LIMIT + 1 bytes. In chunks: one read(LIMIT + 1) allocates 64 MiB for every file."""
    data = bytearray()
    with open(path, "rb") as handle:
        while len(data) <= LIMIT:
            chunk = handle.read(min(1 << 16, LIMIT + 1 - len(data)))
            if not chunk:
                break
            data += chunk
    return bytes(data)


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_name(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_hash(value: Any) -> bool:
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _plain_quote(quote: str) -> str:
    return quote.replace("\r\n", "\n").removesuffix("\n")


SOURCE_FIELDS: dict[str, Callable[[Any], bool]] = {"source_id": _is_name, "path": _is_name}
CARD_FIELDS: dict[str, Callable[[Any], bool]] = {
    "card_id": _is_name, "source_id": _is_str, "source_sha256": _is_hash, "line_start": _is_int,
    "line_end": _is_int, "quote": lambda v: isinstance(v, str) and v.strip() != ""}
COVERAGE_FIELDS: dict[str, Callable[[Any], bool]] = {
    "source_id": _is_str, "pass": lambda v: _is_int(v) or _is_name(v), "subject": _is_name,
    "lines_read": _is_str, "result": lambda v: v in ("cards", "none", "unread")}
COVERAGE_OPTIONAL: dict[str, Callable[[Any], bool]] = {"reason": _is_str, "source_sha256": _is_hash}


def _records(file: Path, required: dict[str, Callable[[Any], bool]],
             optional: dict[str, Callable[[Any], bool]] | None = None,
             unique: str = "") -> Iterator[tuple[int, Record]]:
    try:
        data = _read_limited(file)
    except OSError:
        raise Refused(file, None, "", "missing or unreadable") from None
    if len(data) > LIMIT:
        raise Refused(file, None, "", "over 64 MiB")
    try:
        text = data.decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError:
        raise Refused(file, None, "", "not UTF-8") from None
    seen: set[str] = set()
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            raise Refused(file, number, "", "broken JSON") from None
        if not isinstance(record, dict):
            raise Refused(file, number, "", "not an object")
        for field, fits in required.items():
            if field not in record or not fits(record[field]):
                raise Refused(file, number, field, "missing or mistyped")
        for field, fits in (optional or {}).items():
            if record.get(field) is not None and not fits(record[field]):
                raise Refused(file, number, field, "mistyped")
        if unique:
            if record[unique] in seen:
                raise Refused(file, number, unique, "doubled")
            seen.add(record[unique])
        yield number, record


def _resolve(sources_file: Path, root: str | None,
             sources: list[tuple[int, Record]]) -> list[tuple[int, str, Path]]:
    """Every path is resolved and held against the root before any source is opened."""
    base = Path(root if root is not None else sources_file.parent).resolve()
    out = []
    for number, record in sources:
        try:
            path = (base / record["path"]).resolve()
        except (OSError, ValueError, RuntimeError):
            raise Refused(sources_file, number, "path", "cannot be resolved") from None
        if not path.is_relative_to(base):
            raise Refused(sources_file, number, "path", "outside the root")
        out.append((number, record["source_id"], path))
    return out


# ---- lines and hash ---------------------------------------------------------------------------
def _read_source(path: Path) -> bytes | None:
    """The bytes (at most LIMIT + 1), or None when there is no readable regular file."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        return _read_limited(path)
    except OSError:
        return None


def _split_lines(text: str) -> list[str]:
    parts = text.split("\n")
    last = parts.pop()
    lines = [part.removesuffix("\r") for part in parts]
    if last:
        lines.append(last)
    return lines


def _finding(code: str, source_id: str, file: str, **keys: Any) -> Finding:
    out: Finding = dict.fromkeys(KEYS)
    out.update(code=code, source_id=source_id, file=file, **keys)
    return out


def _card_keys(number: int, card: Record) -> Record:
    return {"card_id": card["card_id"], "line_start": card["line_start"], "line_end": card["line_end"],
            "record_line": number}


def _record_keys(number: int, record: Record) -> Record:
    return {"pass": str(record["pass"]), "subject": record["subject"], "record_line": number}


# ---- quotes -----------------------------------------------------------------------------------
def _check_card(source_id: str, keys: Record, quote: str, text: str,
                starts: list[int]) -> Iterator[Finding]:
    """`starts[i]` is where line i+1 begins in `text`; the last entry is one past the end."""
    first, last, total = keys["line_start"], keys["line_end"], len(starts) - 1
    if first < 1 or last < first or last > total:
        field = "line_start" if first < 1 or first > total else "line_end"
        yield _finding("RANGE_INVALID", source_id, "cards", field=field, **keys)
    elif text.find(quote, starts[first - 1], starts[last] - 1) >= 0:
        return
    place = text.find(quote)
    if place < 0:
        yield _finding("QUOTE_MISMATCH", source_id, "cards", field="quote", **keys)
        return
    line = text.count("\n", 0, place) + 1
    yield _finding("QUOTE_MOVED", source_id, "cards", field="quote", now_start=line,
                   now_end=line + quote.count("\n"), places=text.count(quote), **keys)


# ---- coverage ---------------------------------------------------------------------------------
def _number(digits: str) -> int:
    digits = digits.lstrip("0") or "0"
    return int(digits) if len(digits) < 19 else 10**19  # past any file; int() refuses very long text


def _ranges(lines_read: str, total: int) -> tuple[list[tuple[int, int]], bool]:
    """The ranges that count, and whether any item was invalid."""
    ranges: list[tuple[int, int]] = []
    invalid = False
    if not lines_read.strip(" \t"):
        return ranges, invalid
    for item in lines_read.split(","):
        match = ITEM.fullmatch(item)
        if match is None:
            invalid = True
            continue
        first = _number(match[1])
        last = first if match[2] is None else _number(match[2])
        if first < 1 or last < first:
            invalid = True
            continue
        if last > total:
            invalid = True
            last = total
        if first <= last:
            ranges.append((first, last))
    return ranges, invalid


def _gaps(ranges: list[tuple[int, int]], total: int) -> Iterator[tuple[int, int]]:
    next_line = 1
    for first, last in sorted(ranges):
        if first > next_line:
            yield next_line, first - 1
        next_line = max(next_line, last + 1)
    if next_line <= total:
        yield next_line, total


def check(cards_file: Path, coverage_file: Path, sources_file: Path,
          root: str | None = None) -> tuple[list[Finding], Record]:
    """All findings in output order, and the totals."""
    sources = list(_records(sources_file, SOURCE_FIELDS, unique="source_id"))
    if not sources:
        raise Refused(sources_file, None, "", "no source record")
    cards: dict[str, list[tuple[int, Record]]] = {}
    for number, card in _records(cards_file, CARD_FIELDS, unique="card_id"):
        cards.setdefault(card["source_id"], []).append((number, card))
    coverage: dict[str, list[tuple[int, Record]]] = {}
    subjects: set[str] = set()
    records = without_hash = 0
    for number, record in _records(coverage_file, COVERAGE_FIELDS, COVERAGE_OPTIONAL):
        coverage.setdefault(record["source_id"], []).append((number, record))
        records += 1
        without_hash += record.get("source_sha256") is None
        if str(record["pass"]) == FIRST_PASS:
            subjects.add(record["subject"])
    listed = _resolve(sources_file, root, sources)

    findings: list[Finding] = []
    known = {source_id for _, source_id, _ in listed}
    for source_id, group in cards.items():
        if source_id not in known:
            findings += [_finding("UNKNOWN_SOURCE", source_id, "cards", field="source_id", **_card_keys(n, c))
                         for n, c in group]
    for source_id, group in coverage.items():
        if source_id not in known:
            findings += [_finding("UNKNOWN_SOURCE", source_id, "coverage", field="source_id", **_record_keys(n, r))
                         for n, r in group]

    empty = line_total = 0
    for source_line, source_id, path in listed:
        data = _read_source(path)
        if data is None:
            findings.append(_finding("SOURCE_MISSING", source_id, "sources", record_line=source_line, field="path"))
            continue
        if len(data) > LIMIT:
            raise Refused(sources_file, source_line, "path", "source over 64 MiB")
        digest = hashlib.sha256(data).hexdigest()
        try:
            lines = _split_lines(data.decode("utf-8").removeprefix("\ufeff"))
        except UnicodeDecodeError:
            findings.append(_finding("SOURCE_NOT_TEXT", source_id, "sources", record_line=source_line, field="path"))
            continue
        total = len(lines)
        line_total += total
        empty += total == 0
        text = "\n".join(lines)
        starts = [0]
        for line in lines:
            starts.append(starts[-1] + len(line) + 1)

        for number, card in cards.get(source_id, []):
            keys = _card_keys(number, card)
            if card["source_sha256"].lower() != digest:
                findings.append(_finding("SOURCE_CHANGED", source_id, "cards", field="source_sha256", **keys))
            findings += _check_card(source_id, keys, _plain_quote(card["quote"]), text, starts)

        owed: dict[tuple[str, str], list[tuple[int, int]]] = {(FIRST_PASS, s): [] for s in subjects}
        if not subjects and source_id not in coverage:
            owed[FIRST_PASS, ""] = []
        for number, record in coverage.get(source_id, []):
            keys = _record_keys(number, record)
            recorded = record.get("source_sha256")
            if recorded is not None and recorded.lower() != digest:
                findings.append(_finding("SOURCE_CHANGED", source_id, "coverage", field="source_sha256", **keys))
            if record["result"] == "none" and not (record.get("reason") or "").strip():
                findings.append(_finding("REASON_MISSING", source_id, "coverage", field="reason", **keys))
            ranges, invalid = _ranges(record["lines_read"], total)
            if invalid:
                findings.append(_finding("RANGE_INVALID", source_id, "coverage", field="lines_read", **keys))
            owed.setdefault((keys["pass"], keys["subject"]), []).extend(ranges)
        for (pass_, subject), ranges in owed.items():
            findings += [_finding("UNREAD", source_id, "coverage", line_start=first, line_end=last,
                                  subject=subject, **{"pass": pass_})
                         for first, last in _gaps(ranges, total)]

    findings.sort(key=lambda f: (f["code"], f["source_id"], f["line_start"] or 0, f["card_id"] or "",
                                 f["pass"] or "", f["subject"] or "", f["file"], f["record_line"] or 0))
    totals = {"findings": len(findings), "sources": len(listed), "empty_sources": empty,
              "cards": sum(map(len, cards.values())), "coverage": records,
              "coverage_without_hash": without_hash, "first_pass_subjects": len(subjects),
              "first_pass_unread": sum(f["code"] == "UNREAD" and f["pass"] == FIRST_PASS for f in findings),
              "lines": line_total, "by_code": dict(sorted(Counter(f["code"] for f in findings).items()))}
    return findings, totals


# ---- output -----------------------------------------------------------------------------------
def _value(value: str) -> str:
    if value and not any(c.isspace() or unicodedata.category(c) in ("Cc", "Cs") for c in value):
        return value
    quoted = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in quoted)


def _text_line(f: Finding) -> str:
    parts = [f["code"], _value(f["source_id"])]
    if f["line_start"] is not None:
        parts.append(f"L{f['line_start']}-{f['line_end']}")
    if f["card_id"] is not None:
        parts.append(f"card={_value(f['card_id'])}")
    if f["pass"] is not None:
        parts.append(f"pass={_value(f['pass'])}")
    if f["subject"]:
        parts.append(f"subject={_value(f['subject'])}")
    if f["record_line"] is not None:
        parts.append(f"at={f['file']}:{f['record_line']}")
    if f["field"] is not None:
        parts.append(f"field={f['field']}")
    if f["now_start"] is not None:
        parts.append(f"now=L{f['now_start']}-{f['now_end']}")
    if f["places"] is not None:
        parts.append(f"places={f['places']}")
    return " ".join(parts)


def _render(findings: list[Finding], totals: Record, everything: bool, as_json: bool) -> bytes:
    shown = findings if everything else findings[:SHOWN]
    if as_json:
        out = json.dumps({"findings": shown, "shown": len(shown), "totals": totals}, ensure_ascii=False) + "\n"
    else:
        counts = {"findings": totals["findings"], "shown": len(shown),
                  **{k: v for k, v in totals.items() if k not in ("findings", "by_code")},
                  **totals["by_code"]}
        total = "TOTAL " + " ".join(f"{k}={v}" for k, v in counts.items())
        out = "".join(line + "\n" for line in [*map(_text_line, shown), total])
    # A lone surrogate from a JSON escape has no UTF-8 form; it is written as the escape again.
    return out.encode("utf-8", "backslashreplace")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m cognia.gather", description=LIMITS)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check", help="check quotes, unread lines and changed sources",
                                  description=LIMITS)
    for name in ("--cards", "--coverage", "--sources"):
        command.add_argument(name, required=True, type=Path, metavar="FILE", help="JSON lines file")
    command.add_argument("--root", metavar="DIR", help="source root (default: the folder of the sources file)")
    command.add_argument("--all", action="store_true", help=f"print every finding, not only {SHOWN}")
    command.add_argument("--json", action="store_true", help="print one JSON object")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Exit code: 0 no finding, 1 findings, 2 input refused."""
    args = _parser().parse_args(argv)
    try:
        findings, totals = check(args.cards, args.coverage, args.sources, args.root)
    except Refused as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 2
    sys.stdout.flush()
    sys.stdout.buffer.write(_render(findings, totals, args.all, args.json))
    sys.stdout.buffer.flush()
    return 1 if findings else 0
