"""HE7 acceptance through the registered CLI, with invented inputs only."""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from cognia.application import hermes_link_citations as citations
from cognia.application import hermes_link_decisions as decisions
from cognia.application import hermes_link_export as exporter
from cognia.application import hermes_link_names as names
from cognia.application import hermes_link_select as selector
from cognia.application.hermes_link_source import parse_forms
from cognia.retrieval.canon_snapshot import (
    Passage,
    load_locator_rules,
    parse_allowlist,
    parse_snapshot,
    resolve_text,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"
SOURCE = "invented-field-notes"
PRIVATE = "invented-private-payload"
TARGET = "sample-target"
CITING = "sample-citing"
REMOVED = "sample-retired"
TARGET_TEXT = "첫 관찰\r\n\r\nEnglish observation\n"
CITING_TEXT = "  [sample-target:1–3]\r\n\r\n  [sample-target:1–3]\r\n"
CITATION = {"id": CITING, "target": TARGET, "first": 1, "last": 3,
            "text": "첫 관찰\r\n\r\nEnglish observation"}
FILES = {"export.jsonl", "allowlist.json", "inventory.json", "audit-report", "handoff.json"}
DIGEST_FILES = {"snapshot_sha256": "export.jsonl", "allowlist_sha256": "allowlist.json",
                "audit_receipt_sha256": "audit-report"}
PLAIN = {"name": "plain", "header": [], "close": None, "split": False, "original": "none",
         "not_first": [], "nowhere": ["SHA-256: .*"]}
TITLED = {**PLAIN, "name": "titled", "header": ["# .+"], "retain_header": True}
FENCED = {**PLAIN, "name": "fenced", "header": ["File: (?P<name>.+)",
          "SHA-256: (?P<original>[0-9a-f]{64})"], "close": "```", "original": "header"}


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _row(ident: str, text: str, *, filename: str | None = None, **fields: Any):
    data = text.encode("utf-8")
    key = f"notes/{filename or ident + '.txt'}"
    return ({"id": ident, "role": "content", "form": "plain", "grade": "general",
             "confirmed": True, "cited": [ident], "parts": [{"key": key, "sha256": _sha(data)}],
             "original": None, "original_name": None, **fields}, data)


def _fenced(ident: str, body: str, *, original: str, name: str, filename: str):
    raw = f"File: {name}\nSHA-256: {original}\n{body}```\n"
    return _row(ident, raw, filename=filename, form="fenced", original=original, original_name=name)


def _inventory(ids, *references) -> bytes:
    return _json({"readable_ids": list(ids), "citations": references})


class _Case:
    def __init__(self, root, monkeypatch, command, *, fake_head=True):
        self.root = root
        self.checkout = root / "checkout"
        self.source = self.checkout / "notes"
        self.source.mkdir(parents=True)
        self.controls = root / "controls"
        self.controls.mkdir()
        self.publication_root = root / "publication"
        self.publication_root.mkdir()
        self.public = self.publication_root / "serving"
        self.paths = {role: self.controls / f"{role}.json" for role in (
            "source-list", "forms", "grade-rules", "locator-rules", "store", "inventory",
        )}
        independent = root / "independent"
        independent.mkdir()
        self.paths["marker"] = independent / "marker.json"
        self.store = decisions.DecisionStore(self.paths["store"], self.paths["marker"])
        self.paths["forms"].write_bytes(_json({"forms_version": "sf-1", "forms": [PLAIN, TITLED, FENCED]}))
        self.paths["grade-rules"].write_bytes(_json({
            "rules_version": "gr-1", "equal_original": "allow_if_audited",
            "grades": [{"name": grade, "eligible": grade != "sensitive"}
                       for grade in ("general", "internal", "personal", "sensitive")],
        }))
        self.paths["locator-rules"].write_bytes(_json({
            "rules_version": "invented-1", "source_id": r"(?<![\w.-])sample-[a-z0-9-]+",
            "rules": [{"prefix": "p", "marker": "^Page ([0-9]+)$"}],
        }))
        self.paths["store"].write_bytes(_json({"store_version": "hd-1", "export_number": 0,
                                               "policy_revision": 0, "history": []}))
        self.paths["marker"].write_bytes(_json({"marker_version": "hw-1", "export_number": 0,
                                                "policy_revision": 0}))
        self.pins: dict[str, str] = {}
        monkeypatch.setattr(command, "_SOURCE_PINS", self.pins)

        def checkout_head(checkout):
            assert checkout == self.checkout
            return COMMIT

        if fake_head:
            monkeypatch.setattr(command, "_checkout_head", checkout_head)
        else:
            (self.checkout / ".git").mkdir()

    def seed(self, *rows, inventory, source_name=SOURCE):
        for row, data in rows:
            key = row["parts"][0]["key"]
            (self.checkout / key).write_bytes(data)
        data = _json({"inventory_version": "si-1", "commit": COMMIT, "synthetic": True,
                      "items": [row for row, _ in rows]})
        self.pin(data, source_name)
        self.paths["inventory"].write_bytes(inventory)

    def pin(self, data, source_name=SOURCE):
        self.paths["source-list"].write_bytes(data)
        self.pins[_sha(data)] = source_name

    def policy(self):
        forms = parse_forms(self.paths["forms"].read_bytes())
        rule_data = self.paths["grade-rules"].read_bytes()
        inventory = selector.parse_inventory(self.paths["source-list"].read_bytes(), forms)
        parts = {row.id: {part.key: (self.checkout / part.key).read_bytes() for part in row.parts}
                 for row in inventory.items}
        selection = selector.select(inventory, forms, selector.parse_grade_rules(rule_data), parts)
        return decisions.PolicyInput(inventory, selection, 1, rule_data)

    def state(self):
        return tuple(self.paths[role].read_bytes() for role in ("store", "marker"))

    def restore(self, state):
        for role, data in zip(("store", "marker"), state, strict=True):
            self.paths[role].write_bytes(data)

    def run(self, capsys, *, number=1, extra=(), **overrides):
        from cognia.cli.main import main

        roles = {"checkout": self.checkout, "source-root": self.source,
                 "publication-root": self.publication_root, "publication": self.public,
                 "rule-revision": 1, "export-number": number, **self.paths, **overrides}
        argv = ["hermes-export"]
        for role, value in roles.items():
            argv.extend((f"--{role}", str(value)))
        try:
            exit_code = main([*argv, *extra])
        except SystemExit as error:
            exit_code = error.code
        captured = capsys.readouterr()
        return exit_code, captured.out + captured.err


def _expect(case, capsys, code, diagnostic, **kwargs):
    exit_code, output = case.run(capsys, **kwargs)
    assert exit_code == code, output
    assert diagnostic in output
    assert str(case.root) not in output
    assert PRIVATE not in output
    return output


def _refuse(case, capsys, diagnostic, *, exit_code=1, **kwargs):
    before = _folder(case.public) if case.public.exists() else None
    output = _expect(case, capsys, exit_code, diagnostic, **kwargs)
    if before is None:
        assert not case.public.exists()
    else:
        assert _folder(case.public) == before
    return output


def _folder(path):
    return {entry.name: entry.read_bytes() for entry in path.iterdir()}


def _handoff(files, *, number, revision):
    record = json.loads(files["handoff.json"])
    assert record == {"export_number": number, "policy_revision": str(revision), "commit": COMMIT,
                      **{key: _sha(files[name]) for key, name in DIGEST_FILES.items()}}
    assert type(record["export_number"]) is int
    return record


def _published(case, expected, *, number=1, revision=0, withheld=0):
    files = _folder(case.public)
    assert set(files) == FILES
    _handoff(files, number=number, revision=revision)
    assert files["inventory.json"] == case.paths["inventory"].read_bytes() == expected
    local = parse_allowlist(files["allowlist.json"], recipient="local")
    snapshot = parse_snapshot(files["export.jsonl"], local)
    independent = json.loads(expected)
    assert independent.keys() == {"readable_ids", "citations"}
    assert local.ids == set(snapshot.entries) == set(independent["readable_ids"])
    rules = load_locator_rules(case.paths["locator-rules"])
    actual = []
    for ident, entry in snapshot.entries.items():
        assert entry.path == ident
        for result in resolve_text(snapshot, entry.raw.decode("utf-8"), rules):
            assert isinstance(result, Passage)
            actual.append({"id": ident, "target": result.entry_id, "first": result.first_line,
                           "last": result.last_line, "text": result.text})
    assert actual == independent["citations"]
    assert snapshot.withheld_documents == withheld
    assert not snapshot.hidden
    return files, snapshot, json.loads(files["audit-report"])


def _observe_audits(monkeypatch, audit):
    calls = {"names": [], "citations": [], "render": []}

    def audit_names(items, sources, withheld):
        result = names.audit_names(items, sources, withheld)
        calls["names"].append((items, frozenset(withheld), result))
        return result

    def audit_citations(selection, *, withheld_ids, rules_path):
        result = citations.audit_citations(selection, withheld_ids=withheld_ids, rules_path=rules_path)
        calls["citations"].append((selection.items, frozenset(withheld_ids), result))
        return result

    def render(commit, items, **kwargs):
        calls["render"].append((commit, items, kwargs))
        return exporter.render(commit, items, **kwargs)

    monkeypatch.setattr(audit, "audit_names", audit_names)
    monkeypatch.setattr(audit, "audit_citations", audit_citations)
    monkeypatch.setattr(audit, "render", render)
    return calls


def _places(findings, owner):
    return {(finding.code, finding.place) for finding in findings[owner]}


def _fault_names(case, monkeypatch, audit):
    blocked_id = "sample-secret"
    blocked_alias = "sample-review-ΐ"
    blocked_basename = "draft-secret.txt"
    mixed = quote("SAMPLE％２ＤSECRET", safe="")
    encoded_width = "sample%25EF%25BC%8Dsecret"
    rows = (
        _row(blocked_id, PRIVATE, filename=blocked_basename, cited=[blocked_alias], grade=None),
        _row("probe-text", f"See sample%2Dsecret\r\n{mixed}\r\n{encoded_width}\n"),
        _row("probe-title", "# ＤＲＡＦＴ－ＳＥＣＲＥＴ．ＴＸＴ\nInvented heading\n", form="titled"),
        _row("mentions-sample%252Dsecret", "Invented identifier\n"),
        _row("probe-alias", "Ordinary text\n", cited=["SAMPLE-REVIEW-Ϊ\u0301"]),
        _row("probe-citation", "  [SAMPLE-SECRET:1]\r\n  [draft%2Dsecret.txt:p057]\n"),
        _row("case-pair", "First collision\n", filename="first-collision.txt"),
        _row("CASE-PAIR", "Second collision\n", filename="second-collision.txt"),
        _row("quiet-control", "Literal A+B and malformed sample%GGsecret.\n"),
    )
    expected = _inventory(["quiet-control"])
    case.seed(*rows, inventory=expected)
    calls = _observe_audits(monkeypatch, audit)
    places = {
        "probe-text": {"text line 1", "text line 2", "text line 3"},
        "probe-title": {"text line 1"}, "mentions-sample%252Dsecret": {"id", "alias 1"},
        "probe-alias": {"alias 1"}, "probe-citation": {"text line 1", "text line 2"},
    }
    return expected, calls, places, rows


def _fault_originals(case, monkeypatch, audit):
    name = "invented-raw-source.pdf"
    original = _sha(b"independent invented original")
    part = "sample-first-part.txt"
    case.seed(
        _fenced(TARGET, "Safe fictional text\n", original=original, name=name, filename=part),
        _row("probe-title", f"# {name} {original}\nPlain text\n", form="titled"),
        _row("probe-basename", f"[{part}:1]\n"),
        _row("probe-metadata", f"SHA-256: {original}\n"),
        inventory=_inventory([TARGET]),
    )
    return _observe_audits(monkeypatch, audit), name, original, part


def _fault_padding(case, monkeypatch, audit):
    marker_text = "Page 57\r\nFirst page\r\nPage 58\nSecond page\n"
    note_text = "  [sample-target:p057]\r\n  [sample-target:p57]\n"
    hidden_text = "  [sample-hidden:p057]\r\n  [sample-hidden:p57]\n"
    passage = {"id": CITING, "target": TARGET, "first": 1, "last": 2,
               "text": "Page 57\r\nFirst page"}
    inventory = _inventory([TARGET, CITING], passage, passage)
    case.seed(_row(TARGET, marker_text), _row(CITING, note_text),
              _row("sample-hidden", marker_text, grade="sensitive"),
              _row("sample-hidden-citer", hidden_text), inventory=inventory)
    return _observe_audits(monkeypatch, audit), inventory


def _seed_pair(case):
    expected = _inventory([TARGET, CITING, REMOVED], CITATION, CITATION)
    case.seed(_row(TARGET, TARGET_TEXT), _row(CITING, CITING_TEXT),
              _row(REMOVED, f"{PRIVATE}\n", cited=[REMOVED, "invented-retired-alias"]),
              inventory=expected)
    return expected


def _only_remaining(case):
    expected = _inventory([TARGET, CITING], CITATION, CITATION)
    case.paths["inventory"].write_bytes(expected)
    return expected


@pytest.mark.parametrize("fault", ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11"])
def test_command_audit_faults(fault, tmp_path, monkeypatch, capsys):
    """HE7-1, including complete reader-visible effects for each seeded fault."""
    import cognia.application.hermes_link_command as command
    import cognia.application.hermes_link_audit as audit

    case = _Case(tmp_path, monkeypatch, command)
    clean = _inventory([TARGET])
    if fault == "01":
        checks = {"GRADE_MISSING": {"grade": None}, "GRADE_UNKNOWN": {"grade": "invented-grade"},
                  "GRADE_UNCONFIRMED": {"confirmed": False}, "GRADE_INELIGIBLE": {"grade": "sensitive"}}
        blocked = [_row(f"sample-blocked-{index}", PRIVATE, **fields)
                   for index, fields in enumerate(checks.values())]
        case.seed(_row(TARGET, TARGET_TEXT), *blocked, inventory=clean)
        _expect(case, capsys, 0, "OK")
        files, _, report = _published(case, clean, withheld=4)
        assert report["withheld_counts"] == dict.fromkeys(checks, 1)
        assert all(row["id"].encode() not in b"".join(files.values()) for row, _ in blocked)
        assert PRIVATE.encode() not in b"".join(files.values())
    elif fault == "02":
        case.seed(_row(TARGET, TARGET_TEXT), _row("sample-target-companion", PRIVATE, grade=None),
                  inventory=clean)
        _expect(case, capsys, 0, "OK")
        files, snapshot, report = _published(case, clean, withheld=1)
        assert report["withheld_counts"] == {"GRADE_MISSING": 1}
        assert snapshot.entries[TARGET].raw == TARGET_TEXT.encode()
        assert b"sample-target-companion" not in b"".join(files.values())
    elif fault == "03":
        case.seed(_row(TARGET, TARGET_TEXT), _row("sample-changed", "Former text\n"), inventory=clean)
        (case.source / "sample-changed.txt").write_bytes(PRIVATE.encode())
        _expect(case, capsys, 0, "OK")
        files, _, report = _published(case, clean, withheld=1)
        assert report["withheld_counts"] == {"PART_CHANGED": 1}
        assert PRIVATE.encode() not in b"".join(files.values())
    elif fault == "04":
        expected, calls, places, rows = _fault_names(case, monkeypatch, audit)
        _expect(case, capsys, 0, "OK")
        files, _, report = _published(case, expected, withheld=8)
        findings = calls["names"][0][2]
        for owner, original_positions in places.items():
            assert {place for code, place in _places(findings, owner) if code == "WITHHELD_NAME"} == original_positions
        assert ("LABEL_INVALID", "id") in _places(findings, "mentions-sample%252Dsecret")
        for owner in ("case-pair", "CASE-PAIR"):
            assert ("LABEL_COLLISION", "id") in _places(findings, owner)
        assert report["withheld_counts"]["WITHHELD_NAME"] == len(places)
        public = b"".join(files.values())
        for row, _ in rows[:-1]:
            for label in (row["id"], *row["cited"], row["parts"][0]["key"].split("/")[-1]):
                assert label.encode() not in public
    elif fault == "05":
        calls, name, original, part = _fault_originals(case, monkeypatch, audit)
        _expect(case, capsys, 0, "OK")
        files, _, report = _published(case, clean, withheld=3)
        assert report["withheld_counts"] == {"ORIGINAL_LITERAL": 1, "unmatched_name": 1, "FORBIDDEN_LINE": 1}
        assert ("ORIGINAL_LITERAL", "text line 1") in _places(calls["names"][0][2], "probe-title")
        assert ("unmatched_name", 1) in _places(calls["citations"][0][2].findings, "probe-basename")
        assert all(value.encode() not in b"".join(files.values()) for value in (name, original, part))
    elif fault == "06":
        calls, expected = _fault_padding(case, monkeypatch, audit)
        _expect(case, capsys, 0, "OK")
        _, _, report = _published(case, expected, withheld=2)
        first_citations = calls["citations"][0][2]
        assert _places(first_citations.findings, "sample-hidden-citer") == {("withheld", 1), ("withheld", 2)}
        assert {code for code, _ in _places(first_citations.notes, "sample-hidden-citer")} == {"equivalent_spelling"}
        assert report["withheld_counts"]["withheld"] == 1
        (note,) = report["notes"]
        assert note.keys() == {"id", "code", "place"}
        assert (note["id"], note["code"]) == (CITING, "equivalent_spelling")
        assert note["place"] in (1, 2)
    elif fault == "07":
        case.seed(_row(TARGET, TARGET_TEXT), inventory=clean)
        (case.source / "invented-unlisted.txt").write_bytes(PRIVATE.encode())
        _refuse(case, capsys, "OPEN_FINDING")
    elif fault == "08":
        case.seed(_row(TARGET, TARGET_TEXT), inventory=clean, source_name="invented-other-source")
        _expect(case, capsys, 0, "OK")
        evidence = case.controls / "evidence.json"
        canonical = (case.public / "audit-report").read_bytes()
        evidence.write_bytes(json.dumps(json.loads(canonical), indent=4).encode())
        assert evidence.read_bytes() != canonical
        second = _Case(tmp_path / "second", monkeypatch, command)
        second.seed(_row(TARGET, TARGET_TEXT), inventory=clean)
        assert second.paths["source-list"].read_bytes() == case.paths["source-list"].read_bytes()
        _refuse(second, capsys, "REPORT_BINDING_MISMATCH", extra=("--evidence", str(evidence)))
        second.pin(second.paths["source-list"].read_bytes(), "invented-other-source")
        _expect(second, capsys, 0, "OK", number=2, extra=("--evidence", str(evidence)))
        files, _, _ = _published(second, clean, number=2)
        assert files["audit-report"] == canonical
    elif fault == "09":
        _exercise_rollback(case, capsys)
    elif fault == "10":
        _seed_pair(case)
        initial = case.state()
        case.paths["store"].unlink()
        _refuse(case, capsys, "DECISION_UNREADABLE")
        case.restore(initial)
        policy = case.policy()
        case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
        expected = _only_remaining(case)
        removed, = (item for item in policy.selection.items if item.id == REMOVED)
        injected = []

        def inject_into_clean_candidates(items, rejected):
            assert not rejected
            injected.append(tuple(item.id for item in items))
            return (*items, removed)

        def unexpected(*args, **kwargs):
            pytest.fail("A refused candidate reached render, write or installation")

        with monkeypatch.context() as fault_injection:
            fault_injection.setattr(audit, "_remove_rejected", inject_into_clean_candidates, raising=False)
            fault_injection.setattr(audit, "render", unexpected)
            fault_injection.setattr(command, "write", unexpected)
            fault_injection.setattr(command._Publication, "install", unexpected)
            _refuse(case, capsys, "CANDIDATE_REFUSED")
        assert injected == [(TARGET, CITING)]
        _expect(case, capsys, 0, "OK", number=2)
        _, _, report = _published(case, expected, number=2, revision=1, withheld=1)
        assert report["withheld_counts"] == {"POLICY_WITHDRAWN": 1}
    else:
        expected = _seed_pair(case)
        calls = _observe_audits(monkeypatch, audit)
        case.store.set_decision(case.policy(), TARGET, grade="general")
        _expect(case, capsys, 0, "OK", number=12)
        files, snapshot, report = _published(case, expected, number=12, revision=1)
        assert report["rounds"] == 1 and not report["withheld_counts"]
        assert report["binding"] == {
            "source": SOURCE, "commit": COMMIT, "snapshot_sha256": _sha(files["export.jsonl"]),
            "allowlist_sha256": _sha(files["allowlist.json"]),
            "input_sha256": {role.replace("-", "_"): _sha(case.paths[role].read_bytes())
                             for role in ("source-list", "forms", "grade-rules", "locator-rules")},
        }
        assert len(calls["names"]) == len(calls["citations"]) == len(calls["render"]) == 1
        assert calls["names"][0][0] is calls["citations"][0][0] is calls["render"][0][1]
        assert tuple(snapshot.entries) == (TARGET, CITING, REMOVED)
        assert snapshot.entries[CITING].raw == CITING_TEXT.encode()
        assert snapshot.entries[TARGET].raw == TARGET_TEXT.encode()
        _check_handoff_staged_bytes(tmp_path, files, case.store.evaluate(case.policy()))


def _check_handoff_staged_bytes(root, files, decision):
    import cognia.application.hermes_link_report as report

    folder = root / "changed-stage"
    folder.mkdir()
    for name in DIGEST_FILES.values():
        variant = b" " + files[name] if name == "export.jsonl" else files[name] + b"\n"
        (folder / name).write_bytes(variant)
    report.write_handoff(folder, commit=COMMIT, decision=decision)
    changed = _handoff(_folder(folder), number=decision.export_number, revision=decision.policy_revision)
    stale = json.loads(files["handoff.json"])
    assert all(changed[key] != stale[key] for key in DIGEST_FILES)


@pytest.mark.parametrize("disagreement", (
    "wrong-ids", "wrong-target", "wrong-range", "wrong-text", "wrong-container", "wrong-id-type",
    "wrong-line-type", "extra-top", "extra-citation", "duplicate-top", "duplicate-citation",
    "missing-occurrence", "alias-only", "literal-published-id",
))
def test_command_compares_handmade_inventory(disagreement, tmp_path, monkeypatch, capsys):
    """HE7-1 compares original reader passages and rejects an open or unequal schema."""
    import cognia.application.hermes_link_command as command
    import cognia.application.hermes_link_audit as audit

    case = _Case(tmp_path, monkeypatch, command)
    reference = dict(CITATION)
    ids = [TARGET, CITING]
    data = {"readable_ids": ids, "citations": [reference, dict(CITATION)]}
    target = _row(TARGET, TARGET_TEXT, cited=[TARGET, "sample-alias"])
    cited_text = CITING_TEXT
    if disagreement == "wrong-ids":
        ids[0] = "sample-other"
    elif disagreement == "wrong-target":
        reference["target"] = CITING
    elif disagreement == "wrong-range":
        reference["last"] = 2
    elif disagreement == "wrong-text":
        reference["text"] = reference["text"].replace("\r\n", "\n")
    elif disagreement == "wrong-container":
        data["citations"] = {"first": reference}
    elif disagreement == "wrong-id-type":
        reference["id"] = [CITING]
    elif disagreement == "wrong-line-type":
        reference["first"] = True
    elif disagreement == "extra-top":
        data["comment"] = PRIVATE
    elif disagreement == "extra-citation":
        reference["comment"] = PRIVATE
    elif disagreement == "missing-occurrence":
        data["citations"] = [reference]
    elif disagreement == "alias-only":
        cited_text = CITING_TEXT.replace(TARGET, "sample-alias")
    raw = _json(data)
    if disagreement == "duplicate-top":
        raw = raw.replace(b'{"readable_ids":', b'{"readable_ids": ["invented-private-payload"], "readable_ids":', 1)
    elif disagreement == "duplicate-citation":
        raw = raw.replace(b'{"id":', b'{"id": "invented-private-payload", "id":', 1)
    case.seed(target, _row(CITING, cited_text), inventory=raw)
    calls = _observe_audits(monkeypatch, audit)

    if disagreement == "literal-published-id":
        _expect(case, capsys, 0, "OK")
        _, snapshot, _ = _published(case, raw)
        assert snapshot.entries[CITING].raw == CITING_TEXT.encode()
    else:
        _refuse(case, capsys, "INVENTORY_COMPARISON_MISMATCH")
    assert not calls["citations"][-1][2].findings
    assert tuple(item.id for item in calls["render"][-1][1]) == (TARGET, CITING)


def _move_counters(state, number):
    return tuple(_json({**json.loads(data), "export_number": number}) for data in state)


def _retired(case):
    folders = [path.parent for path in case.publication_root.rglob("handoff.json")
               if path.parent != case.public]
    assert len(folders) == 1
    return _folder(folders[0])


def _exercise_rollback(case, capsys):
    first = _seed_pair(case)
    policy = case.policy()
    _expect(case, capsys, 0, "OK", number=3)
    old_bytes, _, _ = _published(case, first, number=3)
    old_state = case.state()
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    current = case.state()
    newer_inventory = _only_remaining(case)

    case.restore((old_state[0], current[1]))
    _refuse(case, capsys, "DECISION_MISMATCH", number=4)
    case.restore(current)
    _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=3)
    assert not case.public.exists() and _retired(case) == old_bytes
    _expect(case, capsys, 0, "OK", number=4)
    files, _, report = _published(case, newer_inventory, number=4, revision=1, withheld=1)
    assert report["withheld_counts"] == {"POLICY_WITHDRAWN": 1}
    assert all(value.encode() not in b"".join(files.values())
               for value in (REMOVED, "invented-retired-alias", PRIVATE))
    assert _retired(case) == old_bytes
    assert _handoff(_retired(case), number=3, revision=0) == json.loads(old_bytes["handoff.json"])

    current = case.state()
    for state, coordinates in ((_move_counters(current, 3), (3, 1)),
                               (_move_counters(old_state, 4), (4, 0))):
        case.restore(state)
        observed = case.store.evaluate(policy)
        assert (observed.export_number, observed.policy_revision) == coordinates
        _refuse(case, capsys, "DECISION_ROLLBACK", number=5)
        assert case.state() == state
    case.restore(current)


@pytest.mark.parametrize("number", [3, 4])
def test_command_refuses_number_at_or_below_published_even_with_restored_store(
    number, tmp_path, monkeypatch, capsys,
):
    """HE7-2 (W1) checks the independently published number before HE3 reservation."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    old = case.state()
    _expect(case, capsys, 0, "OK", number=4)
    case.restore(old)
    _refuse(case, capsys, "EXPORT_NUMBER_NOT_INCREASING", number=number)
    assert case.state() == old


@pytest.mark.parametrize("history_fault", ["edited", "reordered", "shortened"])
def test_command_rejects_restored_or_edited_decisions(history_fault, tmp_path, monkeypatch, capsys):
    """HE7-2 preserves HE3 history validation and withdrawals when rows disappear."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _exercise_rollback(case, capsys)
    policy = case.policy()
    before_same_grade = case.state()
    case.store.set_decision(policy, TARGET, grade="general")
    recorded = case.state()
    assert json.loads(recorded[0])["policy_revision"] == json.loads(before_same_grade[0])["policy_revision"] + 1
    case.store.set_decision(policy, TARGET, grade="general")
    assert case.state() == recorded

    record = json.loads(recorded[0])
    history = record["history"]
    assert len(history) == 3
    if history_fault == "edited":
        history[1]["decision"]["withdrawn"] = PRIVATE
        code = "DECISION_INVALID"
    elif history_fault == "reordered":
        history[1], history[2] = history[2], history[1]
        code = "DECISION_MISMATCH"
    else:
        history.pop()
        code = "DECISION_INVALID"
    case.restore((_json(record), recorded[1]))
    _refuse(case, capsys, code, number=5)

    case.restore(recorded)
    retained_marker = json.loads(recorded[1])
    case.paths["marker"].unlink()
    case.store.confirm_restore(policy, export_number=4, policy_revision=2,
                               history_digest=retained_marker["history_digest"])
    (case.source / f"{REMOVED}.txt").unlink()
    remaining = _inventory([TARGET, CITING], CITATION, CITATION)
    case.seed(_row(TARGET, TARGET_TEXT), _row(CITING, CITING_TEXT), inventory=remaining)
    assert REMOVED in case.store.evaluate(case.policy()).withdrawn_ids
    _expect(case, capsys, 0, "OK", number=5)
    _, _, report = _published(case, remaining, number=5, revision=2)
    assert not report["withheld_counts"]


def _withdrawal_message(output):
    message = output.casefold()
    assert "session" in message and "restart" in message
    assert "closed" in message and ("observ" in message or "saw" in message)
    assert "recall" in message and ("delivered" in message or "already" in message)


def test_command_retires_publication_before_withdrawal_build(tmp_path, monkeypatch, capsys):
    """HE7-3 (W2, W3) leaves the public name absent when a withdrawal build fails."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    initial = _seed_pair(case)
    policy = case.policy()
    case.store.set_decision(policy, TARGET, grade="general")
    _expect(case, capsys, 0, "OK", number=3)
    prior, _, _ = _published(case, initial, number=3, revision=1)
    prior_state = case.state()
    _only_remaining(case)
    calls = []

    def fail_write(*args, **kwargs):
        assert not case.public.exists()
        assert _retired(case) == prior
        calls.append("write")
        error = OSError(f"{case.root}: {PRIVATE}")
        error.add_note(PRIVATE)
        raise error

    with monkeypatch.context() as failure:
        failure.setattr(command, "write", fail_write)
        with _observe_files(failure, case, source_guard=lambda: not case.public.exists()) as access:
            output = _expect(case, capsys, 1, "EXPORT_IO_REFUSED", number=4, extra=("--withdraw", REMOVED))
    assert access.source_reads and calls == ["write"]
    assert not case.public.exists()
    _withdrawal_message(output)
    _handoff(_retired(case), number=3, revision=1)
    current = case.state()
    assert json.loads(current[0])["export_number"] == 4
    _refuse(case, capsys, "EXPORT_NUMBER_NOT_INCREASING", number=4)

    case.restore(_move_counters(current, 2))
    _refuse(case, capsys, "DECISION_ROLLBACK", number=5)
    earlier = json.loads(prior_state[0])
    earlier["history"] = []
    earlier["policy_revision"] = 0
    marker = {"marker_version": "hw-1", "export_number": 3, "policy_revision": 0}
    case.restore((_json(earlier), _json(marker)))
    _refuse(case, capsys, "DECISION_ROLLBACK", number=5)
    case.restore(prior_state)
    case.paths["inventory"].write_bytes(initial)
    _refuse(case, capsys, "DECISION_ROLLBACK", number=5)
    assert not case.public.exists()
    assert _retired(case) == prior
    case.restore(current)


@pytest.mark.parametrize("source_failure", ["companion", "read"])
def test_command_retires_recorded_withdrawal_before_source_discovery(source_failure, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    first = _seed_pair(case)
    _expect(case, capsys, 0, "OK", number=9)
    old, _, _ = _published(case, first, number=9)
    prior_state = case.state()
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    _only_remaining(case)
    audit_tree = command._check_source_tree
    discovered = []

    def observe_discovery(*args):
        assert not case.public.exists()
        discovered.append(True)
        return audit_tree(*args)

    def fail_read(*args):
        assert not case.public.exists()
        raise OSError

    monkeypatch.setattr(command, "_check_source_tree", observe_discovery)
    if source_failure == "companion":
        (case.source / "invented-unlisted.txt").write_text(PRIVATE, encoding="utf-8")
    else:
        monkeypatch.setattr(command, "_read_part", fail_read)
    code = "OPEN_FINDING" if source_failure == "companion" else "EXPORT_IO_REFUSED"
    output = _expect(case, capsys, 1, code, number=10)
    assert not case.public.exists()
    assert discovered == [True]
    _withdrawal_message(output)
    assert _retired(case) == old

    case.restore(prior_state)
    case.paths["inventory"].write_bytes(first)
    _refuse(case, capsys, "DECISION_ROLLBACK", number=11)
    assert discovered == [True] and _retired(case) == old


def test_command_refused_retirement_does_not_commit_withdrawal(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    first = _seed_pair(case)
    _expect(case, capsys, 0, "OK", number=9)
    old, _, _ = _published(case, first, number=9)
    prior_state = case.state()
    expected = _only_remaining(case)
    rename = Path.rename

    def deny_retirement(path, target):
        if path == case.public:
            raise PermissionError
        return rename(path, target)

    with monkeypatch.context() as failure:
        failure.setattr(Path, "rename", deny_retirement)
        with _observe_files(failure, case) as access:
            _expect(case, capsys, 1, "EXPORT_IO_REFUSED", number=10, extra=("--withdraw", REMOVED))
        assert not access.discovery and not access.source_reads
    assert case.state() == prior_state
    assert _folder(case.public) == old

    with _observe_files(monkeypatch, case, source_guard=lambda: not case.public.exists()) as access:
        _expect(case, capsys, 0, "OK", number=10, extra=("--withdraw", REMOVED))
    assert access.discovery and access.source_reads
    _published(case, expected, number=10, revision=1, withheld=1)
    assert _retired(case) == old


@pytest.mark.parametrize("stale", ["published", "reserved"])
def test_command_retires_recorded_withdrawal_even_when_export_number_is_stale(
    stale, tmp_path, monkeypatch, capsys,
):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    first = _seed_pair(case)
    _expect(case, capsys, 0, "OK", number=9)
    old, _, _ = _published(case, first, number=9)
    stale_number = 9
    if stale == "reserved":
        case.paths["inventory"].write_bytes(_inventory([]))
        _refuse(case, capsys, "INVENTORY_COMPARISON_MISMATCH", number=10)
        stale_number = 10
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    expected = _only_remaining(case)
    recorded = case.state()

    with _observe_files(monkeypatch, case) as access:
        output = _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=stale_number)
    assert not case.public.exists() and _retired(case) == old
    assert not access.discovery and not access.source_reads
    assert case.state() == recorded
    _withdrawal_message(output)
    _refuse(case, capsys, "EXPORT_NUMBER_NOT_INCREASING", number=stale_number)
    _expect(case, capsys, 0, "OK", number=stale_number + 1)
    _published(case, expected, number=stale_number + 1, revision=1, withheld=1)
    assert _retired(case) == old


@pytest.mark.parametrize("blocked", ["marker", "store", "seal", "cleanup"])
def test_command_retries_withdrawal_when_commit_or_seal_fails(blocked, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    first = _seed_pair(case)
    _expect(case, capsys, 0, "OK", number=9)
    old, _, _ = _published(case, first, number=9)
    prior = case.state()
    expected = _only_remaining(case)
    archive = case.public.with_name(f".hermes-retired-{case.public.name}")
    replace_file, mkdir, rename = os.replace, Path.mkdir, Path.rename

    def deny_decision_write(source, destination, *args, **kwargs):
        if blocked in {"marker", "store"} and Path(destination) == case.paths[blocked]:
            assert not case.public.exists()
            raise PermissionError
        return replace_file(source, destination, *args, **kwargs)

    def deny_seal(path, *args, **kwargs):
        if blocked == "seal" and path == archive / "withdrawal-9-1":
            assert not case.public.exists()
            raise PermissionError
        return mkdir(path, *args, **kwargs)

    def deny_cleanup(path, target):
        if blocked == "cleanup" and path == archive / "pending":
            assert not case.public.exists()
            raise PermissionError
        return rename(path, target)

    extra = ("--withdraw", REMOVED)
    with monkeypatch.context() as failure:
        failure.setattr(os, "replace", deny_decision_write)
        failure.setattr(Path, "mkdir", deny_seal)
        failure.setattr(Path, "rename", deny_cleanup)
        with _observe_files(failure, case) as access:
            code = "DECISION_UNWRITABLE" if blocked in {"marker", "store"} else "EXPORT_IO_REFUSED"
            output = _expect(case, capsys, 1, code, number=10, extra=extra)
    assert not access.discovery and not access.source_reads
    assert not case.public.exists() and _retired(case) == old
    _withdrawal_message(output)
    interrupted = case.state()
    assert (interrupted[0] == prior[0]) == (blocked in {"marker", "store"})
    assert (interrupted[1] == prior[1]) == (blocked == "marker")
    assert (archive / "withdrawal-9-1").exists() == (blocked == "cleanup")

    if blocked == "seal":
        _refuse(case, capsys, "WITHDRAWAL_PENDING", number=10, extra=("--withdraw", TARGET))
        assert case.state() == interrupted
        case.restore(_move_counters(prior, 8))
        _refuse(case, capsys, "DECISION_ROLLBACK", number=10, extra=extra)
        case.restore(interrupted)

    with _observe_files(monkeypatch, case, source_guard=lambda: not case.public.exists()) as access:
        _expect(case, capsys, 0, "OK", number=10, extra=extra)
    assert access.discovery and access.source_reads
    _published(case, expected, number=10, revision=1, withheld=1)
    assert not (archive / "pending").exists()
    assert _retired(case) == old
    case.restore(prior)
    _refuse(case, capsys, "DECISION_ROLLBACK", number=11)


def test_command_retries_withdrawal_when_first_checkpoint_cannot_be_installed(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    prior = case.state()
    expected = _only_remaining(case)
    archive = case.public.with_name(f".hermes-retired-{case.public.name}")
    mkdir, rename = Path.mkdir, Path.rename
    attempts = []

    def deny_legacy_checkpoint(path, *args, **kwargs):
        if path == archive / "withdrawal-0-1":
            attempts.append(path)
            raise PermissionError
        return mkdir(path, *args, **kwargs)

    def deny_first_checkpoint(path, target):
        if target == archive:
            attempts.append(target)
            raise PermissionError
        return rename(path, target)

    extra = ("--withdraw", REMOVED)
    with monkeypatch.context() as failure:
        failure.setattr(Path, "mkdir", deny_legacy_checkpoint)
        failure.setattr(Path, "rename", deny_first_checkpoint)
        with _observe_files(failure, case) as access:
            _refuse(case, capsys, "EXPORT_IO_REFUSED", extra=extra)
    assert len(attempts) == 1
    assert not access.discovery and not access.source_reads
    assert case.state() == prior
    _expect(case, capsys, 0, "OK", extra=extra)
    _published(case, expected, revision=1, withheld=1)


def test_command_withdrawal_replaces_with_complete_folder(tmp_path, monkeypatch, capsys):
    """HE7-3 (W2, W3) installs B as a whole and keeps the retired A bytes."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    first = _seed_pair(case)
    _expect(case, capsys, 0, "OK", number=9)
    old, _, _ = _published(case, first, number=9)
    unrelated = case.publication_root / "unrelated"
    unrelated.mkdir()
    (unrelated / "keep").write_bytes(b"Keep this invented file")
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    expected = _only_remaining(case)
    installs = []

    def observe_rename(move):
        def observed(source, destination, *args, **kwargs):
            if Path(destination) == case.public:
                assert not case.public.exists()
                staged = _folder(Path(source))
                assert set(staged) == FILES
                _handoff(staged, number=10, revision=1)
                installs.append(staged)
            return move(source, destination, *args, **kwargs)
        return observed

    monkeypatch.setattr(os, "rename", observe_rename(os.rename))
    monkeypatch.setattr(os, "replace", observe_rename(os.replace))
    output = _expect(case, capsys, 0, "OK", number=10, extra=("--withdraw", REMOVED))
    final, _, _ = _published(case, expected, number=10, revision=1, withheld=1)
    assert installs == [final]
    assert _retired(case) == old
    assert _folder(unrelated) == {"keep": b"Keep this invented file"}
    _withdrawal_message(output)


class _Access:
    def __init__(self):
        self.source_reads = []
        self.control_reads = []
        self.discovery = []
        self.events = []


@contextmanager
def _observe_files(monkeypatch, case, *, source_guard=lambda: True):
    access = _Access()

    def probe_path(file, dir_fd=None):
        if not isinstance(file, (str, bytes, os.PathLike)):
            return None
        path = Path(os.fsdecode(file))
        if dir_fd is not None and not path.is_absolute():
            return case.source / path
        return path.absolute()

    def record_read(file, dir_fd=None):
        path = probe_path(file, dir_fd)
        if path is None or not path.is_relative_to(case.root):
            return
        if path.is_relative_to(case.source):
            assert source_guard(), "Opened a source part before retiring the serving name"
            access.source_reads.append(path)
        else:
            access.control_reads.append(path)
        access.events.append(("read", path))

    def file_open(open_file):
        def observed(file, mode="r", *args, **kwargs):
            if "r" in mode or "+" in mode:
                record_read(file)
            return open_file(file, mode, *args, **kwargs)
        return observed

    os_open = os.open

    def fd_open(path, flags, *args, **kwargs):
        dir_fd = kwargs.get("dir_fd")
        non_read = os.O_WRONLY | getattr(os, "O_DIRECTORY", 0)
        if not flags & non_read and probe_path(path, dir_fd) != case.source:
            record_read(path, dir_fd)
        return os_open(path, flags, *args, **kwargs)

    def discovery(walk):
        def observed(path=".", *args, **kwargs):
            probed = probe_path(path)
            if probed is not None and (probed == case.checkout or probed.is_relative_to(case.source)):
                access.discovery.append(probed)
                access.events.append(("discover", probed))
            return walk(path, *args, **kwargs)
        return observed

    with monkeypatch.context() as spy:
        spy.setattr(builtins, "open", file_open(builtins.open))
        spy.setattr(io, "open", file_open(io.open))
        spy.setattr(os, "open", fd_open)
        spy.setattr(os, "scandir", discovery(os.scandir))
        spy.setattr(os, "listdir", discovery(os.listdir))
        yield access


@pytest.mark.parametrize("selected", [True, False])
def test_command_unlisted_companion_stays_open(selected, tmp_path, monkeypatch, capsys):
    """HE7-4 (B1) treats unlisted physical companions as open findings without opening them."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    rows = (_row(TARGET, TARGET_TEXT),) if selected else ()
    case.seed(*rows, inventory=_inventory([TARGET] if selected else []))
    companion = case.source / "invented-unlisted-companion.txt"
    companion.write_bytes(PRIVATE.encode())
    with _observe_files(monkeypatch, case) as access:
        output = _refuse(case, capsys, "OPEN_FINDING")
    assert access.discovery
    assert companion not in access.source_reads
    assert companion.name not in output


@pytest.mark.skipif(os.name != "nt", reason="Windows Path equality folds case")
def test_command_case_distinct_unlisted_companion_stays_open(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    case.seed(_row(TARGET, TARGET_TEXT, filename="note.txt"), inventory=_inventory([TARGET]))
    companion = case.source / "NOTE.txt"
    try:
        with companion.open("xb") as stream:
            stream.write(PRIVATE.encode())
    except FileExistsError:
        # Model case-sensitive enumeration on hosts that cannot create that directory type.
        other = case.controls / "distinct.txt"
        other.write_bytes(PRIVATE.encode())
        entry = SimpleNamespace(path=str(companion), stat=lambda **kwargs: other.stat())
        scandir = os.scandir
        lstat = Path.lstat

        @contextmanager
        def distinguish_names(path):
            with scandir(path) as entries:
                yield [*entries, entry] if Path(path) == case.source else entries

        def distinguish_stat(path):
            return lstat(other) if str(path) == str(companion) else lstat(path)

        monkeypatch.setattr(os, "scandir", distinguish_names)
        monkeypatch.setattr(Path, "lstat", distinguish_stat)

    with _observe_files(monkeypatch, case) as access:
        _refuse(case, capsys, "OPEN_FINDING")
    assert access.discovery and not access.source_reads


@pytest.mark.parametrize("scenario", [
    "unpinned", "one-byte-pin-mismatch", "missing", "invalid-pinned", "listed-redirect",
    "changed-part", "pinned-clean", "source-list", "forms", "grade-rules", "locator-rules", "store",
    "marker", "inventory", "approval", "evidence", "aliased-control",
])
def test_command_unpinned_source_list_opens_no_source_files(scenario, tmp_path, monkeypatch, capsys):
    """HE7-5 keeps source discovery and every actual part read behind the exact list pin."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    good = _inventory([TARGET])
    case.seed(_row(TARGET, TARGET_TEXT), inventory=good)
    listed = case.source / f"{TARGET}.txt"
    source_list = case.paths["source-list"]
    overrides = {}
    extra = ()
    code = "PATH_REFUSED"
    path_refusal = False
    if scenario == "unpinned":
        assert json.loads(source_list.read_bytes())["synthetic"] is True
        case.pins.clear()
        code = "SOURCE_LIST_UNPINNED"
    elif scenario == "one-byte-pin-mismatch":
        original = source_list.read_bytes()
        source_list.write_bytes(original[:-1] + b" ")
        assert source_list.read_bytes() != original and json.loads(original) == json.loads(source_list.read_bytes())
        code = "SOURCE_LIST_UNPINNED"
    elif scenario == "missing":
        source_list.unlink()
        code = "SOURCE_LIST_UNREADABLE"
    elif scenario == "invalid-pinned":
        case.pin(b'{"synthetic": true,')
        code = "INVENTORY_INVALID"
    elif scenario == "listed-redirect":
        outside = case.root / "invented-outside.txt"
        outside.write_bytes(listed.read_bytes())
        listed.unlink()
        os.link(outside, listed)
    elif scenario == "changed-part":
        listed.write_bytes(PRIVATE.encode())
        good = _inventory([])
        case.paths["inventory"].write_bytes(good)
    elif scenario in ("approval", "evidence"):
        extra = (f"--{scenario}", str(listed))
        path_refusal = True
    elif scenario == "aliased-control":
        alias = case.controls / "invented-aliased-rules.json"
        os.link(listed, alias)
        overrides["forms"] = alias
        path_refusal = True
    elif scenario != "pinned-clean":
        overrides[scenario] = listed
        path_refusal = True

    success = scenario in ("changed-part", "pinned-clean")
    with _observe_files(monkeypatch, case) as access:
        if success:
            _expect(case, capsys, 0, "OK")
        else:
            _refuse(case, capsys, code, extra=extra, **overrides)

    if success:
        assert access.discovery and access.source_reads == [listed]
        assert access.control_reads.count(source_list) == 1
        source_list_read = access.events.index(("read", source_list))
        assert source_list_read < access.events.index(("discover", access.discovery[0]))
        assert source_list_read < access.events.index(("read", listed))
        changed = scenario == "changed-part"
        files, _, report = _published(case, good, withheld=int(changed))
        assert report["withheld_counts"] == ({"PART_CHANGED": 1} if changed else {})
        assert PRIVATE.encode() not in b"".join(files.values())
    else:
        assert not access.source_reads
        if scenario != "listed-redirect":
            assert not access.discovery
        if path_refusal:
            assert not access.control_reads
        if scenario == "listed-redirect":
            assert outside not in access.control_reads


@pytest.mark.parametrize("layout, head, code", [
    ("detached", COMMIT, "OK"), ("loose", COMMIT, "OK"), ("packed", COMMIT, "OK"),
    ("detached", COMMIT[:12], "SOURCE_COMMIT_MISMATCH"),
    ("detached", "b" * 40, "SOURCE_COMMIT_MISMATCH"),
    ("detached", None, "CHECKOUT_UNREADABLE"),
])
def test_command_checks_full_checkout_head_without_shell(layout, head, code, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command, fake_head=False)
    expected = _inventory([TARGET])
    case.seed(_row(TARGET, TARGET_TEXT), inventory=expected)
    dot_git = case.checkout / ".git"
    if head is not None:
        (dot_git / "HEAD").write_bytes(f"{head if layout == 'detached' else 'ref: refs/heads/topic/main'}\n".encode())
    if layout == "loose":
        branch = dot_git / "refs" / "heads" / "topic" / "main"
        branch.parent.mkdir(parents=True)
        branch.write_bytes(f"{head}\n".encode())
        (dot_git / "packed-refs").write_bytes(f"{'b' * 40} refs/heads/topic/main\n".encode())
    elif layout == "packed":
        (dot_git / "packed-refs").write_bytes(
            f"# pack-refs with: peeled fully-peeled sorted\n{'b' * 40} refs/heads/topic/other\n"
            f"{head} refs/heads/topic/main\n".encode()
        )

    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with _observe_files(monkeypatch, case) as access:
        if code == "OK":
            _expect(case, capsys, 0, "OK")
        else:
            _refuse(case, capsys, code)
    assert not calls
    if code == "OK":
        _published(case, expected)
    else:
        assert not access.source_reads and not access.discovery


@pytest.mark.parametrize("metadata", [
    "gitdir", "external", "commondir", "linked", "cross-worktree", "symbolic-chain", "traversal",
])
def test_command_rejects_git_metadata_redirects_before_git_launch(metadata, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command, fake_head=False)
    expected = _inventory([TARGET])
    case.seed(_row(TARGET, TARGET_TEXT), inventory=expected)
    dot_git = case.checkout / ".git"
    if metadata in {"gitdir", "external", "linked"}:
        dot_git.rmdir()
        common = case.root / "main" / ".git"
        git_dir = {
            "gitdir": case.source / "metadata",
            "external": case.root / "outside" / "metadata",
            "linked": common / "worktrees" / "linked",
        }[metadata]
        git_dir.mkdir(parents=True)
        dot_git.write_bytes(f"gitdir: {git_dir.as_posix()}\n".encode())
        (git_dir / "config").write_bytes(b"[core]\n bare = false\n")
        if metadata == "linked":
            (git_dir / "commondir").write_bytes(b"../..\n")
    elif metadata == "commondir":
        (dot_git / "commondir").write_bytes(f"{case.source.as_posix()}\n".encode())
    else:
        ref = {
            "cross-worktree": "worktrees/other/HEAD",
            "symbolic-chain": "refs/heads/main",
            "traversal": "refs/heads/../../../notes/sample-target.txt",
        }[metadata]
        (dot_git / "HEAD").write_bytes(f"ref: {ref}\n".encode())
        if metadata == "symbolic-chain":
            branch = dot_git / "refs" / "heads" / "main"
            branch.parent.mkdir(parents=True)
            branch.write_bytes(b"ref: worktrees/other/HEAD\n")

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, (COMMIT + "\n").encode(), b"")

    monkeypatch.setattr(subprocess, "run", run)
    with _observe_files(monkeypatch, case) as access:
        _refuse(case, capsys, "PATH_REFUSED")
    assert not calls and not access.discovery and not access.source_reads
    if metadata in {"gitdir", "external", "commondir", "linked"}:
        metadata_roots = (dot_git, case.root / "outside", case.root / "main")
        assert not any(path.is_relative_to(root) for path in access.control_reads for root in metadata_roots)


