"""Lane A of wave-1231: external canon snapshot reader (S1-S13)."""

from __future__ import annotations

import inspect
import json
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from cognia.retrieval import canon_snapshot as cs
from cognia.retrieval.canon_snapshot import (
    NO_RULES,
    Passage,
    SnapshotRefused,
    Unresolved,
    check_evidence,
    line_spans,
    load_allowlist,
    load_locator_rules,
    load_snapshot,
    main,
    resolve,
)
from tests.retrieval.canon_fixtures import (
    ALPHA_TEXT,
    COMMIT1,
    COMMIT2,
    MIXED_TEXT,
    STEPS_TEXT,
    TEST_RULES,
    entry,
    fake_canon_tree,
    fingerprint,
    rewrite_digest,
    sha,
    standard_entries,
    write_allowlist,
    write_export,
    write_rules,
)

S = "ZZ-SENTINEL-9"


def build(
    tmp_path: Path,
    entries: list[dict[str, Any]] | None = None,
    withheld: Sequence[str] = (),
    allow: Sequence[str] | None = None,
    *,
    allow_commit: str = COMMIT1,
    recipient: str = "any",
    **kw: Any,
) -> tuple[Path, Path]:
    entries = standard_entries() if entries is None else entries
    ids = [e["id"] for e in entries] if allow is None else allow
    exp = write_export(tmp_path / "export", entries, list(withheld), **kw)
    al = write_allowlist(tmp_path / "export", ids, commit=allow_commit, recipient=recipient)
    return exp, al


def load(
    tmp_path: Path,
    entries: list[dict[str, Any]] | None = None,
    withheld: Sequence[str] = (),
    allow: Sequence[str] | None = None,
    *,
    echo: str | None = None,
    **kw: Any,
) -> cs.Snapshot:
    exp, al = build(tmp_path, entries, withheld, allow, **kw)
    return load_snapshot(exp, load_allowlist(al), echo=echo)


def refused(fn: Callable[[], object]) -> SnapshotRefused:
    with pytest.raises(SnapshotRefused) as ei:
        fn()
    return ei.value


# ---- S1 -------------------------------------------------------------------


