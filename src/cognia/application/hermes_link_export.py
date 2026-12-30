"""Writer of the two files that the link reader reads, from entries already selected.

The caller decides what may be exported and states that the text is invented; neither is checked
here. What the reader refuses is refused before anything is written, by the reader's own parsers.
A refusal names a line and a field, never a value. An existing target is never changed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cognia.application.hermes_link import MAX_READ_BYTES, MAX_SNAPSHOT_BYTES
from cognia.retrieval.canon_snapshot import (
    Allowlist,
    SnapshotRefused,
    line_spans,
    parse_allowlist,
    parse_snapshot,
)

_VERSION = "al-1"
_RECIPIENT = "local"


@dataclass(frozen=True)
class Item:
    id: str
    path: str
    role: str
    text: str


@dataclass(frozen=True)
class Export:
    snapshot: bytes  # export.jsonl
    allowlist: bytes  # allowlist.json


def _utf8(text: str) -> bytes:
    # A lone surrogate passes here and is refused with its line, which holds the same text.
    return text.encode("utf-8", "surrogatepass")


def _line(number: int, record: dict) -> bytes:
    """One record as line `number` of the snapshot."""
    try:
        compact = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        return (compact + "\n").encode("utf-8")
    except UnicodeEncodeError:
        raise SnapshotRefused("ENCODING_INVALID", f"line {number}") from None


def render(
    commit: str,
    items: Sequence[Item],
    *,
    withheld: Sequence[str],
    withheld_documents: int,
    synthetic: bool,
) -> Export:
    """The bytes of an export of `items` in the given order; no file is touched."""
    if synthetic is not True:
        raise SnapshotRefused("NOT_SYNTHETIC", "line 1 field synthetic")
    # A text of another type has nothing to hash; the reader refuses its field.
    texts = [_utf8(item.text) if isinstance(item.text, str) else b"" for item in items]
    records = [
        {
            "record": "entry",
            "id": item.id,
            "path": item.path,
            "role": item.role,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "text": item.text,
        }
        for item, raw in zip(items, texts, strict=True)
    ]
    records += [{"record": "withheld", "id": label} for label in withheld]
    lines = [_line(number, record) for number, record in enumerate(records, 2)]

    for number, raw in enumerate(texts, 2):
        for line, (start, end) in enumerate(line_spans(raw), 1):
            if end - start > MAX_READ_BYTES:
                raise SnapshotRefused("LINE_TOO_LONG", f"line {number} field text line {line}")

    body = b"".join(lines)
    header = {
        "record": "header",
        "schema": "1.0",
        "snapshot": commit,
        "synthetic": synthetic,
        "withheld_documents": withheld_documents,
        "record_count": len(lines),
        "body_sha256": hashlib.sha256(body).hexdigest(),
    }
    snapshot = _line(1, header) + body
    allowlist = json.dumps({
        "allowlist_version": _VERSION,
        "commit": commit,
        "recipient": _RECIPIENT,
        "ids": [item.id for item in items],
    }).encode("utf-8")
    for name, data in (("export.jsonl", snapshot), ("allowlist.json", allowlist)):
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise SnapshotRefused("TOO_LARGE", name)

    # The snapshot first, with no IDs: a bad or double ID is then named with its line.
    parse_snapshot(snapshot, Allowlist(_VERSION, commit, _RECIPIENT, frozenset(), ""))
    parse_allowlist(allowlist, recipient=_RECIPIENT)
    return Export(snapshot, allowlist)


def write(folder: Path, export: Export) -> None:
    """Create `folder`, which must not exist, with the two files of `export`, or nothing."""
    folder.mkdir()
    created: list[Path] = []
    try:
        for name, data in (("export.jsonl", export.snapshot), ("allowlist.json", export.allowlist)):
            handle = (folder / name).open("xb")
            created.append(folder / name)
            # Closed by hand: a `with` block would raise a failing close over the write error.
            try:
                handle.write(data)
            except BaseException as error:
                try:
                    handle.close()
                except OSError as failed:
                    error.add_note(f"close failed: {failed}")
                raise
            handle.close()
    except BaseException as error:
        # Only what this call made: another writer's file keeps the folder.
        for remove in (*(path.unlink for path in created), folder.rmdir):
            try:
                remove()
            except OSError as failed:
                error.add_note(f"clean-up failed: {failed}")
        raise
