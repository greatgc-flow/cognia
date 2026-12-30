"""Audit exported names and original metadata using reviewed source facts."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from types import MappingProxyType
from urllib.parse import unquote

from cognia.application.hermes_link_export import Item
from cognia.application.hermes_link_select import AuditSource, _PrivateMapping
from cognia.retrieval.canon_snapshot import line_spans

_SAFE_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
_PERCENT_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_UNDECODED_BYTE = re.compile(r"[\udc80-\udcff]")


@dataclass(frozen=True)
class NameFinding:
    code: str
    place: str


def _decode_percent_run(match: re.Match[str]) -> str:
    decoded = unquote(match[0], errors="surrogateescape")
    # A later layer can supply the rest of an incomplete UTF-8 sequence.
    return _UNDECODED_BYTE.sub(lambda byte: f"%{ord(byte[0]) - 0xDC00:02X}", decoded)


def _comparison(text: str) -> str:
    # Each layer of escaping comes from the input. The bound also covers malformed input.
    for _ in range(len(text) + 1):
        normalized = unicodedata.normalize("NFKC", text)
        decoded = _PERCENT_RUN.sub(_decode_percent_run, normalized)
        if decoded == text:
            break
        text = decoded
    return unicodedata.normalize("NFKC", text.casefold())


@dataclass(repr=False)
class _LiteralNode:
    children: dict[str, _LiteralNode] = field(default_factory=dict)
    terminal: bool = False


class _LiteralIndex:
    def __init__(self, literals: Iterable[str]) -> None:
        self._root = _LiteralNode()
        for literal in literals:
            node = self._root
            for char in _comparison(literal):
                child = node.children.get(char)
                if child is None:
                    child = node.children[char] = _LiteralNode()
                node = child
            node.terminal = True

    def contains_match(self, text: str) -> bool:
        if not self._root.children:
            return False
        for start, char in enumerate(text):
            node = self._root.children.get(char)
            end = start + 1
            while node is not None:
                if node.terminal:
                    return True
                if end == len(text):
                    break
                node = node.children.get(text[end])
                end += 1
        return False


def audit_names(
    items: Sequence[Item], sources: Mapping[str, AuditSource], withheld: Set[str]
) -> Mapping[str, tuple[NameFinding, ...]]:
    """Return immutable findings by naming entry. Item paths mirror their IDs at this seam."""
    withheld_names = set(withheld)
    originals: set[str] = set()
    for ident, source in sources.items():
        if ident in withheld:
            withheld_names.update((source.id, *source.cited, *source.part_names))
        originals.update(value for value in (source.original_name, source.original) if value)

    indexes = (
        ("WITHHELD_NAME", _LiteralIndex(withheld_names)),
        ("ORIGINAL_LITERAL", _LiteralIndex(originals)),
    )
    findings: dict[str, list[NameFinding]] = defaultdict(list)
    labels: dict[str, list[tuple[str, str]]] = defaultdict(list)

    def inspect(ident: str, place: str, compared: str) -> None:
        for code, index in indexes:
            if index.contains_match(compared):
                findings[ident].append(NameFinding(code, place))

    for item in items:
        raw = item.text.encode("utf-8", errors="surrogatepass")
        for line, (start, end) in enumerate(line_spans(raw), 1):
            text = raw[start:end].decode("utf-8", errors="surrogatepass")
            inspect(item.id, f"text line {line}", _comparison(text))

        source = sources.get(item.id)
        aliases = source.cited if source is not None else ()
        for slot, label in enumerate((item.id, *aliases)):
            place = f"alias {slot}" if slot else "id"
            if not _SAFE_LABEL.fullmatch(label):
                findings[item.id].append(NameFinding("LABEL_INVALID", place))
            compared = _comparison(label)
            inspect(item.id, place, compared)
            if slot == 0 or label != item.id:
                labels[compared].append((item.id, place))

    for entries in labels.values():
        if len(entries) > 1:
            for ident, place in entries:
                findings[ident].append(NameFinding("LABEL_COLLISION", place))

    immutable = MappingProxyType({ident: tuple(places) for ident, places in findings.items()})
    return _PrivateMapping(immutable)
