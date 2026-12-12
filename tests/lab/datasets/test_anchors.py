from cognia.lab.datasets.anchors import map_span


def test_ui09_korean_char_to_byte_offsets():
    ctx = "서울은 대한민국의 수도이다."
    r = map_span(ctx, 0, "서울")
    assert r.status == "OK" and (r.byte_start, r.byte_end) == (0, 6)
    r = map_span(ctx, ctx.index("수도"), "수도")
    assert r.status == "OK"
    assert ctx.encode("utf-8")[r.byte_start : r.byte_end].decode("utf-8") == "수도"
    assert r.byte_start == len("서울은 대한민국의 ".encode("utf-8"))


def test_ui09_crlf_counts_both_chars():
    ctx = "첫 줄\r\n둘째 줄 정답입니다"
    start = ctx.index("정답")
    r = map_span(ctx, start, "정답")
    assert r.status == "OK"
    assert ctx.encode("utf-8")[r.byte_start : r.byte_end] == "정답".encode("utf-8")


def test_ui09_crlf_normalized_context_reports_mismatch_not_silently_fixed():
    original = "첫 줄\r\n둘째 줄 정답입니다"
    start = original.index("정답")  # offset computed on the CRLF text
    normalized = original.replace("\r\n", "\n")
    r = map_span(normalized, start, "정답")
    assert r.status == "MISMATCH"
    assert r.byte_start is None
    assert normalized.index("정답") in r.candidates
    assert "mismatch" in r.reason.lower()


def test_ui09_out_of_range_and_invalid():
    assert map_span("abc", 5, "c").status == "OUT_OF_RANGE"
    assert map_span("abc", -1, "a").status == "OUT_OF_RANGE"
    assert map_span("abc", 0, "").status == "INVALID"


def test_ui09_matching_span_with_unpaired_surrogate_in_source_is_invalid():
    assert map_span("abc\ud800", 0, "abc").status == "INVALID"


def test_ui09_astral_char_counts_as_one_codepoint():
    ctx = "😀 한글 정답"
    r = map_span(ctx, ctx.index("정답"), "정답")
    assert r.status == "OK" and r.byte_start == len("😀 한글 ".encode("utf-8"))