def _extra_field(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["zz_extra"] = "ZZ-X"


def _extra_field_and_kind(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["zz_extra"] = "ZZ-X"
    r.append({"record": "future", "text": "ZZ-X"})


@pytest.mark.parametrize(
    "schema,mutate,code",
    [
        ("1.0", None, None),
        ("2.0", None, "SCHEMA_UNSUPPORTED"),
        ("1.0", _extra_field, "RECORD_INVALID"),
        ("1.1", _extra_field_and_kind, None),
    ],
)
def test_s1_schema_versions(tmp_path: Path, schema: str, mutate: Any, code: str | None) -> None:
    ents = [entry("demo-a", "hello")]
    if code is None:
        snap = load(tmp_path, ents, schema=schema, mutate=mutate)
        assert snap.schema == schema
        assert "ZZ-X" not in repr(snap)
        assert set(snap.entries) == {"demo-a"}
    else:
        assert refused(lambda: load(tmp_path, ents, schema=schema, mutate=mutate)).code == code


# ---- S2 -------------------------------------------------------------------


def _m(fn: Callable[[dict[str, Any], list[Any]], None]) -> Any:
    return fn


def _case1(h: dict[str, Any], r: list[Any]) -> None:
    h["record"] = "entry"


def _case2(h: dict[str, Any], r: list[Any]) -> None:
    del r[0]["sha256"]


def _case3(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["text"] = 5


def _case4(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["id"] = "a:" + S


def _case5(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["path"] = "../" + S


def _case6(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["role"] = S


def _case7(h: dict[str, Any], r: list[Any]) -> None:
    r[0] = (
        '{"record":"entry","id":"demo-a","id":"demo-' + S + '","path":"notes/a.md",'
        '"role":"content","sha256":"' + sha(b"hello") + '","text":"hello"}'
    )


def _case8(h: dict[str, Any], r: list[Any]) -> None:
    r[1]["text"] = S


def _case9(h: dict[str, Any], r: list[Any]) -> None:
    r[0] = entry("demo-" + S, "hello")
    r.append(entry("demo-" + S, "hello"))


def _case10(h: dict[str, Any], r: list[Any]) -> None:
    r[1]["id"] = "a/" + S


def _case11(h: dict[str, Any], r: list[Any]) -> None:
    r[0]["id"] = "demo-a\n" + S


def _case12(h: dict[str, Any], r: list[Any]) -> None:
    h["synthetic"] = S


def _case13(h: dict[str, Any], r: list[Any]) -> None:
    h["withheld_documents"] = -1


def _case14(h: dict[str, Any], r: list[Any]) -> None:
    h["withheld_documents"] = True


S2_CASES = [
    ("first_line_entry", _case1, "RECORD_INVALID"),
    ("missing_sha", _case2, "RECORD_INVALID"),
    ("text_number", _case3, "RECORD_INVALID"),
    ("id_colon", _case4, "RECORD_INVALID"),
    ("path_dotdot", _case5, "RECORD_INVALID"),
    ("bad_role", _case6, "RECORD_INVALID"),
    ("dup_key", _case7, "RECORD_INVALID"),
    ("withheld_text", _case8, "RECORD_INVALID"),
    ("dup_id", _case9, "DUPLICATE_ID"),
    ("withheld_slash", _case10, "RECORD_INVALID"),
    ("id_lf", _case11, "RECORD_INVALID"),
    ("synthetic_str", _case12, "RECORD_INVALID"),
    ("withheld_docs_negative", _case13, "RECORD_INVALID"),
    ("withheld_docs_bool", _case14, "RECORD_INVALID"),
]


@pytest.mark.parametrize("mutate,code", [c[1:] for c in S2_CASES], ids=[c[0] for c in S2_CASES])
def test_s2_invalid_records(tmp_path: Path, mutate: Any, code: str) -> None:
    exp, al = build(tmp_path, [entry("demo-a", "hello")], ["demo-w"], mutate=mutate)
    err = refused(lambda: load_snapshot(exp, load_allowlist(al)))
    assert err.code == code
    assert S not in str(err)
    assert S not in err.detail


# ---- S3 -------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["bom", "bad_byte", "surrogate"])
def test_s3_encoding(tmp_path: Path, kind: str) -> None:
    def add_raw(h: dict[str, Any], r: list[Any]) -> None:
        r.append(
            '{"record":"entry","id":"demo-s","path":"notes/s.md","role":"content",'
            '"sha256":"' + "0" * 64 + '","text":"\\ud800"}'
        )

    ents = [entry("demo-a", "qqq")]
    if kind == "surrogate":
        exp, al = build(tmp_path, ents, mutate=add_raw)
    else:
        exp, al = build(tmp_path, ents)
        data = exp.read_bytes()
        if kind == "bom":
            exp.write_bytes(b"\xef\xbb\xbf" + data)
        else:
            exp.write_bytes(data.replace(b"qqq", b"q\xffq"))
            rewrite_digest(exp)
    assert refused(lambda: load_snapshot(exp, load_allowlist(al))).code == "ENCODING_INVALID"


# ---- S4 -------------------------------------------------------------------


def test_s4_integrity_byte(tmp_path: Path) -> None:
    exp, al = build(tmp_path, [entry("demo-a", "qqq")])
    exp.write_bytes(exp.read_bytes().replace(b"qqq", b"qqr"))
    assert refused(lambda: load_snapshot(exp, load_allowlist(al))).code == "DIGEST_MISMATCH"


def test_s4_integrity_truncated(tmp_path: Path) -> None:
    exp, al = build(tmp_path, standard_entries(), ["demo-w"])
    full = exp.read_bytes()
    lines = full.split(b"\n")[:-1]
    assert len(lines) >= 3
    for n in range(1, len(lines)):
        exp.write_bytes(b"\n".join(lines[:n]) + b"\n")
        assert refused(lambda: load_snapshot(exp, load_allowlist(al))).code == "DIGEST_MISMATCH", n


def test_s4_integrity_entry_hash(tmp_path: Path) -> None:
    def change(h: dict[str, Any], r: list[Any]) -> None:
        r[0]["text"] = "changed"

    exp, al = build(tmp_path, [entry("demo-a", "hello")], mutate=change)
    assert refused(lambda: load_snapshot(exp, load_allowlist(al))).code == "ENTRY_HASH_MISMATCH"


# ---- S5 -------------------------------------------------------------------


@pytest.mark.parametrize(
    "allow_commit,echo,detail",
    [
        (COMMIT2, None, "header vs allowlist"),
        (COMMIT2, COMMIT1, "header vs allowlist"),
        (COMMIT1, COMMIT2, "header vs request"),
    ],
    ids=["allowlist", "allowlist_echo_copies_header", "echo"],
)
def test_s5_stale_refused(tmp_path: Path, allow_commit: str, echo: str | None, detail: str) -> None:
    ents = [entry("demo-a", "hello")]
    err = refused(lambda: load(tmp_path, ents, allow_commit=allow_commit, echo=echo))
    assert err.code == "SNAPSHOT_STALE"
    assert err.detail == detail


def test_s5_echo_optional(tmp_path: Path) -> None:
    ents = [entry("demo-a", "hello")]
    assert load(tmp_path, ents).commit == COMMIT1
    assert load(tmp_path, ents, echo=COMMIT1).commit == COMMIT1


# ---- S6 -------------------------------------------------------------------

HIDDEN_PATH = "memo/zz-path-9.md"


def _hidden_entries() -> list[dict[str, Any]]:
    return [entry("demo-a", "hello"), entry("demo-b", S, path=HIDDEN_PATH)]


def test_s6_allowlist_filters(tmp_path: Path) -> None:
    snap = load(
        tmp_path, _hidden_entries(), ["demo-w"], ["demo-a", "demo-w"], withheld_documents=3
    )
    assert set(snap.entries) == {"demo-a"}
    assert dict(snap.hidden) == {"demo-b": "not_allowed", "demo-w": "withheld"}
    assert snap.withheld_documents == 3


def test_s6_withdrawal_next_load(tmp_path: Path) -> None:
    exp, al = build(tmp_path, [entry("demo-a", "hello"), entry("demo-b", "world")])
    assert set(load_snapshot(exp, load_allowlist(al)).entries) == {"demo-a", "demo-b"}
    write_allowlist(tmp_path / "export", ["demo-a"])
    snap = load_snapshot(exp, load_allowlist(al))
    assert set(snap.entries) == {"demo-a"}
    assert snap.hidden["demo-b"] == "not_allowed"


@pytest.mark.parametrize("case", ["unknown_field", "no_commit", "no_recipient", "bad_recipient"])
def test_s6_allowlist_invalid(tmp_path: Path, case: str) -> None:
    al = write_allowlist(tmp_path, ["demo-a"])
    data = json.loads(al.read_text(encoding="utf-8"))
    if case == "unknown_field":
        data["extra"] = 1
    elif case == "no_commit":
        del data["commit"]
    elif case == "no_recipient":
        del data["recipient"]
    else:
        data["recipient"] = "all"
    al.write_text(json.dumps(data), encoding="utf-8")
    assert refused(lambda: load_allowlist(al)).code == "ALLOWLIST_INVALID"


def test_s6_document_outside_allowlist(tmp_path: Path) -> None:
    exp, al = build(tmp_path, _hidden_entries(), allow=["demo-a"])
    snap = load_snapshot(exp, load_allowlist(al))
    texts = [repr(snap)] + [repr(e) for e in snap.entries.values()]
    for r in resolve(snap, "demo-b"):
        texts.append(repr(r))
    stale_al = write_allowlist(tmp_path / "other", ["demo-a"], commit=COMMIT2)
    err = refused(lambda: load_snapshot(exp, load_allowlist(stale_al)))
    texts.append(str(err))
    for t in texts:
        assert S not in t
        assert HIDDEN_PATH not in t
    assert [type(r) for r in resolve(snap, "demo-b")] == [Unresolved]
    assert resolve(snap, "demo-b")[0] == Unresolved("demo-b", "not_allowed")


# ---- S7 -------------------------------------------------------------------


def test_s7_line_spans() -> None:
    raw = ALPHA_TEXT.encode("utf-8")
    assert line_spans(raw) == ((0, 14), (16, 27), (28, 34))
    for s, e in line_spans(raw):
        raw[s:e].decode("utf-8")
        assert b"\n" not in raw[s:e]
    assert line_spans(b"a\n") == ((0, 1),)
    assert line_spans(b"") == ()
    assert line_spans(b"\n") == ((0, 0),)
    assert line_spans(b"a\rb") == ((0, 3),)
    assert line_spans(b"a\r\n\r\nb") == ((0, 1), (3, 3), (5, 6))


def test_s7_crlf_lf_same_lines() -> None:
    lf = "하나\n둘\n\nthree\n".encode()
    crlf = lf.replace(b"\n", b"\r\n")
    a, b = line_spans(lf), line_spans(crlf)
    assert len(a) == len(b) == 4
    assert [lf[s:e] for s, e in a] == [crlf[s:e] for s, e in b]
    assert all(not crlf[s:e].endswith(b"\r") for s, e in b)


def test_s7_parse_compatible() -> None:
    # Pyright checks this assignment against the `parse` parameter of parse_spans.
    parse: Callable[[bytes], Sequence[tuple[int, int]]] = line_spans
    assert parse(b"x") == ((0, 1),)


# ---- S8 -------------------------------------------------------------------


def P(ref: str, first: int, last: int, start: int, end: int) -> tuple[Any, ...]:
    return ("P", ref, first, last, start, end)


def U(code: str, ref: str | None = None) -> tuple[Any, ...]:
    return ("U", code, ref)


def _check(results: Sequence[Any], expected: Sequence[tuple[Any, ...]]) -> None:
    assert len(results) == len(expected), results
    for got, want in zip(results, expected, strict=True):
        if want[0] == "P":
            assert isinstance(got, Passage), got
            assert (got.ref, got.first_line, got.last_line, got.start, got.end) == want[1:]
        else:
            assert isinstance(got, Unresolved), got
            assert got.code == want[1]
            if want[2] is not None:
                assert got.ref == want[2]


LINE_CASES = [
    ("demo-alpha", [P("demo-alpha", 1, 3, 0, 34)]),
    ("demo-alpha:2", [P("demo-alpha:2", 2, 2, 16, 27)]),
    ("demo-alpha:1-3", [P("demo-alpha:1-3", 1, 3, 0, 34)]),
    ("demo-alpha:1–3", [P("demo-alpha:1–3", 1, 3, 0, 34)]),
    ("demo-alpha:1,3", [P("demo-alpha:1", 1, 1, 0, 14), P("demo-alpha:3", 3, 3, 28, 34)]),
    ("demo-alpha:2 · 3", [P("demo-alpha:2", 2, 2, 16, 27), P("demo-alpha:3", 3, 3, 28, 34)]),
    ("demo-alpha:4", [U("line_out_of_range")]),
    ("demo-alpha:0", [U("line_out_of_range")]),
    ("demo-alpha:3-2", [U("range_reversed")]),
    ("demo-alpha:x-9", [U("unresolved_locator")]),
    ("demo-hidden:1", [U("withheld")]),
    ("demo-none", [U("absent")]),
    ("demo-delta:3", [P("demo-delta:3", 3, 3, 6, 7)]),
    (":2", [U("unresolved_locator")]),
]


def _rules_snapshot(tmp_path: Path) -> tuple[cs.Snapshot, cs.LocatorRules]:
    snap = load(tmp_path, standard_entries(), ["demo-hidden"])
    return snap, load_locator_rules(write_rules(tmp_path / "rules"))


@pytest.mark.parametrize("ref,expected", LINE_CASES, ids=[str(i + 1) for i in range(14)])
def test_s8_resolve_lines(tmp_path: Path, ref: str, expected: list[tuple[Any, ...]]) -> None:
    snap, rules = _rules_snapshot(tmp_path)
    _check(resolve(snap, ref, rules), expected)


def test_s8_line_texts(tmp_path: Path) -> None:
    snap, rules = _rules_snapshot(tmp_path)
    (p,) = resolve(snap, "demo-alpha:2", rules)
    assert isinstance(p, Passage) and p.text == "second line"
    (p,) = resolve(snap, "demo-alpha:1-3", rules)
    assert isinstance(p, Passage) and "\r\n" in p.text
    (p,) = resolve(snap, "demo-delta:3", rules)
    assert isinstance(p, Passage) and p.text == "b"


MARKER_CASES = [
    ("demo-beta:section-1", [P("demo-beta:section-1", 2, 3, 11, 35)]),
    ("demo-beta:section-2", [P("demo-beta:section-2", 4, 8, 36, 98)]),
    ("demo-beta:x-7", [P("demo-beta:x-7", 7, 8, 78, 98)]),
    (
        "demo-beta:1–2·x-9",
        [P("demo-beta:1–2", 1, 2, 0, 24), U("unresolved_locator", "demo-beta:x-9")],
    ),
    ("demo-beta:section-9", [U("unresolved_locator")]),
    ("demo-gamma:section-3", [U("unresolved_locator")]),
    ("demo-beta:chapter-1", [U("unresolved_locator")]),
    ("demo-beta:section-02", [P("demo-beta:section-02", 4, 8, 36, 98)]),
]


@pytest.mark.parametrize("ref,expected", MARKER_CASES, ids=[str(i + 1) for i in range(8)])
def test_s8_resolve_markers(tmp_path: Path, ref: str, expected: list[tuple[Any, ...]]) -> None:
    snap, rules = _rules_snapshot(tmp_path)
    _check(resolve(snap, ref, rules), expected)


def test_s8_markers_need_rules(tmp_path: Path) -> None:
    snap, _ = _rules_snapshot(tmp_path)
    for ref in ("demo-beta:section-1", "demo-beta:section-2", "demo-beta:x-7"):
        _check(resolve(snap, ref, NO_RULES), [U("unresolved_locator")])
        _check(resolve(snap, ref), [U("unresolved_locator")])
    assert NO_RULES.version == "none" and NO_RULES.rules == () and NO_RULES.sha256 is None


def test_s8_rules_loaded(tmp_path: Path) -> None:
    path = write_rules(tmp_path)
    rules = load_locator_rules(path)
    assert rules.version == "test-1" and len(rules.rules) == 2
    assert rules.sha256 == sha(path.read_bytes())


RULE_FAULTS = [
    "unknown_field",
    "missing_source_id",
    "bad_source_id",
    "group_in_source_id",
    "empty_source_id",
    "no_group",
    "bad_regex",
    "empty_prefix",
    "digit_in_prefix",
    "same_prefix_twice",
]


@pytest.mark.parametrize("case", RULE_FAULTS)
def test_s8_rules_invalid(tmp_path: Path, case: str) -> None:
    data = json.loads(json.dumps(TEST_RULES))
    if case == "unknown_field":
        data["rules"][0]["include_marker"] = False
    elif case == "missing_source_id":
        del data["source_id"]
    elif case == "bad_source_id":
        data["source_id"] = "(demo"
    elif case == "group_in_source_id":
        data["source_id"] = "(demo)-[a-z]+"
    elif case == "empty_source_id":
        data["source_id"] = "x*"
    elif case == "no_group":
        data["rules"][0]["marker"] = "<<section-\\d+>>$"
    elif case == "bad_regex":
        data["rules"][0]["marker"] = "(<<"
    elif case == "empty_prefix":
        data["rules"][0]["prefix"] = ""
    elif case == "digit_in_prefix":
        data["rules"][0]["prefix"] = "s1-"
    else:
        data["rules"][1]["prefix"] = data["rules"][0]["prefix"]
    path = write_rules(tmp_path, data)
    assert refused(lambda: load_locator_rules(path)).code == "LOCATOR_RULES_INVALID"


# ---- Wave 1236: shared citation reader (Q1-Q10) ---------------------------


def _wave_snapshot(tmp_path: Path) -> tuple[cs.Snapshot, cs.LocatorRules]:
    ents = standard_entries() + [
        entry("demo-steps", STEPS_TEXT, path="notes/steps.md"),
        entry("demo-mixed", MIXED_TEXT, path="notes/mixed.md"),
    ]
    snap = load(tmp_path, ents, ["demo-hidden"])
    return snap, load_locator_rules(write_rules(tmp_path / "rules"))


def _norm(results: Sequence[Any], with_id: bool = False) -> list[Any]:
    out: list[Any] = []
    for r in results:
        if isinstance(r, Passage):
            out.append((r.ref.split(":")[0], r.first_line, r.last_line) if with_id
                       else (r.first_line, r.last_line))
        else:
            out.append((r.code, r.ref))
    return out


def _same(got: Sequence[Any], want: Sequence[Any]) -> None:
    """A wanted str is an Unresolved code only; (code, ref) also pins the ref."""
    assert len(got) == len(want), got
    for g, w in zip(got, want, strict=True):
        if isinstance(w, str):
            assert isinstance(g, tuple) and g[0] == w, got
        else:
            assert g == w, got


def _beta(ref: str, want: list[Any], tmp_path: Path) -> None:
    snap, rules = _wave_snapshot(tmp_path)
    _same(_norm(resolve(snap, ref, rules)), want)


TR = "trailing_text"


@pytest.mark.parametrize(
    "ref",
    [
        "demo-beta:section-1–2",
        "demo-beta:section-1-2",
        "demo-beta:section-1–section-2",
        "demo-beta:section-1-section-2",
    ],
)
def test_q1_marker_range(tmp_path: Path, ref: str) -> None:
    _beta(ref, [(2, 8)], tmp_path)


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-beta:section-1, 2", [(2, 3), (4, 8)]),
        ("demo-beta:section-1,section-2", [(2, 3), (4, 8)]),
        ("demo-beta:section-1·2", [(2, 3), (4, 8)]),
        ("demo-beta:1, 3", [(1, 1), (3, 3)]),
        ("demo-beta:1, section-2", [(1, 1), (4, 8)]),
        ("demo-steps:section-1, 2–4", [(1, 2), (3, 6)]),
    ],
)
def test_q2_kind_is_inherited(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


def test_q2_refs_written_out(tmp_path: Path) -> None:
    snap, rules = _wave_snapshot(tmp_path)
    got = resolve(snap, "demo-beta:section-1, 2", rules)
    assert [r.ref for r in got] == ["demo-beta:section-1", "demo-beta:section-2"]


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-beta:1–2, 4–5", [(1, 2), (4, 5)]),
        ("demo-beta:1,2-3", [(1, 1), (TR, "demo-beta:2-3")]),
        (
            "demo-beta:section-1, section-2-3",
            [(2, 3), (4, 8), (TR, "demo-beta:-3")],
        ),
    ],
)
def test_q3_hyphen_only_first(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-beta:1, 3회", [(1, 1), (TR, "demo-beta:3회")]),
        ("demo-beta:1, 3x", [(1, 1), (TR, "demo-beta:3x")]),
        ("demo-beta:1, 3%", [(1, 1), (TR, "demo-beta:3%")]),
        ("demo-beta:1, 3.5", [(1, 1), (TR, "demo-beta:3.5")]),
        ("demo-beta:1, 3/4", [(1, 1), (TR, "demo-beta:3/4")]),
        ("demo-beta:1, 3:4", [(1, 1), (TR, "demo-beta:3:4")]),
        ("demo-beta:1, 12회", [(1, 1), (TR, "demo-beta:12회")]),
        ("demo-beta:1, 3–4회", [(1, 1), (TR, "demo-beta:3–4회")]),
        ("demo-beta:1, 3회, 5", [(1, 1), (TR, "demo-beta:3회, 5")]),
        ("demo-beta:1, 3.", [(1, 1), (3, 3), (TR, "demo-beta:.")]),
    ],
)
def test_q4_reading_stops(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-beta:2 lines", [(2, 2), (TR, "demo-beta:lines")]),
        ("demo-beta:1,", [(1, 1)]),
    ],
)
def test_q5_rest_of_a_ref(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-alpha:2–9", ["line_out_of_range"]),
        ("demo-alpha:3–1", ["range_reversed"]),
        ("demo-alpha:9–8", ["range_reversed"]),
        ("demo-beta:section-2–1", ["range_reversed"]),
    ],
)
def test_q6_bad_ranges(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


@pytest.mark.parametrize(
    "ref",
    [
        "demo-mixed:section-1–2",
        "demo-gamma:section-3–4",
        "demo-beta:section-1–9",
        "demo-beta:section-1–x-7",
    ],
)
def test_q7_marker_range_refused(tmp_path: Path, ref: str) -> None:
    _beta(ref, ["unresolved_locator"], tmp_path)


def test_q7_gap_inside_range(tmp_path: Path) -> None:
    snap, rules = _wave_snapshot(tmp_path)
    (p,) = resolve(snap, "demo-steps:section-2–4", rules)
    assert isinstance(p, Passage) and (p.first_line, p.last_line) == (3, 6)
    assert p.text == "<<section-2>>\nb\n<<section-4>>\nc"


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-beta:section-01–02", [(2, 8)]),
        ("demo-beta:section-01, 02", [(2, 3), (4, 8)]),
    ],
)
def test_q1_zeros_in_marker_numbers(tmp_path: Path, ref: str, want: list[Any]) -> None:
    _beta(ref, want, tmp_path)


