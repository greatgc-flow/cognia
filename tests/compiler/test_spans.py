from hashlib import sha256
from pathlib import Path
from unittest.mock import create_autospec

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


def parse_fixture(path: Path, raw: bytes, candidates: tuple[tuple[int, int], ...]):
    from cognia.compiler.spans import parse_spans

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
    return parse_spans(ctx, SOURCE, authority=authority, raw_store=raw_store, parser_fp=PARSER_FP, parse=parse)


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
