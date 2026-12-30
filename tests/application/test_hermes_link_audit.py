"""HE6A and HE6B oracles with invented in-memory rows and copied rule bytes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from cognia.application import hermes_link_citations as citations
from cognia.application import hermes_link_export as writer
from cognia.application import hermes_link_names as names
from cognia.application.hermes_link_decisions import DecisionResult
from cognia.application.hermes_link_select import AuditSource, Selection, Withheld

COMMIT = "a" * 40
RULES = b'{"rules_version":"invented-1","source_id":"sample-[a-z]+","rules":[]}\r\n'
INPUTS = {"source_list": b"invented source-list bytes\r\n", "forms": b"invented form bytes\n",
          "grade_rules": b"invented grade rules\n", "locator_rules": RULES}
SOURCE = "invented-stationery"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _item(ident, text):
    return writer.Item(ident, ident, "content", text)


def _source(ident, *, aliases=(), basename=None, original=None, original_name=None):
    return AuditSource(ident, "general", True, (ident, *aliases), (basename or f"{ident}.txt",),
                       original, original_name)


def _checked(*items, refused=(), withdrawn=(), withheld=(), sources=()):
    facts = {item.id: _source(item.id) for item in items}
    facts.update((source.id, source) for source in sources)
    selection = Selection(COMMIT, True, items, facts, withheld)
    excluded = frozenset(refused) | frozenset(withdrawn) | {row.id for row in withheld}
    decision = DecisionResult(19, 7, tuple(item for item in items if item.id not in excluded),
                              {}, frozenset(withdrawn), excluded, withheld)
    return selection, decision


def _rules(tmp_path):
    path = tmp_path / "captured-rules.json"
    path.write_bytes(RULES)
    return path


def _observe(audit, monkeypatch):
    rounds = []
    renders = []

    def see_names(items, sources, withheld):
        result = names.audit_names(items, sources, withheld)
        rounds.append(("names", items, frozenset(withheld), result))
        return result

    def see_citations(selection, *, withheld_ids, rules_path):
        assert rules_path.read_bytes() == RULES
        result = citations.audit_citations(selection, withheld_ids=withheld_ids, rules_path=rules_path)
        rounds.append(("citations", selection.items, frozenset(withheld_ids), result.findings))
        return result

    def see_render(commit, items, **kwargs):
        exported = writer.render(commit, items, **kwargs)
        renders.append((commit, items, kwargs, exported))
        return exported

    monkeypatch.setattr(audit, "audit_names", see_names)
    monkeypatch.setattr(audit, "audit_citations", see_citations)
    monkeypatch.setattr(audit, "render", see_render)
    return rounds, renders


def test_withholding_repeats_both_audits_to_a_fixed_point(tmp_path, monkeypatch):
    """HE6A-1 (B6) removes a cascade across a citation cycle and keeps an unrelated row."""
    import cognia.application.hermes_link_audit as audit

    a, b, c, d = (f"sample-{letter}" for letter in "abcd")
    survivor = _item(d, "Unrelated Korean and English 관찰\r\n")
    selection, decision = _checked(
        _item(a, f"[{b}:1]\n"), survivor, _item(b, f"[{a}:1]\r\n[{c}:1]\n"),
        withheld=(Withheld(c, "PART_CHANGED", "part 1"),), sources=(_source(c),),
    )
    rounds, renders = _observe(audit, monkeypatch)
    result = audit.audit_export(selection, decision, rules_path=_rules(tmp_path))
    assert result.items == (survivor,)
    assert result.withheld_documents == 3
    assert result.withheld_counts == {"PART_CHANGED": 1, "WITHHELD_NAME": 2, "withheld": 2}
    assert result.rounds == 3 <= len(decision.items) + 1
    assert [kind for kind, *_ in rounds] == ["names", "citations"] * 3
    expected = (((a, d, b), {c}, {b}), ((a, d), {b, c}, {a}), ((d,), {a, b, c}, set()))
    for named, cited, (ids, withheld, owners) in zip(rounds[::2], rounds[1::2], expected, strict=True):
        assert named[1] is cited[1]
        assert tuple(item.id for item in named[1]) == ids
        assert named[2] == cited[2] == withheld
        assert set(named[3]) == set(cited[3]) == owners
    (rendered,) = renders
    assert rendered[1] is rounds[-1][1] is result.items


@pytest.mark.parametrize("owner", [None, "sample-unknown"], ids=["ownerless", "unknown-owner"])
@pytest.mark.parametrize("has_clean_items", [True, False])
@pytest.mark.parametrize("check", ["names", "citations"])
def test_unowned_finding_blocks_export(owner, has_clean_items, check, tmp_path, monkeypatch):
    """HE6A-2 (fault 7) leaves an ownerless finding open in either audit."""
    import cognia.application.hermes_link_audit as audit

    items = (_item("sample-clean", "A clean line\n"),) if has_clean_items else ()
    selection, decision = _checked(*items)
    _, renders = _observe(audit, monkeypatch)
    if check == "names":
        monkeypatch.setattr(audit, "audit_names", lambda *args: {owner: (names.NameFinding("WITHHELD_NAME", "id"),)})
    else:
        monkeypatch.setattr(audit, "audit_citations", lambda *args, **kwargs: citations.CitationAudit(
            {owner: (citations.AuditPlace("absent", 1),)},
            {owner: (citations.AuditPlace("equivalent_spelling", 1),)},
        ))
    with pytest.raises(audit.AuditRefused) as caught:
        audit.audit_export(selection, decision, rules_path=_rules(tmp_path))
    assert caught.value.code == "OPEN_FINDING"
    assert "sample-unknown" not in repr(caught.value)
    assert not renders


@pytest.mark.parametrize("scenario", ["clean", "literal-leak", "withheld-citation"])
def test_final_audit_and_render_use_the_same_candidates(scenario, tmp_path, monkeypatch):
    """HE6A-3 (fault 11) checks exact render input and counts distinct stable exclusions."""
    import cognia.application.hermes_link_audit as audit

    quiet = _item("sample-quiet", "Keep verbatim\r\n\r\n끝\n")
    ident = "sample-equal"
    archived = "sample-archived"
    denied = _item("sample-denied", "Policy-restricted\n")
    filename = "invented-unmasked-original.pdf"
    text = {"clean": "Eligible unmasked text\r\n", "literal-leak": f"Leak {filename}\n",
            "withheld-citation": f"[{archived}:1]\n"}[scenario]
    equal = _item(ident, text)
    facts = _source(ident, original=_sha(text.encode()), original_name=filename)
    if scenario == "clean":
        selection, decision = _checked(quiet, equal, sources=(facts,))
        expected, withheld_count, round_count = (quiet, equal), 0, 1
    else:
        selection, decision = _checked(
            quiet, equal, denied, refused=(denied.id,), withdrawn=(archived,),
            withheld=(Withheld(archived, "GRADE_MISSING", "grade"),), sources=(facts, _source(archived)),
        )
        expected, withheld_count, round_count = (quiet,), 3, 2
    rounds, renders = _observe(audit, monkeypatch)
    result = audit.audit_export(selection, decision, rules_path=_rules(tmp_path))
    assert result.rounds == round_count
    assert result.items == expected
    assert result.withheld_documents == withheld_count
    assert not rounds[-2][3] and not rounds[-1][3]
    (rendered,) = renders
    assert rounds[-2][1] is rounds[-1][1] is rendered[1] is result.items
    assert rendered[2] == {"withheld": (), "withheld_documents": withheld_count, "synthetic": True}
    assert result.export is rendered[3]
    if scenario != "clean":
        assert result.withheld_counts["GRADE_MISSING"] == result.withheld_counts["POLICY_WITHDRAWN"] == 1
        assert result.withheld_counts["ORIGINAL_LITERAL" if scenario == "literal-leak" else "withheld"] == 1


def test_candidate_provenance_is_checked_before_render(tmp_path, monkeypatch):
    """HE6A rejects a selected path mismatch or a rewritten candidate even when it is clean."""
    import cognia.application.hermes_link_audit as audit

    item = _item("sample-clean", "Clean text\n")
    selection, decision = _checked(item)
    _, renders = _observe(audit, monkeypatch)
    changed_path = replace(item, path="sample-unreviewed")
    for selected, proposed in ((selection, replace(item, text="Changed\n")),
                               (replace(selection, items=(changed_path,)), changed_path)):
        with pytest.raises(audit.AuditRefused) as caught:
            audit.audit_export(selected, replace(decision, items=(proposed,)), rules_path=_rules(tmp_path))
        assert caught.value.code == "CANDIDATE_REFUSED"
    assert not renders


def _clean_audit(audit, tmp_path):
    selection, decision = _checked(_item("sample-clean", "Invented observation\r\n"))
    return audit.audit_export(selection, decision, rules_path=_rules(tmp_path)), decision


@pytest.mark.parametrize("changed", ["source", "commit", "snapshot", "allowlist", *INPUTS])
def test_report_binds_source_commit_and_all_input_digests(changed, tmp_path):
    """HE6B-1 (D9, D10, fault 8) compares each bound byte source independently."""
    import cognia.application.hermes_link_audit as audit
    import cognia.application.hermes_link_report as report

    audited, _ = _clean_audit(audit, tmp_path)
    expected = report.build_report(audited, source=SOURCE, commit=COMMIT, inputs=INPUTS)
    assert expected == report.build_report(audited, source=SOURCE, commit=COMMIT, inputs=INPUTS)
    binding = json.loads(expected)["binding"]
    assert binding == {"source": SOURCE, "commit": COMMIT,
                       "snapshot_sha256": _sha(audited.export.snapshot),
                       "allowlist_sha256": _sha(audited.export.allowlist),
                       "input_sha256": {key: _sha(value) for key, value in INPUTS.items()}}
    report.verify_report(expected, expected)

    variant = audited
    source, commit, inputs = SOURCE, COMMIT, INPUTS.copy()
    if changed == "source":
        source = "invented-other-stationery"
    elif changed == "commit":
        commit = "b" * 40
    elif changed == "snapshot":
        variant = replace(audited, export=replace(audited.export, snapshot=b" " + audited.export.snapshot))
    elif changed == "allowlist":
        variant = replace(audited, export=replace(audited.export, allowlist=audited.export.allowlist + b"\n"))
    else:
        inputs[changed] += b" "
    other = report.build_report(variant, source=source, commit=commit, inputs=inputs)
    with pytest.raises(report.ReportRefused) as caught:
        report.verify_report(other, expected)
    assert caught.value.code == "REPORT_BINDING_MISMATCH"


def test_report_counts_findings_without_disclosing_labels(tmp_path, monkeypatch, caplog):
    """HE6B-2 aggregates by code and exposes only positions of final surviving notes."""
    import cognia.application.hermes_link_audit as audit
    import cognia.application.hermes_link_report as report

    ident, alias, filename = "sample-private", "invented-private-alias", "invented-private-original.pdf"
    text = "invented-marked-text"
    original = _sha(b"invented private source bytes")
    host_path = str(tmp_path / "invented-private-input")
    private = (ident, alias, filename, original, host_path, text, "sample-stale-owner")
    keep = _item("sample-keep", "Clean note\nSecond line\n")
    probe = _item("sample-probe", f"{alias}\r\n{alias}\n{filename}\n")
    second = _item("sample-second", f"{original}\n")
    selection, decision = _checked(
        keep, probe, second, withdrawn=(ident,),
        withheld=(Withheld(ident, "GRADE_MISSING", f"{host_path} {text}"),),
        sources=(_source(ident, aliases=(alias,), original=original, original_name=filename),),
    )

    def with_notes(current, **kwargs):
        return citations.CitationAudit({}, {
            keep.id: (citations.AuditPlace("equivalent_spelling", 2),),
            probe.id: (citations.AuditPlace("equivalent_spelling", 1),),
            ident: (citations.AuditPlace("equivalent_spelling", 1),),
            "sample-stale-owner": (citations.AuditPlace("equivalent_spelling", 1),),
        })

    monkeypatch.setattr(audit, "audit_citations", with_notes)
    audited = audit.audit_export(selection, decision, rules_path=_rules(tmp_path))
    data = report.build_report(audited, source=SOURCE, commit=COMMIT, inputs=INPUTS)
    decoded = json.loads(data)
    assert decoded["rounds"] == 2
    assert decoded["withheld_counts"] == {"GRADE_MISSING": 1, "POLICY_WITHDRAWN": 1,
                                          "WITHHELD_NAME": 1, "ORIGINAL_LITERAL": 2}
    assert decoded["notes"] == [{"id": keep.id, "code": "equivalent_spelling", "place": 2}]

    for evidence in (
        json.dumps({**decoded, "notes": [{"id": ident, "code": text, "place": host_path}]}).encode(),
        b'{"notes":["invented-marked-text"],' + data.lstrip()[1:],
    ):
        with pytest.raises(report.ReportRefused) as caught:
            report.verify_report(evidence, data)
        diagnostics = f"{caught.value} {caught.value!r} {caplog.text}"
        assert all(value not in diagnostics for value in private)
    for value in (*private, probe.id, second.id):
        assert value.encode() not in data
        assert value not in repr(audited)


def test_handoff_has_six_fields_and_recomputed_digests(tmp_path):
    """HE6B-3 (request:49) takes coordinates from HE3 and hashes the staged bytes."""
    import cognia.application.hermes_link_audit as audit
    import cognia.application.hermes_link_report as report

    audited, decision = _clean_audit(audit, tmp_path)
    folder = tmp_path / "staged"
    writer.write(folder, audited.export)
    audit_bytes = report.build_report(audited, source=SOURCE, commit=COMMIT, inputs=INPUTS)
    (folder / "audit-report").write_bytes(audit_bytes)
    names_by_digest = {"snapshot_sha256": "export.jsonl", "allowlist_sha256": "allowlist.json",
                       "audit_receipt_sha256": "audit-report"}
    stale = {field: _sha((folder / name).read_bytes()) for field, name in names_by_digest.items()}
    for filename in names_by_digest.values():
        path = folder / filename
        data = path.read_bytes()
        path.write_bytes(b" " + data if filename == "export.jsonl" else data + b"\n")
    report.write_handoff(folder, commit=COMMIT, decision=decision)
    assert {path.name for path in folder.iterdir()} == {*names_by_digest.values(), "handoff.json"}
    handoff = json.loads((folder / "handoff.json").read_bytes())
    assert handoff == {"export_number": 19, "policy_revision": "7", "commit": COMMIT,
                       **{field: _sha((folder / name).read_bytes()) for field, name in names_by_digest.items()}}
    assert type(handoff["export_number"]) is int
    assert all(handoff[field] != digest for field, digest in stale.items())
