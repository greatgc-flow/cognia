"""Lane GCHECK: `python -m cognia.gather check` (wave-1242, invented text only)."""
from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
FINDING_KEYS = ["code", "source_id", "line_start", "line_end", "card_id", "pass", "subject", "file",
                "record_line", "field", "now_start", "now_end", "places"]
TOTAL_KEYS = ["findings", "sources", "empty_sources", "cards", "coverage", "coverage_without_hash",
              "first_pass_subjects", "first_pass_unread", "lines", "by_code"]
BIG = 64 * 1024 * 1024 + 1
SEVEN = "".join(f"line {n}\n" for n in range(1, 8))


def sha(data) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def jl(*records) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8")


def card(card_id, source_id, data, start, end, quote, **extra) -> dict:
    return {"card_id": card_id, "source_id": source_id, "source_sha256": sha(data),
            "line_start": start, "line_end": end, "quote": quote, **extra}


def cov(source_id, pass_, subject, lines_read, result="cards", **extra) -> dict:
    return {"source_id": source_id, "pass": pass_, "subject": subject, "lines_read": lines_read,
            "result": result, **extra}


def finding(code, source_id, file, **keys) -> dict:
    out = dict.fromkeys(FINDING_KEYS)
    out.update(code=code, source_id=source_id, file=file)
    keys = {("pass" if k == "pass_" else k): v for k, v in keys.items()}
    assert set(keys) <= set(out)
    out.update(keys)
    return out


def unread(source_id, start, end, pass_="1", subject="Kim") -> dict:
    return finding("UNREAD", source_id, "coverage", line_start=start, line_end=end, pass_=pass_, subject=subject)


def build(root: Path, sources: dict, cards=(), coverage=()) -> list:
    """Write `<id>.txt` per source and the three files; a source value of None is listed but not written."""
    root.mkdir(parents=True, exist_ok=True)
    for source_id, data in sources.items():
        if data is not None:
            (root / f"{source_id}.txt").write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    (root / "sources.jsonl").write_bytes(jl(*({"source_id": s, "path": f"{s}.txt"} for s in sources)))
    (root / "cards.jsonl").write_bytes(jl(*cards))
    (root / "coverage.jsonl").write_bytes(jl(*coverage))
    return argv(root)


def argv(root: Path) -> list:
    return ["check", "--cards", str(root / "cards.jsonl"), "--coverage", str(root / "coverage.jsonl"),
            "--sources", str(root / "sources.jsonl")]


def run(args, capsysbinary):
    from cognia.gather import check
    capsysbinary.readouterr()
    try:
        code = check.main(list(args))
    except SystemExit as exc:
        code = exc.code
    captured = capsysbinary.readouterr()
    return code, captured.out, captured.err.decode("utf-8", "replace")


def run_json(args, capsysbinary):
    code, out, err = run([*args, "--json"], capsysbinary)
    assert code in (0, 1), err
    obj = json.loads(out.decode("utf-8"))
    assert code == (1 if obj["findings"] else 0)
    return obj["findings"], obj["totals"]


def test_r1_changed_character_is_a_mismatch(tmp_path, capsysbinary):
    """One changed character in a quote is QUOTE_MISMATCH naming the card."""
    from cognia.gather import check  # noqa: F401
    text = "alpha\nKim signed the lease\nomega\n"
    args = build(tmp_path, {"a": text}, [card("c1", "a", text, 2, 2, "Kim signed the leasa")],
                 [cov("a", 1, "Kim", "1-3")])
    findings, _ = run_json(args, capsysbinary)
    assert findings == [finding("QUOTE_MISMATCH", "a", "cards", card_id="c1", line_start=2, line_end=2,
                                record_line=1, field="quote")]


