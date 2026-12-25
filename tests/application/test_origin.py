"""An anchor a user sees names the file under the import root and the lines of its bytes."""

import sqlite3
from contextlib import closing

import pytest

from cognia.application.evidence_config import _LocalEvidenceConfig
from cognia.contracts import cks
from cognia.domain.anchors import make_anchor
from cognia.storage.capture import SQLiteCaptureStore
from cognia.storage.publish import Publisher
from tests.application.test_evidence import FTS, config as config, failed_read, ingest_args, kb as kb, success, trace_args
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


def capture(config, kb, path, raw):
    # The built-in renderer assigns one unit per searchable span of any file.
    config.render = _LocalEvidenceConfig.render
    target = config.import_root / path
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(raw)
    return success(kb(ingest_args(path, f"origin-{target.stem}")), "ACCEPTED")["data"]["source_ref"]


def search(kb):
    result = success(kb(("search", "watermark", "--mode", "fts")))
    cks.validate_result("search", result)
    return result["data"]["hits"]


def read(kb, target):
    result = success(kb(("read", target["id"], "--revision", str(target["revision"]))))
    cks.validate_result("read", result)
    return result["data"]


def trace(kb, ref):
    result = success(kb(trace_args(ref)))
    cks.validate_result("trace", result)
    return result["data"]


def origin(line_start, line_end, path="notes.txt"):
    return {"root_id": "documents", "relative_path": path, "line_start": line_start, "line_end": line_end}


@pytest.mark.parametrize(("raw", "line"), [
    pytest.param("첫 줄\r\n둘째 줄\r\n검토 watermark\r\n".encode(), 3, id="crlf"),
    pytest.param("첫 줄\n둘째 줄\n검토 watermark\n".encode(), 3, id="lf"),
    pytest.param("첫 줄\r둘째 줄\r검토 watermark\r".encode(), 3, id="cr"),
    pytest.param("첫 줄\r\n둘째 줄\n셋째 줄\r검토 watermark\n".encode(), 4, id="mixed"),
    pytest.param("첫 줄\n\n검토 watermark".encode(), 3, id="no-final-ending"),
])
def test_line_numbers_count_every_line_ending(config, kb, raw, line):
    capture(config, kb, "notes.txt", raw)

    [hit] = search(kb)

    assert hit["anchors"][0].get("origin") == origin(line, line)
    assert read(kb, hit["target"])["anchors"][0].get("origin") == origin(line, line)


def test_each_hit_names_its_own_file_and_line(config, kb):
    capture(config, kb, "notes.txt", b"watermark one\nplain\nwatermark two\n")
    capture(config, kb, "minutes/review.txt", b"plain\nwatermark three\n")

    anchors = [anchor for hit in search(kb) for anchor in hit["anchors"]]

    assert all("origin" in anchor for anchor in anchors), anchors
    assert sorted((a["origin"] for a in anchors), key=lambda o: (o["relative_path"], o["line_start"])) == [
        origin(2, 2, "minutes/review.txt"), origin(1, 1), origin(3, 3),
    ]