@pytest.mark.parametrize(
    "ref",
    ["demo-alpha:" + "7" * 5000, "demo-beta:section-" + "7" * 5000, "demo-alpha:01"],
    ids=["long_line", "long_marker", "leading_zero"],
)
def test_q9_odd_numbers_do_not_raise(tmp_path: Path, ref: str) -> None:
    _beta(ref, ["unresolved_locator"], tmp_path)


def test_q9_optional_group_marker(tmp_path: Path) -> None:
    data = json.loads(json.dumps(TEST_RULES))
    data["rules"][0]["marker"] = "<<section-(\\d+)?>>$"
    ents = [entry("demo-odd", "<<section->>\n<<section-1>>\n", path="notes/odd.md")]
    snap = load(tmp_path, ents)
    rules = load_locator_rules(write_rules(tmp_path / "rules", data))
    _same(_norm(resolve(snap, "demo-odd:section-1", rules)), [(2, 2)])


Q8_CASES = [
    ("[note 결정 2026-01-07; demo-alpha:1–2; demo-beta:1]",
     [("demo-alpha", 1, 2), ("demo-beta", 1, 1)]),
    ("(demo-alpha:1, demo-beta:2)", [("demo-alpha", 1, 1), ("demo-beta", 2, 2)]),
    ("표는 demo-alpha:1–2와 demo-beta:section-2 참고",
     [("demo-alpha", 1, 2), ("demo-beta", 4, 8)]),
    ("[demo-alpha:1; 2]", [("demo-alpha", 1, 1)]),
    ("demo-alpha:1은 맞다", [("demo-alpha", 1, 1)]),
    ("demo-alpha:1, 3회 실행", [("demo-alpha", 1, 1), (TR, "demo-alpha:3회")]),
    ("(demo-alpha:1,2-3)", [("demo-alpha", 1, 1), (TR, "demo-alpha:2-3")]),
    ("| demo-alpha:1 | demo-beta:section-1, 2 |",
     [("demo-alpha", 1, 1), ("demo-beta", 2, 3), ("demo-beta", 4, 8)]),
    ("demo-beta:section-1, section-2-3 shows",
     [("demo-beta", 2, 3), ("demo-beta", 4, 8), (TR, "demo-beta:-3")]),
    ("demo-alpha:1.5", [("demo-alpha", 1, 1), (TR, "demo-alpha:.5")]),
    ("demo-alpha:1:4", [("demo-alpha", 1, 1), (TR, "demo-alpha::4")]),
    ("demo-alpha:1-2-3", [("demo-alpha", 1, 2), (TR, "demo-alpha:-3")]),
    ("See demo-alpha:1. Then", [("demo-alpha", 1, 1)]),
    ("demo-alpha:1 - 3 items", [("demo-alpha", 1, 1)]),
    ("demo-alpha:1%", [("demo-alpha", 1, 1)]),
    ("demo-hidden:1, 2 and demo-none:4",
     [("withheld", "demo-hidden:1, 2"), ("absent", "demo-none:4")]),
    ("xdemo-alpha:1", []),
    ("demo-alpha: 1", []),
    ("demo-alpha", []),
    ("", []),
    ("demo-alpha:1,\n3", [("demo-alpha", 1, 1)]),
]