def test_r1_moved_quote_names_its_lines(tmp_path, capsysbinary):
    """A quote found elsewhere is QUOTE_MOVED with the lines where it stands now."""
    from cognia.gather import check  # noqa: F401
    one = "head\nfiller\nother\nKim signed it\ntail\n"
    two = "head\r\nfiller\r\nfee is 20\r\npaid late\r\ngap\r\nfee is 20\r\npaid late\r\n"
    args = build(tmp_path, {"a": one, "b": two},
                 [card("c1", "a", one, 2, 2, "Kim signed"), card("c2", "b", two, 1, 2, "fee is 20\npaid late")],
                 [cov("a", 1, "Kim", "1-5"), cov("b", 1, "Kim", "1-7")])
    findings, _ = run_json(args, capsysbinary)
    assert findings == [
        finding("QUOTE_MOVED", "a", "cards", card_id="c1", line_start=2, line_end=2, record_line=1,
                field="quote", now_start=4, now_end=4, places=1),
        finding("QUOTE_MOVED", "b", "cards", card_id="c2", line_start=1, line_end=2, record_line=2,
                field="quote", now_start=3, now_end=4, places=2),
    ]


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_r1_quote_matches_in_lf_and_crlf(tmp_path, capsysbinary, eol):
    """Part of a line, two Korean lines and one final line end match, with BOMs and either line end."""
    from cognia.gather import check  # noqa: F401
    bom = b"\xef\xbb\xbf"
    lines = ["계약은 2031년에 끝난다", "김 씨가 서명했다", "a\u2028b\x0cc\rd", "the fee is 20"]
    data = bom + (eol.join(lines) + eol).encode("utf-8")
    cards = [
        card("c1", "a", data, 1, 1, "2031년에 끝"),
        card("c2", "a", data, 1, 2, "끝난다\n김 씨가"),
        card("c3", "a", data, 1, 2, "끝난다\r\n김 씨가"),
        card("c4", "a", data, 2, 2, "김 씨가 서명했다\n"),
        card("c5", "a", data, 2, 2, "서명했다\r\n"),
        card("c6", "a", data, 3, 3, "a\u2028b\x0cc\rd"),
        card("c7", "a", data, 4, 4, "the fee is 20", note=None, unknown=[1]),
    ]
    args = build(tmp_path, {"a": data}, cards, [cov("a", 1, "Kim", "1-4")])
    for name in ("sources.jsonl", "cards.jsonl", "coverage.jsonl"):
        body = (tmp_path / name).read_bytes().replace(b"\n", eol.encode())
        (tmp_path / name).write_bytes(bom + body + eol.encode())
    findings, totals = run_json(args, capsysbinary)
    assert findings == []
    assert (totals["lines"], totals["cards"], totals["coverage"]) == (4, 7, 1)


def test_r2_unread_lines_are_computed_not_believed(tmp_path, capsysbinary):
    """Unread lines come from the source and lines_read; a claimed lines_left changes nothing."""
    from cognia.gather import check  # noqa: F401
    args = build(tmp_path, {"a": SEVEN}, coverage=[cov("a", 1, "Kim", " 1 - 3 , 5-6 ", lines_left="")])
    findings, _ = run_json(args, capsysbinary)
    assert findings == [unread("a", 4, 4), unread("a", 7, 7)]


def test_r3_first_pass_owes_every_source(tmp_path, capsysbinary):
    """Every listed source is owed to every subject of pass 1, whatever later passes read."""
    from cognia.gather import check  # noqa: F401
    text = "one\ntwo\n"
    coverage = [cov(s, 1, who, "1-2") for s in ("a", "b") for who in ("Kim", "Lee")]
    coverage.append(cov("d", 2, "Kim", "1-2"))
    args = build(tmp_path, {"a": text, "b": text, "d": text}, coverage=coverage)
    findings, totals = run_json(args, capsysbinary)
    assert findings == [unread("d", 1, 2, subject="Kim"), unread("d", 1, 2, subject="Lee")]
    assert (totals["first_pass_subjects"], totals["first_pass_unread"]) == (2, 2)


