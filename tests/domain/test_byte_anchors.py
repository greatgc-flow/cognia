from hashlib import sha256

import pytest


def test_mfx02_at02_at26_anchors_measure_original_utf8_bytes():
    from cognia.domain.anchors import InvalidAnchor, make_anchor, resolve_anchor

    raw = bytes.fromhex("eab080410d0a")
    source = {"namespace": "fixture", "kind": "source_version", "id": "S1", "revision": 1}
    parser_fp = sha256(b"fixture-parser").hexdigest()
    for start, end, exact in [(0, 3, raw[:3]), (3, 4, b"A"), (4, 6, b"\r\n")]:
        anchor = make_anchor(source, raw, start, end, parser_fp)
        assert anchor["source"] == source
        assert (anchor["start_byte"], anchor["end_byte"]) == (start, end)
        assert anchor["quote_hash"] == sha256(exact).hexdigest()
        assert resolve_anchor(anchor, raw, parser_fp) == exact

    for start, end in [(0, 1), (1, 3), (3, 3), (-1, 3), (4, 7)]:
        with pytest.raises(InvalidAnchor):
            make_anchor(source, raw, start, end, parser_fp)
    with pytest.raises(InvalidAnchor):
        resolve_anchor(anchor, raw[:4] + b"\n\n", parser_fp)
    with pytest.raises(InvalidAnchor):
        resolve_anchor(anchor, raw, "0" * 64)
