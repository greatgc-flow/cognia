"""Part files of one source to its text (hermes-export HE2A), invented text only.

The new module is imported inside test bodies, so each test reports its own cause.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

import pytest

from cognia.retrieval.canon_snapshot import (
    Passage,
    Unresolved,
    parse_allowlist,
    parse_snapshot,
    resolve,
)
from tests.retrieval.canon_fixtures import COMMIT1

_HEADING = "## demo-[a-z]+ — .+"
_HASH = "0123456789abcdef" * 4


def _head(mark: str = "") -> str:
    """A good header of the form `fenced`; `mark` goes into its label and title, not its hash."""
    return f"## demo-a{mark} — Invented notes{mark}\n\nSHA-256: {_HASH}\n\n```text\n"


_HEADER = _head()


def _form(kind: str, /, **changes: Any) -> dict[str, Any]:
    form = {
        "name": kind,
        "split": False,
        "original": "none",
        "close": None,
        "header": [],
        "not_first": [],
        "nowhere": [],
    }
    return {**form, **changes}


def _forms(*forms: dict[str, Any]) -> dict[str, Any]:
    return {"forms_version": "sf-1", "forms": list(forms)}


def _fenced(**changes: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "split": True,
        "original": "header",
        "close": "```",
        "header": [
            "## demo-[a-z]+ — (?P<name>.+)",
            "",
            "SHA-256: (?P<original>[0-9A-Fa-f]{64})",
            "",
            "```text",
        ],
        "nowhere": ["SHA-256: .*"],
    }
    return _form("fenced", **{**fields, **changes})


def _bare(**changes: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "original": "unknown",
        "not_first": [_HEADING],
        "nowhere": ["SHA-256: .*"],
    }
    return _form("bare", **{**fields, **changes})


def _companion() -> dict[str, Any]:
    return _form("companion", not_first=[_HEADING], nowhere=["SHA-256: .*", "```.*"])


_GOOD = _forms(_fenced(), _bare(), _companion())


def _data(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _load(obj: Any = _GOOD):
    from cognia.application.hermes_link_source import parse_forms

    return parse_forms(_data(obj))


def _assemble(parts: list[str | bytes], form: str = "fenced", forms: Any = _GOOD):
    from cognia.application.hermes_link_source import assemble

    raw = [part.encode("utf-8") if isinstance(part, str) else part for part in parts]
    return assemble(raw, _load(forms)[form])


def _refused(call: Callable[[], object]):
    from cognia.application.hermes_link_source import SourceRefused

    with pytest.raises(SourceRefused) as caught:
        call()
    return caught.value


def _refusal(parts: list[str | bytes], form: str = "fenced", forms: Any = _GOOD) -> tuple[str, str]:
    error = _refused(lambda: _assemble(parts, form, forms))
    return error.code, error.detail


# ---- HE2A-1 ---------------------------------------------------------------

_PART1 = _HEADER + "첫 줄 first\r\n```text\ninner 안쪽\n```\n\n"
_PART2 = "\nSHA of nothing\n```\n"
_PART3 = "last 마지막\n```\n"
_TEXT = "첫 줄 first\r\n```text\ninner 안쪽\n```\n\n\nSHA of nothing\n```\nlast 마지막\n"


def test_parts_join_without_header_and_fences() -> None:
    source = _assemble([_PART1, _PART2, _PART3])
    assert source.text.encode("utf-8") == _TEXT.encode("utf-8")
    assert _assemble([_PART1, _PART2, _PART3.removesuffix("\n")]).text == _TEXT
    assert _assemble([_HEADER + "one\n```\ntwo\n```\n"]).text == "one\n```\ntwo\n"
    assert _assemble([_HEADER + "```\n"]).text == ""


# ---- HE2A-2 ---------------------------------------------------------------


def _cited(text: str, numbers: list[int]) -> list[str]:
    from cognia.application.hermes_link_export import Item, render

    export = render(
        COMMIT1,
        [Item(id="demo-a", path="notes/a.md", role="content", text=text)],
        withheld=(),
        withheld_documents=0,
        synthetic=True,
    )
    snapshot = parse_snapshot(export.snapshot, parse_allowlist(export.allowlist, recipient="local"))
    out = []
    for number in numbers:
        (found,) = resolve(snapshot, f"demo-a:{number}")
        if isinstance(found, Unresolved):
            out.append(found.code)
        else:
            assert isinstance(found, Passage)
            out.append(found.text)
    return out


def test_line_n_of_the_text_is_the_cited_line() -> None:
    parts = [_HEADER + "alpha\nbravo\r\ncharlie\n", "delta\necho\n```\n"]
    assert _cited(_assemble(parts).text, [1, 3, 4, 5, 6]) == [
        "alpha",
        "charlie",
        "delta",
        "echo",
        "line_out_of_range",
    ]
    assert _cited(_assemble(parts).text, [2]) == ["bravo"]
    companion = "one\n\nthree\n"
    assert _cited(_assemble([companion], "companion").text, [1, 3]) == ["one", "three"]


# ---- HE2A-3 ---------------------------------------------------------------

_OTHER = _forms(
    _form(
        "tilde",
        original="header",
        close="~~~",
        header=["= (?P<name>.+)", "sum (?P<original>[0-9a-f]{64})", "~~~"],
    ),
    _form("tail-only", close="~~~"),
)


def test_forms_come_from_the_file() -> None:
    tilde = f"= invented.txt\nsum {_HASH}\n~~~\nred\n```\nblue\n~~~\n"
    source = _assemble([tilde], "tilde", _OTHER)
    assert (source.text, source.original, source.name) == (
        "red\n```\nblue\n",
        _HASH,
        "invented.txt",
    )
    assert _assemble(["green\n~~~\n"], "tail-only", _OTHER).text == "green\n"
    fenced = _HEADER + "one\n```\n"
    assert _refusal([fenced], "tilde", _OTHER) == ("HEADER_MISMATCH", "part 1 line 1")
    assert _refusal([fenced], "tail-only", _OTHER) == ("FENCE_OPEN", "part 1")
    assert _refusal([tilde]) == ("HEADER_MISMATCH", "part 1 line 1")


# ---- HE2A-4 ---------------------------------------------------------------


def _header_faults(mark: str = "") -> list[tuple[list[str | bytes], int]]:
    """Faults and their line; `mark` is in the line that is refused, where there is one."""
    head = _head(mark)
    good = head.splitlines()
    broken = [
        f"## note-a{mark} — Invented notes{mark}",
        f"not blank{mark}",
        f"SHA-256: {_HASH[1:]}{mark}",
        f" {mark}",
        f"```python{mark}",
    ]
    faults: list[tuple[list[str | bytes], int]] = []
    for at, line in enumerate(broken):
        lines = [*good[:at], line, *good[at + 1 :], f"body{mark}", "```"]
        faults.append((["\n".join(lines) + "\n"], at + 1))
    faults += [
        (["".join(f"{line}\n" for line in good[:3])], 4),
        ([f"extra{mark}\n" + head + "body\n```\n"], 1),
        ([head.replace("```text", f"```text more{mark}") + "body\n```\n"], 5),
        ([f"body{mark}\n", head + "body\n```\n"], 1),
    ]
    return faults


def test_header_must_match_line_by_line() -> None:
    for parts, line in _header_faults():
        assert _refusal(parts) == ("HEADER_MISMATCH", f"part 1 line {line}"), parts
    crlf = _HEADER.replace("\n", "\r\n") + "body\r\n```\r\n"
    assert _assemble([crlf]).text == "body\r\n"


# ---- HE2A-5 ---------------------------------------------------------------

# The header's last line and the closing line are the same line, and both take a tail.
_EQUAL = _forms(_form("equal", close="~~~.*", header=["title", "~~~.*"]))


def _fence_faults(mark: str = "") -> list[tuple[list[str | bytes], str, Any, int]]:
    """Faults and their part; `mark` is in the last line, or before it where that is blank."""
    head = _head(mark)
    return [
        ([head + f"body{mark}\n"], "fenced", _GOOD, 1),
        ([head + f"body\n```\nafter{mark}\n"], "fenced", _GOOD, 1),
        ([head + f"body\n``` after{mark}\n"], "fenced", _GOOD, 1),
        ([head + f"body{mark}\n```\n\n"], "fenced", _GOOD, 1),
        ([head + "body\n```\n", f"more{mark}\n"], "fenced", _GOOD, 2),
        ([head + f"body{mark}\n```\n", ""], "fenced", _GOOD, 2),
        ([f"title\n~~~{mark}\n"], "equal", _EQUAL, 1),
    ]


def test_closing_fence_is_the_last_line() -> None:
    for parts, form, forms, part in _fence_faults():
        assert _refusal(parts, form, forms) == ("FENCE_OPEN", f"part {part}"), parts
    assert _assemble(["title\n~~~\n~~~\n"], "equal", _EQUAL).text == ""


# ---- HE2A-6 ---------------------------------------------------------------

_BOM = b"\xef\xbb\xbf"


def _part_faults(mark: str = "") -> list[tuple[list[str | bytes], str, str, str]]:
    """Faults, code and detail; `mark` is in the content of the refused parts."""
    text = _head(mark)
    head = text.encode("utf-8")
    tail = f"b{mark}\n```\n"
    cut = f"가{mark}\n```\n".encode()
    return [
        ([], "fenced", "PART_COUNT", "parts"),
        ([f"a{mark}\n", f"b{mark}\n"], "companion", "PART_COUNT", "parts"),
        ([text + f"a{mark}", tail], "fenced", "PART_UNFINISHED", "part 1"),
        ([text, f"a{mark}", tail], "fenced", "PART_UNFINISHED", "part 2"),
        ([text, "", tail], "fenced", "PART_UNFINISHED", "part 2"),
        ([_BOM + head, tail], "fenced", "PART_ENCODING", "part 1"),
        ([head, _BOM + tail.encode()], "fenced", "PART_ENCODING", "part 2"),
        ([head, b"\xff" + tail.encode()], "fenced", "PART_ENCODING", "part 2"),
        ([head + cut[:1], cut[1:]], "fenced", "PART_ENCODING", "part 1"),
    ]


def test_parts_are_whole() -> None:
    for parts, form, code, detail in _part_faults():
        assert _refusal(parts, form) == (code, detail), parts


# ---- HE2A-7 ---------------------------------------------------------------


def _line_faults(mark: str = "") -> list[tuple[list[str | bytes], str, Any, int]]:
    """Faults and their line of the text; `mark` is in the refused line."""
    none = _forms(_bare(original="none"))
    head = _head(mark)
    repeated = head.replace(_HASH, _HASH + mark)
    return [
        ([head + "a\n```\n"], "companion", _GOOD, 1),
        ([f"a\nb\n```sh{mark}\n"], "companion", _GOOD, 3),
        ([f"a\nSHA-256: invented{mark}\n"], "companion", _GOOD, 2),
        ([head + f"one{mark}\ntwo\n", repeated + "three\n```\n"], "fenced", _GOOD, 5),
        ([f"## demo-a{mark} — invented{mark}\nb\n"], "bare", none, 1),
    ]


def test_header_or_fence_where_none_belongs() -> None:
    for parts, form, forms, line in _line_faults():
        assert _refusal(parts, form, forms) == ("FORBIDDEN_LINE", f"line {line}"), parts
    plain = "a\r\n\n## demo-a — invented\nno final break"
    assert _assemble([plain], "companion").text.encode("utf-8") == plain.encode("utf-8")


# ---- HE2A-8 ---------------------------------------------------------------


def _headed(digest: str, body: str) -> str:
    return f"## demo-a — invented-original.pdf\n\nSHA-256: {digest}\n\n```text\n{body}```\n"


def test_original_hash_is_read_and_compared() -> None:
    body = "invented body\n"
    same = hashlib.sha256(body.encode("utf-8")).hexdigest()
    for digest in (same, same.upper()):
        assert _refusal([_headed(digest, body)]) == ("ORIGINAL_SAME", "original")

    other = hashlib.sha256(b"another file").hexdigest()
    source = _assemble([_headed(other.upper(), body)])
    assert (source.text, source.original, source.name) == (body, other, "invented-original.pdf")
    assert other not in source.text.lower() and "invented-original" not in source.text
    shown = repr(source)
    assert "body" not in shown and other not in shown and "invented-original" not in shown

    assert _refusal(["a\n"], "bare") == ("ORIGINAL_UNKNOWN", "original")
    none = _assemble(["a\n"], "companion")
    assert (none.original, none.name) == (None, None)

    # A header whose pattern takes something else than a hash, or nothing, gives no hash.
    loose = _forms(_form("loose", original="header", header=["h(?: (?P<original>.+))?"]))
    for head in ("h", "h 1234"):
        assert _refusal([head + "\na\n"], "loose", loose) == ("ORIGINAL_UNKNOWN", "original")


# ---- HE2A-9 ---------------------------------------------------------------


def _forms_faults(mark: str = "") -> list[tuple[bytes, str]]:
    """Faults and their detail; `mark` is in the form names and in the faulty value."""
    one = _fenced(name=f"fenced{mark}")
    bare = _bare(name=f"bare{mark}")
    whole = _forms(one, bare, {**_companion(), "name": f"companion{mark}"})
    good = _data(whole)
    without = {key: value for key, value in one.items() if key != "nowhere"}
    faults: list[tuple[bytes, str]] = [
        (_BOM + good, "file"),
        (good.replace(b"sf-1", b"sf-\xff"), "file"),
        (good.replace(b'"forms_version"', b'"forms_version": "x", "forms_version"'), "file"),
        (good.replace(b'"split"', b'"split": true, "split"', 1), "file"),
        (b"{" + mark.encode(), "file"),
        (b"[" * 100_000 + mark.encode(), "file"),
        (_data([whole]), "fields"),
        (_data({"forms": [one]}), "fields"),
        (_data({**_forms(one), f"extra{mark}": mark}), "fields"),
        (_data({"forms_version": "", "forms": [one]}), "field forms_version"),
        (_data({"forms_version": "v" * 65 + mark, "forms": [one]}), "field forms_version"),
        (_data({"forms_version": 1, "forms": [one]}), "field forms_version"),
        (_data(_forms()), "field forms"),
        (_data({"forms_version": "v", "forms": {"a": one}}), "field forms"),
        (_data(_forms(bare, without)), "form 2"),
        (_data(_forms({**one, f"extra{mark}": mark})), "form 1"),
        (_data({"forms_version": "v", "forms": [bare, mark or 7]}), "form 2"),
        (_data(_forms(one, one)), "form 2 field name"),
    ]
    header = one["header"]
    fields: list[tuple[str, Any]] = [
        ("name", ""),
        ("name", [mark] if mark else 1),
        ("split", mark or 1),
        ("split", None),
        ("original", f"maybe{mark}"),
        ("original", None),
        ("close", [mark] if mark else 1),
        ("close", f"({mark}"),
        ("close", f"(?P<name>x{mark})"),
        ("header", f"x{mark}"),
        ("header", [*header, [mark] if mark else 1]),
        ("header", [*header, f"({mark}"]),
        ("header", [*header, f"a{{4294967296}}{mark}"]),
        ("header", [*header, f"(x{mark})"]),
        ("header", [*header, f"(?P<title>x{mark})"]),
        ("header", [*header, f"(?P<original>x{mark})"]),
        ("header", [*header, f"(?P<name>x{mark})"]),
        ("header", [mark]),
        ("not_first", [f"(x{mark})"]),
        ("not_first", None),
        ("nowhere", [f"(?P<original>x{mark})"]),
        ("nowhere", [None, mark]),
    ]
    faults += [
        (_data(_forms({**one, field: value})), f"form 1 field {field}") for field, value in fields
    ]
    faults.append((_data(_forms({**one, "original": "none"})), "form 1 field header"))
    return faults


def test_forms_file_is_strict() -> None:
    from cognia.application.hermes_link_source import parse_forms

    assert list(_load()) == ["fenced", "bare", "companion"]
    assert list(_load({**_GOOD, "forms_version": "v" * 64})) == ["fenced", "bare", "companion"]
    for data, detail in _forms_faults():
        error = _refused(lambda: parse_forms(data))
        assert (error.code, error.detail) == ("FORMS_INVALID", detail), data[:200]
        assert str(error) == f"FORMS_INVALID: {detail}"


def test_strict_json_raises_value_error() -> None:
    from cognia.application.hermes_link_source import strict_json

    assert strict_json(b'{"a": [1, "b"]}') == {"a": [1, "b"]}
    for data in (_BOM + b"{}", b'"\xff"', b'{"a": {"b": 1, "b": 1}}', b"{", b"[" * 100_000):
        with pytest.raises(ValueError):
            strict_json(data)
    for literal in (b"NaN", b"Infinity", b"-Infinity"):
        for data in (literal, b'{"a": ' + literal + b"}"):
            with pytest.raises(ValueError) as caught:
                strict_json(data)
            assert str(caught.value) == "not a JSON number", data


# ---- HE2A-10 --------------------------------------------------------------

_MARK = "zzmarkzz"


def _renamed(forms: dict[str, Any], form: str) -> tuple[dict[str, Any], str]:
    entries = [{**entry, "name": f"{entry['name']}-{_MARK}"} for entry in forms["forms"]]
    return {**forms, "forms": entries}, f"{form}-{_MARK}"


def _silent(error) -> None:
    for seen in (str(error), repr(error), error.detail, error.code):
        assert _MARK not in seen
    assert error.__cause__ is None and error.__context__ is None


def test_refusals_show_no_value() -> None:
    from cognia.application.hermes_link_source import parse_forms

    cases: list[tuple[list[str | bytes], str, Any, str, str]] = []
    cases += [
        (parts, "fenced", _GOOD, "HEADER_MISMATCH", f"part 1 line {line}")
        for parts, line in _header_faults(_MARK)
    ]
    cases += [
        (parts, form, forms, "FENCE_OPEN", f"part {part}")
        for parts, form, forms, part in _fence_faults(_MARK)
    ]
    cases += [
        (parts, form, _GOOD, code, detail)
        for parts, form, code, detail in _part_faults(_MARK)
    ]
    cases += [
        (parts, form, forms, "FORBIDDEN_LINE", f"line {line}")
        for parts, form, forms, line in _line_faults(_MARK)
    ]
    body = f"{_MARK}\n"
    digest = hashlib.sha256(body.encode()).hexdigest()
    same = _headed(digest, body).replace("invented-original", _MARK)
    cases += [
        ([same], "fenced", _GOOD, "ORIGINAL_SAME", "original"),
        ([body], "bare", _GOOD, "ORIGINAL_UNKNOWN", "original"),
    ]
    for parts, form, forms, code, detail in cases:
        renamed, name = _renamed(forms, form)
        error = _refused(lambda: _assemble(parts, name, renamed))
        assert (error.code, error.detail) == (code, detail), parts
        _silent(error)

    files = _forms_faults(_MARK)
    files += [
        (_data(_forms(_fenced(name=_MARK), _fenced(name=_MARK))), "form 2 field name"),
        (_data(_forms(_fenced(close=f"({_MARK}"))), "form 1 field close"),
        (_data(_forms(_fenced(header=[f"(?P<{_MARK}>x)"]))), "form 1 field header"),
        (_data({**_GOOD, _MARK: _MARK}), "fields"),
        (f'{{"{_MARK}": 1, "{_MARK}": 2}}'.encode(), "file"),
        (f"{_MARK} not json".encode(), "file"),
        (_MARK.encode() + b"\xff", "file"),
    ]
    for data, detail in files:
        error = _refused(lambda: parse_forms(data))
        assert (error.code, error.detail) == ("FORMS_INVALID", detail), data[:200]
        _silent(error)


# ---- HE2B-8 ---------------------------------------------------------------


def test_retained_header_preserves_bytes_and_checks_the_body() -> None:
    from cognia.application.hermes_link_source import assemble

    titled = _form(
        "titled",
        header=["## demo-[a-z]+ — [A-Za-z]+(?: [A-Za-z]+)*"],
        retain_header=True,
        nowhere=["## demo-[a-z]+ — .*", "SHA-256: .*", "```.*"],
    )
    form = _load(_forms(titled))["titled"]
    title = "## demo-b — Field notes\r\n".encode("utf-8")
    body = b"First observation\n"
    source = assemble([title + body], form)
    assert source.text.encode("utf-8") == title + body
    assert (source.original, source.name) == (None, None)

    stripped = _load(_forms({**titled, "retain_header": False}))["titled"]
    assert assemble([title + body], stripped).text.encode("utf-8") == body

    for forbidden in (title, b"SHA-256: invented\n", b"```text\n", b"```\n"):
        error = _refused(lambda: assemble([title + body + forbidden], form))
        assert (error.code, error.detail) == ("FORBIDDEN_LINE", "line 3")

    for changes in (
        {"retain_header": 1},
        {"retain_header": "true"},
        {"retain_header": None},
        {"header": []},
        {"header": ["## demo-[a-z]+ — (?P<name>.+)"]},
    ):
        error = _refused(lambda: _load(_forms({**titled, **changes})))
        assert error.code == "FORMS_INVALID"


# ---- HE2B-10 --------------------------------------------------------------


def test_allow_equal_original_is_explicit() -> None:
    from cognia.application.hermes_link_source import assemble

    body = "Invented observations\r\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    parts = [_headed(digest, body).encode("utf-8")]
    form = _load()["fenced"]

    source = assemble(parts, form, allow_equal_original=True)
    assert (source.text, source.original, source.name) == (body, digest, "invented-original.pdf")
    for call in (
        lambda: assemble(parts, form),
        lambda: assemble(parts, form, allow_equal_original=False),
    ):
        error = _refused(call)
        assert (error.code, error.detail) == ("ORIGINAL_SAME", "original")
