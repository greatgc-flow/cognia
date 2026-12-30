"""Select candidate entries from a checked synthetic inventory and rule data."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, TypeGuard, TypeVar

from cognia.application import hermes_link_source as source
from cognia.application.hermes_link_export import Item
from cognia.application.hermes_link_source import Form
from cognia.retrieval.canon_snapshot import SnapshotRefused, parse_allowlist

_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ROLES = ("entry_index", "core_rules", "content")
_Value = TypeVar("_Value")


class SelectionRefused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True, eq=False)
class _PrivateMapping(Mapping[str, _Value]):
    """Keep keys and values out of the representation of a read-only mapping."""

    _data: Mapping[str, _Value] = field(repr=False)

    def __getitem__(self, key: str) -> _Value:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


@dataclass(frozen=True)
class Part:
    key: str = field(repr=False)
    sha256: str = field(repr=False)


@dataclass(frozen=True)
class InventoryItem:
    id: str = field(repr=False)
    role: str = field(repr=False)
    form: str = field(repr=False)
    grade: str | None = field(repr=False)
    confirmed: bool = field(repr=False)
    cited: tuple[str, ...] = field(repr=False)
    parts: tuple[Part, ...] = field(repr=False)
    original: str | None = field(repr=False)
    original_name: str | None = field(repr=False)


@dataclass(frozen=True)
class Inventory:
    commit: str = field(repr=False)
    synthetic: bool = field(repr=False)
    items: tuple[InventoryItem, ...] = field(repr=False)


@dataclass(frozen=True)
class GradeRules:
    rank: Mapping[str, int] = field(repr=False)
    eligible: frozenset[str] = field(repr=False)
    equal_original: Literal["withhold", "allow_if_audited"]


@dataclass(frozen=True)
class AuditSource:
    id: str = field(repr=False)
    grade: str | None = field(repr=False)
    confirmed: bool = field(repr=False)
    cited: tuple[str, ...] = field(repr=False)
    part_names: tuple[str, ...] = field(repr=False)
    original: str | None = field(repr=False)
    original_name: str | None = field(repr=False)


@dataclass(frozen=True)
class Withheld:
    id: str = field(repr=False)
    code: str
    detail: str


@dataclass(frozen=True)
class Selection:
    commit: str = field(repr=False)
    synthetic: bool = field(repr=False)
    items: tuple[Item, ...] = field(repr=False)
    sources: Mapping[str, AuditSource] = field(repr=False)
    withheld: tuple[Withheld, ...] = field(repr=False)

    @property
    def withheld_documents(self) -> int:
        return len(self.withheld)


def _read_json(data: bytes, code: str) -> object:
    try:
        return source.strict_json(data)
    except ValueError:
        pass
    raise SelectionRefused(code, "file")


def _inventory_invalid(detail: str) -> SelectionRefused:
    return SelectionRefused("INVENTORY_INVALID", detail)


def _valid_name(value: object, commit: str) -> TypeGuard[str]:
    if not isinstance(value, str):
        return False
    allowlist = {"allowlist_version": "al-1", "commit": commit, "recipient": "local", "ids": [value]}
    try:
        parse_allowlist(json.dumps(allowlist).encode("utf-8"), recipient="local")
    except SnapshotRefused:
        return False
    return True


def _part(raw: object, place: str, commit: str) -> Part:
    if not isinstance(raw, dict) or raw.keys() != {"key", "sha256"}:
        raise _inventory_invalid(place)
    key, digest = raw["key"], raw["sha256"]
    if not _valid_name(key, commit):
        raise _inventory_invalid(f"{place} field key")
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise _inventory_invalid(f"{place} field sha256")
    return Part(key, digest)


def _inventory_item(
    raw: object, place: str, commit: str, forms: Mapping[str, Form]
) -> InventoryItem:
    if not isinstance(raw, dict) or raw.keys() != {
        "id", "role", "form", "grade", "confirmed", "cited", "parts", "original", "original_name"
    }:
        raise _inventory_invalid(place)
    ident, role, form = raw["id"], raw["role"], raw["form"]
    grade, confirmed = raw["grade"], raw["confirmed"]
    original, original_name = raw["original"], raw["original_name"]
    if not _valid_name(ident, commit):
        raise _inventory_invalid(f"{place} field id")
    if not isinstance(role, str) or role not in _ROLES:
        raise _inventory_invalid(f"{place} field role")
    if not isinstance(form, str) or form not in forms:
        raise _inventory_invalid(f"{place} field form")
    if grade is not None and not isinstance(grade, str):
        raise _inventory_invalid(f"{place} field grade")
    if not isinstance(confirmed, bool):
        raise _inventory_invalid(f"{place} field confirmed")
    if original is not None and not isinstance(original, str):
        raise _inventory_invalid(f"{place} field original")
    original_kind = forms[form].original
    if original_kind == "header" and (original is None or not _DIGEST.fullmatch(original)):
        raise _inventory_invalid(f"{place} field original")
    if original_kind == "none" and original is not None:
        raise _inventory_invalid(f"{place} field original")
    if original_name is not None and not isinstance(original_name, str):
        raise _inventory_invalid(f"{place} field original_name")

    raw_cited, raw_parts = raw["cited"], raw["parts"]
    if not isinstance(raw_cited, list) or not raw_cited:
        raise _inventory_invalid(f"{place} field cited")
    if not isinstance(raw_parts, list) or not raw_parts:
        raise _inventory_invalid(f"{place} field parts")
    cited: list[str] = []
    for number, alias in enumerate(raw_cited, 1):
        if not _valid_name(alias, commit):
            raise _inventory_invalid(f"{place} alias {number}")
        cited.append(alias)
    parts = tuple(
        _part(part, f"{place} part {number}", commit) for number, part in enumerate(raw_parts, 1)
    )
    return InventoryItem(
        ident, role, form, grade, confirmed, tuple(cited), parts, original, original_name
    )


def parse_inventory(data: bytes, forms: Mapping[str, Form]) -> Inventory:
    """Validate the reviewed rows and their globally unique IDs, aliases and part keys."""
    raw = _read_json(data, "INVENTORY_INVALID")
    if not isinstance(raw, dict):
        raise _inventory_invalid("fields")
    if raw.get("synthetic") is not True:
        raise SelectionRefused("NOT_SYNTHETIC", "field synthetic")
    if raw.keys() != {"inventory_version", "commit", "synthetic", "items"}:
        raise _inventory_invalid("fields")
    if raw["inventory_version"] != "si-1":
        raise _inventory_invalid("field inventory_version")
    commit, raw_items = raw["commit"], raw["items"]
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise _inventory_invalid("field commit")
    if not isinstance(raw_items, list):
        raise _inventory_invalid("field items")

    items: list[InventoryItem] = []
    ids: set[str] = set()
    aliases: dict[str, str] = {}
    part_keys: set[str] = set()
    fenced_names: set[str] = set()
    for number, raw_item in enumerate(raw_items, 1):
        place = f"item {number}"
        item = _inventory_item(raw_item, place, commit, forms)
        if item.id in ids:
            raise _inventory_invalid(f"{place} field id")
        ids.add(item.id)
        for index, alias in enumerate(item.cited, 1):
            if alias in aliases:
                raise _inventory_invalid(f"{place} alias {index}")
            aliases[alias] = f"{place} alias {index}"
        fenced = forms[item.form].close is not None
        for index, part in enumerate(item.parts, 1):
            if part.key in part_keys:
                raise _inventory_invalid(f"{place} part {index} field key")
            part_keys.add(part.key)
            if fenced:
                fenced_names.add(part.key.rpartition("/")[2])
        items.append(item)

    for alias, place in aliases.items():
        if alias in fenced_names:
            raise _inventory_invalid(place)
    return Inventory(commit, True, tuple(items))


def parse_grade_rules(data: bytes) -> GradeRules:
    """Load grades in ascending strictness and the equal-original rule."""
    code = "GRADE_RULES_INVALID"
    raw = _read_json(data, code)
    if not isinstance(raw, dict) or raw.keys() - {"equal_original"} != {"rules_version", "grades"}:
        raise SelectionRefused(code, "fields")
    if raw["rules_version"] != "gr-1":
        raise SelectionRefused(code, "field rules_version")
    mode = raw.get("equal_original", "withhold")
    if mode not in ("withhold", "allow_if_audited"):
        raise SelectionRefused(code, "field equal_original")
    grades = raw["grades"]
    if not isinstance(grades, list) or not grades:
        raise SelectionRefused(code, "field grades")

    rank: dict[str, int] = {}
    eligible: set[str] = set()
    for index, row in enumerate(grades):
        place = f"grade {index + 1}"
        if not isinstance(row, dict) or row.keys() != {"name", "eligible"}:
            raise SelectionRefused(code, place)
        name, allowed = row["name"], row["eligible"]
        if not isinstance(name, str) or not name or name in rank:
            raise SelectionRefused(code, f"{place} field name")
        if not isinstance(allowed, bool):
            raise SelectionRefused(code, f"{place} field eligible")
        rank[name] = index
        if allowed:
            eligible.add(name)
    return GradeRules(_PrivateMapping(MappingProxyType(rank)), frozenset(eligible), mode)


def _grade_refusal(row: InventoryItem, rules: GradeRules) -> str | None:
    if row.grade is None:
        return "GRADE_MISSING"
    if row.grade not in rules.rank:
        return "GRADE_UNKNOWN"
    if not row.confirmed:
        return "GRADE_UNCONFIRMED"
    if row.grade not in rules.eligible:
        return "GRADE_INELIGIBLE"
    return None


def _checked_parts(row: InventoryItem, supplied: Mapping[str, bytes]) -> tuple[bytes, ...]:
    if supplied.keys() != {part.key for part in row.parts}:
        raise SelectionRefused("PART_SET_MISMATCH", "parts")
    checked: list[bytes] = []
    for number, part in enumerate(row.parts, 1):
        raw = supplied[part.key]
        if hashlib.sha256(raw).hexdigest() != part.sha256:
            raise SelectionRefused("PART_CHANGED", f"part {number}")
        checked.append(raw)
    return tuple(checked)


def select(
    inventory: Inventory,
    forms: Mapping[str, Form],
    rules: GradeRules,
    parts: Mapping[str, Mapping[str, bytes]],
) -> Selection:
    """Build HE1 candidates and keep the reviewed audit facts for every row."""
    if inventory.synthetic is not True:
        raise SelectionRefused("NOT_SYNTHETIC", "field synthetic")
    if parts.keys() - {row.id for row in inventory.items}:
        raise SelectionRefused("PART_INPUT_INVALID", "parts")
    for number, row in enumerate(inventory.items, 1):
        if row.form not in forms:
            raise _inventory_invalid(f"item {number} field form")

    items: list[Item] = []
    sources: dict[str, AuditSource] = {}
    withheld: list[Withheld] = []
    allow_equal_original = rules.equal_original == "allow_if_audited"
    for row in inventory.items:
        sources[row.id] = AuditSource(
            row.id,
            row.grade,
            row.confirmed,
            row.cited,
            tuple(part.key.rpartition("/")[2] for part in row.parts),
            row.original,
            row.original_name,
        )
        code = _grade_refusal(row, rules)
        if code is not None:
            withheld.append(Withheld(row.id, code, "grade"))
            continue
        try:
            checked = _checked_parts(row, parts.get(row.id, {}))
            assembled = source.assemble(
                checked, forms[row.form], allow_equal_original=allow_equal_original
            )
        except (SelectionRefused, source.SourceRefused) as error:
            withheld.append(Withheld(row.id, error.code, error.detail))
            continue
        if (assembled.original, assembled.name) != (row.original, row.original_name):
            withheld.append(Withheld(row.id, "ORIGINAL_METADATA_MISMATCH", "original"))
            continue
        items.append(Item(id=row.id, path=row.id, role=row.role, text=assembled.text))

    return Selection(
        inventory.commit,
        inventory.synthetic,
        tuple(items),
        _PrivateMapping(MappingProxyType(sources)),
        tuple(withheld),
    )
