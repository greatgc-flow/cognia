import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from cognia.lab.datasets import readers
from cognia.lab.datasets.readers import read_preview


def test_ui09_jsonl_preview_bounded(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"q":"한국어 질문","n":1}\nnot json\n[1]\n{"q":"' + "가" * 100 + '","n":2}\n{"q":"c"}\n', encoding="utf-8")
    r = read_preview(p, max_rows=2, max_cell_bytes=10)
    assert r.status == "OK"
    assert len(r.rows) == 2
    assert r.skipped == 2
    assert r.truncated is True
    assert r.columns == ("n", "q")
    assert all(len(str(v).encode("utf-8")) <= 10 for row in r.rows for v in row.values())
    assert r.rows[1]["q"] == "가가가"  # never splits a UTF-8 character
    assert r.rows[0]["q"].startswith("한국")


def test_ui09_untrusted_text_stays_plain_string(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"q":"<script>alert(1)</script> {{x}} $(rm -rf)","o":{"k":[1,2]}}\n', encoding="utf-8")
    r = read_preview(p)
    assert r.rows[0]["q"] == "<script>alert(1)</script> {{x}} $(rm -rf)"
    assert isinstance(r.rows[0]["o"], str) and r.rows[0]["o"] == '{"k":[1,2]}'


def test_ui09_csv_and_tsv(tmp_path):
    c = tmp_path / "a.csv"
    c.write_text("id,text\n1,\"a,b\"\n2,안녕\n", encoding="utf-8-sig")
    r = read_preview(c)
    assert r.columns == ("id", "text") and r.rows[0]["text"] == "a,b" and r.rows[1]["text"] == "안녕"
    t = tmp_path / "a.tsv"
    t.write_text("id\ttext\n1\thello\n", encoding="utf-8")
    assert read_preview(t).rows[0] == {"id": "1", "text": "hello"}


def test_ui09_plain_text_lines(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes("첫째\r\n둘째\n셋째".encode("utf-8"))
    r = read_preview(p, max_rows=2)
    assert r.columns == ("text",)
    assert [x["text"] for x in r.rows] == ["첫째", "둘째"]
    assert r.truncated is True


@pytest.fixture
def bytes_consumed(monkeypatch):
    consumed = []
    open_path = Path.open

    @contextmanager
    def tracked_open(path, mode="r", *args, **kwargs):
        with open_path(path, mode, *args, **kwargs) as stream:
            yield stream
            if mode == "rb":
                consumed.append(stream.tell())

    monkeypatch.setattr(Path, "open", tracked_open)
    return consumed


def test_ui09_huge_line_does_not_load_unbounded(tmp_path, bytes_consumed):
    p = tmp_path / "a.txt"
    p.write_text("x" * 5_000_000 + "\nok\n", encoding="utf-8")
    r = read_preview(p, max_cell_bytes=16, max_line_bytes=1000, max_scan_bytes=4096)
    assert r.rows[0]["text"] == "x" * 16
    assert r.truncated is True
    assert bytes_consumed == [4096]


def test_ui09_jsonl_scan_budget_bounds_skipped_rows(tmp_path, bytes_consumed):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b"bad\n" * 1000 + b'{"q":"ok"}\n')
    r = read_preview(p, max_scan_bytes=64)
    assert r.status == "OK" and r.truncated and r.rows == ()
    assert r.skipped == 16 and bytes_consumed == [64]


def test_ui09_jsonl_rejects_oversized_line_with_valid_prefix(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b'{"q":"bad"}     extra\n{"q":"ok"}\n')
    r = read_preview(p, max_line_bytes=16)
    assert r.rows == ({"q": "ok"},) and r.skipped == 1


@pytest.mark.parametrize("suffix,separator", [(".csv", b","), (".tsv", b"\t")])
def test_ui09_delimited_bounds_multiline_header_before_parsing(tmp_path, suffix, separator):
    p = tmp_path / f"a{suffix}"
    p.write_bytes(b'id' + separator + b'"123456789\n123456789"\n1' + separator + b'ok\n')
    r = read_preview(p, max_line_bytes=20)
    assert r.status == "OK" and r.truncated and r.columns == () and r.rows == ()


