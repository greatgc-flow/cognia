from hashlib import sha256
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from cognia.compiler import spans
from cognia.contracts.ports import (
    AuthorityPort,
    CaptureContext,
    NotFound,
    RawStorePort,
    RefV1,
    SourceOrigin,
    SourceVersion,
)


TEXT = bytes.fromhex("eab080410d0a")  # 가, A, CRLF
PARSER_FP = sha256(b"fixture-parser").hexdigest()
SOURCE: RefV1 = {"namespace": "fixture", "kind": "source_version", "id": "S1", "revision": 1}


def parse_fixture(
    path: Path, raw: bytes, candidates: tuple[tuple[int, int], ...], *, overlap_bytes: int = 0,
):
    path.write_bytes(raw)
    ctx = CaptureContext("fixture-actor", "fixture", ("fixture-scope",), "fixture-snapshot")
    raw_ref: RefV1 = {
        "namespace": ctx.namespace,
        "kind": "raw",
        "id": sha256(raw).hexdigest(),
        "revision": 1,
    }

    def resolve_source(request_ctx, ref):
        if (request_ctx, ref) != (ctx, SOURCE):
            raise NotFound("Source version not found.")
        return SourceVersion(SOURCE.copy(), SourceOrigin("path", "fixture-root", path.name), raw_ref)

    def get(request_ctx, ref, byte_range):
        if (request_ctx, ref, byte_range) != (ctx, raw_ref, None):
            raise NotFound("Raw object not found.")
        return path.read_bytes()

    def parse(parser_input):
        if parser_input != raw:
            raise ValueError("Parser must receive the original captured bytes.")
        return candidates

    authority = create_autospec(AuthorityPort, instance=True, spec_set=True)
    authority.resolve_source.side_effect = resolve_source
    authority.unit_of_work.side_effect = RuntimeError("Compiler must not open a write transaction.")
    raw_store = create_autospec(RawStorePort, instance=True, spec_set=True)
    raw_store.get.side_effect = get
    raw_store.put.side_effect = RuntimeError("Compiler must not write captured bytes.")
    return spans.parse_spans(
        ctx, SOURCE, authority=authority, raw_store=raw_store, parser_fp=PARSER_FP,
        parse=parse, overlap_bytes=overlap_bytes,
    )


def expected_anchor(start: int, end: int, quote: bytes):
    return {
        "source": SOURCE,
        "start_byte": start,
        "end_byte": end,
        "quote_hash": sha256(quote).hexdigest(),
        "parser_fp": PARSER_FP,
    }


def test_mfx02_bytes(tmp_path):
    batch = parse_fixture(tmp_path / "captured.txt", TEXT, ((0, 3), (3, 4), (4, 6)))
    assert batch.primary[0].anchor == expected_anchor(0, 3, bytes.fromhex("eab080"))


def test_mfx02_ascii(tmp_path):
    batch = parse_fixture(tmp_path / "captured.txt", TEXT, ((0, 3), (3, 4), (4, 6)))
    assert batch.primary[1].anchor == expected_anchor(3, 4, b"A")


def test_mfx02_crlf(tmp_path):
    batch = parse_fixture(tmp_path / "captured.txt", TEXT, ((0, 3), (3, 4), (4, 6)))
    assert batch.primary[2].anchor == expected_anchor(4, 6, b"\r\n")


def test_mfx02_boundary(tmp_path):
    batch = parse_fixture(tmp_path / "captured.txt", TEXT, ((1, 3),))
    assert sum(span.anchor is not None for span in batch.primary) == 0


def test_mfx19_pending(tmp_path):
    # The fake Markdown parser offers no candidate for this unresolved reference.
    raw = b"[label][missing]\r\n\xff"
    batch = parse_fixture(tmp_path / "captured.md", raw, ())
    owned_offsets = [
        offset for span in batch.primary for offset in range(span.start_byte, span.end_byte)
    ]
    assert (owned_offsets, {span.disposition for span in batch.primary}) == (
        list(range(len(raw))),
        {"pending"},
    )