def test_r3_later_pass_owes_only_written_pairs(tmp_path, capsysbinary):
    """A later pass owes only the (source, subject) pairs it wrote down."""
    from cognia.gather import check  # noqa: F401
    text = "one\ntwo\n"
    coverage = [cov(s, 1, who, "1-2") for s in ("b", "c") for who in ("Kim", "Lee")]
    coverage += [cov("b", 2, "Kim", "1"), cov("c", 2, "Lee", "", result="unread")]
    args = build(tmp_path, {"b": text, "c": text}, coverage=coverage)
    findings, totals = run_json(args, capsysbinary)
    assert findings == [unread("b", 2, 2, "2", "Kim"), unread("c", 1, 2, "2", "Lee")]
    assert (totals["first_pass_unread"], totals["by_code"]) == (0, {"UNREAD": 2})


def test_r10_no_records_means_unread(tmp_path, capsysbinary):
    """With no cards and no coverage every non-empty source is UNREAD and empty ones are counted."""
    from cognia.gather import check  # noqa: F401
    args = build(tmp_path, {"a": "one\ntwo\nthree", "e": ""})
    findings, totals = run_json(args, capsysbinary)
    assert findings == [unread("a", 1, 3, subject="")]
    assert (totals["sources"], totals["empty_sources"], totals["first_pass_subjects"], totals["lines"]) == (2, 1, 0, 3)
    code, out, _ = run(args, capsysbinary)
    assert code == 1
    assert out.decode("utf-8").splitlines()[0] == "UNREAD a L1-3 pass=1"


def test_r3_pass_labels_without_1_show_zero_first_pass_subjects(tmp_path, capsysbinary):
    """A first pass not named 1 shows first_pass_subjects 0."""
    from cognia.gather import check  # noqa: F401
    text = "one\ntwo\nthree\n"
    args = build(tmp_path, {"a": text, "b": text}, coverage=[cov("a", "first", "Kim", "1")])
    findings, totals = run_json(args, capsysbinary)
    assert findings == [unread("a", 2, 3, "first", "Kim"), unread("b", 1, 3, subject="")]
    assert totals["first_pass_subjects"] == 0


def test_r4_changed_source_lists_cards_and_records(tmp_path, capsysbinary):
    """One changed byte lists each card and hashed record; capitals are the same hash."""
    from cognia.gather import check  # noqa: F401
    old, new, same = "fee is 20\nKim pays\n", "fee is 30\nKim pays\n", "kept\n"
    cards = [card("c1", "a", old, 1, 1, "fee is 20"), card("c2", "a", old, 2, 2, "Kim pays"),
             {**card("c3", "b", same, 1, 1, "kept"), "source_sha256": sha(same).upper()}]
    coverage = [cov("a", 1, "Kim", "1-2", source_sha256=sha(old)), cov("a", 2, "Kim", "1-2"),
                cov("b", 1, "Kim", "1", source_sha256=sha(same).upper()),
                cov("b", 2, "Kim", "1", source_sha256=None)]
    args = build(tmp_path, {"a": new, "b": same}, cards, coverage)
    findings, totals = run_json(args, capsysbinary)
    changed = {"field": "source_sha256"}
    assert findings == [
        finding("QUOTE_MISMATCH", "a", "cards", card_id="c1", line_start=1, line_end=1, record_line=1, field="quote"),
        finding("SOURCE_CHANGED", "a", "coverage", pass_="1", subject="Kim", record_line=1, **changed),
        finding("SOURCE_CHANGED", "a", "cards", card_id="c1", line_start=1, line_end=1, record_line=1, **changed),
        finding("SOURCE_CHANGED", "a", "cards", card_id="c2", line_start=2, line_end=2, record_line=2, **changed),
    ]
    assert totals["coverage_without_hash"] == 2


# ---- refused input ---------------------------------------------------------------------------
MARK = "SECRET7731"
GOOD = {
    "sources": {"source_id": "a", "path": "a.txt"},
    "cards": card("c1", "a", "one\n", 1, 1, "one"),
    "coverage": cov("a", 1, "Kim", "1"),
}
DROP = object()


def _bad(file: str, field: str, value) -> bytes:
    """A good line, a blank line, then the bad record on line 3."""
    record = {**GOOD[file], "note": MARK}
    if file == "cards":
        record["card_id"] = "c2"
    if file == "sources":
        record["source_id"] = "z"
    if value is DROP:
        del record[field]
    else:
        record[field] = value
    return jl(GOOD[file]) + b"\n" + jl(record)