def test_ui09_csv_bounds_multiline_record_before_parsing(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes(b'id,text\n1,"ab\ncd"\n2,"123456789\n123456789"\n3,ok\n')
    r = read_preview(p, max_line_bytes=20)
    assert r.status == "OK" and r.truncated and r.rows == ({"id": "1", "text": "ab\ncd"},)


def test_ui09_csv_does_not_return_record_cut_by_scan_budget(tmp_path, bytes_consumed):
    p = tmp_path / "a.csv"
    p.write_bytes(b'id,text\n1,"ab\ncd"\n2,too-long\n')
    r = read_preview(p, max_scan_bytes=23)
    assert r.status == "OK" and r.truncated and r.rows == ({"id": "1", "text": "ab\ncd"},)
    assert bytes_consumed == [23]


def test_ui09_jsonl_preview_names_and_values_are_valid_utf8(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b'{"\\ud800":"column"}\n{"q":"\\udfff","nested":{"\\ud800":["\\udfff"]}}\n{"q":"ok"}\n')
    r = read_preview(p)
    assert r.status == "OK" and r.rows[-1] == {"q": "ok"}
    assert len(r.rows) == 2
    json.dumps((r.columns, r.rows), ensure_ascii=False).encode("utf-8")


@pytest.fixture
def fake_arrow(monkeypatch):
    class ArrowInvalid(ValueError):
        pass

    arrow = ModuleType("pyarrow")
    arrow.ArrowInvalid = ArrowInvalid
    arrow.ArrowException = ArrowInvalid
    arrow.parquet = ModuleType("pyarrow.parquet")
    monkeypatch.setitem(sys.modules, "pyarrow", arrow)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", arrow.parquet)
    monkeypatch.setattr(readers, "_pyarrow_available", lambda: True)
    return arrow


def test_ui09_parquet_decode_budget_checked_before_batch(tmp_path, fake_arrow):
    p = tmp_path / "large.parquet"
    p.write_bytes(b"PAR1meta\x04\x00\x00\x00PAR1")
    chunk = SimpleNamespace(total_uncompressed_size=64 * 1024**2, total_compressed_size=1024, num_values=1)
    group = SimpleNamespace(num_rows=1, num_columns=1, total_byte_size=chunk.total_uncompressed_size,
                            column=lambda _: chunk)

    def decode(**kwargs):
        pytest.fail("oversized row group reached the decoder")

    def open_parquet(*args, **kwargs):
        return SimpleNamespace(
            metadata=SimpleNamespace(num_rows=1, num_row_groups=1, serialized_size=4,
                                     row_group=lambda _: group),
            schema_arrow=SimpleNamespace(names=["text"]),
            iter_batches=decode,
            close=lambda: None,
        )

    fake_arrow.parquet.ParquetFile = open_parquet
    r = read_preview(p)
    assert r.status == "OK" and r.truncated and r.rows == ()


def test_ui09_parquet_malformed_footer_reports_error(tmp_path, fake_arrow):
    p = tmp_path / "invalid.parquet"
    p.write_bytes(b"PAR1meta\x04\x00\x00\x00PAR1")

    def malformed(*args, **kwargs):
        raise fake_arrow.ArrowInvalid("malformed footer")

    fake_arrow.parquet.ParquetFile = malformed
    assert read_preview(p).status == "ERROR"


@pytest.mark.parametrize("malformed", [False, True])
def test_ui09_parquet_keeps_small_prefix_and_handles_decode_failure(tmp_path, fake_arrow, malformed):
    p = tmp_path / "groups.parquet"
    p.write_bytes(b"PAR1meta\x04\x00\x00\x00PAR1")
    sizes = (16, 64 * 1024**2)
    groups = [
        SimpleNamespace(
            num_rows=1, num_columns=1, total_byte_size=size,
            column=lambda _, size=size: SimpleNamespace(
                total_uncompressed_size=size, total_compressed_size=8, num_values=1,
            ),
        )
        for size in sizes
    ]

    def decode(*, row_groups=None, **kwargs):
        if malformed:
            raise fake_arrow.ArrowInvalid("malformed data page")
        assert row_groups == [0]
        yield SimpleNamespace(nbytes=10, num_rows=1, to_pylist=lambda: [{"text": "hello"}])

    fake_arrow.parquet.ParquetFile = lambda *args, **kwargs: SimpleNamespace(
        metadata=SimpleNamespace(num_rows=2, num_row_groups=2, serialized_size=4,
                                 row_group=groups.__getitem__),
        schema_arrow=SimpleNamespace(names=["text"]),
        iter_batches=decode,
        close=lambda: None,
    )
    r = read_preview(p, max_cell_bytes=3)
    if malformed:
        assert r.status == "ERROR"
    else:
        assert r.status == "OK" and r.truncated and r.rows == ({"text": "hel"},)


def test_ui09_parquet_unsupported_without_pyarrow(tmp_path, monkeypatch):
    monkeypatch.setattr(readers, "_pyarrow_available", lambda: False)
    p = tmp_path / "a.parquet"
    p.write_bytes(b"PAR1")
    r = read_preview(p)
    assert r.status == "UNSUPPORTED"
    assert "pip extra 'data'" in r.remediation


def test_ui09_unknown_extension_and_missing_file(tmp_path):
    assert read_preview(tmp_path / "x.bin").status == "UNSUPPORTED"
    assert read_preview(tmp_path / "nope.jsonl").status == "ERROR"
