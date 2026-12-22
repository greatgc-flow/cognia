"""Repro M1: search concatenates hits per source in manifest order and truncates at top_k.

NOT RUN by the auditor (pytest is unavailable in the audit session).
Needs the E2 harness, so copy this file into cognia/tests/application/ and run:
    .venv/Scripts/python -m pytest tests/application/test_r_search_cross_source.py -q
Expected today: FAIL. Source A (ingested first, so carried and iterated first)
yields 25 "watermark" lines; the CLI caps top_k at 20; source B's single,
best-matching line is dropped and next_cursor is None.
"""

from hashlib import sha256

from tests.application.test_evidence import (  # noqa: F401  (fixtures)
    _publication_run, config, ingest_args, kb, parse_lines, publication_root, success,
)

A_RAW = "".join(f"watermark filler {n:02d} alpha beta gamma\n" for n in range(25)).encode()
B_RAW = b"watermark\n"


def _per_line_render(batch, pieces):
    raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
    tag = sha256(raw).hexdigest()[:8]
    ids = {start: f"{tag}-{start}" for start, _ in parse_lines(raw)}
    return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}


def test_best_hit_from_second_source_is_not_silently_cut(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", _per_line_render)
    (config.import_root / "bulk-a.txt").write_bytes(A_RAW)
    (config.import_root / "single-b.txt").write_bytes(B_RAW)
    success(kb(ingest_args("bulk-a.txt", "bulk-a")), "ACCEPTED")
    success(kb(ingest_args("single-b.txt", "single-b")), "ACCEPTED")

    data = success(kb(("search", "watermark", "--mode", "fts")))["data"]
    b_unit = f"{sha256(B_RAW).hexdigest()[:8]}-0"
    units = [hit["unit_id"] for hit in data["hits"]]

    assert len(units) == 20  # harness sanity: CLI top_k
    # Either B's (highest-bm25) line is returned, or truncation is at least signalled.
    assert b_unit in units or data["next_cursor"] is not None, units