@pytest.mark.parametrize("text,want", Q8_CASES)
def test_q8_resolve_text(tmp_path: Path, text: str, want: list[Any]) -> None:
    snap, rules = _wave_snapshot(tmp_path)
    got = cs.resolve_text(snap, text, rules)
    assert isinstance(got, tuple)
    assert _norm(got, with_id=True) == want


def test_q8_needs_source_id(tmp_path: Path) -> None:
    snap, _ = _wave_snapshot(tmp_path)
    assert refused(lambda: cs.resolve_text(snap, "demo-alpha:1", NO_RULES)).code == (
        "LOCATOR_RULES_INVALID"
    )


@pytest.mark.parametrize(
    "ref,want",
    [
        ("demo-alpha:1é", [(1, 1), (TR, "demo-alpha:é")]),
        ("demo-alpha:1 and", [(1, 1), (TR, "demo-alpha:and")]),
    ],
)
def test_q5_rest_in_prose_vs_ref(tmp_path: Path, ref: str, want: list[Any]) -> None:
    """`resolve` reports any unread text; `resolve_text` calls the same prose."""
    snap, rules = _wave_snapshot(tmp_path)
    _same(_norm(resolve(snap, ref, rules)), want)
    got = cs.resolve_text(snap, ref, rules)
    assert _norm(got, with_id=True) == [("demo-alpha", 1, 1)]


