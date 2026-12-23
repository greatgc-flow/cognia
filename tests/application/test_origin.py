"""An anchor a user sees names the file under the import root and the lines of its bytes."""

import sqlite3
from contextlib import closing

import pytest

from cognia.application.evidence_config import _LocalEvidenceConfig
from cognia.contracts import cks
from tests.application.test_evidence import config as config, ingest_args, kb as kb, success, trace_args
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


def capture(config, kb, path, raw):
    # The built-in renderer assigns one unit per searchable span of any file.
    config.render = _LocalEvidenceConfig.render
    target = config.import_root / path
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(raw)
    success(kb(ingest_args(path, f"origin-{target.stem}")), "ACCEPTED")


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
