"""The part files of one source to its text, whose line N is the cited line, or a refusal.

A forms file, which is data, says what each kind of source looks like: the header lines and the
closing line to drop, and the lines that must not be in the text. Position decides what is
dropped, not a search. No file is opened here. A refusal names a place, never a value.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import NoReturn

from cognia.retrieval.canon_snapshot import line_spans

_BOM = b"\xef\xbb\xbf"
_ORIGINALS = ("header", "none", "unknown")
_HEADER_GROUPS = frozenset({"original", "name"})
_DIGEST = re.compile("[0-9A-Fa-f]{64}")


class SourceRefused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Form:
    name: str
    header: tuple[re.Pattern[str], ...]
    close: re.Pattern[str] | None
    split: bool
    original: str  # "header", "none" or "unknown"
    not_first: tuple[re.Pattern[str], ...]
    nowhere: tuple[re.Pattern[str], ...]
    retain_header: bool = False


@dataclass(frozen=True)
class Source:
    text: str = field(repr=False)
    original: str | None = field(repr=False)  # hash of the original file, lowercase
    name: str | None = field(repr=False)  # name of the original file


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("repeated key")
    return out


def _no_constant(_: str) -> NoReturn:
    # `NaN`, `Infinity` and `-Infinity`, which the decoder would take, are not JSON.
    raise ValueError("not a JSON number")


def strict_json(data: bytes) -> object:
    """JSON from UTF-8 without BOM and without a repeated key, else `ValueError`."""
    if data.startswith(_BOM):
        raise ValueError("byte order mark")
    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_no_constant
        )
    except RecursionError:
        raise ValueError("nested too deeply") from None


# ---- forms file -----------------------------------------------------------


def _invalid(detail: str) -> SourceRefused:
    return SourceRefused("FORMS_INVALID", detail)


def _pattern(value: object, groups: frozenset[str], detail: str) -> re.Pattern[str]:
    """`value` compiled; its groups are all named, each by one of `groups`."""
    compiled = None
    if isinstance(value, str):
        try:
            compiled = re.compile(value)
        except (re.error, OverflowError, RecursionError):
            pass  # raised below, so that no chained error carries the pattern
    if (
        compiled is None
        or compiled.groups != len(compiled.groupindex)
        or not groups.issuperset(compiled.groupindex)
    ):
        raise _invalid(detail)
    return compiled


def _patterns(value: object, groups: frozenset[str], detail: str) -> tuple[re.Pattern[str], ...]:
    if not isinstance(value, list):
        raise _invalid(detail)
    return tuple(_pattern(item, groups, detail) for item in value)


def _form(raw: object, number: int) -> Form:
    required = set(Form.__dataclass_fields__) - {"retain_header"}
    if not isinstance(raw, dict) or set(raw) - {"retain_header"} != required:
        raise _invalid(f"form {number}")

    def at(key: str) -> str:
        return f"form {number} field {key}"

    name, split, original, close = raw["name"], raw["split"], raw["original"], raw["close"]
    if not isinstance(name, str) or not name:
        raise _invalid(at("name"))
    if not isinstance(split, bool):
        raise _invalid(at("split"))
    if original not in _ORIGINALS:
        raise _invalid(at("original"))
    header = _patterns(raw["header"], _HEADER_GROUPS, at("header"))
    found = [group for pattern in header for group in pattern.groupindex]
    if len(found) != len(set(found)) or ("original" in found) != (original == "header"):
        raise _invalid(at("header"))
    retain_header = raw.get("retain_header", False)
    if not isinstance(retain_header, bool) or (
        retain_header and (not header or found or original != "none")
    ):
        raise _invalid(at("retain_header"))
    no_groups: frozenset[str] = frozenset()
    return Form(
        name=name,
        header=header,
        close=None if close is None else _pattern(close, no_groups, at("close")),
        split=split,
        original=original,
        not_first=_patterns(raw["not_first"], no_groups, at("not_first")),
        nowhere=_patterns(raw["nowhere"], no_groups, at("nowhere")),
        retain_header=retain_header,
    )


def parse_forms(data: bytes) -> Mapping[str, Form]:
    """The forms of a forms file by name, in its order."""
    obj, readable = None, True
    try:
        obj = strict_json(data)
    except ValueError:
        readable = False  # raised below, so that no chained error carries the bytes
    if not readable:
        raise _invalid("file")
    if not isinstance(obj, dict) or set(obj) != {"forms_version", "forms"}:
        raise _invalid("fields")
    version, raw_forms = obj["forms_version"], obj["forms"]
    if not isinstance(version, str) or not 1 <= len(version) <= 64:
        raise _invalid("field forms_version")
    if not isinstance(raw_forms, list) or not raw_forms:
        raise _invalid("field forms")
    forms: dict[str, Form] = {}
    for number, raw in enumerate(raw_forms, 1):
        form = _form(raw, number)
        if form.name in forms:
            raise _invalid(f"form {number} field name")
        forms[form.name] = form
    return MappingProxyType(forms)


# ---- assembly -------------------------------------------------------------


def _decoded(part: bytes) -> str | None:
    if part.startswith(_BOM):
        return None
    try:
        return part.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _lines(raw: bytes) -> list[str]:
    """The lines of checked UTF-8, counted as the reader counts them."""
    return [raw[start:end].decode("utf-8") for start, end in line_spans(raw)]


def _header(first: bytes, form: Form) -> tuple[int, dict[str, str | None]]:
    """The bytes that the header lines of the first part take, and what their groups hold."""
    spans = line_spans(first)
    values: dict[str, str | None] = {}
    for number, pattern in enumerate(form.header, 1):
        match = None
        if number <= len(spans):
            start, end = spans[number - 1]
            match = pattern.fullmatch(first[start:end].decode("utf-8"))
        if match is None:
            raise SourceRefused("HEADER_MISMATCH", f"part 1 line {number}")
        values.update(match.groupdict())
    count = len(form.header)
    return (spans[count][0] if count < len(spans) else len(first)), values


def assemble(
    parts: Sequence[bytes], form: Form, *, allow_equal_original: bool = False
) -> Source:
    """The text of a source of `form` from the bytes of its part files, in their order."""
    if not parts or (len(parts) > 1 and not form.split):
        raise SourceRefused("PART_COUNT", "parts")
    for number, part in enumerate(parts, 1):
        if _decoded(part) is None:
            raise SourceRefused("PART_ENCODING", f"part {number}")
        if number < len(parts) and not part.endswith(b"\n"):
            raise SourceRefused("PART_UNFINISHED", f"part {number}")

    skip, values = _header(parts[0], form)
    kept = list(parts)
    if form.close is not None:
        spans = line_spans(kept[-1])
        # A line of the header, which only the first part has, cannot also close.
        header_lines = len(form.header) if len(kept) == 1 else 0
        if len(spans) <= header_lines:
            raise SourceRefused("FENCE_OPEN", f"part {len(kept)}")
        start, end = spans[-1]
        if form.close.fullmatch(kept[-1][start:end].decode("utf-8")) is None:
            raise SourceRefused("FENCE_OPEN", f"part {len(kept)}")
        kept[-1] = kept[-1][:start]
    prefix = kept[0][:skip] if form.retain_header else b""
    kept[0] = kept[0][skip:]
    raw = b"".join(kept)

    prefix_lines = len(form.header) if form.retain_header else 0
    for number, line in enumerate(_lines(raw), 1):
        patterns = (*form.nowhere, *form.not_first) if number == 1 else form.nowhere
        if any(pattern.fullmatch(line) for pattern in patterns):
            raise SourceRefused("FORBIDDEN_LINE", f"line {number + prefix_lines}")

    original = values.get("original")
    if form.original != "none":
        # Without a readable hash there is nothing to compare with: the same as `unknown`.
        if original is None or not _DIGEST.fullmatch(original):
            raise SourceRefused("ORIGINAL_UNKNOWN", "original")
        original = original.lower()
        if allow_equal_original is not True and original == hashlib.sha256(raw).hexdigest():
            raise SourceRefused("ORIGINAL_SAME", "original")
    return Source((prefix + raw).decode("utf-8"), original, values.get("name"))