@pytest.mark.parametrize("text", ["demo-alpha:1은", "demo-alpha:1%", "demo-alpha:1. x"])
def test_q5_rest_in_prose(tmp_path: Path, text: str) -> None:
    snap, rules = _wave_snapshot(tmp_path)
    assert _norm(cs.resolve_text(snap, text, rules), with_id=True) == [("demo-alpha", 1, 1)]


# ---- S9 -------------------------------------------------------------------


def test_s9_zero_writes(tmp_path: Path) -> None:
    canon, export = fake_canon_tree(tmp_path)
    exp, al = build(export.parent, standard_entries(), ["demo-hidden"])
    rules_path = write_rules(export)
    refs = [c[0] for c in LINE_CASES] + [c[0] for c in MARKER_CASES]
    before = (fingerprint(canon), fingerprint(export))
    for _ in range(3):
        allow = load_allowlist(al)
        rules = load_locator_rules(rules_path)
        snap = load_snapshot(exp, allow)
        for ref in refs:
            resolve(snap, ref, rules)
    assert (fingerprint(canon), fingerprint(export)) == before


def test_s9_fingerprint_detects_change(tmp_path: Path) -> None:
    canon, _ = fake_canon_tree(tmp_path)
    base = fingerprint(canon)
    (canon / "new.md").write_text("x", encoding="utf-8")
    assert fingerprint(canon) != base
    (canon / "new.md").unlink()
    assert fingerprint(canon) == base
    target = canon / "notes" / "alpha.md"
    st = target.stat()
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert fingerprint(canon) != base


