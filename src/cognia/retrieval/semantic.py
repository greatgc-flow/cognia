"""Pure functions for search by meaning (wave 1239, lane SEMCORE).

No I/O, no model, no logging.
"""

import hashlib
import itertools
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar

from cognia.retrieval.fusion import FusedHit, RankedRow, RankedShard, fuse_ranked

DEFAULT_FLOOR = 0.82
MAX_LENGTH = 512
TEXT_RULE = "near3-v1"

_FINGERPRINT_FIELDS = (
    "repo_id",
    "revision",
    "asset_sha256",
    "tokenizer",
    "pooling",
    "prefix",
    "normalize",
    "dimensions",
    "device",
    "runtime",
)

_T = TypeVar("_T")


@dataclass(frozen=True)
class SemanticSettings:
    profile_id: str
    floor: float


def embed_text(body: str) -> str | None:
    """Return the passage text for one line, or None for a blank line."""
    if body.endswith("\r\n"):
        line = body[:-2]
    elif body.endswith("\n"):
        line = body[:-1]
    else:
        line = body
    if line.strip() == "":
        return None
    return "passage: " + line


def query_text(query: str) -> str:
    return "query: " + query


def with_neighbours(
    rows: Iterable[tuple[str, str]], limit: int = 600,
) -> tuple[tuple[str, str], ...]:
    """Add the nearest non-blank lines of one source, testing the previous line first.

    The center line is always kept. Separating line feeds do not count toward the limit.
    """
    lines: list[tuple[str, str]] = []
    for unit_id, body in rows:
        line = body[:-2] if body.endswith("\r\n") else body.removesuffix("\n")
        if line.strip():
            lines.append((unit_id, line))

    windows: list[tuple[str, str]] = []
    for index, (unit_id, line) in enumerate(lines):
        parts = [line]
        remaining = limit - len(line)
        if index > 0:
            previous = lines[index - 1][1]
            if len(previous) <= remaining:
                parts.insert(0, previous)
                remaining -= len(previous)
        if index + 1 < len(lines):
            following = lines[index + 1][1]
            if len(following) <= remaining:
                parts.append(following)
        windows.append((unit_id, "\n".join(parts)))
    return tuple(windows)


def fingerprint(record: Mapping[str, str]) -> str:
    """Return the sha256 hex digest of the canonical profile record."""
    payload = {field: record[field] for field in _FINGERPRINT_FIELDS}
    payload["max_length"] = MAX_LENGTH
    payload["text_rule"] = TEXT_RULE
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def routing_label(fp: str, floor: float) -> str:
    return f"sem.{fp[:12]}.f{round(floor * 1000):03d}"


def apply_floor(rows: Iterable[tuple[str, float]], floor: float) -> list[tuple[str, float]]:
    return [row for row in rows if row[1] >= floor]


def merge_topk(
    parts: Iterable[Iterable[tuple[str, float]]], k: int
) -> list[tuple[str, float]]:
    merged = [row for part in parts for row in part]
    merged.sort(key=lambda row: (-row[1], row[0]))
    return merged[:k]


def chunks(rows: Iterable[_T], size: int) -> Iterator[list[_T]]:
    """Yield lists of at most ``size`` items in input order; ``rows`` is read once."""
    if size < 1:
        raise ValueError("INVALID_REQUEST")
    return _chunks(rows, size)


def _chunks(rows: Iterable[_T], size: int) -> Iterator[list[_T]]:
    reader = iter(rows)
    while batch := list(itertools.islice(reader, size)):
        yield batch


def fuse_channels(
    lexical: Sequence[RankedRow],
    dense: Sequence[RankedRow],
    lexical_keys: set[str],
) -> tuple[FusedHit, ...]:
    """Fuse two channels; ties go to literal hits in word order (DESIGN §5.1 step 6), never to a random id."""
    word_rank = {row.evidence_unit_key: row.rank for row in lexical}
    limit = len(lexical) + len(dense)
    lex_shard = RankedShard(("lexical", "fts"), "lexical", "fts", tuple(lexical))
    dense_shard = RankedShard(("dense", "fp16"), "dense", "fp16", tuple(dense))
    fused = fuse_ranked((lex_shard, dense_shard), limit=limit)
    ordered = sorted(
        fused,
        key=lambda hit: (
            not hit.exact_identifier,
            -hit.score,
            (hit.evidence_unit_key or "") not in lexical_keys,
            word_rank.get(hit.evidence_unit_key, limit + 1),
            hit.evidence_unit_key or "",
        ),
    )
    return tuple(ordered)