def _field_cases():
    table = {
        "sources": {"source_id": [DROP, 7731, "", None], "path": [DROP, [MARK], "", None]},
        "cards": {"card_id": [DROP, 7731, "", None], "source_id": [DROP, [MARK], None],
                  "source_sha256": [DROP, MARK, "a" * 63, "g" * 64, 7731, None],
                  "line_start": [DROP, True, MARK, 1.5, None], "line_end": [DROP, False, MARK, None],
                  "quote": [DROP, [MARK], "", "\n", "\r\n", " \t\n", None]},
        "coverage": {"source_id": [DROP, [MARK], None], "pass": [DROP, True, "", [MARK], 1.5, None],
                     "subject": [DROP, [MARK], "", None], "lines_read": [DROP, [MARK], 7731, None],
                     "result": [DROP, MARK, 7731, None], "reason": [[MARK], 7731],
                     "source_sha256": [MARK, "a" * 65, [MARK]]},
    }
    for file, fields in table.items():
        for field, values in fields.items():
            for i, value in enumerate(values):
                yield pytest.param(file, _bad(file, field, value), 3, field, id=f"{file}-{field}-{i}")


def _line_cases():
    for file, good in GOOD.items():
        yield pytest.param(file, jl(good) + b"{" + MARK.encode() + b"\n", 2, "", id=f"{file}-broken-json")
        yield pytest.param(file, jl(good, [MARK]), 2, "", id=f"{file}-not-object")
        yield pytest.param(file, jl(good) + b"\xff" + MARK.encode() + b"\n", None, "", id=f"{file}-not-utf8")
        for kind in ("missing", "unreadable", "too-big"):
            yield pytest.param(file, kind, None, "", id=f"{file}-{kind}")
    yield pytest.param("cards", jl(GOOD["cards"], {**GOOD["cards"], "note": MARK}), 2, "card_id", id="doubled-card")
    yield pytest.param("sources", jl(GOOD["sources"], {"source_id": "a", "path": MARK}), 2, "source_id",
                       id="doubled-source")
    yield pytest.param("sources", b"\n\n", None, "", id="no-source-record")
    yield pytest.param("sources", jl(GOOD["sources"], {"source_id": "z", "path": f"../{MARK}.txt"}), 2, "path",
                       id="path-outside")
    yield pytest.param("sources", jl(GOOD["sources"], {"source_id": "z", "path": f"{MARK}\0.txt"}), 2, "path",
                       id="path-nul")
    yield pytest.param("sources", "big-source", 1, "path", id="source-too-big")


@pytest.mark.parametrize("file,content,line,field", [*_field_cases(), *_line_cases()])
def test_r5_refused_input_names_file_line_field(tmp_path, capsysbinary, file, content, line, field):
    """Each exit 2 input names file, line and field on one stderr line and never the value."""
    from cognia.gather import check  # noqa: F401
    root = tmp_path / "root"
    args = build(root, {"a": "one\n"}, [GOOD["cards"]], [GOOD["coverage"]])
    target = root / f"{file}.jsonl"
    if content == "missing":
        target.unlink()
    elif content == "unreadable":
        target.unlink()
        target.mkdir()
    elif content in ("too-big", "big-source"):
        big = target if content == "too-big" else root / "a.txt"
        with open(big, "r+b") as handle:
            handle.truncate(BIG)
    else:
        target.write_bytes(content)
    code, out, err = run(args, capsysbinary)
    assert code == 2, err
    assert out == b""
    assert len(err.strip().splitlines()) == 1, err
    assert (target.name if line is None else f"{target.name}:{line}") in err
    assert field in err
    if content in ("too-big", "big-source"):
        assert "over 64 MiB" in err
    assert MARK not in err and "7731" not in err


