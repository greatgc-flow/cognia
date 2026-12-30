"""Audit citations in selected synthetic Hermes export candidates."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Set
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from cognia.application.hermes_link_export import Item, render
from cognia.application.hermes_link_select import Selection
from cognia.retrieval.canon_snapshot import (
    LocatorRules,
    Snapshot,
    SnapshotRefused,
    Unresolved,
    load_locator_rules,
    parse_allowlist,
    parse_snapshot,
    resolve,
    resolve_text,
)

_SHORT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_NAME_CHAR = re.compile(r"[\w./-]")
_LIST_SEPARATOR = re.compile(r"[ \t]*[,·][ \t]*")
_CHAR_CLASS = r"\[(?:\\.|[^\]\\])+\]"
_SOURCE_BRANCH = rf"(?:\\.|{_CHAR_CLASS}|[^\\\[\]()|])*"
_SOURCE_CHOICES = re.compile(
    rf"(?P<boundary>\(\?<!{_CHAR_CLASS}\))?"
    rf"\(\?:(?P<choices>{_SOURCE_BRANCH}(?:\|{_SOURCE_BRANCH})*)\)"
)
_SOURCE_CHOICE = re.compile(rf"({_SOURCE_BRANCH})\|")


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


class _AuditRulesPath(Path):
    """Supply the reader with nonempty branches from a generated source-name list."""

    def read_bytes(self) -> bytes:
        data = super().read_bytes()
        try:
            fields = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            return data
        if not isinstance(fields, dict) or not isinstance(source := fields.get("source_id"), str):
            return data
        choices = _SOURCE_CHOICES.fullmatch(source)
        if choices is None:
            return data

        # Consume escapes and character classes before treating a pipe as a separator.
        branches = _SOURCE_CHOICE.findall(choices["choices"] + "|")
        nonempty = [branch for branch in branches if branch]
        if not nonempty or len(nonempty) == len(branches):
            return data
        boundary = choices["boundary"] or ""
        fields["source_id"] = rf"{boundary}(?:{'|'.join(nonempty)})"
        return json.dumps(fields).encode("utf-8")


@dataclass(frozen=True)
class AuditPlace:
    code: str
    place: int  # 1-based line of the citation in the citing entry


@dataclass(frozen=True, eq=False, repr=False)
class _Places(Mapping[str, tuple[AuditPlace, ...]]):
    _data: Mapping[str, tuple[AuditPlace, ...]]

    def __getitem__(self, key: str) -> tuple[AuditPlace, ...]:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return f"<audit places for {len(self)} entries>"


@dataclass(frozen=True)
class CitationAudit:
    findings: Mapping[str, tuple[AuditPlace, ...]]
    notes: Mapping[str, tuple[AuditPlace, ...]]


def _snapshot(selection: Selection, withheld_ids: Set[str]) -> Snapshot:
    items = [
        Item(alias, alias, item.role, item.text)
        for item in selection.items if item.id not in withheld_ids
        for alias in selection.sources[item.id].cited
    ]
    withheld = [
        alias
        for row in selection.sources.values() if row.id in withheld_ids
        for alias in row.cited if _SHORT_ID.fullmatch(alias)
    ]
    export = render(
        selection.commit, items, withheld=withheld, withheld_documents=len(withheld_ids),
        synthetic=selection.synthetic,
    )
    return parse_snapshot(export.snapshot, parse_allowlist(export.allowlist, recipient="local"))


def _names_pattern(selection: Selection, number: str) -> re.Pattern[str]:
    names = {
        name for row in selection.sources.values() for name in (row.id, *row.cited, *row.part_names)
    }
    alternatives = "|".join(re.escape(name) for name in sorted(names)) or r"(?!)"
    # A suffix is evidence of an attempt. Only the reader can admit an exact alias.
    return re.compile(rf"(?:{alternatives}):(?=[ \t]*{number})", re.IGNORECASE)


def _marker_spellings(
    body: str, item: re.Pattern[str],
) -> Iterator[tuple[tuple[str, str, str | None], tuple[str, str | None]]]:
    inherited = None
    for written in _LIST_SEPARATOR.split(body):
        match = item.fullmatch(written)
        if match is None:
            break
        prefix, low, end_prefix, high = match.groups()
        prefix = prefix or inherited
        if prefix and (end_prefix is None or end_prefix == prefix):
            value = (low.lstrip("0"), high.lstrip("0") if high is not None else None)
            yield (prefix, *value), (low, high)
        inherited = prefix


def _audit_entry(
    text: str, snapshot: Snapshot, rules: LocatorRules, start: re.Pattern[str],
    names: re.Pattern[str], run: re.Pattern[str], marker_item: re.Pattern[str],
    source_ids: Mapping[str, str],
) -> tuple[tuple[AuditPlace, ...], tuple[AuditPlace, ...]]:
    findings: list[AuditPlace] = []
    notes: list[AuditPlace] = []
    spellings: dict[tuple[str, str, str, str | None], tuple[str, str | None]] = {}
    noted: set[tuple[str, str, str, str | None]] = set()
    for place, line in enumerate(text.split("\n"), 1):
        starts = list(start.finditer(line))
        consumed_colons = set()
        for index, match in enumerate(starts):
            if match.start() and _NAME_CHAR.fullmatch(line[match.start() - 1]):
                continue
            consumed_colons.add(match.end() - 1)
            # Keep result attribution local even when two citations share a line.
            end = starts[index + 1].start() if index + 1 < len(starts) else len(line)
            reference = line[match.start():end]
            results = resolve_text(snapshot, reference, rules)
            codes = [result.code for result in results if isinstance(result, Unresolved)]
            findings.extend(AuditPlace(code, place) for code in codes)

            locator = run.match(line, match.end(), end)
            if locator is None:
                continue
            body = locator.group()
            name = match.group()[:-1]
            if locator.group("more") and "trailing_text" not in codes:
                bounded = resolve(snapshot, f"{name}:{body}", rules)
                if any(isinstance(result, Unresolved) and result.code == "trailing_text" for result in bounded):
                    findings.append(AuditPlace("trailing_text", place))
            for value, spelling in _marker_spellings(body, marker_item):
                key = (source_ids.get(name, name), *value)
                if spellings.setdefault(key, spelling) != spelling and key not in noted:
                    notes.append(AuditPlace("equivalent_spelling", place))
                    noted.add(key)

        for attempt in names.finditer(line):
            if attempt.end() - 1 not in consumed_colons:
                findings.append(AuditPlace("unmatched_name", place))
    return tuple(findings), tuple(notes)


def audit_citations(
    selection: Selection, *, withheld_ids: Set[str], rules_path: Path,
) -> CitationAudit:
    """Record only codes and places without modifying the selection or exporting data."""
    snapshot = _snapshot(selection, withheld_ids)
    rules = load_locator_rules(_AuditRulesPath(rules_path))
    start = rules.start
    if start is None:
        raise SnapshotRefused("LOCATOR_RULES_INVALID", "field source_id")
    prefixes = "|".join(re.escape(rule.prefix) for rule in sorted(
        rules.rules, key=lambda rule: len(rule.prefix), reverse=True,
    )) or r"(?!)"
    number = rf"(?:{prefixes})?[0-9]+"
    names = _names_pattern(selection, number)
    # The first number starts at the reader's match. Continue only across locator syntax.
    run = re.compile(rf"{number}(?P<more>(?:[ \t]*[;—~–,+·./:-]?[ \t]*{number}(?!\w))*)")
    marker_item = re.compile(rf"({prefixes})?([0-9]+)(?:[-–]({prefixes})?([0-9]+))?")
    source_ids = {alias: row.id for row in selection.sources.values() for alias in row.cited}
    findings: dict[str, tuple[AuditPlace, ...]] = {}
    notes: dict[str, tuple[AuditPlace, ...]] = {}
    for item in selection.items:
        if item.id not in withheld_ids:
            entry_findings, entry_notes = _audit_entry(
                item.text, snapshot, rules, start, names, run, marker_item, source_ids,
            )
            if entry_findings:
                findings[item.id] = entry_findings
            if entry_notes:
                notes[item.id] = entry_notes
    return CitationAudit(_Places(MappingProxyType(findings)), _Places(MappingProxyType(notes)))
