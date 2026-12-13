"""Partition captured evidence into primary byte spans and context references."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from typing import Literal

from cognia.contracts.ports import AuthorityPort, CaptureContext, RawStorePort, RefV1
from cognia.domain.anchors import Anchor, make_anchor


class InvalidSpanRequest(ValueError):
    """The parser or caller supplied an invalid range configuration."""

    code = "INVALID_REQUEST"


@dataclass(frozen=True)
class PrimarySpan:
    start_byte: int
    end_byte: int
    quote_hash: str
    disposition: Literal["text", "pending"]
    anchor: Anchor | None


@dataclass(frozen=True)
class SpanBatch:
    source: RefV1
    parser_fp: str
    primary: tuple[PrimarySpan, ...]
    # The keys and values are indices into primary. Only primary owns bytes.
    overlap_map: dict[int, tuple[int, ...]]


def _candidate_groups(
    candidates: Sequence[tuple[int, int]], size: int,
) -> Iterator[tuple[int, int, bool]]:
    """Yield ordered candidate unions and flag those with competing ranges."""
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes, bytearray)):
        raise InvalidSpanRequest("Parser must return a sequence of byte ranges.")
    ordered: list[tuple[int, int]] = []
    for pair in candidates:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise InvalidSpanRequest("Parser candidate must be a pair of byte offsets.")
        start, end = pair
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= size:
            raise InvalidSpanRequest("Parser candidate is outside the source byte range.")
        ordered.append((start, end))
    ordered.sort()

    group_start = group_end = 0
    ambiguous = False
    for start, end in ordered:
        if start < group_end:
            group_end = max(group_end, end)
            ambiguous = True
        else:
            if group_end:
                yield group_start, group_end, ambiguous
            group_start, group_end, ambiguous = start, end, False
    if group_end:
        yield group_start, group_end, ambiguous


def _context_map(primary: tuple[PrimarySpan, ...], overlap_bytes: int) -> dict[int, tuple[int, ...]]:
    if not overlap_bytes:
        return {}
    starts = [span.start_byte for span in primary]
    ends = [span.end_byte for span in primary]
    context = {}
    for index, span in enumerate(primary):
        left = bisect_right(ends, span.start_byte - overlap_bytes)
        right = bisect_left(starts, span.end_byte + overlap_bytes)
        neighbors = (*range(left, index), *range(index + 1, right))
        if neighbors:
            context[index] = neighbors
    return context


def parse_spans(
    ctx: CaptureContext,
    source: RefV1,
    *,
    authority: AuthorityPort,
    raw_store: RawStorePort,
    parser_fp: str,
    parse: Callable[[bytes], Sequence[tuple[int, int]]],
    overlap_bytes: int = 0,
) -> SpanBatch:
    """Read captured bytes and anchor unambiguous, decodable parser candidates."""
    if type(overlap_bytes) is not int or overlap_bytes < 0:
        raise InvalidSpanRequest("Overlap must be a nonnegative byte count.")
    version = authority.resolve_source(ctx, source)
    raw = raw_store.get(ctx, version.raw_ref, None)
    primary: list[PrimarySpan] = []

    def pending(start: int, end: int) -> None:
        primary.append(PrimarySpan(start, end, sha256(raw[start:end]).hexdigest(), "pending", None))

    cursor = 0
    for start, end, ambiguous in _candidate_groups(parse(raw), len(raw)):
        if cursor < start:
            pending(cursor, start)
        if ambiguous:
            pending(start, end)
        else:
            try:
                raw[start:end].decode("utf-8")
            except UnicodeDecodeError:
                pending(start, end)
            else:
                anchor = make_anchor(version.source_ref, raw, start, end, parser_fp)
                primary.append(PrimarySpan(start, end, anchor["quote_hash"], "text", anchor))
        cursor = end
    if cursor < len(raw):
        pending(cursor, len(raw))

    records = tuple(primary)
    if sum(span.end_byte - span.start_byte for span in records) != len(raw):
        raise InvalidSpanRequest("Primary span widths do not sum to the source byte length.")
    if any(left.end_byte != right.start_byte for left, right in pairwise(records)):
        raise InvalidSpanRequest("Primary spans must be contiguous.")
    return SpanBatch(version.source_ref, parser_fp, records, _context_map(records, overlap_bytes))