@pytest.mark.parametrize("metadata", ["include", "same-line-include", "alternates"])
def test_command_never_opens_config_or_object_redirects(metadata, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command, fake_head=False)
    case.seed(_row(TARGET, TARGET_TEXT), inventory=_inventory([TARGET]))
    dot_git = case.checkout / ".git"
    head = dot_git / "HEAD"
    head.write_bytes(f"{COMMIT}\n".encode())
    unlisted = case.source / "invented-unlisted.txt"
    unlisted.write_bytes(PRIVATE.encode())
    if metadata == "alternates":
        info = dot_git / "objects" / "info"
        info.mkdir(parents=True)
        (info / "alternates").write_bytes(f"{case.source.as_posix()}\n".encode())
    else:
        prefix = b"[core] " if metadata == "same-line-include" else b""
        (dot_git / "config").write_bytes(prefix + b"[include]\n  path = ../notes/invented-unlisted.txt\n")

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, (COMMIT + "\n").encode(), b"")

    monkeypatch.setattr(subprocess, "run", run)
    with _observe_files(monkeypatch, case) as access:
        _refuse(case, capsys, "OPEN_FINDING")
    assert not calls and not access.source_reads
    assert [path for path in access.control_reads if path.is_relative_to(dot_git)] == [head]


@pytest.mark.parametrize("invalid, code, exit_code", [
    ("flag", "INVALID_SYNTAX", 2), ("export-number", "INVALID_SYNTAX", 2),
    ("forms-missing", "CONTROL_UNREADABLE", 1), ("grade-rules", "GRADE_RULES_INVALID", 1),
    ("locator-rules", "LOCATOR_RULES_INVALID", 1), ("synthetic", "NOT_SYNTHETIC", 1),
    ("id", "INVENTORY_INVALID", 1), ("path", "INVENTORY_INVALID", 1),
    ("approval", "DECISION_INVALID", 1), ("history", "DECISION_INVALID", 1),
])
def test_command_rejects_invalid_input_without_rewriting(invalid, code, exit_code, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    case.seed(_row(TARGET, TARGET_TEXT), inventory=_inventory([TARGET]))
    extra = ()
    number = 1
    if invalid == "flag":
        extra = (f"--{PRIVATE}",)
    elif invalid == "export-number":
        number = PRIVATE
    elif invalid == "forms-missing":
        case.paths["forms"].unlink()
    elif invalid in ("grade-rules", "locator-rules"):
        case.paths[invalid].write_bytes(_json({"invented-private-payload": True}))
    elif invalid in ("synthetic", "id", "path"):
        data = json.loads(case.paths["source-list"].read_bytes())
        if invalid == "synthetic":
            data["synthetic"] = "true"
        elif invalid == "id":
            data["items"][0]["id"] = f"../{PRIVATE}"
        else:
            data["items"][0]["parts"][0]["key"] = f"notes/../{PRIVATE}"
        case.pin(_json(data))
    elif invalid == "approval":
        path = case.controls / "approval.json"
        path.write_bytes(_json({"id": PRIVATE}))
        extra = ("--approval", str(path))
    else:
        store, marker = case.state()
        case.restore((_json({**json.loads(store), "history": [{"decision": PRIVATE}]}), marker))
    _refuse(case, capsys, code, exit_code=exit_code, extra=extra, number=number)


def test_command_rejects_unknown_withdrawal(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    case.seed(_row(TARGET, TARGET_TEXT), inventory=_inventory([TARGET]))
    actual_set = decisions.DecisionStore.set_decision
    observed = []

    def set_decision(store, policy, ident, **kwargs):
        observed.append((ident, kwargs["withdrawn"]))
        return actual_set(store, policy, ident, **kwargs)

    monkeypatch.setattr(decisions.DecisionStore, "set_decision", set_decision)
    output = _refuse(case, capsys, "DECISION_INVALID", extra=("--withdraw", "sample-unknown"))
    assert observed == [("sample-unknown", True)]
    assert "sample-unknown" not in output


def test_command_enforces_final_audit(tmp_path, monkeypatch, capsys):
    """HE6A-1 and HE6A-3 pass the same ordered fixed point through render and HE1 write."""
    import cognia.application.hermes_link_command as command
    import cognia.application.hermes_link_audit as audit

    case = _Case(tmp_path, monkeypatch, command)
    a, b, c, d = (f"sample-{letter}" for letter in "abcd")
    plain_equal = "An unchanged invented observation.\r\n"
    equal_digest = _sha(plain_equal.encode())
    contaminated_equal = "[sample-c:1]\r\n"
    bad_hash = _sha(contaminated_equal.encode())
    expected = _inventory([d, "sample-equal"])
    case.seed(
        _row(a, f"[{b}:1]\n"), _row(d, "Quiet survivor\n"), _row(b, f"[{a}:1]\n[{c}:1]\n"),
        _row(c, "Excluded note\n", grade=None),
        _fenced("sample-equal", plain_equal, original=equal_digest, name="invented-equal.pdf",
                filename="sample-equal-part.txt"),
        _fenced("sample-tainted", contaminated_equal, original=bad_hash, name="invented-tainted.pdf",
                filename="sample-tainted-part.txt"),
        inventory=expected,
    )
    case.store.set_decision(case.policy(), c, grade="general", withdrawn=True)
    calls = _observe_audits(monkeypatch, audit)
    writes = []

    def write(folder, export):
        writes.append(export)
        exporter.write(folder, export)

    monkeypatch.setattr(command, "write", write)
    _expect(case, capsys, 0, "OK")
    files, snapshot, report = _published(case, expected, revision=1, withheld=4)
    assert tuple(snapshot.entries) == (d, "sample-equal")
    assert snapshot.entries["sample-equal"].raw == plain_equal.encode()
    assert equal_digest == next(row["sha256"] for row in map(json.loads, files["export.jsonl"].splitlines())
                                if row.get("id") == "sample-equal")
    assert bad_hash.encode() not in b"".join(files.values())
    assert report["withheld_counts"] == {"GRADE_MISSING": 1, "POLICY_WITHDRAWN": 1,
                                         "WITHHELD_NAME": 3, "withheld": 3}
    assert report["rounds"] == 3
    assert len(calls["names"]) == len(calls["citations"]) == 3
    first_candidates = len(calls["names"][0][0])
    assert len(calls["names"]) <= first_candidates + 1
    expected_ids = ((a, d, b, "sample-equal", "sample-tainted"), (a, d, "sample-equal"), (d, "sample-equal"))
    expected_withheld = ({c}, {c, b, "sample-tainted"}, {c, b, "sample-tainted", a})
    for named, cited, ids, withheld in zip(calls["names"], calls["citations"], expected_ids,
                                           expected_withheld, strict=True):
        assert named[0] is cited[0]
        assert tuple(item.id for item in named[0]) == ids
        assert named[1] == cited[1] == withheld
    assert not calls["names"][-1][2] and not calls["citations"][-1][2].findings
    (rendered,) = calls["render"]
    assert rendered[0] == COMMIT and rendered[1] is calls["names"][-1][0]
    assert rendered[2] == {"withheld": (), "withheld_documents": 4, "synthetic": True}
    (written,) = writes
    assert (written.snapshot, written.allowlist) == (files["export.jsonl"], files["allowlist.json"])


def test_command_keeps_private_values_out_of_every_output(tmp_path, monkeypatch, capsys, caplog):
    """HE6B-2 and HE7 keep stale evidence, retired content and exceptions private."""
    import cognia.application.hermes_link_command as command
    import cognia.application.hermes_link_audit as audit

    case = _Case(tmp_path, monkeypatch, command)
    hidden_id = "sample-private-row"
    hidden_alias = "invented-hidden-alias"
    original_name = "invented-hidden.pdf"
    original_hash = _sha(b"original invented bytes")
    old = _inventory([TARGET, REMOVED])
    clean = _inventory([TARGET])
    case.seed(_row(TARGET, TARGET_TEXT), _row(REMOVED, f"retired-{PRIVATE}"),
              _fenced(hidden_id, f"{PRIVATE}\n", original=original_hash, name=original_name,
                      filename="invented-hidden-part.txt"), inventory=old)
    data = json.loads(case.paths["source-list"].read_bytes())
    data["items"][-1].update(grade="sensitive", cited=[hidden_alias])
    case.pin(_json(data))
    _expect(case, capsys, 0, "OK")
    _published(case, old, withheld=1)
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    case.paths["inventory"].write_bytes(clean)
    outputs = []
    audit_results = []
    audit_export = audit.audit_export

    def observed(*args, **kwargs):
        result = audit_export(*args, **kwargs)
        audit_results.append(result)
        return result

    monkeypatch.setattr(audit, "audit_export", observed)
    outputs.append(_expect(case, capsys, 0, "OK", number=2, extra=("--withdraw", REMOVED)))
    files, _, report = _published(case, clean, number=2, revision=1, withheld=2)
    assert report["withheld_counts"] == {"GRADE_INELIGIBLE": 1, "POLICY_WITHDRAWN": 1}
    assert report["notes"] == [] and len(audit_results) == 1

    evidence = case.controls / "supplied-evidence.json"
    stale = {**report, "notes": [{"id": hidden_id, "code": "equivalent_spelling", "place": 1},
                                {"id": PRIVATE, "code": PRIVATE, "place": str(case.root)}]}
    evidence.write_bytes(_json(stale))
    outputs.append(_refuse(case, capsys, "REPORT_BINDING_MISMATCH", number=3,
                           extra=("--evidence", str(evidence))))
    case.paths["inventory"].write_bytes(b'{"readable_ids":["invented-private-payload"],'
                                       b'"readable_ids":["sample-target"],"citations":[]}')
    outputs.append(_refuse(case, capsys, "INVENTORY_COMPARISON_MISMATCH", number=4))
    case.paths["inventory"].write_bytes(clean)

    def bad_write(*args, **kwargs):
        error = OSError(f"{case.root} {original_name} {PRIVATE}")
        error.add_note(f"{hidden_id} {hidden_alias} {original_hash}")
        raise error

    monkeypatch.setattr(command, "write", bad_write)
    outputs.append(_refuse(case, capsys, "EXPORT_IO_REFUSED", number=5))
    public = b"\n".join([*files.values(), *[value.encode() for value in outputs],
                          caplog.text.encode(), repr(audit_results).encode()])
    for private in (hidden_id, hidden_alias, original_name, original_hash, REMOVED, PRIVATE,
                    str(case.root), "invented-hidden-part.txt"):
        assert private.encode() not in public