# ---- findings for bad records ----------------------------------------------------------------
def _card_case(start, end, quote, field, then):
    cards = [card("c1", "a", SEVEN, start, end, quote)]
    keys = {"card_id": "c1", "line_start": start, "line_end": end, "record_line": 1}
    if then == "QUOTE_MOVED":
        second = finding(then, "a", "cards", field="quote", now_start=2, now_end=2, places=1, **keys)
    else:
        second = finding(then, "a", "cards", field="quote", **keys)
    expected = [second, finding("RANGE_INVALID", "a", "cards", field=field, **keys)]
    return {"a": SEVEN}, cards, [cov("a", 1, "Kim", "1-7")], expected


def _range_case(lines_read, *left):
    expected = [finding("RANGE_INVALID", "a", "coverage", pass_="1", subject="Kim", record_line=1,
                        field="lines_read")]
    expected += [unread("a", lo, hi) for lo, hi in left]
    return {"a": SEVEN}, [], [cov("a", 1, "Kim", lines_read)], expected


def _reason_case(**reason):
    expected = [finding("REASON_MISSING", "a", "coverage", pass_="1", subject="Kim", record_line=1,
                        field="reason")]
    return {"a": SEVEN}, [], [cov("a", 1, "Kim", "1-7", result="none", **reason)], expected


def _unknown_cases():
    cards = [card("c9", "nope", "x", 3, 4, "x")]
    coverage = [cov("a", 1, "Kim", "1-7"), cov("nope", 2, "Lee", "bad", result="none")]
    expected = [
        finding("UNKNOWN_SOURCE", "nope", "coverage", pass_="2", subject="Lee", record_line=2, field="source_id"),
        finding("UNKNOWN_SOURCE", "nope", "cards", card_id="c9", line_start=3, line_end=4, record_line=1,
                field="source_id"),
    ]
    return {"a": SEVEN}, cards, coverage, expected


def _source_case(code, data):
    cards = [card("c1", "b", "x", 1, 1, "x"), card("c2", "b", "x", 0, 9, "y")]
    coverage = [cov("a", 1, "Kim", "1-7"), cov("b", 1, "Kim", "0", result="none")]
    expected = [finding(code, "b", "sources", record_line=2, field="path")]
    return {"a": SEVEN, "b": data}, cards, coverage, expected


def _clean_case():
    coverage = [cov("a", 1, "Kim", "1-7", result="none", reason="nothing there", source_sha256=None)]
    return {"a": SEVEN}, [], coverage, []


FINDING_CASES = {
    "card-start-0": _card_case(0, 2, "line 2", "line_start", "QUOTE_MOVED"),
    "card-end-before-start": _card_case(3, 2, "line 2", "line_end", "QUOTE_MOVED"),
    "card-end-past-last": _card_case(7, 9, "absent", "line_end", "QUOTE_MISMATCH"),
    "card-start-past-last": _card_case(8, 9, "line 2", "line_start", "QUOTE_MOVED"),
    "read-5-9": _range_case("5-9", (1, 4)),
    "read-past-end": _range_case("9-12"),
    "read-0-5": _range_case("0-5", (1, 7)),
    "read-reversed": _range_case("5-3", (1, 7)),
    "read-zero": _range_case("0,1-7"),
    "read-grammar": _range_case("1-3,x,5-", (4, 7)),
    "read-once-per-record": _range_case("0,8-9,z,1-2", (3, 7)),
    "reason-absent": _reason_case(),
    "reason-blank": _reason_case(reason="   "),
    "reason-null": _reason_case(reason=None),
    "unknown-source": _unknown_cases(),
    "source-missing": _source_case("SOURCE_MISSING", None),
    "source-not-text": _source_case("SOURCE_NOT_TEXT", b"\xff\xfe\x00"),
    "clean-none-with-reason": _clean_case(),
}
# Nothing is left to cut in "9-12": the whole source stays unread.
FINDING_CASES["read-past-end"][3].append(unread("a", 1, 7))