# ---- S10 ------------------------------------------------------------------


def test_s10_case_exact(tmp_path: Path) -> None:
    ents = [
        entry("demo-up", "one", path="Notes/a.md"),
        entry("demo-low", "two", path="notes/a.md"),
    ]
    snap = load(tmp_path, ents)
    assert set(snap.entries) == {"demo-up", "demo-low"}
    _check(resolve(snap, "DEMO-UP"), [U("absent")])


def test_s10_id_equals_path(tmp_path: Path) -> None:
    ents = [
        entry("Notes/a.md", "one", path="Notes/a.md"),
        entry("notes/a.md", "two", path="notes/a.md"),
    ]
    snap = load(tmp_path, ents)
    assert set(snap.entries) == {"Notes/a.md", "notes/a.md"}
    _check(resolve(snap, "NOTES/a.md"), [U("absent")])
    _check(resolve(snap, "Notes/a.md:1"), [P("Notes/a.md:1", 1, 1, 0, 3)])


@pytest.mark.parametrize("bad", ["C:/example/x", "/x"], ids=["drive", "slash"])
def test_s10_no_absolute_path(tmp_path: Path, bad: str) -> None:
    ents = [entry("demo-p", "one", path=bad)]
    assert refused(lambda: load(tmp_path, ents)).code == "RECORD_INVALID"


