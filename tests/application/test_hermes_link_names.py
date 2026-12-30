"""Name audit oracles for invented Hermes link sources (HE4)."""

from __future__ import annotations

import hashlib
import json
import logging
import operator
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Protocol
from urllib.parse import quote

import pytest

from cognia.application import hermes_link_select as selector
from cognia.application.hermes_link_export import Item, render
from cognia.application.hermes_link_select import AuditSource, Inventory, InventoryItem, Part
from cognia.application.hermes_link_source import Form

_COMMIT = "0123456789abcdef0123456789abcdef01234567"
_BODY = b"Invented observations\r\n"
_TITLE = Form("titled", (re.compile(r"# .+"),), None, False, "none", (), (), True)
_FENCED = Form(
    "fenced",
    (re.compile(r"File: (?P<name>.+)"), re.compile(r"SHA-256: (?P<original>[0-9a-f]{64})")),
    re.compile(r"```"),
    False,
    "header",
    (),
    (),
)


class _Finding(Protocol):
    @property
    def code(self) -> str: ...

    @property
    def place(self) -> str: ...


def _places(findings: Iterable[_Finding]) -> set[tuple[str, str]]:
    return {(finding.code, finding.place) for finding in findings}


def _entry(ident: str, text: str = "Ordinary observations\n") -> Item:
    return Item(id=ident, path=ident, role="content", text=text)


def _facts(ident: str, *aliases: str) -> AuditSource:
    return AuditSource(ident, "general", True, aliases, (), None, None)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _row(
    ident: str,
    basename: str,
    form: Form,
    raw: bytes,
    *,
    cited: tuple[str, ...] = (),
    original: str | None = None,
    original_name: str | None = None,
) -> InventoryItem:
    return InventoryItem(
        id=ident,
        role="content",
        form=form.name,
        grade="general",
        confirmed=True,
        cited=cited or (ident,),
        parts=(Part(f"notes/{basename}", _digest(raw)),),
        original=original,
        original_name=original_name,
    )


def _fenced(ident: str, name: str, original: str) -> tuple[InventoryItem, bytes]:
    raw = f"File: {name}\nSHA-256: {original}\n".encode() + _BODY + b"```\n"
    return _row(
        ident, f"{ident}.txt", _FENCED, raw, original=original, original_name=name
    ), raw


def _rules(**fields: str) -> selector.GradeRules:
    data = {"rules_version": "gr-1", "grades": [{"name": "general", "eligible": True}], **fields}
    return selector.parse_grade_rules(json.dumps(data).encode())


def _spellings(label: str) -> tuple[str, ...]:
    first, last = label.split("-", 1)
    full_width = "".join(chr(ord(char) + 0xFEE0) for char in label.upper())
    # UTF-8 escaping and NFKC together expose the inner percent escape.
    mixed = quote(f"{first.upper()}％２Ｄ{last.upper()}", safe="")
    return (
        label,
        f"{first}%2D{last}",
        f"{first}%252D{last}",
        label.upper(),
        full_width,
        mixed,
        f"{first}%EF%BC%８D{last}",
        f"{first}%25EF%25BC%8D{last}",
    )


def _with_probe(
    facts: Mapping[str, AuditSource], ident: str, *aliases: str
) -> dict[str, AuditSource]:
    return {**facts, ident: _facts(ident, *aliases)}


def test_withheld_names_are_found_after_combined_normalization() -> None:
    """HE4-1 (fault 4)."""
    import cognia.application.hermes_link_names as names

    archived = _row(
        "demo-secret",
        "archive-draft.txt",
        _TITLE,
        b"# Archived field notes\n",
        cited=("reviewed-alias",),
    )
    selection = selector.select(
        Inventory(_COMMIT, True, (archived,)), {_TITLE.name: _TITLE}, _rules(), {}
    )
    assert not selection.items
    assert [(entry.id, entry.code) for entry in selection.withheld] == [
        (archived.id, "PART_SET_MISMATCH")
    ]
    # The caller may have withheld more IDs since selection.
    later = _facts("later-withheld", "later-alias", "A B", "reviewed-\u0390")
    facts = {**selection.sources, later.id: later}
    withheld = frozenset((archived.id, later.id))
    clean = _entry(
        "quiet-control", "# Quiet notes\r\nLiteral A+B, malformed %GG and demo%EF%GGsecret.\n"
    )
    facts[clean.id] = _facts(clean.id, "quiet-copy")

    assert not names.audit_names((clean,), facts, withheld)
    labels = (archived.id, "reviewed-alias", "archive-draft.txt", "later-alias")
    spellings = [(label, _spellings(label)) for label in labels]
    # Folding can leave equivalent spellings in different normalization forms.
    spellings.append(("reviewed-\u0390", ("reviewed-\u03aa\u0301",)))
    for label, variants in spellings:
        for spelling in variants:
            probes = (
                (_entry("text-probe", f"# Field notes\r\nSee {spelling} for details.\n"),
                 (), "text line 2"),
                (_entry(f"mentions-{spelling}"), (), "id"),
                (_entry("alias-probe"), (spelling, "ordinary-alias"), "alias 1"),
                (_entry("alias-probe"), ("ordinary-alias", spelling), "alias 2"),
            )
            for probe, aliases, place in probes:
                findings = names.audit_names(
                    (clean, probe), _with_probe(facts, probe.id, *aliases), withheld
                )
                assert set(findings) == {probe.id}, (label, spelling, place)
                assert ("WITHHELD_NAME", place) in _places(findings[probe.id]), (spelling, place)