def test_spans_positive_overlap_references_neighbors_within_byte_window(tmp_path):
    ranges = ((0, 1), (1, 2), (2, 3))
    batch = parse_fixture(tmp_path / "captured.txt", b"abc", ranges, overlap_bytes=1)
    assert tuple((span.start_byte, span.end_byte) for span in batch.primary) == ranges
    assert batch.overlap_map == {0: (1,), 1: (0, 2), 2: (1,)}


def test_spans_empty_input_has_no_primary_or_context(tmp_path):
    batch = parse_fixture(tmp_path / "empty.txt", b"", (), overlap_bytes=1)
    assert (batch.primary, batch.overlap_map) == ((), {})


def test_spans_overlapping_candidates_form_one_pending_union(tmp_path):
    batch = parse_fixture(tmp_path / "captured.txt", b"abcd", ((1, 3), (0, 2), (3, 4)))
    pending, text = batch.primary
    assert pending == spans.PrimarySpan(0, 3, sha256(b"abc").hexdigest(), "pending", None)
    assert text.anchor == expected_anchor(3, 4, b"d")


@pytest.mark.parametrize(("candidates", "overlap_bytes", "message"), [
    ((), -1, "nonnegative byte count"),
    ((), True, "nonnegative byte count"),
    (b"bad", 0, "sequence of byte ranges"),
    (((0,),), 0, "pair of byte offsets"),
    (((0, 2),), 0, "outside the source byte range"),
])
def test_spans_rejects_invalid_request(tmp_path, candidates, overlap_bytes, message):
    with pytest.raises(spans.InvalidSpanRequest, match=message) as failure:
        parse_fixture(tmp_path / "captured.txt", b"a", candidates, overlap_bytes=overlap_bytes)
    assert failure.value.code == "INVALID_REQUEST"


@pytest.mark.parametrize("missing", ["source", "raw"])
def test_spans_propagates_not_found(missing):
    ctx = CaptureContext("fixture-actor", "fixture", ("fixture-scope",), "fixture-snapshot")
    raw_ref: RefV1 = {**SOURCE, "kind": "raw"}
    authority = create_autospec(AuthorityPort, instance=True, spec_set=True)
    raw_store = create_autospec(RawStorePort, instance=True, spec_set=True)
    failure = NotFound(f"Missing {missing}")
    if missing == "source":
        authority.resolve_source.side_effect = failure
    else:
        authority.resolve_source.return_value = SourceVersion(
            SOURCE, SourceOrigin("path", "fixture-root", "captured.txt"), raw_ref,
        )
        raw_store.get.side_effect = failure

    with pytest.raises(NotFound) as raised:
        spans.parse_spans(
            ctx, SOURCE, authority=authority, raw_store=raw_store, parser_fp=PARSER_FP, parse=lambda _: (),
        )
    assert raised.value is failure


def test_spans_rejects_primary_ranges_with_incorrect_total_width(tmp_path, monkeypatch):
    monkeypatch.setattr(spans, "_candidate_groups", lambda *_: iter(((0, 2, False), (1, 3, False))))

    with pytest.raises(spans.InvalidSpanRequest) as failure:
        parse_fixture(tmp_path / "captured.txt", b"abc", ())
    assert failure.value.code == "INVALID_REQUEST"


def test_spans_rejects_noncontiguous_primary_ranges_of_correct_total_width(tmp_path, monkeypatch):
    primary_span = spans.PrimarySpan

    def shift_second_span(start, end, *metadata):
        offset = int(start == 1)
        return primary_span(start + offset, end + offset, *metadata)

    monkeypatch.setattr(spans, "PrimarySpan", shift_second_span)

    with pytest.raises(spans.InvalidSpanRequest) as failure:
        parse_fixture(tmp_path / "captured.txt", b"abc", ((0, 1), (1, 2), (2, 3)))
    assert failure.value.code == "INVALID_REQUEST"