# ---- S11 ------------------------------------------------------------------

REPORT = b"audit ok\n"


def _evidence_snapshot(tmp_path: Path) -> cs.Snapshot:
    return load(tmp_path, [entry("demo-a", "hello")])


@pytest.mark.parametrize(
    "case",
    ["pass", "fail", "commit_mismatch", "bad_exit", "bad_commit", "empty", "not_utf8", "json_is_text"],
)
def test_s11_evidence(tmp_path: Path, case: str) -> None:
    snap = _evidence_snapshot(tmp_path)
    kw: dict[str, Any] = {"report": REPORT, "commit": COMMIT1, "exit_code": 0}
    code = None
    if case == "fail":
        kw["exit_code"] = 1
    elif case == "commit_mismatch":
        kw["commit"] = COMMIT2
        code = "EVIDENCE_COMMIT_MISMATCH"
    elif case == "bad_exit":
        kw["exit_code"] = 3
        code = "EVIDENCE_INVALID"
    elif case == "bad_commit":
        kw["commit"] = "xyz"
        code = "EVIDENCE_INVALID"
    elif case == "empty":
        kw["report"] = b""
        code = "EVIDENCE_INVALID"
    elif case == "not_utf8":
        kw["report"] = b"\xff\xfe"
        code = "EVIDENCE_INVALID"
    elif case == "json_is_text":
        kw["report"] = json.dumps({"k": S}).encode()
    if code is not None:
        assert refused(lambda: check_evidence(snap.commit, **kw)).code == code
        return
    rec = check_evidence(snap.commit, **kw)
    assert rec.commit == COMMIT1
    assert rec.exit_code == kw["exit_code"]
    assert rec.passed is (kw["exit_code"] == 0)
    assert rec.report_sha256 == sha(kw["report"])
    assert S not in repr(rec)


