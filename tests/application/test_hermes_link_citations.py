"""Citation audit oracles for hermes-export HE5, using only invented data."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from cognia.application.hermes_link_export import Item, render
from cognia.application.hermes_link_select import AuditSource, Selection, Withheld
from cognia.retrieval.canon_snapshot import (
    NO_RULES,
    Passage,
    SnapshotRefused,
    Unresolved,
    parse_allowlist,
    parse_snapshot,
    resolve_text,
)

_COMMIT = "0123456789abcdef0123456789abcdef01234567"
_CITING = "invented-citing-entry"
_CITING_ALIAS = "invented-reader-label"
_PASSAGE = "Invented passage privacy marker"
_LINES = "\n".join(f"{_PASSAGE} {number}" for number in range(1, 17))
_DELIMITERS = (("[", "]"), ("(", ")"), ("`", "`"))


def _source(ident: str, *aliases: str, parts: tuple[str, ...] = ()) -> AuditSource:
    return AuditSource(ident, "general", True, aliases, parts, None, None)


def _selection(
    citations: str,
    *rows: tuple[AuditSource, str | None],
) -> Selection:
    rows = ((_source(_CITING, _CITING_ALIAS), citations), *rows)
    return Selection(
        commit=_COMMIT,
        synthetic=True,
        items=tuple(Item(row.id, row.id, "content", body) for row, body in rows if body is not None),
        sources={row.id: row for row, _ in rows},
        withheld=tuple(Withheld(row.id, "PART_CHANGED", "part 1") for row, body in rows if body is None),
    )


def _rules(directory: Path, *aliases: str) -> Path:
    path = directory / "locator-rules.json"
    names = "|".join([*(re.escape(alias) for alias in aliases), "sample-[a-z0-9]+"])
    path.write_text(
        json.dumps({
            "rules_version": "invented-1",
            "source_id": rf"(?<![\w.-])(?:{names})",
            "rules": [{"prefix": "p", "marker": "^Page ([0-9]+)$"}],
        }),
        encoding="utf-8",
    )
    return path


def _findings(report) -> Counter[tuple[int, str]]:
    assert set(report.findings) == {_CITING}
    return Counter((finding.place, finding.code) for finding in report.findings[_CITING])


def _observe_reader(monkeypatch, audit):
    calls = []

    def observed(snapshot, text, rules):
        results = resolve_text(snapshot, text, rules)
        calls.append((snapshot, text, results))
        return results

    monkeypatch.setattr(audit, "resolve_text", observed)
    return calls


def _reader_results(calls):
    return [result for _, _, results in calls for result in results]


def test_withheld_and_absent_aliases_are_findings(tmp_path, monkeypatch) -> None:
    """HE5-1."""
    import cognia.application.hermes_link_citations as audit

    long_alias = "sample-" + "x" * 58
    assert len(long_alias) == 65
    citing = f"(sample-short:1)\n[{long_alias}:1]\n`sample-unknown:1`"
    selection = _selection(
        citing,
        (_source("inventory-refusal", "sample-initial"), None),
        (_source("newly-withheld", "sample-short", "sample-other", long_alias), _LINES),
    )
    rules_path = _rules(tmp_path)
    calls = _observe_reader(monkeypatch, audit)
    report = audit.audit_citations(
        selection, withheld_ids={"inventory-refusal", "newly-withheld"}, rules_path=rules_path
    )

    assert _findings(report) == Counter({(1, "withheld"): 1, (2, "absent"): 1, (3, "absent"): 1})
    snapshot = calls[0][0]
    assert snapshot.withheld_documents == 2
    assert snapshot.hidden == dict.fromkeys(("sample-initial", "sample-short", "sample-other"), "withheld")
    assert set(snapshot.entries) == {_CITING_ALIAS}
    assert not report.notes
    for private in (_CITING, "sample-short", long_alias, "sample-unknown", _PASSAGE):
        assert private not in repr(report)
        assert private not in repr(report.findings)
        assert private not in repr(report.findings[_CITING])
    with pytest.raises(TypeError):
        report.findings[_CITING] = ()


def test_every_unresolved_result_is_a_finding(tmp_path, monkeypatch, caplog, capsys) -> None:
    """HE5-2."""
    import cognia.application.hermes_link_citations as audit

    cases = (
        ("sample-withheld:1", "withheld"),
        ("sample-denied:1", "not_allowed"),
        ("sample-absent:1", "absent"),
        ("demo-a:p99", "unresolved_locator"),
        ("demo-a:5–2", "range_reversed"),
        ("demo-a:90", "line_out_of_range"),
        ("demo-a:12, 14%", "trailing_text"),
    )
    bad_lines = [(f"{left}{ref}{right}", code) for left, right in _DELIMITERS for ref, code in cases]
    clean_lines = ["[demo-a:12]", "(demo-a:2–4)", "`demo-a:p57`", "[demo-a:1, 3, demo-a:4]"]
    citing = "\n".join([line for line, _ in bad_lines] + clean_lines)
    selection = _selection(
        citing,
        (_source("demo-a", "demo-a"), f"Page 57\n{_LINES}"),
        (_source("closed-row", "sample-denied"), _PASSAGE),
        (_source("withheld-row", "sample-withheld"), None),
    )
    rules_path = _rules(tmp_path, "demo-a")

    def reduced_allowlist(data, *, recipient):
        obj = json.loads(data)
        obj["ids"].remove("sample-denied")
        return parse_allowlist(json.dumps(obj).encode("utf-8"), recipient=recipient)

    monkeypatch.setattr(audit, "parse_allowlist", reduced_allowlist)
    calls = _observe_reader(monkeypatch, audit)
    with caplog.at_level(logging.DEBUG):
        report = audit.audit_citations(selection, withheld_ids={"withheld-row"}, rules_path=rules_path)

    snapshot = calls[0][0]
    results = _reader_results(calls)
    assert snapshot.hidden["sample-denied"] == "not_allowed"
    assert [result.code for result in results if isinstance(result, Unresolved)] == [
        code for _, code in bad_lines
    ]
    assert _findings(report) == Counter((place, code) for place, (_, code) in enumerate(bad_lines, 1))
    assert not report.notes
    captured = capsys.readouterr()
    visible = "\n".join((
        repr(report), repr(report.findings), repr(report.findings[_CITING]),
        caplog.text, captured.out, captured.err,
    ))
    for private in (_CITING, _PASSAGE, *(ref for ref, _ in cases)):
        assert private not in visible

    marked_ref = "demo-a:16"

    def reader_with_new_code(snapshot, text, rules):
        return tuple(
            Unresolved(result.ref, "invented_new_code") if result.ref == marked_ref else result
            for result in resolve_text(snapshot, text, rules)
        )

    monkeypatch.setattr(audit, "resolve_text", reader_with_new_code)
    new_code_selection = _selection(
        f"[{marked_ref}]",
        (_source("demo-a", "demo-a"), _LINES),
        (_source("closed-row", "sample-denied"), _PASSAGE),
    )
    report = audit.audit_citations(new_code_selection, withheld_ids=set(), rules_path=rules_path)
    assert _findings(report) == Counter({(1, "invented_new_code"): 1})
    assert marked_ref not in repr(report.findings)


def test_only_explicit_aliases_resolve_to_the_original_lines(tmp_path, monkeypatch) -> None:
    """HE5-3."""
    import cognia.application.hermes_link_citations as audit

    calls = _observe_reader(monkeypatch, audit)
    families = (
        (
            "demo-a", "demo-a", "demo-a.txt", "demo-a-02.txt",
            "demo-a-identifiers", "demo-a-identifiers.txt", "demo-b.txt",
        ),
        (
            "blue-notes", "blue-label", "start.txt", "finish.txt",
            "blue-index", "blue-index-v2.txt", "field-title.txt",
        ),
    )
    for ident, label, first, later, bare, full, title_alias in families:
        calls.clear()
        citing = "\n".join((
            f"({first}:5)", f"[{later}:5]", f"`{bare}:3`", f"({full}:3)", f"[{title_alias}:1, 2]",
        ))
        title = "## Invented field title"
        next_line = "First observation"
        third = "Third identifier"
        selection = _selection(
            citing,
            (_source(ident, label, parts=(first, later)), _LINES),
            (_source(bare, full, parts=(full,)), f"First identifier\r\n\n{third}\n"),
            (_source("title-row", title_alias, parts=(title_alias,)), f"{title}\r\n{next_line}\n"),
        )
        selection = replace(selection, items=(*selection.items[:-1], replace(selection.items[-1], role="core_rules")))
        report = audit.audit_citations(
            selection, withheld_ids=set(), rules_path=_rules(tmp_path, label, full, title_alias)
        )

        assert Counter(finding.place for finding in report.findings[_CITING]) == Counter((1, 2, 3))
        snapshot = calls[0][0]
        results = _reader_results(calls)
        assert set(snapshot.entries) == {_CITING_ALIAS, label, full, title_alias}
        assert all(isinstance(result, Passage) for result in results)
        assert [(p.entry_id, p.first_line, p.last_line, p.text) for p in results] == [
            (full, 3, 3, third), (title_alias, 1, 1, title), (title_alias, 2, 2, next_line),
        ]
        assert [(p.path, p.role) for p in results] == [
            (full, "content"), (title_alias, "core_rules"), (title_alias, "core_rules"),
        ]


def test_prefixed_padding_is_a_note_and_plain_padding_is_a_finding(tmp_path) -> None:
    """HE5-4."""
    import cognia.application.hermes_link_citations as audit

    rules_path = _rules(tmp_path, "demo-a")
    source = (_source("demo-a", "demo-a"), f"Page 57\n{_LINES}\nPage 58\nLast page")
    citing = "[demo-a:p57]\n(demo-a:p057)\n`demo-a:p058`\n[demo-a:p057]"
    eligible = audit.audit_citations(_selection(citing, source), withheld_ids=set(), rules_path=rules_path)
    assert not eligible.findings
    assert set(eligible.notes) == {_CITING}
    (note,) = eligible.notes[_CITING]
    assert note.code and note.place in (1, 2, 4)
    assert "demo-a" not in repr(eligible.notes)
    assert "p057" not in repr(note)

    hidden = audit.audit_citations(_selection(citing, source), withheld_ids={"demo-a"}, rules_path=rules_path)
    assert _findings(hidden) == Counter((place, "withheld") for place in range(1, 5))
    assert [(n.code, n.place) for n in hidden.notes[_CITING]] == [(note.code, note.place)]

    padded = audit.audit_citations(
        _selection("[demo-a:12]\n[demo-a:012]", source), withheld_ids=set(), rules_path=rules_path
    )
    assert _findings(padded) == Counter({(2, "unresolved_locator"): 1})
    assert not padded.notes


def test_cited_marker_numbers_must_be_unique_and_increasing(tmp_path) -> None:
    """HE5-5."""
    import cognia.application.hermes_link_citations as audit

    duplicate = "\n".join(("Page 5\nFirst part", "Page 5\nLater part"))
    falling = "Page 1\nPage 4\nPage 3\nPage 6\nPage 8\nPage 10\nPage 9\nPage 11"
    selection = _selection(
        "[demo-a:p5]\n(demo-b:p1–6)\n`demo-b:p6–8`",
        (_source("demo-a", "demo-a", parts=("demo-a.txt", "demo-a-02.txt")), duplicate),
        (_source("demo-b", "demo-b"), falling),
    )
    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=_rules(tmp_path, "demo-a", "demo-b"))
    assert _findings(report) == Counter({(1, "unresolved_locator"): 1, (2, "unresolved_locator"): 1})
    assert not report.notes


def test_unconsumed_locator_numbers_are_findings(tmp_path) -> None:
    """HE5-6."""
    import cognia.application.hermes_link_citations as audit

    malformed = [f"[demo-a:{tail}]" for tail in ("12; 14", "12—14", "12~14", "12 – 14")]
    clean = ["[demo-a:12]", "(demo-a:12 after the heading)", "`demo-a:12–14`", "[demo-a:12] then 14 words"]
    selection = _selection("\n".join(malformed + clean), (_source("demo-a", "demo-a"), _LINES))
    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=_rules(tmp_path, "demo-a"))
    assert _findings(report) == Counter((place, "trailing_text") for place in range(1, 5))
    assert not report.notes


def test_bounded_locator_reports_each_unresolved_code_once(tmp_path, monkeypatch) -> None:
    """HE5-2 and HE5-6."""
    import cognia.application.hermes_link_citations as audit
    from cognia.retrieval.canon_snapshot import resolve

    primary_ref = "demo-a:90"
    bounded_ref = "demo-a:90; 14"
    selection = _selection(f"[{bounded_ref}]", (_source("demo-a", "demo-a"), _LINES))

    def bounded(snapshot, ref, rules):
        assert ref == bounded_ref
        return (
            *resolve(snapshot, ref, rules),
            Unresolved(ref, "invented_bounded_code"),
        )

    monkeypatch.setattr(audit, "resolve", bounded)
    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=_rules(tmp_path, "demo-a"))
    assert _findings(report) == Counter({
        (1, "line_out_of_range"): 1,
        (1, "trailing_text"): 1,
        (1, "invented_bounded_code"): 1,
    })
    for private in (primary_ref, bounded_ref):
        assert private not in repr(report.findings[_CITING])


def test_delimiter_lookbehind_keeps_reader_findings_without_fallback_duplicates(tmp_path, monkeypatch) -> None:
    """HE5-2 and HE5-7."""
    import cognia.application.hermes_link_citations as audit

    selection = _selection("[demo-a:12] [demo-a:90]", (_source("demo-a", "demo-a"), _LINES))
    path = _rules(tmp_path, "demo-a")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["source_id"] = r"(?<=[\s\[(`])(?:demo-a)"
    path.write_text(json.dumps(data), encoding="utf-8")
    calls = _observe_reader(monkeypatch, audit)

    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=path)
    assert _findings(report) == Counter({(1, "line_out_of_range"): 1})
    assert [result.ref for result in _reader_results(calls) if isinstance(result, Passage)] == ["demo-a:12"]


def test_whitespace_lookbehind_keeps_multiline_reader_findings_without_fallback_duplicates(
    tmp_path, monkeypatch,
) -> None:
    """HE5-2 and HE5-7."""
    import cognia.application.hermes_link_citations as audit
    from cognia.retrieval.canon_snapshot import load_locator_rules

    citing = "Heading\nsample-missing:90\ndemo-a:12"
    selection = _selection(citing, (_source("demo-a", "demo-a"), _LINES))
    path = _rules(tmp_path, "demo-a")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["source_id"] = r"(?<=\s)(?:demo-a|sample-[a-z0-9]+)"
    path.write_text(json.dumps(data), encoding="utf-8")
    calls = _observe_reader(monkeypatch, audit)

    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=path)

    assert _findings(report) == Counter({(2, "absent"): 1})
    snapshot = calls[0][0]
    expected = resolve_text(snapshot, citing, load_locator_rules(path))
    absent, passage = expected
    assert isinstance(absent, Unresolved) and absent.code == "absent"
    assert isinstance(passage, Passage) and passage.first_line == passage.last_line == 12
    assert _reader_results(calls) == list(expected)
    assert all(reader_text == citing for _, reader_text, _ in calls)


def test_unmatched_whole_name_uses_are_findings_once(tmp_path, monkeypatch) -> None:
    """HE5-7."""
    import cognia.application.hermes_link_citations as audit

    full = "demo-a-identifiers.txt"
    unmatched = [
        "[demo-a.txt:12]", "(demo-a-02.txt:12)", "`old-demo-a:12`", "[demo-a: 12]",
        "(DEMO-A:12)", "[Demo-A-Identifiers.TXT:3]", "`demo-a-identifiers:3`",
    ]
    accepted = [f"{left}{ref}{right}" for left, right in _DELIMITERS for ref in ("demo-a:12", f"{full}:3")]
    citing = "\n".join(unmatched + accepted)
    selection = _selection(
        citing,
        (_source("demo-a", "demo-a", parts=("demo-a.txt", "demo-a-02.txt")), _LINES),
        (_source("demo-a-identifiers", full, parts=(full,)), _LINES),
    )
    calls = _observe_reader(monkeypatch, audit)
    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=_rules(tmp_path, "demo-a", full))

    assert Counter(finding.place for finding in report.findings[_CITING]) == Counter(range(1, len(unmatched) + 1))
    results = _reader_results(calls)
    assert all(isinstance(result, Passage) for result in results)
    assert [result.ref for result in results] == [ref for _ in _DELIMITERS for ref in ("demo-a:12", f"{full}:3")]
    assert not report.notes


def test_audit_snapshot_uses_parser_and_requires_synthetic_true(tmp_path, monkeypatch, caplog) -> None:
    """HE5-8."""
    import cognia.application.hermes_link_citations as audit

    citing = "[demo-a:1]"
    selection = _selection(citing, (_source("demo-a", "demo-a"), _PASSAGE))
    rules_path = _rules(tmp_path, "demo-a")
    events = []
    parsed = []

    def observed_render(commit, items, **options):
        events.append("render")
        assert commit == selection.commit
        return render(commit, items, **options)

    def observed_allowlist(data, *, recipient):
        events.append("allowlist")
        assert recipient == "local"
        return parse_allowlist(data, recipient=recipient)

    def observed_snapshot(data, allowlist):
        events.append("snapshot")
        snapshot = parse_snapshot(data, allowlist)
        parsed.append(snapshot)
        return snapshot

    def observed_resolve_text(snapshot, text, rules):
        events.append("resolve_text")
        assert snapshot is parsed[-1]
        return resolve_text(snapshot, text, rules)

    monkeypatch.setattr(audit, "render", observed_render)
    monkeypatch.setattr(audit, "parse_allowlist", observed_allowlist)
    monkeypatch.setattr(audit, "parse_snapshot", observed_snapshot)
    monkeypatch.setattr(audit, "resolve_text", observed_resolve_text)
    report = audit.audit_citations(selection, withheld_ids=set(), rules_path=rules_path)
    assert events[:3] == ["render", "allowlist", "snapshot"]
    assert "resolve_text" in events[3:]
    assert not report.findings and not report.notes

    with caplog.at_level(logging.DEBUG):
        for assertion in (False, 1, "true"):
            events.clear()
            with pytest.raises(SnapshotRefused) as refused:
                audit.audit_citations(replace(selection, synthetic=assertion), withheld_ids=set(), rules_path=rules_path)
            assert refused.value.code == "NOT_SYNTHETIC"
            assert "resolve_text" not in events
            assert citing not in str(refused.value)
            assert _PASSAGE not in repr(refused.value)

        def corrupted_render(commit, items, **options):
            export = observed_render(commit, items, **options)
            return replace(export, snapshot=export.snapshot + b"corrupted\n")

        with monkeypatch.context() as patch:
            patch.setattr(audit, "render", corrupted_render)
            events.clear()
            with pytest.raises(SnapshotRefused) as refused:
                audit.audit_citations(selection, withheld_ids=set(), rules_path=rules_path)
            assert refused.value.code == "DIGEST_MISMATCH"
            assert events == ["render", "allowlist", "snapshot"]
            assert citing not in str(refused.value)
            assert _PASSAGE not in repr(refused.value)

        invalid = tmp_path / "invalid-rules.json"
        invalid.write_text("{invented private rule contents", encoding="utf-8")
        for path in (tmp_path / "missing-rules.json", invalid, rules_path):
            with monkeypatch.context() as patch:
                if path == rules_path:
                    patch.setattr(audit, "load_locator_rules", lambda _: NO_RULES)
                events.clear()
                with pytest.raises(SnapshotRefused) as refused:
                    audit.audit_citations(selection, withheld_ids=set(), rules_path=path)
                assert refused.value.code == "LOCATOR_RULES_INVALID"
                assert "invented private rule contents" not in str(refused.value)
                assert str(path) not in str(refused.value)

    assert citing not in caplog.text
    assert _PASSAGE not in caplog.text


def test_locator_rules_with_empty_source_alternative_are_refused(tmp_path, monkeypatch) -> None:
    """HE5-8."""
    import cognia.application.hermes_link_citations as audit

    selection = _selection("[demo-a:1]", (_source("demo-a", "demo-a"), _LINES))
    path = _rules(tmp_path, "demo-a")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["source_id"] = r"(?<![\w.-])(?:|demo-a)"
    path.write_text(json.dumps(data), encoding="utf-8")
    calls = _observe_reader(monkeypatch, audit)

    with pytest.raises(SnapshotRefused) as refused:
        audit.audit_citations(selection, withheld_ids=set(), rules_path=path)
    assert refused.value.code == "LOCATOR_RULES_INVALID"
    assert not calls
