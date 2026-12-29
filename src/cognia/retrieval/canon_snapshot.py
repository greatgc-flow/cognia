"""External canon snapshot reader: strict, read-only, all-or-nothing.

Cognia never writes to the canon. Files are opened only with `Path.read_bytes()`.
A refusal names a line and a field, never a value.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class SnapshotRefused(Exception):
    code: str
    detail: str

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Allowlist:
    version: str
    commit: str
    recipient: str
    ids: frozenset[str]
    sha256: str


@dataclass(frozen=True)
class Entry:
    id: str
    path: str
    role: str
    raw: bytes
    spans: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Snapshot:
    commit: str
    schema: str
    allowlist: Allowlist
    entries: Mapping[str, Entry]
    hidden: Mapping[str, str]
    withheld_documents: int


@dataclass(frozen=True)
class LocatorRule:
    prefix: str
    marker: re.Pattern[str]


@dataclass(frozen=True)
class LocatorRules:
    version: str
    start: re.Pattern[str] | None
    rules: tuple[LocatorRule, ...]
    sha256: str | None


NO_RULES = LocatorRules("none", None, (), None)


@dataclass(frozen=True)
class Passage:
    ref: str
    entry_id: str
    path: str
    role: str
    first_line: int
    last_line: int
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Unresolved:
    ref: str
    code: str


@dataclass(frozen=True)
class EvidenceReceipt:
    commit: str
    exit_code: int
    passed: bool
    report_sha256: str


_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SCHEMA = re.compile(r"([0-9]+)\.([0-9]+)")
_SHORT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ROLES = frozenset({"entry_index", "core_rules", "content"})
_BOM = b"\xef\xbb\xbf"
_HEADER_FIELDS = frozenset(
    {"record", "schema", "snapshot", "synthetic", "withheld_documents", "record_count", "body_sha256"}
)
_ENTRY_FIELDS = frozenset({"record", "id", "path", "role", "sha256", "text"})
_WITHHELD_FIELDS = frozenset({"record", "id"})
_SEP = re.compile(r" *[,\u00b7] *")
_KEY = re.compile(r"[0-9]{1,9}")
_ASCII_DIGITS = "0123456789"
_PREFIX_FORBIDDEN = frozenset(",\u00b7\u2013;:[]")
_RUN_STOP = frozenset(",\u00b7;|[](){}")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _no_dup(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _name_ok(value: Any) -> bool:
    """Entry `id` and `path` rule: relative POSIX, case-exact, no control characters."""
    if not isinstance(value, str) or not 1 <= len(value) <= 255:
        return False
    if value.startswith("/") or "\\" in value or ":" in value:
        return False
    if any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F for c in value):
        return False
    return all(seg not in ("", ".", "..") for seg in value.split("/"))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bad(line: int, field: str | None = None, code: str = "RECORD_INVALID") -> SnapshotRefused:
    return SnapshotRefused(code, f"line {line}" + (f" field {field}" if field else ""))


def _parse_line(text: str, line: int) -> dict[str, Any]:
    try:
        obj = json.loads(text, object_pairs_hook=_no_dup)
    except (ValueError, RecursionError):
        raise _bad(line) from None
    if not isinstance(obj, dict):
        raise _bad(line)
    return obj


# ---- allowlist ------------------------------------------------------------


def _allowlist_invalid(detail: str = "file") -> SnapshotRefused:
    return SnapshotRefused("ALLOWLIST_INVALID", detail)


def _check_recipient(recipient: str) -> None:
    if recipient not in ("cloud", "local"):
        raise ValueError("recipient must be 'cloud' or 'local'")


def load_allowlist(path: Path, *, recipient: str = "cloud") -> Allowlist:
    _check_recipient(recipient)
    try:
        data = path.read_bytes()
    except OSError:
        raise _allowlist_invalid() from None
    return parse_allowlist(data, recipient=recipient)


def parse_allowlist(data: bytes, *, recipient: str = "cloud") -> Allowlist:
    """Internal: `load_allowlist` on bytes already read. The loader is the supported interface."""
    _check_recipient(recipient)
    if data.startswith(_BOM):
        raise _allowlist_invalid()
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_no_dup)
    except (ValueError, RecursionError):
        raise _allowlist_invalid() from None
    if not isinstance(obj, dict):
        raise _allowlist_invalid()
    if set(obj) != {"allowlist_version", "commit", "recipient", "ids"}:
        raise _allowlist_invalid("fields")
    version, commit, listed, ids = obj["allowlist_version"], obj["commit"], obj["recipient"], obj["ids"]
    if not isinstance(version, str) or not 1 <= len(version) <= 64:
        raise _allowlist_invalid("field allowlist_version")
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise _allowlist_invalid("field commit")
    if listed not in ("any", "local"):
        raise _allowlist_invalid("field recipient")
    if not isinstance(ids, list) or not all(_name_ok(i) for i in ids) or len(set(ids)) != len(ids):
        raise _allowlist_invalid("field ids")
    if listed == "local" and recipient != "local":
        raise SnapshotRefused("RECIPIENT_NOT_ALLOWED", "allowlist vs server")
    return Allowlist(version, commit, listed, frozenset(ids), _sha(data))


# ---- locator rules --------------------------------------------------------


def load_locator_rules(path: Path) -> LocatorRules:
    def invalid(detail: str = "file") -> SnapshotRefused:
        return SnapshotRefused("LOCATOR_RULES_INVALID", detail)

    try:
        data = path.read_bytes()
    except OSError:
        raise invalid() from None
    if data.startswith(_BOM):
        raise invalid()
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_no_dup)
    except (ValueError, RecursionError):
        raise invalid() from None
    if not isinstance(obj, dict) or set(obj) != {"rules_version", "source_id", "rules"}:
        raise invalid("fields")
    version, source, raw_rules = obj["rules_version"], obj["source_id"], obj["rules"]
    if not isinstance(version, str) or not 1 <= len(version) <= 64:
        raise invalid("field rules_version")
    if not isinstance(source, str):
        raise invalid("field source_id")
    try:
        source_pat = re.compile(source)
    except re.error:
        raise invalid("field source_id") from None
    if source_pat.groups != 0 or source_pat.search("") is not None:
        raise invalid("field source_id")
    if not isinstance(raw_rules, list) or len(raw_rules) > 8:
        raise invalid("field rules")
    rules: list[LocatorRule] = []
    for n, raw in enumerate(raw_rules, 1):
        if not isinstance(raw, dict) or set(raw) != {"prefix", "marker"}:
            raise invalid(f"rule {n}")
        prefix, src = raw["prefix"], raw["marker"]
        if (
            not isinstance(prefix, str)
            or not 1 <= len(prefix) <= 16
            or any(c.isspace() or c.isdigit() or c in _PREFIX_FORBIDDEN for c in prefix)
            or any(r.prefix == prefix for r in rules)
        ):
            raise invalid(f"rule {n} field prefix")
        if not isinstance(src, str):
            raise invalid(f"rule {n} field marker")
        try:
            marker = re.compile(src)
        except re.error:
            raise invalid(f"rule {n} field marker") from None
        if marker.groups != 1:
            raise invalid(f"rule {n} field marker")
        rules.append(LocatorRule(prefix, marker))
    kinds = "|".join(re.escape(p) for p in sorted((r.prefix for r in rules), key=len, reverse=True))
    lead = f"(?:{kinds})?" if kinds else ""
    try:
        start = re.compile(f"(?:{source}):(?={lead}[0-9])")
    except re.error:
        raise invalid("field source_id") from None
    return LocatorRules(version, start, tuple(rules), _sha(data))


# ---- lines ----------------------------------------------------------------


def line_spans(raw: bytes) -> tuple[tuple[int, int], ...]:
    """Half-open byte spans of lines; LF and CRLF are breaks, a lone CR is text."""
    spans: list[tuple[int, int]] = []
    start = 0
    while True:
        i = raw.find(b"\n", start)
        if i < 0:
            break
        end = i - 1 if i > start and raw[i - 1] == 13 else i
        spans.append((start, end))
        start = i + 1
    if start < len(raw):
        spans.append((start, len(raw)))
    return tuple(spans)


# ---- snapshot -------------------------------------------------------------


def _validate_header(head: dict[str, Any]) -> tuple[str, int]:
    if head.get("record") != "header":
        raise _bad(1, "record")
    schema = head.get("schema")
    m = _SCHEMA.fullmatch(schema) if isinstance(schema, str) else None
    if m is None:
        raise _bad(1, "schema")
    if int(m.group(1)) != 1:
        raise SnapshotRefused("SCHEMA_UNSUPPORTED", "line 1 field schema")
    minor = int(m.group(2))
    missing = _HEADER_FIELDS - set(head)
    if missing:
        raise _bad(1, sorted(missing)[0])
    if minor == 0 and set(head) - _HEADER_FIELDS:
        raise _bad(1)
    snap = head["snapshot"]
    if not isinstance(snap, str) or not _COMMIT.fullmatch(snap):
        raise _bad(1, "snapshot")
    if not isinstance(head["synthetic"], bool):
        raise _bad(1, "synthetic")
    for field in ("withheld_documents", "record_count"):
        if not _is_int(head[field]) or head[field] < 0:
            raise _bad(1, field)
    body = head["body_sha256"]
    if not isinstance(body, str) or not _HEX64.fullmatch(body):
        raise _bad(1, "body_sha256")
    return schema, minor


def _entry_record(rec: dict[str, Any], line: int, minor: int) -> tuple[Entry, str]:
    if minor == 0 and set(rec) - _ENTRY_FIELDS:
        raise _bad(line)
    missing = _ENTRY_FIELDS - set(rec)
    if missing:
        raise _bad(line, sorted(missing)[0])
    if not _name_ok(rec["id"]):
        raise _bad(line, "id")
    if not _name_ok(rec["path"]):
        raise _bad(line, "path")
    if not isinstance(rec["role"], str) or rec["role"] not in _ROLES:
        raise _bad(line, "role")
    digest = rec["sha256"]
    if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
        raise _bad(line, "sha256")
    text = rec["text"]
    if not isinstance(text, str):
        raise _bad(line, "text")
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        raise _bad(line, "text", "ENCODING_INVALID") from None
    if _sha(raw) != digest:
        raise _bad(line, "sha256", "ENTRY_HASH_MISMATCH")
    return Entry(rec["id"], rec["path"], rec["role"], raw, line_spans(raw)), rec["id"]


def load_snapshot(path: Path, allowlist: Allowlist, *, echo: str | None = None) -> Snapshot:
    try:
        data = path.read_bytes()
    except OSError:
        raise SnapshotRefused("SNAPSHOT_UNAVAILABLE", "file") from None
    return parse_snapshot(data, allowlist, echo=echo)


def parse_snapshot(data: bytes, allowlist: Allowlist, *, echo: str | None = None) -> Snapshot:
    """Internal: `load_snapshot` on bytes already read. The loader is the supported interface."""
    if data.startswith(_BOM):
        raise SnapshotRefused("ENCODING_INVALID", "line 1")
    cut = data.find(b"\n")
    if cut < 0:
        raise _bad(1)
    try:
        head_text = data[:cut].decode("utf-8")
    except UnicodeDecodeError:
        raise SnapshotRefused("ENCODING_INVALID", "line 1") from None
    head = _parse_line(head_text, 1)
    schema, minor = _validate_header(head)
    if head["synthetic"] is not True:
        raise SnapshotRefused("NOT_SYNTHETIC", "line 1 field synthetic")
    commit: str = head["snapshot"]
    if commit != allowlist.commit:
        raise SnapshotRefused("SNAPSHOT_STALE", "header vs allowlist")
    if echo is not None and echo != commit:
        raise SnapshotRefused("SNAPSHOT_STALE", "header vs request")

    body = data[cut + 1 :]
    if _sha(body) != head["body_sha256"]:
        raise SnapshotRefused("DIGEST_MISMATCH", "file")
    if body and not body.endswith(b"\n"):
        raise SnapshotRefused("RECORD_INVALID", "file")
    lines = body.split(b"\n")[:-1] if body else []
    if len(lines) != head["record_count"]:
        raise SnapshotRefused("DIGEST_MISMATCH", "file")

    entries: dict[str, Entry] = {}
    hidden: dict[str, str] = {}
    seen: set[str] = set()
    for n, line_bytes in enumerate(lines, 2):
        try:
            text = line_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise SnapshotRefused("ENCODING_INVALID", f"line {n}") from None
        rec = _parse_line(text, n)
        kind = rec.get("record")
        if kind == "entry":
            entry, rid = _entry_record(rec, n, minor)
            if rid in seen:
                raise _bad(n, "id", "DUPLICATE_ID")
            seen.add(rid)
            if rid in allowlist.ids:
                entries[rid] = entry
            else:
                hidden[rid] = "not_allowed"
        elif kind == "withheld":
            if set(rec) != _WITHHELD_FIELDS:
                raise _bad(n)
            wid = rec["id"]
            if not isinstance(wid, str) or not _SHORT_ID.fullmatch(wid):
                raise _bad(n, "id")
            if wid in seen:
                raise _bad(n, "id", "DUPLICATE_ID")
            seen.add(wid)
            hidden[wid] = "withheld"
        elif minor == 0 or not isinstance(kind, str):
            raise _bad(n, "record")
    return Snapshot(
        commit,
        schema,
        allowlist,
        types.MappingProxyType(entries),
        types.MappingProxyType(hidden),
        head["withheld_documents"],
    )


# ---- resolve --------------------------------------------------------------


def _passage(entry: Entry, ref: str, first: int, last: int) -> Passage:
    if first == 0:  # empty text
        return Passage(ref, entry.id, entry.path, entry.role, 0, 0, 0, 0, "")
    start, end = entry.spans[first - 1][0], entry.spans[last - 1][1]
    return Passage(
        ref, entry.id, entry.path, entry.role, first, last, start, end,
        entry.raw[start:end].decode("utf-8"),
    )  # fmt: skip


@dataclass(frozen=True)
class _Item:
    ref: str  # as written; an inherited prefix is written out
    rule: int | None  # index of the rule whose prefix applies; None = lines
    first: str
    last: str | None
    mixed: bool  # the end of a range names another kind


@dataclass(frozen=True)
class _Scan:
    items: tuple[_Item, ...]
    end: int  # end of the last item read
    stop: int  # where reading stopped, after any separator
    rejected: bool  # a later bare item was started and not read


def _digits_end(s: str, i: int) -> int:
    while i < len(s) and s[i] in _ASCII_DIGITS:
        i += 1
    return i


def _prefix_at(s: str, i: int, rules: LocatorRules) -> int | None:
    best: int | None = None
    for n, rule in enumerate(rules.rules):
        if s.startswith(rule.prefix, i) and (
            best is None or len(rule.prefix) > len(rules.rules[best].prefix)
        ):
            best = n
    return best


def _read_item(
    s: str, pos: int, rules: LocatorRules, *, first: bool, inherited: int | None
) -> tuple[_Item, int, bool] | None:
    """Read one item at `pos`: (item, end, rejected), or None if no item starts here."""
    own = _prefix_at(s, pos, rules)
    i = pos + len(rules.rules[own].prefix) if own is not None else pos
    j = _digits_end(s, i)
    if j == i:
        return None
    rule = own if own is not None else inherited
    low, high, end, mixed = s[i:j], None, j, False
    if j < len(s) and (s[j] == "\u2013" or (first and s[j] == "-")):
        other = _prefix_at(s, j + 1, rules)
        k = j + 1 + (len(rules.rules[other].prefix) if other is not None else 0)
        m = _digits_end(s, k)
        if m > k:
            high, end = s[k:m], m
            mixed = other is not None and other != rule
    if own is None and not first:
        nxt = s[end : end + 2]
        if nxt and (
            nxt[0].isalpha()
            or nxt[0] == "%"
            or (nxt[0] in "-./:" and len(nxt) == 2 and nxt[1] in _ASCII_DIGITS)
        ):
            return _Item("", rule, low, high, mixed), end, True
    written = s[pos:end]
    if own is None and rule is not None:
        written = rules.rules[rule].prefix + written
    return _Item(written, rule, low, high, mixed), end, False


def _scan(s: str, rules: LocatorRules) -> _Scan:
    got = _read_item(s, 0, rules, first=True, inherited=None)
    if got is None:
        return _Scan((), 0, 0, False)
    item, end, _ = got
    items = [item]
    while True:
        sep = _SEP.match(s, end)
        if sep is None:
            return _Scan(tuple(items), end, end, False)
        got = _read_item(s, sep.end(), rules, first=False, inherited=items[-1].rule)
        if got is None:
            return _Scan(tuple(items), end, sep.end(), False)
        item, nxt, rejected = got
        if rejected:
            return _Scan(tuple(items), end, sep.end(), True)
        items.append(item)
        end = nxt


def _marker_passage(
    entry: Entry, ref: str, rule: LocatorRule, low: int, high: int
) -> Passage | Unresolved:
    marks: list[tuple[int, int | None]] = []
    for n, (s, e) in enumerate(entry.spans, 1):
        m = rule.marker.match(entry.raw[s:e].decode("utf-8"))
        if m is None:
            continue
        found = m.group(1)
        marks.append((n, int(found) if found is not None and _KEY.fullmatch(found) else None))
    first = [i for i, (_, key) in enumerate(marks) if key == low]
    last = [i for i, (_, key) in enumerate(marks) if key == high]
    if len(first) != 1 or len(last) != 1 or last[0] < first[0]:
        return Unresolved(ref, "unresolved_locator")
    keys = [key for _, key in marks[first[0] : last[0] + 1]]
    numbers = [k for k in keys if k is not None]
    if len(numbers) != len(keys) or any(a >= b for a, b in zip(numbers, numbers[1:], strict=False)):
        return Unresolved(ref, "unresolved_locator")
    after = last[0] + 1
    end_line = marks[after][0] - 1 if after < len(marks) else len(entry.spans)
    return _passage(entry, ref, marks[first[0]][0], end_line)


def _item_result(
    entry: Entry, ident: str, item: _Item, rules: LocatorRules
) -> Passage | Unresolved:
    ref = f"{ident}:{item.ref}"
    nums = [item.first] if item.last is None else [item.first, item.last]
    if item.mixed or any(len(n) > 9 for n in nums):
        return Unresolved(ref, "unresolved_locator")
    if item.rule is None and any(len(n) > 1 and n[0] == "0" for n in nums):
        return Unresolved(ref, "unresolved_locator")
    low = int(item.first)
    high = low if item.last is None else int(item.last)
    if high < low:
        return Unresolved(ref, "range_reversed")
    if item.rule is not None:
        return _marker_passage(entry, ref, rules.rules[item.rule], low, high)
    if low < 1 or high > len(entry.spans):
        return Unresolved(ref, "line_out_of_range")
    return _passage(entry, ref, low, high)


def _lookup(snapshot: Snapshot, ident: str) -> Entry | str:
    """The entry, or the code that refuses it; checked before any item is read."""
    if ident in snapshot.hidden:
        return snapshot.hidden[ident]
    entry = snapshot.entries.get(ident)
    return "absent" if entry is None else entry


def resolve(
    snapshot: Snapshot, ref: str, rules: LocatorRules = NO_RULES
) -> tuple[Passage | Unresolved, ...]:
    ident, sep, items = ref.partition(":")
    if not ident:
        return (Unresolved(ref, "unresolved_locator"),)
    entry = _lookup(snapshot, ident)
    if isinstance(entry, str):
        return (Unresolved(ref, entry),)
    count = len(entry.spans)
    if not sep:
        return (_passage(entry, ident, 1 if count else 0, count),)
    scan = _scan(items, rules)
    if not scan.items:
        return (Unresolved(ref, "unresolved_locator"),)
    out: list[Passage | Unresolved] = [_item_result(entry, ident, i, rules) for i in scan.items]
    rest = items[scan.stop :].strip(" ")
    if rest:
        out.append(Unresolved(f"{ident}:{rest}", "trailing_text"))
    return tuple(out)


def _suspect_run(body: str, scan: _Scan) -> str:
    """The unread run to report in prose, or "" when the rest is only prose."""
    touches = (
        scan.stop == scan.end
        and scan.end + 1 < len(body)
        and body[scan.end] in "-\u2013./:"
        and body[scan.end + 1] in _ASCII_DIGITS
    )
    if not (scan.rejected or touches):
        return ""
    stop = scan.stop
    while stop < len(body) and not body[stop].isspace() and body[stop] not in _RUN_STOP:
        stop += 1
    return body[scan.stop : stop]


def resolve_text(
    snapshot: Snapshot, text: str, rules: LocatorRules
) -> tuple[Passage | Unresolved, ...]:
    """Resolve every citation found in running text, in text order."""
    if rules.start is None:
        raise SnapshotRefused("LOCATOR_RULES_INVALID", "field source_id")
    starts = list(rules.start.finditer(text))
    out: list[Passage | Unresolved] = []
    for n, m in enumerate(starts):
        ident = m.group(0)[:-1]
        stop = starts[n + 1].start() if n + 1 < len(starts) else len(text)
        body = text[m.end() : stop]
        scan = _scan(body, rules)
        entry = _lookup(snapshot, ident)
        if isinstance(entry, str):
            written = body[: scan.end]
            out.append(Unresolved(f"{ident}:{written}" if written else ident, entry))
            continue
        out.extend(_item_result(entry, ident, i, rules) for i in scan.items)
        run = _suspect_run(body, scan)
        if run:
            out.append(Unresolved(f"{ident}:{run}", "trailing_text"))
    return tuple(out)


# ---- evidence -------------------------------------------------------------


def check_evidence(
    snapshot_commit: str, *, report: bytes, commit: str, exit_code: int
) -> EvidenceReceipt:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise SnapshotRefused("EVIDENCE_INVALID", "commit")
    if not _is_int(exit_code) or exit_code not in (0, 1):
        raise SnapshotRefused("EVIDENCE_INVALID", "exit code")
    if not report:
        raise SnapshotRefused("EVIDENCE_INVALID", "report")
    try:
        report.decode("utf-8")
    except UnicodeDecodeError:
        raise SnapshotRefused("EVIDENCE_INVALID", "report") from None
    if commit != snapshot_commit:
        raise SnapshotRefused("EVIDENCE_COMMIT_MISMATCH", "commit vs header")
    return EvidenceReceipt(commit, exit_code, exit_code == 0, _sha(report))


def _check_evidence_cli(args: argparse.Namespace) -> int:
    try:
        allowlist = load_allowlist(Path(args.allowlist), recipient=args.recipient)
        snapshot = load_snapshot(Path(args.snapshot), allowlist)
        try:
            report = Path(args.report).read_bytes()
        except OSError:
            raise SnapshotRefused("EVIDENCE_INVALID", "report") from None
        receipt = check_evidence(
            snapshot.commit, report=report, commit=args.commit, exit_code=args.exit_code
        )
    except SnapshotRefused as err:
        print(f"refused {err.code}: {err.detail}", file=sys.stderr)
        return 2
    verdict = "passed" if receipt.passed else "failed"
    print(
        f"evidence {receipt.commit[:12]} exit {receipt.exit_code} {verdict} "
        f"report_sha256:{receipt.report_sha256[:12]}"
    )
    return 0 if receipt.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="canon_snapshot")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("check-evidence")
    ev.add_argument("--snapshot", required=True)
    ev.add_argument("--allowlist", required=True)
    ev.add_argument("--report", required=True)
    ev.add_argument("--commit", required=True)
    ev.add_argument("--exit-code", required=True, type=int)
    ev.add_argument("--recipient", choices=("cloud", "local"), default="cloud")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    return _check_evidence_cli(args)


if __name__ == "__main__":
    sys.exit(main())
