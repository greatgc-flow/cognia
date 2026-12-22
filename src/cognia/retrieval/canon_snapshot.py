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
    item: re.Pattern[str]
    marker: re.Pattern[str]


@dataclass(frozen=True)
class LocatorRules:
    version: str
    rules: tuple[LocatorRule, ...]
    sha256: str | None


NO_RULES = LocatorRules("none", (), None)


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
_DIGITS = re.compile(r"[0-9]+")
_NUM = r"(?:0|[1-9][0-9]*)"
_LINE_ITEM = re.compile(rf"({_NUM})(?:[-\u2013]({_NUM}))?")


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


def load_allowlist(path: Path, *, recipient: str = "cloud") -> Allowlist:
    if recipient not in ("cloud", "local"):
        raise ValueError("recipient must be 'cloud' or 'local'")
    try:
        data = path.read_bytes()
    except OSError:
        raise _allowlist_invalid() from None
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
    if not isinstance(obj, dict) or set(obj) != {"rules_version", "rules"}:
        raise invalid("fields")
    version, raw_rules = obj["rules_version"], obj["rules"]
    if not isinstance(version, str) or not 1 <= len(version) <= 64:
        raise invalid("field rules_version")
    if not isinstance(raw_rules, list) or len(raw_rules) > 8:
        raise invalid("field rules")
    rules: list[LocatorRule] = []
    for n, raw in enumerate(raw_rules, 1):
        if not isinstance(raw, dict) or set(raw) != {"item", "marker"}:
            raise invalid(f"rule {n}")
        compiled: list[re.Pattern[str]] = []
        for field in ("item", "marker"):
            src = raw[field]
            if not isinstance(src, str):
                raise invalid(f"rule {n} field {field}")
            try:
                pat = re.compile(src)
            except re.error:
                raise invalid(f"rule {n} field {field}") from None
            if pat.groups != 1:
                raise invalid(f"rule {n} field {field}")
            compiled.append(pat)
        rules.append(LocatorRule(compiled[0], compiled[1]))
    return LocatorRules(version, tuple(rules), _sha(data))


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


def _key_equal(a: str, b: str) -> bool:
    if _DIGITS.fullmatch(a) and _DIGITS.fullmatch(b):
        return int(a) == int(b)
    return a == b


def _passage(entry: Entry, ref: str, first: int, last: int) -> Passage:
    if first == 0:  # empty text
        return Passage(ref, entry.id, entry.path, entry.role, 0, 0, 0, 0, "")
    start, end = entry.spans[first - 1][0], entry.spans[last - 1][1]
    return Passage(
        ref, entry.id, entry.path, entry.role, first, last, start, end,
        entry.raw[start:end].decode("utf-8"),
    )  # fmt: skip


def _resolve_marker(entry: Entry, ref: str, item: str, rules: LocatorRules) -> Passage | Unresolved:
    fail = Unresolved(ref, "unresolved_locator")
    matched = [r for r in rules.rules if r.item.fullmatch(item)]
    if len(matched) != 1:
        return fail
    rule = matched[0]
    key = rule.item.fullmatch(item)
    assert key is not None
    wanted = key.group(1)
    marker_lines: list[int] = []
    hits: list[int] = []
    for n, (s, e) in enumerate(entry.spans, 1):
        m = rule.marker.match(entry.raw[s:e].decode("utf-8"))
        if m is None:
            continue
        marker_lines.append(n)
        found = m.group(1)
        if found is not None and _key_equal(found, wanted):
            hits.append(n)
    if len(hits) != 1:
        return fail
    first = hits[0]
    later = [n for n in marker_lines if n > first]
    last = later[0] - 1 if later else len(entry.spans)
    return _passage(entry, ref, first, last)


def resolve(
    snapshot: Snapshot, ref: str, rules: LocatorRules = NO_RULES
) -> tuple[Passage | Unresolved, ...]:
    ident, sep, items = ref.partition(":")
    if not ident:
        return (Unresolved(ref, "unresolved_locator"),)
    if ident in snapshot.hidden:
        return (Unresolved(ref, snapshot.hidden[ident]),)
    entry = snapshot.entries.get(ident)
    if entry is None:
        return (Unresolved(ref, "absent"),)
    count = len(entry.spans)
    if not sep:
        return (_passage(entry, ident, 1 if count else 0, count),)
    out: list[Passage | Unresolved] = []
    for part in re.split(r"[,\u00b7]", items):
        item = part.strip(" ")
        sub = f"{ident}:{item}"
        m = _LINE_ITEM.fullmatch(item)
        if m is None:
            out.append(_resolve_marker(entry, sub, item, rules))
            continue
        first = int(m.group(1))
        last = int(m.group(2)) if m.group(2) is not None else first
        if first < 1 or last < first or last > count:
            out.append(Unresolved(sub, "line_out_of_range"))
        else:
            out.append(_passage(entry, sub, first, last))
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
