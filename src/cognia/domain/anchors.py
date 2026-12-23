"""Exact UTF-8 byte anchors into immutable captured evidence."""

from hashlib import sha256
from typing import NotRequired, TypedDict

from cognia.contracts.cks import validate
from cognia.contracts.ports import AuthorityPort, CaptureContext, RawStorePort, RefV1


class InvalidAnchor(ValueError):
    """The anchor cannot be verified against the original bytes and parser fingerprint."""


class Origin(TypedDict):
    """The file under an import root, and the 1-based lines, that hold an anchor's bytes."""

    root_id: str
    relative_path: str
    line_start: int
    line_end: int


class Anchor(TypedDict):
    source: RefV1
    start_byte: int
    end_byte: int
    quote_hash: str
    parser_fp: str
    origin: NotRequired[Origin]


def _slice(raw: bytes, start: int, end: int) -> bytes:
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
        raise InvalidAnchor("Invalid byte range.")
    quote = raw[start:end]
    try:
        quote.decode("utf-8")
    except UnicodeDecodeError:
        raise InvalidAnchor("Range contains invalid or incomplete UTF-8.") from None
    return quote


def make_anchor(source: RefV1, raw: bytes, start: int, end: int, parser_fp: str) -> Anchor:
    quote = _slice(raw, start, end)
    anchor: Anchor = {
        "source": source.copy(),
        "start_byte": start,
        "end_byte": end,
        "quote_hash": sha256(quote).hexdigest(),
        "parser_fp": parser_fp,
    }
    if source["kind"] != "source_version":
        raise InvalidAnchor("Anchor requires a source version.")
    validate("rev5_base#Anchor", anchor)
    return anchor


def resolve_anchor(anchor: Anchor, raw: bytes, parser_fp: str) -> bytes:
    quote = _slice(raw, anchor["start_byte"], anchor["end_byte"])
    if anchor["parser_fp"] != parser_fp or anchor["quote_hash"] != sha256(quote).hexdigest():
        raise InvalidAnchor("Anchor fingerprint does not match.")
    return quote


def trace_anchor(
    ctx: CaptureContext, anchor: Anchor, parser_fp: str, authority: AuthorityPort, raw_store: RawStorePort
) -> bytes:
    source = authority.resolve_source(ctx, anchor["source"])
    return resolve_anchor(anchor, raw_store.get(ctx, source.raw_ref, None), parser_fp)