def test_original_literals_are_scanned_in_both_equal_hash_modes() -> None:
    """HE4-2 (fault 5)."""
    import cognia.application.hermes_link_names as names

    equal, equal_raw = _fenced("equal", "invented-equal.pdf", _digest(_BODY))
    available_hash = _digest(b"Independent invented original one")
    missing_hash = _digest(b"Independent invented original two")
    available_name = "invented-source-one-\u0390.pdf"
    missing_name = "invented-source-two.pdf"
    available, available_raw = _fenced("available", available_name, available_hash)
    missing, _ = _fenced("missing", missing_name, missing_hash)
    forms = {form.name: form for form in (_FENCED, _TITLE)}

    def select_title(title: str, rules: selector.GradeRules) -> selector.Selection:
        raw = f"# {title}\r\nOrdinary field observations\n".encode()
        titled = _row("titled-entry", "field-notes.txt", _TITLE, raw)
        inventory = Inventory(_COMMIT, True, (equal, available, missing, titled))
        parts = {
            row.id: {row.parts[0].key: data}
            for row, data in ((equal, equal_raw), (available, available_raw), (titled, raw))
        }
        return selector.select(inventory, forms, rules, parts)

    default_rules = _rules()
    permissive_rules = _rules(equal_original="allow_if_audited")
    assert default_rules.equal_original == "withhold"
    for rules in (default_rules, permissive_rules):
        clean = select_title("Field notes", rules)
        permissive = rules.equal_original == "allow_if_audited"
        expected = [(missing.id, "PART_SET_MISMATCH")]
        if not permissive:
            expected.insert(0, (equal.id, "ORIGINAL_SAME"))
        assert [(row.id, row.code) for row in clean.withheld] == expected
        expected_ids = (available.id, "titled-entry")
        if permissive:
            expected_ids = (equal.id, *expected_ids)
        assert tuple(item.id for item in clean.items) == expected_ids
        withheld = frozenset(row.id for row in clean.withheld)
        assert not names.audit_names(clean.items, clean.sources, withheld)

        if permissive:
            exported = render(
                clean.commit,
                clean.items,
                withheld=sorted(withheld),
                withheld_documents=clean.withheld_documents,
                synthetic=clean.synthetic,
            )
            records = [json.loads(line) for line in exported.snapshot.splitlines()]
            equal_record = next(record for record in records if record.get("id") == equal.id)
            assert equal_record["sha256"] == equal.original == _digest(_BODY)
            assert equal_record["text"].encode() == _BODY

        for literal in (
            available_name,
            available_hash.upper(),
            missing_name,
            missing_hash,
            "invented%EF%BC%８Dsource-one-\u0390.pdf",
            "invented%25EF%25BC%8Dsource-two.pdf",
            "invented-source-one-\u03aa\u0301.pdf",
        ):
            titled = select_title(f"Field notes about {literal}", rules)
            assert titled.items[-1].text.startswith(f"# Field notes about {literal}\r\n")
            findings = names.audit_names(titled.items, titled.sources, withheld)
            assert set(findings) == {"titled-entry"}
            assert ("ORIGINAL_LITERAL", "text line 1") in _places(findings["titled-entry"])

            for probe, aliases, place in (
                (_entry("body-probe", f"# Field notes\nSee {literal}.\n"), (), "text line 2"),
                (_entry(literal), (), "id"),
                (_entry("literal-probe"), ("ordinary-alias", literal), "alias 2"),
            ):
                findings = names.audit_names(
                    (*clean.items, probe), _with_probe(clean.sources, probe.id, *aliases), withheld
                )
                assert set(findings) == {probe.id}, (literal, place)
                assert ("ORIGINAL_LITERAL", place) in _places(findings[probe.id]), (literal, place)

        if permissive:
            for literal in (available_name, missing_hash):
                equal_facts = clean.sources[equal.id]
                facts = {
                    **clean.sources,
                    equal.id: replace(equal_facts, cited=(*equal_facts.cited, literal)),
                }
                findings = names.audit_names(clean.items, facts, withheld)
                assert set(findings) == {equal.id}
                assert ("ORIGINAL_LITERAL", "alias 2") in _places(findings[equal.id])