@pytest.mark.parametrize("case", list(FINDING_CASES))
def test_r5_bad_records_are_findings(tmp_path, capsysbinary, case):
    """Each bad record row gives its finding and no other, and the rest of the record still counts."""
    from cognia.gather import check  # noqa: F401
    sources, cards, coverage, expected = FINDING_CASES[case]
    findings, totals = run_json(build(tmp_path, sources, cards, coverage), capsysbinary)
    assert findings == expected
    if case == "clean-none-with-reason":
        assert totals["coverage_without_hash"] == 1


# ---- paths -----------------------------------------------------------------------------------
def redirect_directory(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_r9_root_holds_the_sources(tmp_path, capsysbinary):
    """--root is where source paths start; without it the folder of the sources file is used."""
    root, work = tmp_path / "root", tmp_path / "work"
    root.mkdir()
    (root / "a.txt").write_bytes(b"one\n")
    args = build(work, {"a": None}, [GOOD["cards"]], [GOOD["coverage"]])
    assert run_json([*args, "--root", str(root)], capsysbinary)[0] == []
    assert [f["code"] for f in run_json(args, capsysbinary)[0]] == ["SOURCE_MISSING"]


@pytest.mark.parametrize("how", ["dotdot", "absolute", "junction"])
def test_r9_path_outside_root_is_refused_before_open(tmp_path, capsysbinary, monkeypatch, how):
    """A path leading outside --root is exit 2 before any source is opened."""
    from cognia.gather import check  # noqa: F401
    root, outside, work = tmp_path / "root", tmp_path / "outside", tmp_path / "work"
    for folder in (root, outside, work):
        folder.mkdir()
    (root / "inside.txt").write_bytes(b"one\n")
    (outside / "secret.txt").write_bytes(b"two\n")
    if how == "junction":
        redirect_directory(root / "link", outside)
    bad = {"dotdot": "../outside/secret.txt", "absolute": str(outside / "secret.txt"),
           "junction": "link/secret.txt"}[how]
    args = build(work, {"a": None})
    (work / "sources.jsonl").write_bytes(jl({"source_id": "a", "path": str(root / "inside.txt")},
                                            {"source_id": "b", "path": bad}))
    opened = []

    def watch(real):
        def wrapper(file, *a, **kw):
            if not isinstance(file, int):
                opened.append(os.path.basename(os.fsdecode(file)))
            return real(file, *a, **kw)
        return wrapper

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", watch(builtins.open))
        patch.setattr(io, "open", watch(io.open))
        patch.setattr(os, "open", watch(os.open))
        code, out, err = run([*args, "--root", str(root)], capsysbinary)
    assert (code, out) == (2, b""), err
    assert "sources.jsonl:2" in err and "path" in err and "secret" not in err
    assert "sources.jsonl" in opened  # the watch sees what the check opens
    assert "secret.txt" not in opened and "inside.txt" not in opened


# ---- output ----------------------------------------------------------------------------------
def snapshot(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): sha(p.read_bytes()) if p.is_file() else None
            for p in folder.rglob("*")}


def test_r7_r8_output_is_bounded_stable_silent_and_read_only(tmp_path, capsysbinary):
    """At most 50 findings unless --all, byte-equal runs, no source text or quote, nothing written."""
    from cognia.gather import check  # noqa: F401
    text = "SOURCETEXT one\nSOURCETEXT two\nSOURCETEXT three\n"
    cards = [card(f"c{n:02}", "a", text, 1, 1, f"SECRETQUOTE {n}") for n in range(1, 59)]
    coverage = [cov("a", 1, "Lee Ann", "1-2"), cov("a", 1, "Kim", "1"), cov("a", "1", "Kim", "2")]
    args = build(tmp_path, {"a": text}, cards, coverage)
    before = snapshot(tmp_path)

    runs = {}
    for name, extra in (("text", []), ("all", ["--all"]), ("json", ["--json"]), ("json-all", ["--json", "--all"])):
        first, second = run([*args, *extra], capsysbinary), run([*args, *extra], capsysbinary)
        assert first == second
        code, out, err = first
        assert code == 1 and err == ""
        assert b"SECRETQUOTE" not in out and b"SOURCETEXT" not in out
        runs[name] = out.decode("utf-8")
    assert snapshot(tmp_path) == before

    total = ("TOTAL findings=60 shown={} sources=1 empty_sources=0 cards=58 coverage=3 coverage_without_hash=3 "
             "first_pass_subjects=2 first_pass_unread=2 lines=3 QUOTE_MISMATCH=58 UNREAD=2")
    short, full = runs["text"].splitlines(), runs["all"].splitlines()
    assert len(short) == 51 and short[-1] == total.format(50)
    assert len(full) == 61 and full[-1] == total.format(60)
    assert full[:50] == short[:-1]
    assert full[0] == "QUOTE_MISMATCH a L1-1 card=c01 at=cards:1 field=quote"
    assert full[58:60] == ["UNREAD a L3-3 pass=1 subject=Kim", 'UNREAD a L3-3 pass=1 subject="Lee Ann"']
    short_json, full_json = json.loads(runs["json"]), json.loads(runs["json-all"])
    assert (len(short_json["findings"]), short_json["shown"], short_json["totals"]["findings"]) == (50, 50, 60)
    assert (len(full_json["findings"]), full_json["shown"], full_json["totals"]["findings"]) == (60, 60, 60)
    assert short_json["totals"]["by_code"] == {"QUOTE_MISMATCH": 58, "UNREAD": 2}