@pytest.mark.parametrize("case", ["batch-hit", "batch-miss", "denied"])
def test_ranked_search_reuses_resolved_origins(config, kb, monkeypatch, case):
    paths = ("audit.txt", "minutes.txt", "notes.txt") if case == "batch-hit" else ("notes.txt",)
    expected_anchors = []
    for path in paths:
        raw = f"heading\nwatermark {path}\n".encode()
        source = capture(config, kb, path, raw)
        anchor = make_anchor(source, raw, len(b"heading\n"), len(raw), config.parser_fp)
        expected_anchors.append({**anchor, "origin": origin(2, 2, path)})

    last_source = expected_anchors[-1]["source"]
    warnings = [{"code": "LEXICAL_ONLY", "ref": None}]
    if case == "batch-hit":
        (config.import_root / paths[-1]).unlink()
        warnings.append({
            "code": "SOURCE_FILE_MISSING",
            "ref": last_source["id"],
            "safe_message": "File notes.txt is no longer in import root documents; run kb remove to drop it.",
        })
    if case == "denied":
        # Ranking checks the source. Deny the span so it still reaches decoration.
        [hit] = search(kb)
        config.policy.denied_ref = hit["target"]

    def ref_key(ref):
        return ref["namespace"], ref["kind"], ref["id"], ref["revision"]

    selected = {ref_key(anchor["source"]) for anchor in expected_anchors}
    search_pinned = Publisher.search_pinned
    resolve_sources = SQLiteCaptureStore.resolve_sources
    resolve_source = SQLiteCaptureStore.resolve_source
    get = SQLiteCaptureStore.get

    def finish_ranking(publisher, ctx, token, query, *, rank=None, select=None):
        nonlocal ranked
        assert rank is not None
        found = search_pinned(publisher, ctx, token, query, rank=rank, select=select)
        ranked = True
        return found

    def record_batch(store, ctx, refs):
        found = resolve_sources(store, ctx, refs)
        # Leave the publisher's visibility batches intact.
        if ranked:
            if omit_from_batch:
                del found[ref_key(last_source)]
            batches.append(({ref_key(ref) for ref in refs}, set(found)))
        return found

    def record_single(store, ctx, ref):
        singles.append(ref_key(ref))
        return resolve_source(store, ctx, ref)

    def record_read(store, ctx, ref, byte_range):
        reads.append(ref)
        return get(store, ctx, ref, byte_range)

    monkeypatch.setattr(Publisher, "search_pinned", finish_ranking)
    monkeypatch.setattr(SQLiteCaptureStore, "resolve_sources", record_batch)
    monkeypatch.setattr(SQLiteCaptureStore, "resolve_source", record_single)
    monkeypatch.setattr(SQLiteCaptureStore, "get", record_read)

    for omit_from_batch in ((False, True) if case == "denied" else (case == "batch-miss",)):
        ranked = False
        batches, singles, reads = [], [], []
        response = kb(FTS)
        if case == "denied":
            failed_read(response, "DENIED")
            assert reads == []
        else:
            result = success(response)
            cks.validate_result("search", result)
            assert [anchor for hit in result["data"]["hits"] for anchor in hit["anchors"]] == expected_anchors
            assert result["warnings"] == warnings

        assert batches == [(selected, set() if omit_from_batch else selected)]
        assert singles == ([ref_key(last_source)] if case == "batch-miss" else [])


def test_multi_line_span_names_first_and_last_line(config, kb):
    lines = (b"title\r\n", b"first watermark\r\n", b"second line\n", b"third line\r", b"tail\r\n")
    start = len(lines[0])
    end = start + len(b"".join(lines[1:4]))
    config.parse = lambda raw: [(start, end)]
    capture(config, kb, "notes.txt", b"".join(lines))

    [hit] = search(kb)
    found = hit["anchors"][0].get("origin")

    assert found == origin(2, 4)
    # JSON Schema cannot compare two fields, so the order of the lines is checked here.
    assert found["line_end"] >= found["line_start"]
    assert read(kb, hit["target"])["anchors"][0].get("origin") == origin(2, 4)


def test_span_inside_a_line_names_that_line(config, kb):
    raw = b"title\nbefore watermark after\ntail\n"
    start = raw.index(b"watermark")
    config.parse = lambda raw: [(start, start + len(b"watermark"))]
    capture(config, kb, "notes.txt", raw)

    [hit] = search(kb)

    assert hit["anchors"][0].get("origin") == origin(2, 2)


def test_trace_names_the_lines_of_a_span_but_not_of_a_source(config, kb):
    capture(config, kb, "notes.txt", "첫 줄\r\n검토 watermark\r\n".encode())
    [hit] = search(kb)

    assert trace(kb, hit["target"]).get("origin") == origin(2, 2)
    assert "origin" not in trace(kb, hit["anchors"][0]["source"])


def test_source_without_a_path_has_no_origin(config, kb):
    capture(config, kb, "notes.txt", b"first\nwatermark\n")
    [hit] = search(kb)
    assert hit["anchors"][0].get("origin") == origin(2, 2)

    # The local capture command takes paths only, so the stored origin is rewritten.
    with closing(sqlite3.connect(config.import_root / "capture.sqlite")) as db, db:
        assert db.execute("UPDATE source SET origin_kind='inline', root_id=''").rowcount == 1

    [hit] = search(kb)
    assert "origin" not in hit["anchors"][0]
    assert "origin" not in read(kb, hit["target"])["anchors"][0]
    assert "origin" not in trace(kb, hit["target"])