def test_labels_follow_the_safe_grammar_and_are_unique() -> None:
    """HE4-3."""
    import cognia.application.hermes_link_names as names

    good = (_entry("Same-1"), _entry("B" + "x" * 254), _entry("2_Notes.v1"))
    facts = {
        good[0].id: _facts(good[0].id, good[0].id, "Same-copy"),
        good[1].id: _facts(good[1].id),
        good[2].id: _facts(good[2].id, "Unrelated-2"),
    }
    assert not names.audit_names(good, facts, frozenset())

    for bad in ("", "label[one]", "other\u200f", "_leading", "A" * 256):
        bad_id, bad_alias = _entry(bad), _entry("alias-owner")
        findings = names.audit_names(
            (*good, bad_id, bad_alias),
            {**facts, bad: _facts(bad), bad_alias.id: _facts(bad_alias.id, bad)},
            frozenset(),
        )
        assert set(findings) == {bad, bad_alias.id}
        assert ("LABEL_INVALID", "id") in _places(findings[bad])
        assert ("LABEL_INVALID", "alias 1") in _places(findings[bad_alias.id])

    for first, second in (("Case-Label", "case-label"), ("Ｗｉｄｅ-Label", "Wide%2DLabel")):
        left, right = _entry(first), _entry("other-owner")
        findings = names.audit_names(
            (*good, left, right),
            {**facts, left.id: _facts(left.id), right.id: _facts(right.id, second)},
            frozenset(),
        )
        collisions = {
            (owner, finding.place)
            for owner in findings
            for finding in findings[owner]
            if finding.code == "LABEL_COLLISION"
        }
        assert collisions == {(left.id, "id"), (right.id, "alias 1")}

    owner = _entry("single-owner")
    findings = names.audit_names(
        (*good, owner), _with_probe(facts, owner.id, "Distinct-Case", "distinct-case"), frozenset()
    )
    assert set(findings) == {owner.id}
    collisions = {place for code, place in _places(findings[owner.id]) if code == "LABEL_COLLISION"}
    assert collisions == {"alias 1", "alias 2"}


def test_name_findings_identify_only_the_naming_entry_and_place(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """HE4-4."""
    import cognia.application.hermes_link_names as names

    caplog.set_level(logging.DEBUG)
    secret = "withheld-marker-731"
    naming_id = f"mentions-{secret}"
    private_alias = "invented-copy-642"
    original_name = "invented-archive-864.pdf"
    original_hash = _digest(b"An independently invented archive")
    excerpt = "excerpt-marker-957"
    namer = _entry(
        naming_id, f"# Field notes\r\nOther text\n{excerpt}\r{original_hash}\u2028{secret}\n"
    )
    original_owner = _entry("original-owner")
    clean = _entry("unrelated-entry")
    items = [clean, namer, original_owner]
    facts = {
        namer.id: _facts(namer.id, private_alias, original_name),
        clean.id: _facts(clean.id),
        secret: _facts(secret),
        original_owner.id: replace(
            _facts(original_owner.id), original=original_hash, original_name=original_name
        ),
    }

    def payload_bytes() -> list[tuple[bytes, bytes, bytes, bytes, tuple[bytes, ...]]]:
        return [
            (
                item.id.encode(),
                item.path.encode(),
                item.role.encode(),
                item.text.encode(),
                tuple(alias.encode() for alias in facts[item.id].cited),
            )
            for item in items
        ]

    before = payload_bytes()
    findings = names.audit_names(items, facts, frozenset((secret,)))
    assert payload_bytes() == before
    assert tuple(findings) == (naming_id,)
    entry_findings = findings[naming_id]
    assert len(entry_findings) == 4
    assert _places(entry_findings) == {
        ("WITHHELD_NAME", "id"),
        ("WITHHELD_NAME", "text line 3"),
        ("ORIGINAL_LITERAL", "text line 3"),
        ("ORIGINAL_LITERAL", "alias 2"),
    }
    repeated = names.audit_names(items, facts, frozenset((secret,)))
    assert tuple((finding.code, finding.place) for finding in repeated[naming_id]) == tuple(
        (finding.code, finding.place) for finding in entry_findings
    )
    assert isinstance(entry_findings, tuple)
    with pytest.raises(TypeError):
        operator.setitem(findings, naming_id, ())
    with pytest.raises(AttributeError):
        setattr(entry_findings[0], "place", "alias 99")

    streams = capsys.readouterr()
    diagnostics = (
        repr(findings), str(findings), repr(entry_findings),
        *(str(finding) for finding in entry_findings), caplog.text, streams.out, streams.err,
    )
    for value in (secret, naming_id, private_alias, original_name, original_hash, excerpt):
        assert all(value not in diagnostic for diagnostic in diagnostics)
    assert payload_bytes() == before