def module_run(args, encoding="cp949"):
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": encoding, "PYTHONUTF8": "0"}
    return subprocess.run([sys.executable, "-m", "cognia.gather", *args], capture_output=True, env=env, timeout=60)


def test_r10_r11_r12_module_run(tmp_path):
    """`-m cognia.gather` exits 0, 1, 2, writes UTF-8 on a cp949 console and states its limits."""
    from cognia.gather import check  # noqa: F401
    text = "계약은 2031년에 끝난다\nKim signed it\n\nthe fee is 20\n"
    cards = [card("c1", "a", text, 1, 1, "2031년에 끝난다"), card("c2", "a", text, 1, 1, "Kim signed it")]
    args = build(tmp_path / "one", {"a": text}, cards, [cov("a", 1, "김é", "1-2")])

    found = module_run(args)
    assert found.returncode == 1, found.stderr
    assert found.stdout.decode("utf-8").splitlines() == [
        "QUOTE_MOVED a L1-1 card=c2 at=cards:2 field=quote now=L2-2 places=1",
        "UNREAD a L3-4 pass=1 subject=김é",
        "TOTAL findings=2 shown=2 sources=1 empty_sources=0 cards=2 coverage=1 coverage_without_hash=1 "
        "first_pass_subjects=1 first_pass_unread=1 lines=4 QUOTE_MOVED=1 UNREAD=1",
    ]

    as_json = module_run([*args, "--json"])
    assert as_json.returncode == 1, as_json.stderr
    obj = json.loads(as_json.stdout.decode("utf-8"))
    assert list(obj) == ["findings", "shown", "totals"]
    assert list(obj["totals"]) == TOTAL_KEYS
    assert [list(f) for f in obj["findings"]] == [FINDING_KEYS, FINDING_KEYS]
    assert obj["findings"][1]["subject"] == "김é"

    clean = module_run([*build(tmp_path / "two", {"e": ""}), "--json"])
    assert clean.returncode == 0, clean.stderr
    totals = json.loads(clean.stdout)["totals"]
    assert (totals["findings"], totals["sources"], totals["empty_sources"]) == (0, 1, 1)

    assert module_run([]).returncode == 2
    assert module_run(["check"]).returncode == 2
    (tmp_path / "two" / "sources.jsonl").write_bytes(b"")
    refused = module_run(argv(tmp_path / "two"))
    assert (refused.returncode, refused.stdout) == (2, b""), refused.stderr

    for help_args in (["--help"], ["check", "--help"]):
        shown = module_run(help_args)
        assert shown.returncode == 0, shown.stderr
        words = " ".join(shown.stdout.decode("utf-8").split()).lower()
        assert "does not judge whether a fact is true or a line was understood" in words
        assert "source without a recorded hash cannot be seen as changed" in words
        assert "first pass must be named 1" in words
