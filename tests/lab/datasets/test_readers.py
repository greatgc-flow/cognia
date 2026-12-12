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


def test_ui09_huge_line_does_not_load_unbounded(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("x" * 5_000_000 + "\nok\n", encoding="utf-8")
    r = read_preview(p, max_cell_bytes=16, max_line_bytes=1000)
    assert r.rows[0]["text"] == "x" * 16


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