def _cli(tmp_path: Path, exp: Path, al: Path, *extra: str, exit_code: str = "0",
         commit: str = COMMIT1, report: bytes = REPORT) -> list[str]:
    rp = tmp_path / "report.txt"
    rp.write_bytes(report)
    return [
        "check-evidence", "--snapshot", str(exp), "--allowlist", str(al),
        "--report", str(rp), "--commit", commit, "--exit-code", exit_code, *extra,
    ]  # fmt: skip


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    try:
        rc = main(argv)
    except SystemExit as e:
        rc = int(e.code) if isinstance(e.code, int) else 1
    out = capsys.readouterr()
    return rc, out.out + out.err


def test_s11_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exp, al = build(tmp_path, [entry("demo-a", "hello")])
    rc, out = _run(_cli(tmp_path, exp, al), capsys)
    assert rc == 0
    assert f"evidence {COMMIT1[:12]} exit 0 passed report_sha256:{sha(REPORT)[:12]}" in out
    rc, out = _run(_cli(tmp_path, exp, al, exit_code="1"), capsys)
    assert rc == 1 and "failed" in out
    rc, out = _run(_cli(tmp_path, exp, al, commit=COMMIT2), capsys)
    assert rc == 2 and "EVIDENCE_COMMIT_MISMATCH" in out
    rc, out = _run(_cli(tmp_path, exp, al, report=json.dumps({"k": S}).encode()), capsys)
    assert rc == 0 and S not in out


# ---- S12 ------------------------------------------------------------------


@pytest.mark.parametrize("case", ["false", "false_and_stale", "check_evidence_cli"])
def test_s12_not_synthetic(
    tmp_path: Path, case: str, capsys: pytest.CaptureFixture[str]
) -> None:
    ents = [entry("demo-a", "hello")]
    commit = COMMIT2 if case == "false_and_stale" else COMMIT1
    exp, al = build(tmp_path, ents, synthetic=False, commit=commit)
    if case == "check_evidence_cli":
        rc, out = _run(_cli(tmp_path, exp, al), capsys)
        assert rc == 2 and "refused NOT_SYNTHETIC" in out
        return
    err = refused(lambda: load_snapshot(exp, load_allowlist(al)))
    assert err.code == "NOT_SYNTHETIC"
    assert err.detail == "line 1 field synthetic"


def test_s12_no_switch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert list(inspect.signature(load_snapshot).parameters) == ["path", "allowlist", "echo"]
    exp, al = build(tmp_path, [entry("demo-a", "hello")])
    rc, _ = _run(_cli(tmp_path, exp, al, "--allow-real"), capsys)
    assert rc == 2


# ---- S13 ------------------------------------------------------------------


@pytest.mark.parametrize(
    "listed,declared,ok",
    [("any", "cloud", True), ("any", "local", True), ("local", "cloud", False), ("local", "local", True)],
    ids=["any_cloud", "any_local", "local_cloud", "local_local"],
)
def test_s13_recipient(tmp_path: Path, listed: str, declared: str, ok: bool) -> None:
    al = write_allowlist(tmp_path, ["demo-a"], recipient=listed)
    if ok:
        got = load_allowlist(al, recipient=declared)
        assert got.recipient == listed and got.ids == frozenset({"demo-a"})
        assert got.commit == COMMIT1 and got.version == "al-1"
        assert got.sha256 == sha(al.read_bytes())
    else:
        err = refused(lambda: load_allowlist(al, recipient=declared))
        assert err.code == "RECIPIENT_NOT_ALLOWED"
        assert err.detail == "allowlist vs server"


def test_s13_default_is_cloud(tmp_path: Path) -> None:
    al = write_allowlist(tmp_path, ["demo-a"], recipient="local")
    assert refused(lambda: load_allowlist(al)).code == "RECIPIENT_NOT_ALLOWED"
    assert re.fullmatch(r"[0-9a-f]{40}", COMMIT1)
