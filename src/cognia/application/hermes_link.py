"""Read-only reader of the two pinned invented exports: admission and one session.

Nothing is written. The index lives in memory and goes with the session.
A bare `Session` serves the snapshot it was given and never looks at the files again. Withdrawal
is the matter of the serving boundary, the server module: it asks `is_withdrawn` at its calls and
keeps the result for its session.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import unicodedata
from pathlib import Path

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.domain.anchors import make_anchor
from cognia.retrieval.canon_snapshot import (
    Snapshot,
    SnapshotRefused,
    parse_allowlist,
    parse_snapshot,
)
from cognia.retrieval.lexical import LexicalIndex

MAX_SNAPSHOT_BYTES = 16_777_216
MAX_HITS = 5
MAX_QUERY_BYTES = 512
MAX_EXCERPT_BYTES = 256
MAX_READ_BYTES = 4_096
MAX_SEARCHES = 3

# (SHA-256 of export.jsonl, SHA-256 of allowlist.json) of invented exports only: A and B, then the trial.
EXPORTS = frozenset({
    (
        "077fa4354bf12cf3b34dfbbc3aa6720699be75d700b3d749ec844c6c7a167a3d",
        "62bc2a9d01b5fe851a2eec8935031aa4069b7935910d58e21a8551d3e4dab1d7",
    ),
    (
        "73f23faa7782a13195e3754f4f86d396e9053f482c85f0bf92254e40df815ef1",
        "e9220e821c1e1091c9021d60acc6a2d9365009103bd301928f13643525309635",
    ),
    # The invented tile notes of the Windows trial: the first export, then the one after a withdrawal.
    (
        "32db670029f618c302b9f880e37157d79a11aad9f72ab4057c5e34cea5f53b42",
        "29ccfd4062ee138b92be713665e44a46ab0121420040c12970b61e61971c4c1f",
    ),
    (
        "4349e442174d6c72b79a326a06fcb31bd0412fd8cb20480d6b54722802df643a",
        "c78a4ceb63c208b5e6e322bb16312c6f9aeba4cdb4c1565015169a15dcaaa875",
    ),
})

_PARSER_FP = hashlib.sha256(b"line_spans").hexdigest()
_GENERATION = "hermes_link"


class Refused(Exception):
    """A request or a folder that is not served. The text is the code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def admit(folder: Path) -> Snapshot:
    """The snapshot of a folder that holds a pinned pair, parsed from the bytes that were hashed."""
    read = []
    try:
        for name in ("export.jsonl", "allowlist.json"):
            with (folder / name).open("rb") as handle:
                read.append(handle.read(MAX_SNAPSHOT_BYTES + 1))
    except OSError:
        raise Refused("EXPORT_MISMATCH") from None
    export, allowed = read
    pair = (hashlib.sha256(export).hexdigest(), hashlib.sha256(allowed).hexdigest())
    if max(len(export), len(allowed)) > MAX_SNAPSHOT_BYTES or pair not in EXPORTS:
        raise Refused("EXPORT_MISMATCH")
    try:
        return parse_snapshot(export, parse_allowlist(allowed, recipient="local"))
    except SnapshotRefused:
        raise Refused("EXPORT_MISMATCH") from None


def is_withdrawn(folder: Path, snapshot: Snapshot) -> bool:
    """Whether `folder` no longer gives the admitted `snapshot`: the check of the start, again."""
    try:
        return admit(folder) != snapshot
    except Refused:
        return True


def _shown(line: bytes) -> str:
    """A line as it is given out: no control characters but tab."""
    return "".join(c for c in line.decode("utf-8") if c == "\t" or unicodedata.category(c) != "Cc")


class Session:
    """The search budget, the targets and the index of one connection."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._searches = 0
        self._targets: dict[str, tuple[str, int]] = {}  # target -> (label, line)
        self._lines: dict[str, list[bytes]] = {}
        self._places: dict[str, tuple[str, int]] = {}  # unit ID -> (label, line)
        self._db = sqlite3.connect(":memory:")
        self._db.execute("PRAGMA temp_store = MEMORY")
        self._index = LexicalIndex(self._db)
        for label, entry in snapshot.entries.items():
            self._stage(label, entry.raw, entry.spans)

    def _stage(self, label: str, raw: bytes, spans: tuple[tuple[int, int], ...]) -> None:
        source = {"namespace": "hermes_link", "kind": "source_version", "id": label, "revision": 1}
        primary, unit_ids = [], {}
        for number, (start, end) in enumerate(spans, 1):
            if start == end:
                continue
            anchor = make_anchor(source, raw, start, end, _PARSER_FP)
            primary.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
            # The leading space keeps a stripped query from ever being a unit ID.
            unit_ids[start] = f" {label}:{number}"
            self._places[unit_ids[start]] = (label, number)
        self._lines[label] = [raw[start:end] for start, end in spans]
        self._index.stage(_GENERATION, SpanBatch(source, _PARSER_FP, tuple(primary), {}), raw, unit_ids)

    def search(self, query: str) -> dict:
        if self._searches >= MAX_SEARCHES:
            raise Refused("SEARCH_LIMIT")
        self._searches += 1
        if len(query.encode("utf-8")) > MAX_QUERY_BYTES:
            raise Refused("TOO_LARGE")
        hits = []
        for found in self._index.lookup(_GENERATION, query.strip())[:MAX_HITS]:
            label, line = self._places[found.unit_id]
            target = secrets.token_hex(16)
            self._targets[target] = (label, line)
            excerpt = _shown(self._lines[label][line - 1]).encode("utf-8")[:MAX_EXCERPT_BYTES]
            # The only bytes that can fail to decode are those of a character cut at the end.
            hits.append({
                "target": target,
                "label": label,
                "line": line,
                "excerpt": excerpt.decode("utf-8", "ignore"),
            })
        return {"hits": hits}

    def read(self, target: str) -> dict:
        if target not in self._targets:
            raise Refused("UNKNOWN_TARGET")
        label, line = self._targets[target]
        lines = self._lines[label]
        first = last = line
        text = _shown(lines[line - 1])
        size = len(text.encode("utf-8"))
        if size > MAX_READ_BYTES:
            raise Refused("TOO_LARGE")
        while last < len(lines):
            after = _shown(lines[last])
            grown = size + 1 + len(after.encode("utf-8"))
            if grown > MAX_READ_BYTES:
                break
            text, size, last = f"{text}\n{after}", grown, last + 1
        while first > 1:
            before = _shown(lines[first - 2])
            grown = size + 1 + len(before.encode("utf-8"))
            if grown > MAX_READ_BYTES:
                break
            text, size, first = f"{before}\n{text}", grown, first - 1
        return {"label": label, "first": first, "last": last, "text": text}

    def close(self) -> None:
        self._db.close()
