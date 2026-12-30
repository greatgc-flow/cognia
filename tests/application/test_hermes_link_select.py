"""Selection of invented Hermes link sources (hermes-export HE2B)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

import pytest

from cognia.application.hermes_link_export import render
from cognia.application.hermes_link_source import SourceRefused, parse_forms
from cognia.retrieval.canon_snapshot import (
    Passage,
    Unresolved,
    parse_allowlist,
    parse_snapshot,
    resolve,
)

_COMMIT = "0123456789abcdef0123456789abcdef01234567"
_MARK = "zz-invented-marker"
_HEADING = "## demo-[a-z]+ — .+"
_FENCED = {
    "name": "fenced",
    "header": [
        "## demo-[a-z]+ — (?P<name>.+)",
        "",
        "SHA-256: (?P<original>[0-9A-Fa-f]{64})",
        "",
        "```text",
    ],
    "close": "```",
    "split": True,
    "original": "header",
    "not_first": [],
    "nowhere": ["SHA-256: .*"],
}
_COMPANION = {
    "name": "companion",
    "header": [],
    "close": None,
    "split": False,
    "original": "none",
    "not_first": [_HEADING],
    "nowhere": ["SHA-256: .*", "```.*"],
}
_TITLED = {
    **_COMPANION,
    "name": "titled",
    "header": ["## demo-[a-z]+ — [A-Za-z]+(?: [A-Za-z]+)*"],
    "retain_header": True,
    "not_first": [],
    "nowhere": ["## demo-[a-z]+ — .*", "SHA-256: .*", "```.*"],
}
_TITLE = "## demo-b — Field notes"
_TITLED_BYTES = (_TITLE + "\r\nFirst observation\n").encode("utf-8")
_COMPANION_BYTES = b"First identifier\r\n\nThird identifier\n"
_GRADES = (("general", True), ("internal", True), ("personal", True), ("sensitive", False))
_ORIGINAL_NAME = "invented-original.pdf"

_Row = tuple[dict[str, Any], dict[str, bytes]]


def _data(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _forms(*forms):
    return parse_forms(_data({"forms_version": "sf-1", "forms": forms}))


def _rules(grades=_GRADES, **fields) -> bytes:
    return _data(
        {
            "rules_version": "gr-1",
            "grades": [{"name": name, "eligible": eligible} for name, eligible in grades],
            **fields,
        }
    )


def _row(ident: str, form: str, parts: dict[str, bytes], **fields: Any) -> _Row:
    return (
        {
            "id": ident,
            "role": "content",
            "form": form,
            "grade": "general",
            "confirmed": True,
            "cited": [ident],
            "parts": [{"key": key, "sha256": _digest(raw)} for key, raw in parts.items()],
            "original": None,
            "original_name": None,
            **fields,
        },
        parts,
    )


def _headed_part(digest: str, body: bytes, name: str = _ORIGINAL_NAME) -> bytes:
    header = f"## demo-a — {name}\n\nSHA-256: {digest}\n\n```text\n"
    return header.encode("utf-8") + body


def _demo_a() -> _Row:
    original = _digest(b"Invented original file")
    return _row(
        "demo-a",
        "fenced",
        {
            "notes/demo-a.txt": _headed_part(original, b"First note\r\n"),
            "notes/demo-a-02.txt": b"Second note\n```\n",
        },
        grade="internal",
        original=original,
        original_name=_ORIGINAL_NAME,
    )


def _companion(ident: str, raw: bytes = _COMPANION_BYTES, **fields: Any) -> _Row:
    fields.setdefault("cited", [f"{ident}.txt"])
    return _row(ident, "companion", {f"notes/{ident}.txt": raw}, **fields)


def _titled(parts: dict[str, bytes] | None = None) -> _Row:
    return _row(
        "demo-b",
        "titled",
        {"notes/demo-b.txt": _TITLED_BYTES} if parts is None else parts,
        grade="personal",
        cited=["demo-b", "demo-b.txt"],
    )


def _inventory(*rows: _Row) -> dict[str, Any]:
    return {
        "inventory_version": "si-1",
        "commit": _COMMIT,
        "synthetic": True,
        "items": [item for item, _ in rows],
    }


def _part_groups(*rows: _Row) -> dict[str, dict[str, bytes]]:
    return {item["id"]: parts for item, parts in rows}


def _select(selector, *rows: _Row, forms=None, rules=None, parts=None):
    if forms is None:
        forms = _forms(_FENCED, _COMPANION)
    inventory = selector.parse_inventory(_data(_inventory(*rows)), forms)
    return selector.select(
        inventory,
        forms,
        selector.parse_grade_rules(_rules() if rules is None else rules),
        _part_groups(*rows) if parts is None else parts,
    )


def _ids(selection) -> list[str]:
    return [item.id for item in selection.items]


def _withheld(selection) -> list[tuple[str, str, str]]:
    return [(row.id, row.code, row.detail) for row in selection.withheld]


def _export(selection):
    export = render(
        selection.commit,
        selection.items,
        withheld=(),
        withheld_documents=selection.withheld_documents,
        synthetic=selection.synthetic,
    )
    allowlist = parse_allowlist(export.allowlist, recipient="local")
    return export, parse_snapshot(export.snapshot, allowlist)


def _alias_view(snapshot, selection, ident):
    # The reader indexes entries by ID. Bind private aliases in memory for citation checks.
    entry = snapshot.entries[ident]
    return replace(snapshot, entries={alias: entry for alias in selection.sources[ident].cited})


def _assert_refusal(selector, expected, call, *args) -> None:
    with pytest.raises(selector.SelectionRefused) as caught:
        call(*args)
    error = caught.value
    assert (error.code, error.detail) == expected
    assert _MARK not in str(error)
    assert _MARK not in repr(error)
    assert error.__cause__ is None and error.__context__ is None


def test_only_confirmed_eligible_grades_are_selected() -> None:
    """HE2B-1."""
    import cognia.application.hermes_link_select as selector

    rules = selector.parse_grade_rules(_rules())
    assert tuple(rules.rank[name] for name, _ in _GRADES) == (0, 1, 2, 3)
    assert rules.eligible == frozenset({"general", "internal", "personal"})
    rows = (
        _companion("general-row", grade="general"),
        _companion("missing-row", grade=None),
        _companion("internal-row", grade="internal"),
        _companion("draft-row", grade="sensitive", confirmed=False),
        _companion("personal-row", grade="personal"),
        _companion("sensitive-row", grade="sensitive"),
        _companion("unknown-row", grade="other", confirmed=False),
        _companion("wrong-case-row", grade="General"),
    )
    result = _select(selector, *rows)
    assert _ids(result) == ["general-row", "internal-row", "personal-row"]
    assert _withheld(result) == [
        ("missing-row", "GRADE_MISSING", "grade"),
        ("draft-row", "GRADE_UNCONFIRMED", "grade"),
        ("sensitive-row", "GRADE_INELIGIBLE", "grade"),
        ("unknown-row", "GRADE_UNKNOWN", "grade"),
        ("wrong-case-row", "GRADE_UNKNOWN", "grade"),
    ]

    renamed = _rules((("topaz", True), ("opal", False), ("amber", True)))
    other_rules = selector.parse_grade_rules(renamed)
    assert dict(other_rules.rank) == {"topaz": 0, "opal": 1, "amber": 2}
    assert other_rules.eligible == frozenset({"amber", "topaz"})
    other = _select(
        selector,
        _companion("amber-row", grade="amber"),
        _companion("opal-row", grade="opal"),
        _companion("topaz-row", grade="topaz"),
        _companion("old-grade", grade="general"),
        rules=renamed,
    )
    assert _ids(other) == ["amber-row", "topaz-row"]
    assert _withheld(other) == [
        ("opal-row", "GRADE_INELIGIBLE", "grade"),
        ("old-grade", "GRADE_UNKNOWN", "grade"),
    ]


def test_companion_requires_its_own_confirmed_grade() -> None:
    """HE2B-2."""
    import cognia.application.hermes_link_select as selector

    ident = "demo-a-identifiers"
    result = _select(
        selector,
        _demo_a(),
        _companion(f"{ident}-ungraded", grade=None),
        _companion(f"{ident}-draft", grade="general", confirmed=False),
        _companion(f"{ident}-sensitive", grade="sensitive"),
        _companion(ident, grade="general", confirmed=True),
    )
    assert _ids(result) == ["demo-a", ident]
    assert _withheld(result) == [
        (f"{ident}-ungraded", "GRADE_MISSING", "grade"),
        (f"{ident}-draft", "GRADE_UNCONFIRMED", "grade"),
        (f"{ident}-sensitive", "GRADE_INELIGIBLE", "grade"),
    ]
    _, snapshot = _export(result)
    assert snapshot.entries[ident].raw == _COMPANION_BYTES
    aliases = _alias_view(snapshot, result, ident)
    assert tuple(aliases.entries) == ("demo-a-identifiers.txt",)
    for number, line in ((1, "First identifier"), (3, "Third identifier")):
        ref = f"demo-a-identifiers.txt:{number}"
        (passage,) = resolve(aliases, ref)
        assert isinstance(passage, Passage)
        assert (passage.entry_id, passage.first_line, passage.last_line, passage.text) == (
            ident,
            number,
            number,
            line,
        )


def test_every_part_must_match_the_checked_inventory() -> None:
    """HE2B-3."""
    import cognia.application.hermes_link_select as selector

    item, checked = _demo_a()
    first, second = checked
    changed = {**checked, second: b"Second note!\n```\n"}
    for supplied, code, detail in (
        (changed, "PART_CHANGED", "part 2"),
        ({first: checked[first]}, "PART_SET_MISMATCH", "parts"),
        ({**checked, "notes/extra.txt": b"Extra\n"}, "PART_SET_MISMATCH", "parts"),
    ):
        result = _select(selector, (item, checked), parts={"demo-a": supplied})
        assert _ids(result) == []
        assert _withheld(result) == [("demo-a", code, detail)]

    reordered = _select(
        selector,
        (item, checked),
        parts={"demo-a": {second: checked[second], first: checked[first]}},
    )
    assert _withheld(reordered) == []
    assert _ids(reordered) == ["demo-a"]
    assert reordered.items[0].text.encode("utf-8") == b"First note\r\nSecond note\n"

    rechecked = {
        **item,
        "parts": [item["parts"][0], {"key": second, "sha256": _digest(changed[second])}],
    }
    result = _select(selector, (rechecked, checked), parts={"demo-a": changed})
    assert _withheld(result) == []
    assert _ids(result) == ["demo-a"]
    assert result.items[0].text.encode("utf-8") == b"First note\r\nSecond note!\n"

    _assert_refusal(
        selector,
        ("PART_INPUT_INVALID", "parts"),
        lambda: _select(
            selector, (item, checked), parts={"demo-a": checked, _MARK: {"extra.txt": b"Extra"}}
        ),
    )


def test_assembly_refusals_withhold_only_the_affected_item() -> None:
    """HE2B-4."""
    import cognia.application.hermes_link_select as selector

    loose = {
        **_FENCED,
        "name": "loose",
        "header": [*_FENCED["header"][:2], "SHA-256: (?P<original>.+)", *_FENCED["header"][3:]],
    }
    legacy = {**_COMPANION, "name": "legacy", "original": "unknown"}
    forms = _forms(_FENCED, _COMPANION, loose, legacy)
    body = b"Invented note\n"
    original = _digest(b"Different invented original")
    complete = body + b"```\n"
    cases = (
        ("companion", [b"First\n", b"Second\n"], "PART_COUNT", "parts"),
        ("fenced", [_headed_part(original, body), b"\xff"], "PART_ENCODING", "part 2"),
        (
            "fenced",
            [_headed_part(original, body.rstrip(b"\n")), b"```\n"],
            "PART_UNFINISHED",
            "part 1",
        ),
        ("fenced", [complete], "HEADER_MISMATCH", "part 1 line 1"),
        ("fenced", [_headed_part(original, body), b"Second note\n"], "FENCE_OPEN", "part 2"),
        (
            "fenced",
            [_headed_part(original, body + b"SHA-256: stray\n```\n")],
            "FORBIDDEN_LINE",
            "line 2",
        ),
        ("loose", [_headed_part("malformed-hash", complete)], "ORIGINAL_UNKNOWN", "original"),
        ("legacy", [body], "ORIGINAL_UNKNOWN", "original"),
        (
            "fenced",
            [_headed_part(_digest(body), complete)],
            "ORIGINAL_SAME",
            "original",
        ),
    )
    good = _companion("good")
    for form, raw_parts, code, detail in cases:
        reviewed_original = _digest(body) if code == "ORIGINAL_SAME" else original
        fenced = form in {"fenced", "loose"}
        fault = _row(
            "bad",
            form,
            {f"notes/fault-{index}.txt": raw for index, raw in enumerate(raw_parts, 1)},
            original=reviewed_original if fenced else None,
            original_name=_ORIGINAL_NAME if fenced else None,
        )
        result = _select(selector, fault, good, forms=forms)
        assert _ids(result) == ["good"], (form, code)
        assert _withheld(result) == [("bad", code, detail)]

    for metadata in (
        {"original": _digest(b"Unmatched reviewed original"), "original_name": _ORIGINAL_NAME},
        {"original": original, "original_name": "unmatched-original.pdf"},
    ):
        fault = _row(
            "bad", "fenced", {"notes/fault.txt": _headed_part(original, complete)}, **metadata
        )
        result = _select(selector, fault, good, forms=forms)
        assert _ids(result) == ["good"]
        assert _withheld(result) == [("bad", "ORIGINAL_METADATA_MISMATCH", "original")]

    with pytest.raises(SourceRefused) as caught:
        _select(selector, good, forms=parse_forms(b'{"forms_version":'))
    assert (caught.value.code, caught.value.detail) == ("FORMS_INVALID", "file")


def test_export_path_is_the_id_and_metadata_stays_private() -> None:
    """HE2B-5."""
    import cognia.application.hermes_link_select as selector

    rows = []
    private_values = []
    for ident in ("accepted", "missing", "changed"):
        basename = f"archived-{ident}.txt"
        path = f"invented-archive/{basename}"
        name = f"reviewed-original-{ident}.pdf"
        original = _digest(f"Original of {ident}".encode("utf-8"))
        row = _row(
            ident,
            "fenced",
            {path: _headed_part(original, b"Plain observation\n```\n", name)},
            original=original,
            original_name=name,
        )
        rows.append(row)
        private_values.extend((path, basename, name, original))
    accepted, _, changed = rows
    changed_key = next(iter(changed[1]))
    supplied = {
        "accepted": accepted[1],
        "missing": {},
        "changed": {changed_key: b"Unread changed content\n"},
    }

    forms = _forms(_FENCED)
    inventory = selector.parse_inventory(_data(_inventory(*rows)), forms)
    result = selector.select(inventory, forms, selector.parse_grade_rules(_rules()), supplied)
    assert [(item.id, item.path) for item in result.items] == [("accepted", "accepted")]
    assert _withheld(result) == [
        ("missing", "PART_SET_MISMATCH", "parts"),
        ("changed", "PART_CHANGED", "part 1"),
    ]
    assert set(result.sources) == {"accepted", "missing", "changed"}
    for item, _ in rows:
        ident = item["id"]
        source = result.sources[ident]
        assert (source.id, source.grade, source.confirmed, source.cited) == (
            ident,
            "general",
            True,
            (ident,),
        )
        assert (source.part_names, source.original_name, source.original) == (
            (f"archived-{ident}.txt",),
            item["original_name"],
            item["original"],
        )
    export, snapshot = _export(result)
    assert [(entry.id, entry.path) for entry in snapshot.entries.values()] == [
        ("accepted", "accepted")
    ]
    shown = [
        repr(inventory),
        repr(inventory.items),
        repr(result),
        repr(result.sources),
        *(repr(source) for source in result.sources.values()),
        *(str(refusal) for refusal in result.withheld),
        repr(result.withheld),
    ]
    for value in private_values:
        assert all(value not in representation for representation in shown)
        assert value.encode("utf-8") not in export.snapshot
        assert value.encode("utf-8") not in export.allowlist


def test_export_counts_withheld_items_without_records_or_labels() -> None:
    """HE2B-6."""
    import cognia.application.hermes_link_select as selector

    two_faults = _companion("withheld-dual", grade=None, cited=["withheld-dual-alias.txt"])
    draft = _companion("withheld-draft", confirmed=False, cited=["withheld-draft-alias.txt"])
    zeta = _companion("zeta")
    alpha = _companion("alpha")
    expected_withheld = [
        ("withheld-dual", "GRADE_MISSING", "grade"),
        ("withheld-draft", "GRADE_UNCONFIRMED", "grade"),
    ]
    for rows, ids in (
        ((zeta, two_faults, alpha, draft), ["zeta", "alpha"]),
        ((two_faults, draft), []),
    ):
        supplied = _part_groups(*rows)
        supplied["withheld-dual"] = {}
        result = _select(selector, *rows, parts=supplied)
        assert _ids(result) == ids
        assert _withheld(result) == expected_withheld
        assert result.withheld_documents == 2

        export, snapshot = _export(result)
        assert snapshot.withheld_documents == 2
        assert snapshot.hidden == {}
        assert list(snapshot.entries) == ids
        assert snapshot.allowlist.ids == frozenset(ids)
        assert json.loads(export.allowlist)["ids"] == ids
        header, *records = [json.loads(line) for line in export.snapshot.splitlines()]
        assert header["record_count"] == len(ids)
        assert [(record["record"], record["id"]) for record in records] == [
            ("entry", ident) for ident in ids
        ]
        for item, _ in (two_faults, draft):
            for label in (item["id"], *item["cited"]):
                assert label.encode("utf-8") not in export.snapshot
                assert label.encode("utf-8") not in export.allowlist


def test_inventory_aliases_are_explicit_and_unique() -> None:
    """HE2B-7."""
    import cognia.application.hermes_link_select as selector

    forms = _forms(_FENCED, _COMPANION, _TITLED)
    fenced, companion, titled = _demo_a(), _companion("demo-a-identifiers"), _titled()
    rows = fenced, companion, titled
    inventory = selector.parse_inventory(_data(_inventory(*rows)), forms)
    expected = {
        "demo-a": ("demo-a",),
        "demo-a-identifiers": ("demo-a-identifiers.txt",),
        "demo-b": ("demo-b", "demo-b.txt"),
    }
    assert {item.id: item.cited for item in inventory.items} == expected
    result = _select(selector, *rows, forms=forms)
    assert {ident: source.cited for ident, source in result.sources.items()} == expected
    actual_aliases = {alias for source in result.sources.values() for alias in source.cited}
    assert "demo-a-identifiers" not in actual_aliases

    first, second = fenced[0]["parts"]
    for index, changes, place in (
        (1, {"cited": ["demo-a"]}, "item 2 alias 1"),
        (2, {"cited": ["demo-b", "demo-b"]}, "item 3 alias 2"),
        (2, {"cited": [f"../{_MARK}"]}, "item 3 alias 1"),
        (2, {"id": f"/{_MARK}"}, "item 3 field id"),
        (1, {"id": "demo-a"}, "item 2 field id"),
        (1, {"parts": [second]}, "item 2 part 1 field key"),
        (0, {"parts": [first, first]}, "item 1 part 2 field key"),
        (0, {"parts": [{**first, "key": f"notes/../{_MARK}"}]}, "item 1 part 1 field key"),
        (0, {"cited": ["demo-a.txt"]}, "item 1 alias 1"),
        (1, {"cited": ["demo-a-02.txt"]}, "item 2 alias 1"),
    ):
        invalid = _inventory(*rows)
        invalid["items"][index] = {**invalid["items"][index], **changes}
        _assert_refusal(
            selector, ("INVENTORY_INVALID", place), selector.parse_inventory, _data(invalid), forms
        )

    renamed = _row(
        "blue-notes",
        "fenced",
        dict(zip(("files/start.txt", "files/finish.txt"), fenced[1].values(), strict=True)),
        cited=["blue-label"],
        original=fenced[0]["original"],
        original_name=fenced[0]["original_name"],
    )
    new_companion = _companion("blue-index", cited=["blue-index-v2.txt"])
    new_result = _select(selector, renamed, new_companion, forms=forms)
    assert _ids(new_result) == ["blue-notes", "blue-index"]
    assert new_result.sources["blue-notes"].cited == ("blue-label",)
    assert new_result.sources["blue-index"].cited == ("blue-index-v2.txt",)
    for alias in ("start.txt", "finish.txt"):
        invalid = _inventory(renamed, new_companion)
        invalid["items"][0] = {**renamed[0], "cited": [alias]}
        _assert_refusal(
            selector,
            ("INVENTORY_INVALID", "item 1 alias 1"),
            selector.parse_inventory,
            _data(invalid),
            forms,
        )


def test_unfenced_title_is_cited_line_one() -> None:
    """HE2B-8."""
    import cognia.application.hermes_link_select as selector

    forms = _forms(_TITLED)
    row = _titled()
    result = _select(selector, row, forms=forms)
    assert _ids(result) == ["demo-b"]
    assert _withheld(result) == []
    source = result.sources["demo-b"]
    assert (source.original, source.original_name) == (None, None)
    _, snapshot = _export(result)
    assert snapshot.entries["demo-b"].raw == _TITLED_BYTES
    aliases = _alias_view(snapshot, result, "demo-b")
    assert tuple(aliases.entries) == ("demo-b", "demo-b.txt")
    for alias in ("demo-b", "demo-b.txt"):
        reader = snapshot if alias == "demo-b" else aliases
        assert reader.entries[alias].raw == _TITLED_BYTES
        for number, literal in ((1, _TITLE), (2, "First observation")):
            ref = f"{alias}:{number}"
            (passage,) = resolve(reader, ref)
            assert isinstance(passage, Passage)
            assert (passage.ref, passage.first_line, passage.last_line, passage.text) == (
                ref,
                number,
                number,
                literal,
            )
        assert resolve(reader, f"{alias}:3") == (Unresolved(f"{alias}:3", "line_out_of_range"),)

    key = "notes/demo-b.txt"
    title_bytes = (_TITLE + "\r\n").encode("utf-8")
    for raw, code, detail in (
        (b"First observation\n", "HEADER_MISMATCH", "part 1 line 1"),
        (
            "## other-b — Field notes\nFirst observation\n".encode("utf-8"),
            "HEADER_MISMATCH",
            "part 1 line 1",
        ),
        (title_bytes + _TITLED_BYTES, "FORBIDDEN_LINE", "line 2"),
        (_TITLED_BYTES + b"SHA-256: invented\n", "FORBIDDEN_LINE", "line 3"),
        (_TITLED_BYTES + b"```text\n", "FORBIDDEN_LINE", "line 3"),
        (_TITLED_BYTES + b"```\n", "FORBIDDEN_LINE", "line 3"),
    ):
        fault = _select(selector, _titled({key: raw}), forms=forms)
        assert _ids(fault) == []
        assert _withheld(fault) == [("demo-b", code, detail)]

    two_parts = _titled({key: _TITLED_BYTES, "notes/demo-b-02.txt": _TITLED_BYTES})
    fault = _select(selector, two_parts, forms=forms)
    assert _ids(fault) == []
    assert _withheld(fault) == [("demo-b", "PART_COUNT", "parts")]

    changed = {key: title_bytes + b"Changed observation\n"}
    fault = _select(selector, row, forms=forms, parts={"demo-b": changed})
    assert _ids(fault) == []
    assert _withheld(fault) == [("demo-b", "PART_CHANGED", "part 1")]


def test_companion_rejects_a_header_fence_or_second_part() -> None:
    """HE2B-9."""
    import cognia.application.hermes_link_select as selector

    ident = "demo-a-identifiers"
    for raw, line in (
        (("## demo-a — Invented notes\n" + "identifier\n").encode("utf-8"), 1),
        (b"First\nSecond\n```text\nThird\n", 3),
        (b"First\nSHA-256: invented\n", 2),
    ):
        result = _select(selector, _companion(ident, raw))
        assert _ids(result) == []
        assert _withheld(result) == [(ident, "FORBIDDEN_LINE", f"line {line}")]

    double = _row(
        ident,
        "companion",
        {f"notes/{ident}.txt": b"One\n", f"notes/{ident}-02.txt": b"Two\n"},
        cited=[f"{ident}.txt"],
    )
    result = _select(selector, double)
    assert _ids(result) == []
    assert _withheld(result) == [(ident, "PART_COUNT", "parts")]

    plain = _select(selector, _companion(ident))
    assert _ids(plain) == [ident]
    assert _withheld(plain) == []
    assert plain.items[0].text.encode("utf-8") == _COMPANION_BYTES


def test_equal_original_changes_only_with_rule_data() -> None:
    """HE2B-10."""
    import cognia.application.hermes_link_select as selector

    equal_body = b"Invented equal text\r\n"
    equal_hash = _digest(equal_body)
    other_body = b"Different selected text\n"
    other_hash = _digest(b"An invented original file")
    name = "private-reviewed-original.pdf"

    def fenced(ident: str, body: bytes, digest: str, **fields: Any) -> _Row:
        return _row(
            ident,
            "fenced",
            {f"notes/{ident}.txt": _headed_part(digest, body + b"```\n", name)},
            original=digest,
            original_name=name,
            **fields,
        )

    rows = (
        fenced("equal", equal_body, equal_hash),
        fenced("unknown", equal_body, equal_hash, grade="undeclared"),
        fenced("draft", equal_body, equal_hash, confirmed=False),
        fenced("changed", equal_body, equal_hash),
        fenced("non-equal", other_body, other_hash),
    )
    forms = _forms(_FENCED)
    inventory = selector.parse_inventory(_data(_inventory(*rows)), forms)
    parts = _part_groups(*rows)
    parts["changed"]["notes/changed.txt"] = _headed_part(equal_hash, b"Changed text\n```\n", name)
    expected_other_refusals = [
        ("unknown", "GRADE_UNKNOWN", "grade"),
        ("draft", "GRADE_UNCONFIRMED", "grade"),
        ("changed", "PART_CHANGED", "part 1"),
    ]
    for data in (_rules(), _rules(equal_original="withhold")):
        rules = selector.parse_grade_rules(data)
        assert rules.equal_original == "withhold"
        result = selector.select(inventory, forms, rules, parts)
        assert _ids(result) == ["non-equal"]
        expected_withheld = [("equal", "ORIGINAL_SAME", "original"), *expected_other_refusals]
        assert _withheld(result) == expected_withheld
        assert result.items[0].text.encode("utf-8") == other_body

    rules = selector.parse_grade_rules(_rules(equal_original="allow_if_audited"))
    assert rules.equal_original == "allow_if_audited"
    allowed = selector.select(inventory, forms, rules, parts)
    assert _ids(allowed) == ["equal", "non-equal"]
    assert _withheld(allowed) == expected_other_refusals
    assert (allowed.sources["equal"].original, allowed.sources["equal"].original_name) == (
        equal_hash,
        name,
    )
    assert all(value not in repr(allowed.sources) for value in (equal_hash, other_hash, name))

    export, snapshot = _export(allowed)
    assert snapshot.entries["equal"].raw == equal_body
    assert snapshot.entries["non-equal"].raw == other_body
    _, *records = [json.loads(line) for line in export.snapshot.splitlines()]
    assert records == [
        {
            "record": "entry",
            "id": ident,
            "path": ident,
            "role": "content",
            "sha256": _digest(body),
            "text": body.decode("utf-8"),
        }
        for ident, body in (("equal", equal_body), ("non-equal", other_body))
    ]
    assert export.snapshot.count(equal_hash.encode("ascii")) == 1
    for private in (other_hash, name):
        assert private.encode("ascii") not in export.snapshot
    for private in (equal_hash, other_hash, name):
        assert private.encode("ascii") not in export.allowlist


def test_selection_inputs_are_strict_and_errors_name_places() -> None:
    """HE2B-11."""
    import cognia.application.hermes_link_select as selector

    forms = _forms(_FENCED, _COMPANION)
    sample = _inventory(_companion(_MARK))
    item = sample["items"][0]
    part = item["parts"][0]

    def with_item(**changes: Any) -> bytes:
        return _data({**sample, "items": [{**item, **changes}]})

    raw = _data(sample)
    invalid_inventories = (
        (b"\xef\xbb\xbf" + raw, "file"),
        (raw.replace(b'"confirmed": true', b'"confirmed": true, "confirmed": false'), "file"),
        (raw.replace(b'"confirmed": true', b'"confirmed": NaN'), "file"),
        (b'{"' + _MARK.encode("ascii") + b'\xff": 1}', "file"),
        (_data([sample]), "fields"),
        (_data({"inventory_version": "si-1", "synthetic": True, "items": [item]}), "fields"),
        (_data({**sample, _MARK: True}), "fields"),
        (_data({**sample, "inventory_version": _MARK}), "field inventory_version"),
        (_data({**sample, "commit": _MARK}), "field commit"),
        (_data({**sample, "commit": _COMMIT.upper()}), "field commit"),
        (_data({**sample, "items": _MARK}), "field items"),
        (with_item(role=_MARK), "item 1 field role"),
        (with_item(form=_MARK), "item 1 field form"),
        (with_item(grade=[_MARK]), "item 1 field grade"),
        (with_item(confirmed=1), "item 1 field confirmed"),
        (with_item(cited=[]), "item 1 field cited"),
        (with_item(parts=[]), "item 1 field parts"),
        (with_item(parts=[{**part, "sha256": _MARK}]), "item 1 part 1 field sha256"),
        (with_item(parts=[{**part, "sha256": "F" * 64}]), "item 1 part 1 field sha256"),
        (with_item(original=_MARK), "item 1 field original"),
    )
    for invalid, place in invalid_inventories:
        _assert_refusal(
            selector, ("INVENTORY_INVALID", place), selector.parse_inventory, invalid, forms
        )

    without_synthetic = {key: value for key, value in sample.items() if key != "synthetic"}
    bad_flags = [{**sample, "synthetic": value} for value in (False, None, 1, _MARK)]
    for invalid in (without_synthetic, *bad_flags):
        _assert_refusal(
            selector,
            ("NOT_SYNTHETIC", "field synthetic"),
            selector.parse_inventory,
            _data(invalid),
            forms,
        )

    marked_rules = _rules(((_MARK, True),))
    invalid_rules = (
        (b"\xef\xbb\xbf" + marked_rules, "file"),
        (marked_rules.replace(b'"eligible": true', b'"eligible": true, "eligible": false'), "file"),
        (marked_rules.replace(b'"eligible": true', b'"eligible": Infinity'), "file"),
        (_data({"rules_version": "gr-1", _MARK: []}), "fields"),
        (_data({"rules_version": "gr-1"}), "fields"),
        (_rules(((_MARK, True),), rules_version=_MARK), "field rules_version"),
        (_rules(((_MARK, True),), equal_original=_MARK), "field equal_original"),
        (_rules(()), "field grades"),
        (_rules(((_MARK, 1),)), "grade 1 field eligible"),
        (_rules((([_MARK], True),)), "grade 1 field name"),
        (_rules(((_MARK, True), (_MARK, False))), "grade 2 field name"),
    )
    for invalid, place in invalid_rules:
        _assert_refusal(
            selector, ("GRADE_RULES_INVALID", place), selector.parse_grade_rules, invalid
        )

    empty = selector.parse_inventory(_data(_inventory()), forms)
    assert (empty.commit, empty.synthetic, empty.items) == (_COMMIT, True, ())
    result = selector.select(empty, forms, selector.parse_grade_rules(_rules()), {})
    assert (result.commit, result.synthetic) == (_COMMIT, True)
    assert (result.items, result.sources, result.withheld, result.withheld_documents) == (
        (),
        {},
        (),
        0,
    )
