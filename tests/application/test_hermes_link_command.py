"""HE7 acceptance through the standalone CLI, with invented inputs only."""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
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
READER_FILES = {"export.jsonl", "allowlist.json"}
FILES = READER_FILES | {"inventory.json", "audit-report", "handoff.json"}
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
        self.pins = {}
        monkeypatch.setattr(command, "_SOURCE_PINS", self.pins)
        monkeypatch.setattr(command, "_registered_roots", lambda: (root.resolve(),), raising=False)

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
        self.pins[_sha(data)] = _TestPin(source_name)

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

    @property
    def journal(self):
        return self.publication_root / ".hermes-journal-serving.json"

    def accept(self):
        """Write the journal that an accepted run leaves for the current pair."""
        history = json.loads(self.paths["store"].read_bytes())["history"]
        record = json.loads(self.paths["store"].read_bytes())
        latest = {event["decision"]["id"]: event["decision"]["withdrawn"] for event in history if event["decision"]}
        self.journal.write_bytes(_journal(
            record["export_number"], record["policy_revision"], history,
            held=sorted(ident for ident, withdrawn in latest.items() if withdrawn),
        ))

    def journal_record(self):
        return json.loads(self.journal.read_bytes())

    def run(self, capsys, *, number=1, extra=(), **overrides):
        from cognia.cli.hermes_link_export import main

        roles = {"checkout": self.checkout, "source-root": self.source,
                 "publication-root": self.publication_root, "publication": self.public,
                 "rule-revision": 1, **({} if number is None else {"export-number": number}),
                 **self.paths, **overrides}
        argv = []
        for role, value in roles.items():
            argv.extend((f"--{role}", str(value)))
        exit_code = main([*argv, *extra])
        captured = capsys.readouterr()
        return exit_code, captured.out + captured.err


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def _journal(number, revision, history, *, held=(), seen=(), pending=()):
    floor = {"export_number": number, "policy_revision": revision, "history_length": len(history),
             "history_digest": _sha(_canonical(history))}
    return _canonical({"journal_version": "hj-1", "floor": floor, "held": list(held), "seen": list(seen),
                       "pending": list(pending)})


_BLOCKED = ("Restore access, pass the required approvals, or put back from its copy the marker or store that is lost "
            "or damaged. Never put an older marker over one that can be read, and never write one by hand.")


_REPAIR = "run --repair E:R:D with the numbers and the digest of the marker line"
_BUSY = "Wait for the other run to end, then repeat the command."
_SYNTAX = ("INVALID_SYNTAX\n"
           "Use exactly one of --export-number N, --withdraw ID (repeatable), or --repair E:R:D. See --help.\n")
_EMPTY_STORE = ('write {"store_version":"hd-1","export_number":0,"policy_revision":0,"history":[]} as the store, '
                f"keep the marker, run again, then {_REPAIR} that run prints, and enter lost decisions again")
_NO_COPY = f" With no good copy of the store, set aside what is there, then {_EMPTY_STORE}."
_DIFFERS = ("Keep the marker. If a copy of the store exists that is newer than this store and was written with this "
            f"marker, put it back. Otherwise {_REPAIR}.")
_REPAIRED = ("The repair knows only the withdrawals in this store and in the journal. Before the next publication "
            "repeat every withdrawal that still applies and is in neither. If an ID is refused as unknown, publish "
            "only from a source without that entry, with a reviewed and pinned list.")
_ROLLBACK = ("The store or marker is older than an accepted run, or records less than a refused run saw withdrawn. "
             "Put back a store and marker only if they were written together and are newer than these, then repeat "
             f"every withdrawal that they lack. Otherwise {_REPAIR}.")


class _TestPin(str):
    layout = "invented"
    commit = COMMIT

    @property
    def source(self):
        return str(self)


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
        _row("probe-citation", "  [SAMPLE-SECRET:1]\r\n  [draft%2Dsecret.txt:p057]\n"
                               "  [sample-target:sample%252Dsecret]\n"),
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
        "probe-alias": {"alias 1"}, "probe-citation": {"text line 1", "text line 2", "text line 3"},
    }
    return expected, calls, places, rows


def _fault_originals(case, monkeypatch, audit):
    name = "invented-raw-source.pdf"
    original = _sha(b"independent invented original")
    part = "sample-first-part.txt"
    case.seed(
        _fenced(TARGET, "Safe fictional text\n", original=original, name=name, filename=part),
        _row("probe-original-name", f"# {name}\nPlain text\n", form="titled"),
        _row("probe-original-hash", f"# {original}\nPlain text\n", form="titled"),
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
        files, _, report = _published(case, clean, withheld=4)
        assert report["withheld_counts"] == {"ORIGINAL_LITERAL": 2, "unmatched_name": 1, "FORBIDDEN_LINE": 1}
        findings = calls["names"][0][2]
        assert ("ORIGINAL_LITERAL", "text line 1") in _places(findings, "probe-original-name")
        assert ("ORIGINAL_LITERAL", "text line 1") in _places(findings, "probe-original-hash")
        assert ("unmatched_name", 1) in _places(calls["citations"][0][2].findings, "probe-basename")
        assert all(value.encode() not in data for data in files.values()
                   for value in (name, original, part, "probe-original-name", "probe-original-hash"))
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
        evidence = second.controls / "evidence.json"
        evidence.write_bytes(json.dumps(json.loads(canonical), indent=4).encode())
        assert second.paths["source-list"].read_bytes() == case.paths["source-list"].read_bytes()
        _refuse(second, capsys, "REPORT_BINDING_MISMATCH", extra=("--evidence", str(evidence)))
        second.pin(second.paths["source-list"].read_bytes(), "invented-other-source")
        _expect(second, capsys, 0, "OK", number=2, extra=("--evidence", str(evidence)))
        files, _, _ = _published(second, clean, number=2)
        assert files["audit-report"] == canonical
    elif fault == "09":
        first = _seed_pair(case)
        _expect(case, capsys, 0, "OK", number=3)
        original, _, _ = _published(case, first, number=3)
        old = case.state()

        second = _Case(tmp_path / "second", monkeypatch, command)
        _seed_pair(second)
        assert second.paths["source-list"].read_bytes() == case.paths["source-list"].read_bytes()
        second.restore(old)
        second.store.set_decision(second.policy(), REMOVED, grade="general", withdrawn=True)
        current = second.state()
        expected = _only_remaining(second)

        second.restore((old[0], current[1]))
        _refuse(second, capsys, "RESTORE_UNCONFIRMED", number=4)
        assert second.state() == (old[0], current[1])
        second.restore(current)
        second.accept()
        _refuse(second, capsys, "EXPORT_NUMBER_NOT_INCREASING", number=3)
        assert second.state() == current
        _expect(second, capsys, 0, "OK", number=4)
        files, _, report = _published(second, expected, number=4, revision=1, withheld=1)
        assert report["withheld_counts"] == {"POLICY_WITHDRAWN": 1}
        assert all(value.encode() not in b"".join(files.values())
                   for value in (REMOVED, "invented-retired-alias", PRIVATE))
        assert _folder(case.public) == original
    elif fault == "10":
        _seed_pair(case)
        initial = case.state()
        case.paths["store"].unlink()
        _refuse(case, capsys, "RESTORE_UNCONFIRMED")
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
            fault_injection.setattr(Path, "rename", unexpected)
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


@pytest.mark.parametrize("history_fault", ["edited", "reordered", "shortened"])
def test_command_rejects_edited_decision_history(history_fault, tmp_path, monkeypatch, capsys):
    """The command preserves HE3 history validation and withdrawals when rows disappear."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    policy = case.policy()
    case.store.reserve_export(policy, 4)
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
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
        detail = "record"
    elif history_fault == "reordered":
        history[1], history[2] = history[2], history[1]
        detail = "differs"
    else:
        history.pop()
        detail = "record"
    case.restore((_json(record), recorded[1]))
    assert f"detail {detail}" in _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=5).splitlines()

    case.restore((recorded[0], before_same_grade[1]))
    _repair(case, capsys)
    (case.source / f"{REMOVED}.txt").unlink()
    remaining = _inventory([TARGET, CITING], CITATION, CITATION)
    case.seed(_row(TARGET, TARGET_TEXT), _row(CITING, CITING_TEXT), inventory=remaining)
    assert REMOVED in case.store.evaluate(case.policy()).withdrawn_ids
    _expect(case, capsys, 0, "OK", number=5)
    _, _, report = _published(case, remaining, number=5, revision=3)
    assert not report["withheld_counts"]


class _Access:
    def __init__(self):
        self.source_reads = []
        self.control_reads = []
        self.discovery = []
        self.events = []


@contextmanager
def _observe_files(monkeypatch, case):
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


@pytest.mark.parametrize("name", ["archive", "journal"])
@pytest.mark.parametrize("condition", ["complete", "empty", "damaged", "unreadable"])
def test_command_refuses_without_the_journal_of_an_earlier_run(name, condition, tmp_path, monkeypatch, capsys):
    """HE7-F1 checks names under the locks before opening any source or rule input."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _inventory([TARGET])
    case.seed(_row(TARGET, TARGET_TEXT), inventory=expected)
    archive = case.publication_root / ".hermes-retired-serving"
    names = {"archive": archive, "journal": case.journal}
    artifact = names[name]
    if condition == "complete":
        if name == "journal":
            binding = []
            for role in ("store", "marker"):
                path = case.paths[role]
                info = path.parent.stat()
                binding.append([info.st_dev, info.st_ino, path.name])
            artifact.write_bytes(_json({"version": 1, "binding": binding, "prepared": None,
                                        "floor": {"number": 0, "revision": 0, "history": None}}))
        else:
            _expect(case, capsys, 0, "OK")
            _published(case, expected)
            if name == "archive":
                archive.mkdir()
                case.public.rename(archive / "1")
                case.journal.unlink()
    elif condition == "empty" and name != "journal":
        artifact.mkdir()
    else:
        artifact.write_bytes(b"" if condition == "empty" else PRIVATE.encode())

    def artifact_bytes():
        if artifact.is_dir():
            return {path.relative_to(artifact): path.read_bytes() for path in artifact.rglob("*") if path.is_file()}
        return artifact.read_bytes()

    state, original = case.state(), artifact_bytes()
    probes, locked = set(), set()
    roots = {case.publication_root, case.controls, case.paths["marker"].parent}
    lstat, lock_enter = Path.lstat, command.RootLock.__enter__

    def track_lock(lock):
        entered = lock_enter(lock)
        locked.add(lock._root)
        return entered

    def probe(path):
        if path in names.values():
            assert locked == roots
            probes.add(path)
            if path == artifact and condition == "unreadable":
                raise PermissionError(PRIVATE)
        return lstat(path)

    def unexpected(*args, **kwargs):
        pytest.fail("Decision reservation or export staging reached an occupied publication")

    with monkeypatch.context() as blocked:
        blocked.setattr(command.RootLock, "__enter__", track_lock)
        blocked.setattr(Path, "lstat", probe)
        blocked.setattr(command.DecisionStore, "reserve_export", unexpected)
        blocked.setattr(command, "TemporaryDirectory", unexpected)
        with _observe_files(blocked, case) as access:
            if name == "archive":
                code = "JOURNAL_MISSING"
            else:
                code = "JOURNAL_UNREADABLE" if condition == "unreadable" else "JOURNAL_INVALID"
            _expect(case, capsys, 1, code, number=2)
    assert artifact in probes
    assert not access.discovery and not access.source_reads
    opened = {case.paths["store"], case.paths["marker"], case.journal}
    assert all(path.name == ".portable.lock" or path in opened for path in access.control_reads)
    assert case.state() == state and artifact_bytes() == original
    assert {path for path in names.values() if path.exists()} - {case.journal} == {artifact} - {case.journal}


@pytest.mark.parametrize("pair", ["current", "invalid", "rolled-back-store", "half-written"])
def test_command_never_publishes_a_withdrawn_entry(pair, tmp_path, monkeypatch, capsys):
    """HE7-F2 applies current decisions to the older pinned checkout."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command, fake_head=False)
    _seed_pair(case)
    (case.checkout / ".git" / "HEAD").write_bytes(f"{COMMIT}\n".encode("ascii"))
    policy = case.policy()
    case.store.reserve_export(policy, 2)
    older = case.state()
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    current = case.state()
    case.accept()
    expected = _only_remaining(case)

    if pair == "current":
        _expect(case, capsys, 0, "OK", number=3)
        files, _, report = _published(case, expected, number=3, revision=1, withheld=1)
        assert report["withheld_counts"] == {"POLICY_WITHDRAWN": 1}
        assert all(REMOVED.encode() not in files[name] for name in READER_FILES)
        return

    if pair == "invalid":
        case.restore((b"{", current[1]))
    elif pair == "rolled-back-store":
        case.restore((older[0], current[1]))
    else:
        replace = os.replace

        def fail_store_write(source, target):
            if target == case.paths["store"]:
                raise PermissionError
            return replace(source, target)

        with monkeypatch.context() as fault:
            fault.setattr(os, "replace", fail_store_write)
            _refuse(case, capsys, "DECISION_UNWRITABLE", number=3)
        stored, marker = case.state()
        assert stored == current[0] and json.loads(marker)["export_number"] == 3

    refused = case.state()
    _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=4)
    assert case.state() == refused
    assert not list(case.publication_root.glob(".hermes-stage-*"))


@pytest.mark.parametrize("step", ["stage", "audit", "export", "comparison", "report", "evidence", "handoff", "rename"])
def test_command_failed_build_leaves_no_publication(step, tmp_path, monkeypatch, capsys):
    """HE7-F3 spends the number at every failure after reservation."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    seams = {
        "stage": (command, "TemporaryDirectory"),
        "audit": (command.audit, "audit_export"),
        "export": (command, "write"),
        "comparison": (command, "_compare_inventory"),
        "report": (command.report, "build_report"),
        "evidence": (command.report, "verify_report"),
        "handoff": (command.report, "write_handoff"),
        "rename": (Path, "rename"),
    }
    reached = []

    def fail(*args, **kwargs):
        assert not case.public.exists()
        if step == "rename":
            stage, target = args
            assert target == case.public and stage.is_relative_to(case.publication_root)
            assert _folder(stage).keys() == FILES
        reached.append(step)
        raise PermissionError(PRIVATE)

    extra = ()
    if step == "evidence":
        evidence = case.controls / "evidence.json"
        evidence.write_bytes(b"{}")
        extra = ("--evidence", str(evidence))
    with monkeypatch.context() as failure:
        failure.setattr(*seams[step], fail)
        _refuse(case, capsys, "EXPORT_IO_REFUSED", extra=extra)
    assert reached == [step]
    assert not list(case.publication_root.glob(".hermes-stage-*"))
    assert case.store.evaluate(case.policy()).export_number == 1
    _refuse(case, capsys, "EXPORT_NUMBER_NOT_INCREASING")
    _expect(case, capsys, 0, "OK", number=2)
    _published(case, expected, number=2)
    assert not list(case.publication_root.glob(".hermes-stage-*"))


def test_command_sets_aside_what_appears_at_the_serving_name(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    write_handoff = command.report.write_handoff

    def appear(stage, **kwargs):
        write_handoff(stage, **kwargs)
        case.public.mkdir()

    monkeypatch.setattr(command.report, "write_handoff", appear)
    _expect(case, capsys, 0, "OK")
    assert _folder(case.public).keys() == FILES
    assert [_folder(entry) for entry in _retired(case)] == [{}]
    assert not list(case.publication_root.glob(".hermes-stage-*"))


def test_command_reports_cleanup_failure_after_install(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    cleanup = command.TemporaryDirectory.__exit__

    def fail_cleanup(directory, *exc):
        cleanup(directory, *exc)
        assert case.public.is_dir()
        raise PermissionError

    monkeypatch.setattr(command.TemporaryDirectory, "__exit__", fail_cleanup)
    output = _expect(case, capsys, 0, "OK")
    assert "EXPORT_CLEANUP_FAILED" in output
    _published(case, expected)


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


def _simulate_case_distinct_companion(monkeypatch, case, companion):
    # Give the simulated entry a distinct identity even on a case-insensitive filesystem.
    other = case.controls / "distinct.txt"
    other.write_bytes(PRIVATE.encode())
    info = other.stat()
    extra = SimpleNamespace(name=companion.name, path=str(companion), stat=lambda **kwargs: info)
    scandir = os.scandir
    lstat = Path.lstat

    @contextmanager
    def source_entries(entries):
        with entries:
            yield iter((*entries, extra))

    def with_companion(path="."):
        entries = scandir(path)
        if isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)) == case.source:
            return source_entries(entries)
        return entries

    def companion_lstat(path):
        return info if path.parts == companion.parts else lstat(path)

    monkeypatch.setattr(os, "scandir", with_companion)
    monkeypatch.setattr(Path, "lstat", companion_lstat)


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
        _simulate_case_distinct_companion(monkeypatch, case, companion)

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


@pytest.mark.parametrize("argv", [["--help"], ["--help", "--export-number", "invented"]])
def test_command_help_answers_before_other_arguments(argv, capsys):
    from cognia.cli.hermes_link_export import main

    with pytest.raises(SystemExit) as stopped:
        main(argv)
    captured = capsys.readouterr()
    assert stopped.value.code == 0 and "--source-list" in captured.out and captured.err == ""
    help_text = " ".join(captured.out.split())
    assert "A newer export replaces the published folder" in help_text
    assert "--withdraw ID" in captured.out and "--repair E:R:D" in captured.out
    assert "a folder that serves no entry known to be withdrawn stays during a refusal" in help_text
    assert "A withdrawal made directly in the store is known only from the next run" in help_text
    assert "no command" not in help_text


def test_command_module_reports_missing_option_on_stderr():
    result = subprocess.run(
        [sys.executable, "-m", "cognia.cli.hermes_link_export", "--checkout", "invented"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2
    assert result.stderr == _SYNTAX
    assert result.stdout == ""


def test_busy_outcome_carries_retry_guidance(monkeypatch):
    from cognia.application import hermes_link_command as command

    def busy(_root):
        raise ValueError("ROOT_BUSY")

    monkeypatch.setattr(command, "_validate_layout", lambda request: request)
    monkeypatch.setattr(command, "RootLock", busy)
    outcome = command.run_export(SimpleNamespace(publication_root=Path("invented")))
    assert (outcome.code, outcome.exit_code, outcome.notes) == ("EXPORT_BUSY", 1, (_BUSY,))


@pytest.mark.parametrize("invalid, code, exit_code", [
    ("flag", "INVALID_SYNTAX", 2), ("export-number", "INVALID_SYNTAX", 2),
    ("withdraw", "INVALID_SYNTAX", 2),
    ("forms-missing", "CONTROL_UNREADABLE", 1), ("grade-rules", "GRADE_RULES_INVALID", 1),
    ("locator-rules", "LOCATOR_RULES_INVALID", 1), ("synthetic", "NOT_SYNTHETIC", 1),
    ("id", "INVENTORY_INVALID", 1), ("path", "INVENTORY_INVALID", 1),
    ("approval", "APPROVAL_REQUIRED", 1), ("history", "RESTORE_UNCONFIRMED", 1),
])
def test_command_rejects_invalid_input_without_rewriting(invalid, code, exit_code, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    case.seed(_row(TARGET, TARGET_TEXT), inventory=_inventory([TARGET]))
    extra = ()
    number = 1
    if invalid == "flag":
        extra = (f"--{PRIVATE}",)
    elif invalid == "withdraw":
        with _observe_files(monkeypatch, case) as access:
            _refuse(case, capsys, code, exit_code=exit_code, extra=("--withdraw", TARGET))
        assert not access.control_reads and not access.source_reads and not access.discovery
        return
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


def test_shipped_pins_are_the_reviewed_lists():
    import cognia.application.hermes_link_command as command

    empty = "1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad"
    samples = "4743b774b80725387f0da86085b330949120fa14"
    reviewed = {
        _sha(f'{{"inventory_version":"si-1","commit":"{empty}","synthetic":true,"items":[]}}\n'.encode("ascii")):
            ("invented-empty-control", "invented", empty),
        "aff2b99a11da6cc712184c62b14e46d0b4b827e9103341e91485a645d1827291": ("ceramic-samples", "invented", samples),
        "0a0e0512b5e8000af0acaaecb2ba6c0bf4250433d3afb6040edb20562cabf70b": ("ceramic-samples", "invented", samples),
    }
    assert {digest: (pin.source, pin.layout, pin.commit) for digest, pin in command._SOURCE_PINS.items()} == reviewed


@pytest.mark.parametrize("fault", ["subtree", "source-list", "forms", "grade-rules", "locator-rules",
                                  "store", "marker", "inventory", "approval", "evidence",
                                  "pin", "gitdir", "chain", "head", "include", "shipped-pin",
                                  "plain-checkout", "unregistered", "role-part", "role-unc"])
def test_registered_source_boundary(fault, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    shipped_pins = command._SOURCE_PINS
    case = _Case(tmp_path, monkeypatch, command, fake_head=False)
    git = case.checkout / ".git"
    head = git / "HEAD"
    (git / "objects").mkdir()
    (git / "refs").mkdir()
    if fault in {"shipped-pin", "plain-checkout"}:
        if fault == "shipped-pin":
            commit = "1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad"
            pin = "invented-empty-control"
            source_list = (
                b'{"inventory_version":"si-1","commit":"1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad",'
                b'"synthetic":true,"items":[]}\n'
            )
            monkeypatch.setattr(command, "_SOURCE_PINS", shipped_pins)
        else:
            commit = _invented_git_commit(git)
            pin = SOURCE
            source_list = _json({"inventory_version": "si-1", "commit": commit, "synthetic": True, "items": []})
            case.pin(source_list)
            case.pins[_sha(source_list)].commit = commit
        head.write_text("ref: refs/heads/main\n", encoding="ascii")
        branch = git / "refs" / "heads" / "main"
        branch.parent.mkdir()
        branch.write_text(commit + "\n", encoding="ascii")
        case.paths["source-list"].write_bytes(source_list)
        expected = _inventory([])
        case.paths["inventory"].write_bytes(expected)
        with _observe_files(monkeypatch, case) as access:
            _expect(case, capsys, 0, "OK")
        assert [path for path in access.control_reads if path.is_relative_to(git)] == [head, branch]
        assert not access.source_reads and access.discovery
        files = _folder(case.public)
        assert set(files) == FILES and files["inventory.json"] == expected
        assert json.loads(files["handoff.json"])["commit"] == commit
        assert json.loads(files["audit-report"])["binding"]["source"] == pin
        return

    initial = _seed_pair(case)
    head.write_text(COMMIT + "\n", encoding="ascii")
    state = case.state()
    publication_entries = {path.parts for path in case.publication_root.rglob("*")}
    listed = case.source / f"{TARGET}.txt"
    source_data = case.paths["source-list"].read_bytes()
    sibling = case.checkout / "sibling"
    sibling.mkdir()
    extras = ()
    overrides = {}
    code = "PATH_REFUSED"
    if fault in {"subtree", *case.paths, "approval", "evidence"}:
        overrides["source-root"] = sibling
        if fault in case.paths:
            overrides[fault] = listed
        elif fault in {"approval", "evidence"}:
            extras += (f"--{fault}", str(listed))
    elif fault in {"role-part", "role-unc"}:
        overrides["forms"] = listed if fault == "role-part" else "\\\\" + r"invented.invalid\unc-control\forms.json"
    elif fault == "pin":
        case.paths["source-list"].write_bytes(source_data + b" ")
        code = "SOURCE_LIST_UNPINNED"
    elif fault == "gitdir":
        moved = case.root / "metadata"
        git.rename(moved)
        git.write_text("gitdir: ../metadata\n", encoding="ascii")
    elif fault == "chain":
        branch = git / "refs" / "heads" / "main"
        branch.parent.mkdir()
        branch.write_text("ref: refs/heads/other\n", encoding="ascii")
        head.write_text("ref: refs/heads/main\n", encoding="ascii")
    elif fault == "head":
        head.write_text("b" * 40 + "\n", encoding="ascii")
        code = "SOURCE_COMMIT_MISMATCH"
    elif fault == "include":
        (git / "config").write_text("[core] [include]\npath = ../notes/sample-target.txt\n", encoding="ascii")
        # A working checkout ignores config and detects the intentional independent-inventory error.
        case.paths["inventory"].write_bytes(_inventory([]))
        code = "INVENTORY_COMPARISON_MISMATCH"
    with monkeypatch.context() as faulted:
        if fault == "unregistered":
            faulted.setattr(command, "_registered_roots", lambda: (), raising=False)
        if fault in {"role-part", "role-unc"}:
            rejected = Path(overrides["forms"]).absolute()

            def guard_metadata(probe):
                def guarded(path, *args, **kwargs):
                    if path == rejected or (rejected.anchor.startswith("\\\\") and path in rejected.parents):
                        pytest.fail("Metadata lookup reached a path before its role was authorized")
                    return probe(path, *args, **kwargs)
                return guarded

            faulted.setattr(Path, "lstat", guard_metadata(Path.lstat))
            faulted.setattr(Path, "resolve", guard_metadata(Path.resolve))
        # Fixture snapshots belong outside the command's read trace.
        with _observe_files(faulted, case) as access:
            _refuse(case, capsys, code, number=2, extra=extras, **overrides)
    assert git / "config" not in access.control_reads
    if fault != "include":
        assert not access.source_reads and not access.discovery
        assert case.state() == state
    if overrides or fault == "unregistered":
        assert not access.control_reads
        assert {path.parts for path in case.publication_root.rglob("*")} == publication_entries
    if fault == "gitdir":
        git.unlink()
        moved.rename(git)
    head.write_text(COMMIT + "\n", encoding="ascii")
    case.paths["source-list"].write_bytes(source_data)
    case.paths["inventory"].write_bytes(initial)
    _expect(case, capsys, 0, "OK", number=3)
    _published(case, initial, number=3)


def _invented_git_commit(git):
    import zlib

    def store_object(kind, data):
        payload = f"{kind} {len(data)}\0".encode("ascii") + data
        ident = hashlib.sha1(payload, usedforsecurity=False).hexdigest()
        pointer = git / "objects" / ident[:2] / ident[2:]
        pointer.parent.mkdir(exist_ok=True)
        pointer.write_bytes(zlib.compress(payload))
        return ident

    tree = store_object("tree", b"")
    identity = "Invented Author <invented@example.invalid> 1000000000 +0000"
    return store_object("commit", f"tree {tree}\nauthor {identity}\ncommitter {identity}\n\nInvented.\n".encode())


@pytest.mark.parametrize("failure_kind", ["discovery", "read", "companion", "candidate"])
def test_source_and_candidate_failures(failure_kind, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_audit as audit
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    policy = case.policy()
    removed, = (item for item in policy.selection.items if item.id == REMOVED)
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    expected = _only_remaining(case)

    def refuse_io(*args, **kwargs):
        assert not case.public.exists()
        raise OSError

    def fail_if_reached(*args, **kwargs):
        pytest.fail("A refused source or candidate reached render, export write or install")

    def inject(items, rejected):
        assert not case.public.exists() and not rejected
        return (*items, removed)

    with monkeypatch.context() as failure:
        failure.setattr(audit, "render", fail_if_reached)
        failure.setattr(command, "write", fail_if_reached)
        failure.setattr(Path, "rename", fail_if_reached)
        code = "EXPORT_IO_REFUSED"
        if failure_kind == "companion":
            _simulate_case_distinct_companion(failure, case, case.source / f"{TARGET.upper()}.txt")
            code = "OPEN_FINDING"
        elif failure_kind == "candidate":
            failure.setattr(audit, "_remove_rejected", inject)
            code = "CANDIDATE_REFUSED"
        else:
            seam = "_check_source_tree" if failure_kind == "discovery" else "_read_part"
            failure.setattr(command, seam, refuse_io)
        with _observe_files(failure, case) as access:
            _refuse(case, capsys, code, number=2)
        if failure_kind == "companion":
            assert access.discovery
        assert bool(access.source_reads) == (failure_kind == "candidate")
    _expect(case, capsys, 0, "OK", number=3)
    _published(case, expected, number=3, revision=1, withheld=1)


def test_command_keeps_private_values_out_of_every_output(tmp_path, monkeypatch, capsys, caplog):
    """HE6B-2 and HE7 keep stale evidence, withheld content and exceptions private."""
    import cognia.application.hermes_link_command as command
    import cognia.application.hermes_link_audit as audit

    case = _Case(tmp_path, monkeypatch, command)
    hidden_id = "sample-private-row"
    hidden_alias = "invented-hidden-alias"
    original_name = "invented-hidden.pdf"
    original_hash = _sha(b"original invented bytes")
    clean = _inventory([TARGET])
    rows = (_row(TARGET, TARGET_TEXT), _row(REMOVED, f"withheld-{PRIVATE}"),
            _fenced(hidden_id, f"{PRIVATE}\n", original=original_hash, name=original_name,
                    filename="invented-hidden-part.txt"))
    case.seed(*rows, inventory=clean)
    data = json.loads(case.paths["source-list"].read_bytes())
    data["items"][-1].update(grade="sensitive", cited=[hidden_alias])
    case.pin(_json(data))
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    outputs = []
    audit_results = []
    audit_export = audit.audit_export

    def observed(*args, **kwargs):
        result = audit_export(*args, **kwargs)
        audit_results.append(result)
        return result

    monkeypatch.setattr(audit, "audit_export", observed)
    outputs.append(_expect(case, capsys, 0, "OK", number=2))
    files, _, report = _published(case, clean, number=2, revision=1, withheld=2)
    assert report["withheld_counts"] == {"GRADE_INELIGIBLE": 1, "POLICY_WITHDRAWN": 1}
    assert report["notes"] == [] and len(audit_results) == 1

    second = _Case(tmp_path / "second", monkeypatch, command)
    second.seed(*rows, inventory=clean)
    second.pin(_json(data))
    second.restore(case.state())
    second.accept()
    evidence = second.controls / "evidence.json"
    stale = {**report, "notes": [{"id": hidden_id, "code": "equivalent_spelling", "place": 1},
                                {"id": PRIVATE, "code": PRIVATE, "place": str(case.root)}]}
    evidence.write_bytes(_json(stale))
    outputs.append(_refuse(second, capsys, "REPORT_BINDING_MISMATCH", number=3,
                           extra=("--evidence", str(evidence))))
    second.paths["inventory"].write_bytes(b'{"readable_ids":["invented-private-payload"],'
                                         b'"readable_ids":["sample-target"],"citations":[]}')
    outputs.append(_refuse(second, capsys, "INVENTORY_COMPARISON_MISMATCH", number=4))
    second.paths["inventory"].write_bytes(clean)

    def bad_write(*args, **kwargs):
        error = OSError(f"{case.root} {original_name} {PRIVATE}")
        error.add_note(f"{hidden_id} {hidden_alias} {original_hash}")
        raise error

    monkeypatch.setattr(command, "write", bad_write)
    outputs.append(_refuse(second, capsys, "EXPORT_IO_REFUSED", number=5))
    public = b"\n".join([*files.values(), *[value.encode() for value in outputs],
                          caplog.text.encode(), repr(audit_results).encode()])
    for private in (hidden_id, hidden_alias, original_name, original_hash, REMOVED, PRIVATE,
                    str(case.root), "invented-hidden-part.txt"):
        assert private.encode() not in public


def test_run_keeps_a_second_writer_out(tmp_path, monkeypatch, capsys):
    """During a run another writer gets DECISION_BUSY."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    policy = case.policy()
    other = decisions.DecisionStore(case.paths["store"], case.paths["marker"])
    audit_export = command.audit.audit_export
    answers = []

    def second_writer(*args, **kwargs):
        before = case.state()
        try:
            other.set_decision(policy, REMOVED, grade="general", withdrawn=True)
        except decisions.DecisionRefused as error:
            answers.append(error.code)
        else:
            answers.append("written")
        assert case.state() == before
        return audit_export(*args, **kwargs)

    with monkeypatch.context() as during:
        during.setattr(command.audit, "audit_export", second_writer)
        _expect(case, capsys, 0, "OK")
    assert answers == ["DECISION_BUSY"]
    _published(case, expected)
    other.set_decision(policy, REMOVED, grade="general", withdrawn=True)


def test_command_answers_busy_while_the_state_is_locked(tmp_path, monkeypatch, capsys):
    """While another holds locked(), the command answers EXPORT_BUSY."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    state = case.state()
    with case.store.locked():
        assert _refuse(case, capsys, "EXPORT_BUSY").splitlines() == ["EXPORT_BUSY", _BUSY]
        assert case.state() == state
    _expect(case, capsys, 0, "OK")
    _published(case, expected)


def test_reservation_cut_after_the_marker_refuses_the_next_run(tmp_path, monkeypatch, capsys):
    """The marker is written first, so a cut reservation is never taken for a whole one."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    replace = os.replace

    def cut_store_write(source, target):
        if target == case.paths["store"]:
            raise PermissionError
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", cut_store_write)
        _refuse(case, capsys, "DECISION_UNWRITABLE")
    cut = case.state()
    _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)
    assert case.state() == cut


def _tree(root):
    return {path.relative_to(root): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*") if path.name != ".portable.lock"}


def _marker_line(case, output):
    record = json.loads(case.paths["marker"].read_bytes())
    history = json.loads(case.paths["store"].read_bytes())["history"]
    line = f"marker {record['export_number']}:{record['policy_revision']} store {_sha(_canonical(history))}"
    assert line in output.splitlines()


def _fail_build(case, capsys, monkeypatch, *, number=1):
    """Cut a run at its installation, after the reservation."""
    def fail(*args, **kwargs):
        raise PermissionError(PRIVATE)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "rename", fail)
        _refuse(case, capsys, "EXPORT_IO_REFUSED", number=number)


@pytest.mark.parametrize("row,code,detail", [
    ("store-missing", "RESTORE_UNCONFIRMED", "record"),
    ("store-damaged", "RESTORE_UNCONFIRMED", "record"),
    ("store-unreadable", "RESTORE_UNCONFIRMED", "record"),
    ("marker-missing", "RESTORE_UNCONFIRMED", "marker"),
    ("marker-damaged", "RESTORE_UNCONFIRMED", "marker"),
    ("marker-unreadable", "RESTORE_UNCONFIRMED", "marker"),
    ("differs", "RESTORE_UNCONFIRMED", "differs"),
    ("rollback", "RESTORE_UNCONFIRMED", "rollback"),
    ("journal-damaged", "JOURNAL_INVALID", None),
    ("journal-unreadable", "JOURNAL_UNREADABLE", None),
    ("journal-lost", "JOURNAL_MISSING", None),
])
def test_unconfirmed_state_changes_nothing(row, code, detail, tmp_path, monkeypatch, capsys):
    """Each refused row changes no byte, makes no file, opens no source and prints the way out."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    initial = case.state()
    _expect(case, capsys, 0, "OK")
    target, _, fault = row.partition("-")
    if target in ("store", "marker", "journal"):
        path = case.journal if target == "journal" else case.paths[target]
        if fault in ("missing", "lost"):
            path.unlink()
        elif fault == "damaged":
            path.write_bytes(b"{" + PRIVATE.encode())
    elif row == "differs":
        store, marker = case.state()
        case.restore((store, _canonical({**json.loads(marker), "export_number": 9})))
    else:
        case.restore(initial)
    before = _tree(tmp_path)
    read_bytes, open_file = Path.read_bytes, Path.open

    def denied(original):
        def call(self, *args, **kwargs):
            if fault == "unreadable" and self == path:
                raise PermissionError(PRIVATE)
            return original(self, *args, **kwargs)
        return call

    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "read_bytes", denied(read_bytes))
        blocked.setattr(Path, "open", denied(open_file))
        with _observe_files(blocked, case) as access:
            output = _refuse(case, capsys, code, number=2)
    assert not access.source_reads and not access.discovery
    assert _tree(tmp_path) == before
    lines = output.splitlines()
    assert lines[0] == code
    assert [line for line in lines if line.startswith("detail ")] == ([f"detail {detail}"] if detail else [])
    line, = (line for line in lines if line.startswith("marker "))
    assert line.startswith("marker - ") is (target == "marker")
    assert line.endswith(" store -") is (target == "store")
    assert len(lines) >= 3 + bool(detail) and "delet" not in output.casefold()
    assert (_EMPTY_STORE in output) is (target == "store")  # never advised over a store that can be read


def test_floor_keeps_the_history_of_a_failed_build(tmp_path, monkeypatch, capsys):
    """An older pair with the same export number and another history is a rollback."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    initial = case.state()
    _fail_build(case, capsys, monkeypatch)
    case.restore(initial)
    policy = case.policy()
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    case.store.reserve_export(policy, 1)
    _only_remaining(case)
    _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)


def test_floor_follows_a_decision_seen_by_a_later_run(tmp_path, monkeypatch, capsys):
    """After a run accepted an added decision, the pair without it is a rollback."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    older = case.state()
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    _only_remaining(case)
    _expect(case, capsys, 0, "OK", number=2)
    assert case.journal_record()["held"] == [REMOVED]
    case.restore(older)
    output = _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=3)
    assert "detail rollback" in output.splitlines()


def test_lost_journal_is_not_a_new_folder(tmp_path, monkeypatch, capsys):
    """A used pair without its journal publishes nothing."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _fail_build(case, capsys, monkeypatch)
    case.journal.unlink()
    before = _tree(tmp_path)
    _refuse(case, capsys, "JOURNAL_MISSING", number=2)
    assert _tree(tmp_path) == before


def test_floor_reaches_the_number_before_the_install(tmp_path, monkeypatch, capsys):
    """A run cut before its install leaves the floor at its number."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    _fail_build(case, capsys, monkeypatch, number=3)
    history = json.loads(case.state()[0])["history"]
    assert case.journal.read_bytes() == _journal(3, 0, history)
    output = _expect(case, capsys, 0, "OK", number=4)
    _marker_line(case, output)
    _published(case, expected, number=4)


def test_refused_run_stores_what_it_saw(tmp_path, monkeypatch, capsys):
    """A refused run records a later withdrawal as seen and leaves the floor and held."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    accepted = case.journal_record()
    marker = case.state()[1]
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    case.restore((case.state()[0], marker))
    _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal_record() == {**accepted, "seen": [REMOVED]}
    assert not case.public.exists()


def test_reinstatements_take_one_approval_file_each(tmp_path, monkeypatch, capsys):
    """Every file directly in controls/approvals is one approval record."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    policy = case.policy()
    folder = case.controls / "approvals"
    folder.mkdir()
    rules = {"revision": 1, "digest": _sha(policy.rule_data)}
    paths = []
    for index, (ident, revision) in enumerate(((REMOVED, 1), (TARGET, 3))):
        case.store.set_decision(policy, ident, grade="general", withdrawn=True,
                                approvals=[path.read_bytes() for path in paths])
        record = _canonical({
            "approval_version": "ha-1", "id": ident, "policy_revision": revision,
            "previous": {"grade": "general", "withdrawn": True, "eligible": False},
            "proposed": {"grade": "general", "withdrawn": False, "eligible": True},
            "previous_rule": rules, "proposed_rule": rules,
        })
        paths.append(folder / f"invented-{index}.json")
        paths[-1].write_bytes(record)
        case.store.set_decision(policy, ident, grade="general",
                                approvals=[path.read_bytes() for path in paths])
    extra = tuple(value for path in paths for value in ("--approval", str(path)))
    output = _refuse(case, capsys, "APPROVAL_REQUIRED", extra=extra[:2])
    assert output.splitlines() == ["APPROVAL_REQUIRED", _BLOCKED]
    _expect(case, capsys, 0, "OK", extra=extra)
    _published(case, expected, revision=4)


@pytest.mark.parametrize("change", [
    {"journal_version": "hj-2"}, {"extra": []}, {"held": ["b", "a"]}, {"seen": ["a", "a"]}, {"pending": [1]},
    {"held": [""]}, {"floor": {}}, {"floor.export_number": -1}, {"floor.history_length": True},
    {"floor.history_digest": "0" * 63}, {"spaced": True},
])
def test_journal_of_another_shape_is_damaged(change, tmp_path, monkeypatch, capsys):
    """Only the exact canonical record is read as a journal."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    case.accept()
    record = case.journal_record()
    for key, value in change.items():
        place, _, field = key.partition(".")
        if field:
            record[place][field] = value
        elif place != "spaced":
            record[place] = value
    data = json.dumps(record).encode() if "spaced" in change else _canonical(record)
    case.journal.write_bytes(data)
    _refuse(case, capsys, "JOURNAL_INVALID")
    assert case.journal.read_bytes() == data


@pytest.mark.parametrize("when", ["accept", "install"])
def test_unwritable_journal_stops_before_the_install(when, tmp_path, monkeypatch, capsys):
    """A refused journal write ends the run; only step 9 has spent a number."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    replace, writes = os.replace, []

    def cut_journal_write(source, target):
        if target == case.journal:
            writes.append(target)
            if len(writes) == (1 if when == "accept" else 2):
                raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", cut_journal_write)
        output = _refuse(case, capsys, "JOURNAL_UNWRITABLE")
    _marker_line(case, output)
    assert json.loads(case.state()[0])["export_number"] == (0 if when == "accept" else 1)
    assert list(case.publication_root.glob(".hermes-*.json")) == ([] if when == "accept" else [case.journal])


def test_accepted_run_records_a_pending_id_that_the_store_lacks(tmp_path, monkeypatch, capsys):
    """Pending drops what the store holds, records the rest and then holds both."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    policy = case.policy()
    case.journal.write_bytes(_journal(0, 0, [], pending=[CITING, REMOVED]))
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    expected = _inventory([TARGET])
    case.paths["inventory"].write_bytes(expected)
    _expect(case, capsys, 0, "OK")
    _published(case, expected, revision=2, withheld=2)
    record = case.journal_record()
    assert record["pending"] == [] and record["held"] == [CITING, REMOVED]


def _line(case):
    record = json.loads(case.paths["marker"].read_bytes())
    history = json.loads(case.paths["store"].read_bytes())["history"]
    return f"marker {record['export_number']}:{record['policy_revision']} store {_sha(_canonical(history))}"


def test_empty_decision_id_never_reaches_the_journal(tmp_path, monkeypatch, capsys):
    """An empty ID in a damaged history leaves the readable journal as it was."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    accepted, journal = case.state(), case.journal.read_bytes()
    record = json.loads(accepted[0])
    damaged = {**record["history"][-1], "decision": {"id": "", "grade": "general", "withdrawn": True}}
    case.restore((_json({**record, "history": [*record["history"], damaged]}), accepted[1]))
    _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal.read_bytes() == journal
    case.restore(accepted)
    _expect(case, capsys, 0, "OK", number=2)


def test_journal_write_refuses_what_its_parser_would_not_read(tmp_path, monkeypatch):
    """A readable journal is never replaced by an unreadable one."""
    import cognia.application.hermes_link_publication as publication

    path = tmp_path / "journal.json"
    good = publication.Journal(publication.Floor(0, 0, 0, _sha(b"[]")))
    assert publication.write(path, good)
    before = path.read_bytes()
    for held in ({""}, {PRIVATE * 9}):
        with monkeypatch.context() as small:
            small.setattr(publication, "READ_LIMIT", len(before) + 16, raising=False)
            assert not publication.write(path, publication.Journal(good.floor, held=frozenset(held)))
        assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_inspection_judges_one_read_of_the_store(tmp_path, monkeypatch, capsys):
    """A store restored between two reads cannot pass with the history of one and the marker of the other."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    older = case.state()
    _fail_build(case, capsys, monkeypatch)
    newer = case.state()
    case.restore((newer[0], older[1]))
    read_bytes, reads = Path.read_bytes, []

    def restored_after_first_read(path):
        data = read_bytes(path)
        if path == case.paths["store"]:
            reads.append(path)
            path.write_bytes(older[0])
        return data

    with monkeypatch.context() as fault:
        fault.setattr(Path, "read_bytes", restored_after_first_read)
        inspection = decisions.DecisionStore(case.paths["store"], case.paths["marker"]).inspect(())
    assert (inspection.state, len(reads)) == ("DIFFERS", 1)


def test_a_store_replaced_during_evaluation_is_kept(tmp_path, monkeypatch, capsys):
    """The pair is compared again after the policy is judged, right before it is written."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    older = case.state()
    _fail_build(case, capsys, monkeypatch)
    newer, journal = case.state(), case.journal.read_bytes()
    evaluate = decisions.DecisionStore._evaluate

    def replaced_during_evaluation(*args):
        case.paths["store"].write_bytes(older[0])
        return evaluate(*args)

    with monkeypatch.context() as fault:
        fault.setattr(decisions.DecisionStore, "_evaluate", staticmethod(replaced_during_evaluation))
        output = _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)
    assert "detail differs" in output.splitlines()
    assert case.state() == (older[0], newer[1]) and case.journal.read_bytes() == journal
    assert not case.public.exists()


def test_a_pair_restored_with_older_rules_after_the_gate_is_answered_as_changed(tmp_path, monkeypatch, capsys):
    """The refusal that the older rules cause does not hide that the pair on disk is another one."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _fail_build(case, capsys, monkeypatch)
    older, older_rules = case.state(), case.paths["grade-rules"].read_bytes()
    rules = json.loads(older_rules)
    for grade in rules["grades"]:
        grade["eligible"] = grade["name"] == "general"
    case.paths["grade-rules"].write_bytes(_json(rules))
    newer_revision = {"rule-revision": 2}
    with monkeypatch.context() as fault:
        fault.setattr(Path, "rename", lambda *args: (_ for _ in ()).throw(PermissionError(PRIVATE)))
        _refuse(case, capsys, "EXPORT_IO_REFUSED", number=2, **newer_revision)
    journal = case.journal.read_bytes()
    preflight = command._source_preflight

    def restored_after_the_gate(request):
        case.restore(older)
        case.paths["grade-rules"].write_bytes(older_rules)
        return preflight(request)

    with monkeypatch.context() as fault:
        fault.setattr(command, "_source_preflight", restored_after_the_gate)
        output = _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=3, **newer_revision)
    lines = output.splitlines()
    assert "detail differs" in lines and lines[-1] == command.publication.CHANGED
    assert case.state() == older and case.journal.read_bytes() == journal


@pytest.mark.parametrize("change", ["older", "missing"])
def test_reservation_needs_the_pair_the_gate_accepted(change, tmp_path, monkeypatch, capsys):
    """A pair that changed after the gate is not reserved from, and the floor stays."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    older = case.state()
    _fail_build(case, capsys, monkeypatch)
    journal = case.journal.read_bytes()
    select = command.select

    def changed_meanwhile(*args, **kwargs):
        if change == "older":
            case.restore(older)
        else:
            case.paths["store"].unlink()
        return select(*args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(command, "select", changed_meanwhile)
        output = _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)
    lines = output.splitlines()
    assert lines[1] == ("detail differs" if change == "older" else "detail record")
    assert lines[2].startswith("marker ") and len(lines) == 4
    assert case.journal.read_bytes() == journal
    if change == "older":
        assert case.state() == older


def test_a_pair_that_cannot_be_read_after_the_reservation_gets_no_floor(tmp_path, monkeypatch, capsys):
    """The floor is written only while the run can read the pair its reservation wrote."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    read = decisions._read

    def busy_after_reservation(path, *args, **kwargs):
        if path == case.paths["store"] and json.loads(path.read_bytes())["export_number"]:
            raise decisions.DecisionRefused("DECISION_UNREADABLE", "store")
        return read(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(decisions, "_read", busy_after_reservation)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED")
    assert output.splitlines()[1] == "detail record" and command.publication.CHANGED in output.splitlines()
    assert case.journal_record()["floor"]["export_number"] == 0 and not case.public.exists()
    _expect(case, capsys, 0, "OK", number=2)
    assert case.public.exists()


@pytest.mark.parametrize("fault", ["missing-folder", "denied"])
def test_approval_that_cannot_be_read_blocks_with_a_way_out(fault, tmp_path, monkeypatch, capsys):
    """An authorized approval path that is missing or denied is APPROVAL_REQUIRED."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    path = case.controls / "approvals" / "invented.json"
    if fault == "denied":
        path.parent.mkdir()
        path.write_bytes(b"{}")
    lstat = Path.lstat

    def denied(self):
        if fault == "denied" and self == path:
            raise PermissionError(PRIVATE)
        return lstat(self)

    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "lstat", denied)
        output = _refuse(case, capsys, "APPROVAL_REQUIRED", extra=("--approval", str(path)))
    assert output.splitlines() == ["APPROVAL_REQUIRED", _BLOCKED]
    assert not case.journal.exists()


def test_refused_run_says_when_the_journal_was_not_updated(tmp_path, monkeypatch, capsys):
    """A lost `seen` update keeps the gate's code and says to restore access first."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    journal, marker = case.journal.read_bytes(), case.state()[1]
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    case.restore((case.state()[0], marker))
    replace = os.replace

    def held_open(source, target):
        if target == case.journal:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    lines = output.splitlines()
    assert lines[:3] == ["RESTORE_UNCONFIRMED", "detail differs", _line(case)]
    assert lines[4:] == [("The publication journal could not be updated. "
                          "Restore access to it before anything is put back."), _RESTART]
    assert case.journal.read_bytes() == journal and not case.public.exists()


@pytest.mark.parametrize("first", ["G1", "G2"])
def test_the_first_matching_gate_row_answers(first, tmp_path, monkeypatch, capsys):
    """An unreadable record outranks an unreadable journal, which outranks a differing marker."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    store, marker = case.state()
    case.journal.unlink()
    case.journal.mkdir()  # A folder in its place cannot be read as a journal.
    if first == "G1":
        case.paths["store"].write_bytes(b"{")
        expected = ["RESTORE_UNCONFIRMED", "detail record", "marker 1:0 store -", _BLOCKED + _NO_COPY]
    else:
        case.restore((store, _canonical({**json.loads(marker), "export_number": 9})))
        expected = ["JOURNAL_UNREADABLE", _line(case),
                    ("Restore access to the publication journal and keep it where it is. If access cannot make it "
                     f"readable, keep it under another name and {_REPAIR}.")]
    assert _refuse(case, capsys, expected[0], number=2).splitlines() == expected


@pytest.mark.parametrize("lock, error, expected", [
    ("publication", ValueError("ROOT_BUSY"), ["EXPORT_BUSY", _BUSY]),
    ("publication", ValueError("ESCAPE_DENIED"),
     ["PATH_REFUSED", "Make the lock file of the publication folder a plain file again."]),
    ("publication", PermissionError(PRIVATE),
     ["EXPORT_IO_REFUSED", "Restore access to a plain lock file in the publication folder and run again."]),
    ("independent", PermissionError(PRIVATE),
     ["RESTORE_UNCONFIRMED", "detail record", "<marker>", "<blocked>",
      "Restore access to the store and marker folders and run again."]),
])
def test_only_a_busy_lock_is_answered_as_busy(lock, error, expected, tmp_path, monkeypatch, capsys):
    """Another lock failure has its own answer and way out."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    enter = command.RootLock.__enter__

    def failing(self):
        if self._root == case.root / lock:
            raise error
        return enter(self)

    with monkeypatch.context() as fault:
        fault.setattr(command.RootLock, "__enter__", failing)
        output = _refuse(case, capsys, expected[0])
    known = {"<marker>": _line(case), "<blocked>": _BLOCKED}
    assert output.splitlines() == [known.get(line, line) for line in expected]


_RESTART = "A session that observed withdrawal stays closed and must restart. Text already delivered cannot be recalled."


def _retired(case):
    """The folders set aside from the serving name."""
    place = case.publication_root / ".hermes-retired-serving"
    return sorted(place.iterdir()) if place.is_dir() else []


def test_a_newer_export_replaces_the_published_folder(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    first = _folder(case.public)
    output = _expect(case, capsys, 0, "OK", number=2)
    _published(case, expected, number=2)
    retired, = _retired(case)
    assert _folder(retired) == first
    assert len(retired.name) == 32 and set(retired.name) <= set("0123456789abcdef")
    assert output.splitlines() == ["OK", _line(case), _RESTART]


def test_a_replacement_that_cannot_set_the_folder_aside_keeps_it(tmp_path, monkeypatch, capsys):
    """A retired place that is not a folder refuses the replacement and leaves what is served."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    place = case.publication_root / ".hermes-retired-serving"
    place.write_bytes(b"invented")
    output = _refuse(case, capsys, "REPLACE_REFUSED", number=2)
    assert output.splitlines() == ["REPLACE_REFUSED", (
        "Close every program that uses the serving folder, or move .hermes-retired-serving aside, "
        "then run again with a higher export number.")]
    assert place.read_bytes() == b"invented" and not list(case.publication_root.glob(".hermes-stage-*"))
    place.unlink()
    _expect(case, capsys, 0, "OK", number=3)
    _published(case, expected, number=3)


def test_a_failed_install_after_the_folder_was_set_aside_says_so(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    expected = _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    rename = Path.rename

    def fail_the_install(source, target):
        if target == case.public:
            raise PermissionError(PRIVATE)
        return rename(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "rename", fail_the_install)
        output = _expect(case, capsys, 1, "EXPORT_IO_REFUSED", number=2)
    assert output.splitlines() == [
        "EXPORT_IO_REFUSED", "Nothing is served now.",
        ("The export could not be written. Free space or restore write access at the publication folder, "
         "then run again with an export number of at least 3."), _RESTART]
    assert not case.public.exists() and len(_retired(case)) == 1
    _expect(case, capsys, 0, "OK", number=3)
    _published(case, expected, number=3)


def _link(path, target, *, folder=False):
    """A symbolic link at `path`, or a junction for a folder where Windows allows only that."""
    if folder and os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(path))
        return
    try:
        path.symlink_to(target, target_is_directory=folder)
    except OSError:
        pytest.skip("symbolic links unavailable on this platform")


def _served_then_withdrawn(tmp_path, monkeypatch, capsys):
    """A published folder that serves REMOVED, which the store then withdraws."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    case.before_withdrawal, case.served = case.state(), _folder(case.public)
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    case.remaining = _only_remaining(case)
    return case


def _assert_retired(case, output):
    assert not case.public.exists()
    retired, = _retired(case)
    assert _folder(retired) == case.served
    assert output.splitlines()[-1] == _RESTART


@pytest.mark.parametrize("refusal,code", [
    ("differs", "RESTORE_UNCONFIRMED"), ("journal-lost", "JOURNAL_MISSING"),
    ("journal-damaged", "JOURNAL_INVALID"), ("approval", "APPROVAL_REQUIRED"),
    ("source-list", "SOURCE_LIST_UNREADABLE"), ("number", "EXPORT_NUMBER_NOT_INCREASING"),
    ("role", "PATH_REFUSED"), ("rule-revision", "DECISION_INVALID"),
])
def test_a_withdrawn_entry_leaves_the_serving_name_under_a_refusal(refusal, code, tmp_path, monkeypatch, capsys):
    """Retirement waits neither for the gate nor for the build, and precedes any source access."""
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    number, overrides, extra = 2, {}, ()
    if refusal == "differs":
        case.restore((case.state()[0], case.before_withdrawal[1]))
    elif refusal == "journal-lost":
        case.journal.unlink()
    elif refusal == "journal-damaged":
        case.journal.write_bytes(b"{")
    elif refusal == "approval":
        extra = ("--approval", str(case.controls / "approval.json"))
    elif refusal == "source-list":
        case.paths["source-list"].unlink()
    elif refusal == "number":
        number = 1
    elif refusal == "role":
        forms = case.paths["forms"]
        forms.unlink()
        forms.mkdir()
    else:
        overrides = {"rule-revision": -1}
    with _observe_files(monkeypatch, case) as access:
        output = _expect(case, capsys, 1, code, number=number, extra=extra, **overrides)
    assert not access.discovery and not access.source_reads
    _assert_retired(case, output)


@pytest.mark.parametrize("fault,code,detail", [
    ("marker-folder-absent", "RESTORE_UNCONFIRMED", "marker"),
    ("marker-folder-linked", "RESTORE_UNCONFIRMED", "marker"),
    ("marker-linked", "RESTORE_UNCONFIRMED", "marker"),
    ("marker-hard-linked", "RESTORE_UNCONFIRMED", "marker"),
    ("store-linked", "RESTORE_UNCONFIRMED", "record"),
    ("store-lock", "RESTORE_UNCONFIRMED", "record"),
    ("marker-lock", "RESTORE_UNCONFIRMED", "record"),
    ("journal-linked", "JOURNAL_UNREADABLE", None),
])
def test_a_fault_in_the_pair_or_journal_still_retires(fault, code, detail, tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    independent = case.paths["marker"].parent
    aside = case.root / "invented-aside"
    if fault.startswith("marker-folder"):
        independent.rename(aside)
        if fault.endswith("linked"):
            _link(independent, aside, folder=True)
    elif fault.endswith("-lock"):
        lock = (case.controls if fault == "store-lock" else independent) / ".portable.lock"
        lock.unlink(missing_ok=True)
        lock.mkdir()
    else:
        path = case.journal if fault == "journal-linked" else case.paths[fault.split("-")[0]]
        if fault == "store-linked":
            case.accept()  # an unreadable store tells nothing; the journal alone holds the withdrawal
        data = path.read_bytes()
        path.rename(aside)
        if fault.endswith("hard-linked"):
            os.link(aside, path)
        else:
            _link(path, aside)
    output = _expect(case, capsys, 1, code, number=2)
    lines = output.splitlines()
    if detail is not None:
        way_out = _BLOCKED + _NO_COPY if fault == "store-linked" else _BLOCKED
        assert lines[:2] == [code, f"detail {detail}"] and way_out in lines
    unlockable = fault.endswith("-lock") or fault.startswith("marker-folder")
    assert ("Restore access to the store and marker folders and run again." in lines) == unlockable
    _assert_retired(case, output)
    if fault.endswith(("-linked", "hard-linked")) and not fault.startswith("marker-folder"):
        assert aside.read_bytes() == data and (path.is_symlink() or path.stat().st_nlink == 2)


def test_a_junction_at_the_serving_name_is_set_aside_itself(tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    target = case.root / "invented-target"
    case.public.rename(target)
    _link(case.public, target, folder=True)
    case.paths["source-list"].unlink()
    _expect(case, capsys, 1, "SOURCE_LIST_UNREADABLE", number=2)
    retired, = _retired(case)
    assert not os.path.lexists(case.public) and _folder(target) == case.served
    assert os.path.samefile(retired, target) and os.path.lexists(retired)


@pytest.mark.parametrize("damage", ["export", "allowlist", "listed-only", "unlisted-entry"])
def test_a_folder_that_is_not_certainly_clean_is_retired(damage, tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    if damage == "export":
        (case.public / "export.jsonl").write_bytes(b"invented\n")
    elif damage == "allowlist":
        (case.public / "allowlist.json").unlink()
    elif damage == "unlisted-entry":  # the text is still in the folder, only the list no longer names it
        allowlist = case.public / "allowlist.json"
        record = json.loads(allowlist.read_bytes())
        allowlist.write_bytes(_json({**record, "ids": [ident for ident in record["ids"] if ident != REMOVED]}))
    else:
        _expect(case, capsys, 0, "OK", number=2)
        allowlist = case.public / "allowlist.json"
        record = json.loads(allowlist.read_bytes())
        allowlist.write_bytes(_json({**record, "ids": [*record["ids"], REMOVED]}))
    served = _folder(case.public)
    case.paths["source-list"].unlink()
    _expect(case, capsys, 1, "SOURCE_LIST_UNREADABLE", number=3)
    assert not case.public.exists() and served in [_folder(entry) for entry in _retired(case)]


def test_a_folder_clean_of_the_withdrawn_entry_stays(tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    _expect(case, capsys, 0, "OK", number=2)
    served = _folder(case.public)
    case.paths["source-list"].unlink()
    output = _expect(case, capsys, 1, "SOURCE_LIST_UNREADABLE", number=3)
    assert _folder(case.public) == served and _RESTART not in output


_STILL = ("Close every program that uses the serving folder, or move .hermes-retired-serving aside, "
          "then run again.")


def _block_retirement(case):
    place = case.publication_root / ".hermes-retired-serving"
    place.write_bytes(b"invented")
    return place


def _hold_open(monkeypatch, case):
    """Refuse the rename of the serving folder alone, as an open handle does on Windows."""
    rename = Path.rename

    def held(source, target):
        if source == case.public:
            raise PermissionError(PRIVATE)
        return rename(source, target)

    monkeypatch.setattr(Path, "rename", held)


@pytest.mark.parametrize("block", ["place-is-a-file", "folder-held-open"])
@pytest.mark.parametrize("gate", ["passed", "refused"])
def test_a_folder_that_cannot_be_retired_overrides_the_code(gate, block, tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    if gate == "refused":
        case.restore((case.state()[0], case.before_withdrawal[1]))
    with monkeypatch.context() as fault:
        if block == "folder-held-open":
            _hold_open(fault, case)
        else:
            place = _block_retirement(case)
        output = _refuse(case, capsys, "WITHDRAWAL_STILL_SERVING", number=2)
    assert output.splitlines() == ["WITHDRAWAL_STILL_SERVING", _STILL]
    assert _folder(case.public) == case.served
    if block == "place-is-a-file":
        place.unlink()
    _expect(case, capsys, 0 if gate == "passed" else 1,
            "OK" if gate == "passed" else "RESTORE_UNCONFIRMED", number=2)
    assert case.served in [_folder(entry) for entry in _retired(case)]


def test_an_older_pair_does_not_keep_what_the_journal_held(tmp_path, monkeypatch, capsys):
    """An accepted withdrawal stays known when the folder could not be retired and the pair goes back."""
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    place = _block_retirement(case)
    _refuse(case, capsys, "WITHDRAWAL_STILL_SERVING", number=2)
    place.unlink()
    case.restore(case.before_withdrawal)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert "detail rollback" in output.splitlines()
    _assert_retired(case, output)


def test_an_old_reinstatement_does_not_free_a_held_entry(tmp_path, monkeypatch, capsys):
    """A reinstatement in the older record says nothing about the withdrawal accepted after it."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    policy = case.policy()
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True)
    rules = {"revision": 1, "digest": _sha(policy.rule_data)}
    approval = case.controls / "approval.json"
    approval.write_bytes(_canonical({
        "approval_version": "ha-1", "id": REMOVED, "policy_revision": 1,
        "previous": {"grade": "general", "withdrawn": True, "eligible": False},
        "proposed": {"grade": "general", "withdrawn": False, "eligible": True},
        "previous_rule": rules, "proposed_rule": rules,
    }))
    approvals = [approval.read_bytes()]
    case.store.set_decision(policy, REMOVED, grade="general", approvals=approvals)
    extra = ("--approval", str(approval))
    _expect(case, capsys, 0, "OK", extra=extra)
    older, case.served = case.state(), _folder(case.public)
    case.store.set_decision(policy, REMOVED, grade="general", withdrawn=True, approvals=approvals)
    _only_remaining(case)
    place = _block_retirement(case)
    _refuse(case, capsys, "WITHDRAWAL_STILL_SERVING", number=2, extra=extra)
    place.unlink()
    case.restore(older)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2, extra=extra)
    _assert_retired(case, output)


def test_what_a_refused_run_saw_is_retired_later(tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    withdrawn = case.state()
    case.restore((withdrawn[0], case.before_withdrawal[1]))
    place = _block_retirement(case)
    _refuse(case, capsys, "WITHDRAWAL_STILL_SERVING", number=2)
    place.unlink()
    case.restore((case.before_withdrawal[0], withdrawn[1]))  # differs again, and holds nothing itself
    _assert_retired(case, _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2))


def test_a_pending_entry_is_retired_then_recorded(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    case.served = _folder(case.public)
    history = json.loads(case.state()[0])["history"]
    case.journal.write_bytes(_journal(1, 0, history, pending=[REMOVED]))
    expected = _only_remaining(case)
    output = _expect(case, capsys, 0, "OK", number=2)
    assert output.splitlines() == ["OK", _line(case), _RESTART]
    _published(case, expected, number=2, revision=1, withheld=1)
    assert _held(case) == {REMOVED} and case.journal_record()["pending"] == []
    assert case.served in [_folder(entry) for entry in _retired(case)]


@pytest.mark.parametrize("role", ["store", "marker"])
@pytest.mark.parametrize("kind", ["symbolic", "hard"])
def test_a_link_put_in_place_during_the_run_is_not_written_over(role, kind, tmp_path, monkeypatch, capsys):
    """A link to a byte-identical copy is refused right before the first replace."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    state, path, copy = case.state(), case.paths[role], case.root / "invented-copy"
    preflight = command._source_preflight

    def linked_after_the_gate(request):
        path.rename(copy)
        if kind == "hard":
            os.link(copy, path)
        else:
            _link(path, copy)
        return preflight(request)

    with monkeypatch.context() as fault:
        fault.setattr(command, "_source_preflight", linked_after_the_gate)
        output = _refuse(case, capsys, "RESTORE_UNCONFIRMED", number=2)
    lines = output.splitlines()
    assert lines[1] == f"detail {'record' if role == 'store' else 'marker'}"
    assert lines[-1] == command.publication.CHANGED
    assert path.is_symlink() if kind == "symbolic" else path.stat().st_nlink == 2
    assert case.state() == state and not case.public.exists()


def test_an_unwritable_journal_does_not_keep_a_withdrawn_entry_served(tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    journal, replace = case.journal.read_bytes(), os.replace

    def held_open(source, target):
        if target == case.journal:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        output = _expect(case, capsys, 1, "JOURNAL_UNWRITABLE", number=2)
    assert case.journal.read_bytes() == journal
    _assert_retired(case, output)


@pytest.mark.parametrize("held_open", [False, True])
@pytest.mark.parametrize("written", ["pair", "store"])
def test_a_withdrawal_found_at_the_reservation_is_retired(written, held_open, tmp_path, monkeypatch, capsys):
    """A pair that changed during the run is judged as a refused gate: seen, retired, then answered."""
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    withdrawn = case.state()
    if written == "store":
        withdrawn = (withdrawn[0], case.before_withdrawal[1])
    case.restore(case.before_withdrawal)
    preflight = command._source_preflight

    def changed_after_the_gate(request):
        case.restore(withdrawn)
        return preflight(request)

    with monkeypatch.context() as fault:
        fault.setattr(command, "_source_preflight", changed_after_the_gate)
        if held_open:
            _hold_open(fault, case)
        code = "WITHDRAWAL_STILL_SERVING" if held_open else "RESTORE_UNCONFIRMED"
        output = _expect(case, capsys, 1, code, number=2)
    assert case.state() == withdrawn and case.journal_record()["seen"] == [REMOVED]
    if held_open:
        assert output.splitlines() == [code, _STILL] and _folder(case.public) == case.served
    else:
        digest = _sha(_canonical(json.loads(withdrawn[0])["history"]))
        marker = json.loads(withdrawn[1])
        line = f"marker {marker['export_number']}:{marker['policy_revision']} store {digest}"
        assert output.splitlines() == [code, "detail differs", line, command.publication.CHANGED, _RESTART]
        _assert_retired(case, output)


@pytest.mark.parametrize("step", ["retirement", "replacement"])
def test_a_retired_place_that_is_a_link_is_not_used(step, tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    if step == "replacement":
        case.restore(case.before_withdrawal)
        case.paths["inventory"].write_bytes(_inventory([TARGET, CITING, REMOVED], CITATION, CITATION))
    target = case.root / "invented-elsewhere"
    target.mkdir()
    _link(case.publication_root / ".hermes-retired-serving", target, folder=True)
    code = "WITHDRAWAL_STILL_SERVING" if step == "retirement" else "REPLACE_REFUSED"
    _refuse(case, capsys, code, number=2)
    assert _folder(case.public) == case.served and not list(target.iterdir())


def test_the_restart_notice_is_said_once(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    write_handoff = command.report.write_handoff

    def appear(stage, **kwargs):
        write_handoff(stage, **kwargs)
        case.public.mkdir()

    monkeypatch.setattr(command.report, "write_handoff", appear)
    output = _expect(case, capsys, 0, "OK", number=2)
    assert len(_retired(case)) == 2 and output.splitlines().count(_RESTART) == 1


def _newer_journal(case, state):
    """A journal that an accepted run could have left for a later number of the pair in `state`."""
    record = json.loads(state[0])
    return _journal(record["export_number"] + 7, record["policy_revision"], record["history"], held=[REMOVED])


def _changed_lines(case, *after):
    import cognia.application.hermes_link_command as command

    return ["RESTORE_UNCONFIRMED", "detail differs", _line(case), command.publication.CHANGED, *after]


@pytest.mark.parametrize("restored", ["pair-and-journal", "journal"])
def test_a_journal_restored_during_the_run_keeps_its_floor(restored, tmp_path, monkeypatch, capsys):
    """The late refusal reads the journal again and lowers no floor it has not read."""
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    newer = case.state()
    journal = _newer_journal(case, newer)
    case.restore(case.before_withdrawal)
    case.paths["inventory"].write_bytes(_inventory([TARGET, CITING, REMOVED], CITATION, CITATION))
    preflight = command._source_preflight

    def restored_after_the_gate(request):
        if restored == "pair-and-journal":
            case.restore(newer)
        case.journal.write_bytes(journal)
        return preflight(request)

    with monkeypatch.context() as fault:
        fault.setattr(command, "_source_preflight", restored_after_the_gate)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal.read_bytes() == journal
    assert output.splitlines() == _changed_lines(case, _RESTART)
    _assert_retired(case, output)


def test_the_late_refusal_retires_what_the_gate_journal_named(tmp_path, monkeypatch, capsys):
    """The journal of the gate still counts when the fresh pair and a missing journal name nothing."""
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    preflight = command._source_preflight

    def all_gone_after_the_gate(request):
        retired, = _retired(case)
        retired.rename(case.public)  # the folder that serves the entry is back
        case.restore(case.before_withdrawal)
        case.journal.unlink()
        return preflight(request)

    with monkeypatch.context() as fault:
        fault.setattr(command, "_source_preflight", all_gone_after_the_gate)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert not case.journal.exists() and not case.public.exists()
    assert output.splitlines().count(_RESTART) == 1


@pytest.mark.parametrize("gate", ["passed", "refused"])
def test_a_journal_changed_under_the_gate_is_not_written_over(gate, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    journal = _newer_journal(case, case.state())
    if gate == "refused":
        case.restore((case.state()[0], case.before_withdrawal[1]))
    seam = "accept" if gate == "passed" else "observe"
    judge = getattr(command.publication, seam)

    def changed_meanwhile(*args):
        case.journal.write_bytes(journal)
        return judge(*args)

    with monkeypatch.context() as fault:
        fault.setattr(command.publication, seam, changed_meanwhile)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal.read_bytes() == journal
    if gate == "passed":
        assert output.splitlines() == _changed_lines(case, _RESTART)
    else:
        assert command.publication.NOT_UPDATED in output.splitlines()
    _assert_retired(case, output)


# Where a restore can land: the function it precedes, and for a write the place and its occurrence.
_POINTS = {
    "accept": ("accept", None), "step-3-staging": ("_write", ("journal", 1)),
    "observe": ("observe", None), "seen-staging": ("_write", ("journal", 1)),
    "preflight": ("_source_preflight", None), "reservation-staging": ("_write", ("marker", 1)),
    "step-9-staging": ("_write", ("journal", 2)),
}
_REFUSED_GATE = {"observe", "seen-staging"}


@pytest.mark.parametrize("files", ["pair-and-journal", "journal"])
@pytest.mark.parametrize("known_by", ["gate", "restored-journal"])
@pytest.mark.parametrize("point", _POINTS)
def test_files_restored_during_the_run_are_not_written_over(point, known_by, files, tmp_path, monkeypatch, capsys):
    """Every write compares all the run has read, and every ID any reading named leaves the serving name.

    "gate": the served folder holds an ID that only the first reading names. "restored-journal": it holds
    one that only the journal restored during the run names.
    """
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    number, named = 2, []
    if known_by == "restored-journal":
        served_history = json.loads(case.before_withdrawal[0])["history"]
        _expect(case, capsys, 0, "OK", number=2)
        floor = case.journal_record()["floor"]
        case.journal.write_bytes(_journal(1, floor["policy_revision"] - 1, served_history))
        number, named = 3, [TARGET]
    store = json.loads(case.state()[0])
    journal = _journal(store["export_number"] + 7, store["policy_revision"], store["history"], seen=named)
    if point in _REFUSED_GATE:
        case.restore((case.state()[0], case.before_withdrawal[1]))  # the gate refuses: the two differ
    seam, write = _POINTS[point]
    owner = {"accept": command.publication, "observe": command.publication,
             "_source_preflight": command, "_write": decisions}[seam]
    original, writes, restored = getattr(owner, seam), [], []
    pair = case.before_withdrawal if files == "pair-and-journal" else case.state()

    def restore():
        case.restore(pair)
        case.journal.write_bytes(journal)
        restored.append(True)

    def restoring(*args):
        if write is None:
            if not restored:
                restore()
            return original(*args)
        writes.append(args[0][0][2])
        if restored or (args[0][0][2], writes.count(write[0])) != write:
            return original(*args)
        fsync, staged = os.fsync, []

        def restore_once_staged(handle):
            fsync(handle)
            staged.append(handle)
            if len(staged) == len(args[0]):  # the last record of this write is on disk
                restore()

        with monkeypatch.context() as staging:
            staging.setattr(os, "fsync", restore_once_staged)
            return original(*args)

    with monkeypatch.context() as fault:
        fault.setattr(owner, seam, restoring)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=number)
    assert restored
    assert case.journal.read_bytes() == journal
    assert case.state() == pair
    assert not case.public.exists() and _RESTART in output.splitlines()
    lines = output.splitlines()
    if point in _REFUSED_GATE:
        assert command.publication._DIFFERS in lines and command.publication.NOT_UPDATED in lines
    else:
        assert command.publication.CHANGED in lines


@pytest.mark.parametrize("files", ["store", "pair-and-journal"])
def test_a_restore_between_the_two_replaces_is_not_written_over(files, tmp_path, monkeypatch, capsys):
    """Each replace is compared: what was restored survives, and the next run refuses the pair too."""
    import cognia.application.hermes_link_command as command

    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    store = json.loads(case.state()[0])
    journal = _journal(store["export_number"] + 7, store["policy_revision"], store["history"])
    replace, restored = os.replace, []

    def restored_after_the_marker(source, target):
        replace(source, target)
        if Path(target) == case.paths["marker"] and not restored:
            if files == "store":
                case.paths["store"].write_bytes(case.before_withdrawal[0])
            else:
                case.restore(case.before_withdrawal)
                case.journal.write_bytes(journal)
            restored.append(case.state())

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", restored_after_the_marker)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.state() == restored[0] and command.publication.CHANGED in output.splitlines()
    assert not case.public.exists()
    if files == "pair-and-journal":
        assert case.journal.read_bytes() == journal
    _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=3)
    assert case.state() == restored[0]


def test_files_restored_before_the_install_leave_nothing_installed(tmp_path, monkeypatch, capsys):
    """The comparison runs once more directly before the staged folder takes the serving name."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    _expect(case, capsys, 0, "OK")
    served, older = _folder(case.public), case.state()
    handoff = command.report.write_handoff

    def restored_after_staging(*args, **kwargs):
        handoff(*args, **kwargs)
        case.restore(older)

    with monkeypatch.context() as fault:
        fault.setattr(command.report, "write_handoff", restored_after_staging)
        output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert command.publication.CHANGED in output.splitlines()
    assert _folder(case.public) == served and case.state() == older


def _held(case):
    return set(decisions.held_ids(json.loads(case.paths["store"].read_bytes())["history"]))


def _numbers(case, role):
    record = json.loads(case.paths[role].read_bytes())
    return record["export_number"], record["policy_revision"]


def _confirmed(case):
    """What a person reads off the marker line."""
    export_number, revision = _numbers(case, "marker")
    return f"{export_number}:{revision}:{_sha(_canonical(json.loads(case.paths['store'].read_bytes())['history']))}"


def _repair(case, capsys, code=0, diagnostic="OK", confirmation=None, **kwargs):
    extra = ("--repair", confirmation or _confirmed(case))
    return _expect(case, capsys, code, diagnostic, number=None, extra=extra, **kwargs)


def _publish_remaining(case, capsys, *, number):
    """Publish without REMOVED, whatever policy revision the pair has reached."""
    expected = _only_remaining(case)
    _expect(case, capsys, 0, "OK", number=number)
    _published(case, expected, number=number, revision=_numbers(case, "store")[1], withheld=1)


_LARGE_RULES = 9 * 1024 * 1024  # spaces; in an event, hex makes such rules over 16 MiB


def _accepted(tmp_path, monkeypatch, capsys, padding=0):
    """An accepted publication of all three entries; `before` is its pair."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    case.expected = _seed_pair(case)
    case.paths["grade-rules"].write_bytes(case.paths["grade-rules"].read_bytes() + b" " * padding)
    case.initial = case.state()
    _expect(case, capsys, 0, "OK")
    case.before = case.state()
    case.served = _folder(case.public)
    return case


def _withdraw(case):
    case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True)
    case.withdrawn = case.state()


def _reinstate(case):
    """Reinstate REMOVED with its approval; returns the extra arguments that pass it."""
    policy = case.policy()
    revision = _numbers(case, "store")[1]
    rules = {"revision": 1, "digest": _sha(policy.rule_data)}
    approval = case.controls / "approval.json"
    approval.write_bytes(_canonical({
        "approval_version": "ha-1", "id": REMOVED, "policy_revision": revision,
        "previous": {"grade": "general", "withdrawn": True, "eligible": False},
        "proposed": {"grade": "general", "withdrawn": False, "eligible": True},
        "previous_rule": rules, "proposed_rule": rules,
    }))
    case.store.set_decision(policy, REMOVED, grade="general", approvals=[approval.read_bytes()])
    return ("--approval", str(approval))


def _seen_only(tmp_path, monkeypatch, capsys):
    """A refused run saw REMOVED withdrawn in a later store that the marker did not record."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    _withdraw(case)
    case.restore((case.withdrawn[0], case.before[1]))
    _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal_record()["seen"] == [REMOVED]
    return case


class _Cut(BaseException):
    pass


@pytest.mark.parametrize("kind", ["refused", "cut"])
@pytest.mark.parametrize("write", range(1, 8))
def test_a_repair_stopped_at_any_write_still_keeps_the_seen_entry_out(write, kind, tmp_path, monkeypatch, capsys):
    """Journal, marker, store, journal, marker, store, journal: the ID never returns to the export."""
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore((case.before[0], case.withdrawn[1]))
    replace, targets = os.replace, {case.journal, case.paths["marker"], case.paths["store"]}
    writes = []

    def stopped(source, target):
        if Path(target) in targets:
            writes.append(target)
            if len(writes) == write:
                raise PermissionError(PRIVATE) if kind == "refused" else _Cut
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", stopped)
        try:
            exit_code, output = case.run(capsys, number=None, extra=("--repair", _confirmed(case)))
        except _Cut:
            capsys.readouterr()
        else:
            assert exit_code == 1, output
    assert len(writes) >= write
    _only_remaining(case)
    exit_code, output = case.run(capsys, number=10)  # the person goes on without repeating the repair
    if exit_code:
        assert REMOVED not in (case.public / "export.jsonl").read_text("utf-8") if case.public.exists() else True
        _repair(case, capsys)
    _publish_remaining(case, capsys, number=11)
    assert _held(case) == {REMOVED}


def test_the_journal_keeps_what_was_seen_before_the_pair_changes(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore((case.before[0], case.withdrawn[1]))
    replace, pending = os.replace, []

    def watched(source, target):
        if Path(target) == case.paths["marker"] and not pending:
            pending.append(case.journal_record()["pending"])
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", watched)
        _repair(case, capsys)
    assert pending == [[REMOVED]]


def test_a_repair_whose_journal_write_is_refused_adopts_nothing(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore((case.before[0], case.withdrawn[1]))
    state, journal, replace = case.state(), case.journal.read_bytes(), os.replace
    retired, = _retired(case)
    retired.rename(case.public)  # the folder that serves the entry is back

    def held_open(source, target):
        if Path(target) == case.journal:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        output = _repair(case, capsys, 1, "JOURNAL_UNWRITABLE")
    assert case.state() == state and case.journal.read_bytes() == journal
    assert not case.public.exists() and output.splitlines()[-1] == _RESTART


def test_a_repair_of_an_older_store_takes_numbers_above_all_known(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.restore((case.initial[0], case.before[1]))  # the store is restored, the marker is kept
    output = _repair(case, capsys)
    revision = _numbers(case, "marker")[1]
    assert output.splitlines() == ["OK", _line(case), _REPAIRED]
    assert _numbers(case, "store") == _numbers(case, "marker") == (1, 1)
    history = json.loads(case.state()[0])["history"]
    assert [event["inventory"] for event in history] == [{}] and revision == 1
    assert case.journal.read_bytes() == _journal(1, 1, history)
    assert _folder(case.public) == case.served  # nothing it serves is withdrawn
    _expect(case, capsys, 0, "OK", number=2)
    _published(case, case.expected, number=2, revision=1)


@pytest.mark.parametrize("wrong", ["export-number", "revision", "store-numbers", "digest", "no-marker"])
def test_a_repair_without_the_exact_confirmation_changes_nothing(wrong, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.restore((case.initial[0], case.before[1]))
    export_number, revision, digest = _confirmed(case).split(":")
    if wrong == "export-number":
        export_number = "2"
    elif wrong == "revision":
        revision = "7"
    elif wrong == "store-numbers":
        export_number, revision = map(str, _numbers(case, "store"))
        assert (export_number, revision) != tuple(map(str, _numbers(case, "marker")))
    elif wrong == "digest":
        digest = _sha(_canonical(json.loads(case.before[0])["history"]))
    else:
        case.paths["marker"].unlink()
    before = _tree(tmp_path)
    code = "RESTORE_UNCONFIRMED"
    output = _repair(case, capsys, 1, code, confirmation=f"{export_number}:{revision}:{digest}")
    detail = "marker" if wrong == "no-marker" else "confirmation"
    assert output.splitlines()[:2] == [code, f"detail {detail}"]
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("value", ["1:0", "1::" + "0" * 64, ":0:" + "0" * 64, "1:0:" + "0" * 63,
                                   "-1:0:" + "0" * 64, "1:0:" + "0" * 64 + ":"])
def test_a_confirmation_of_another_shape_is_invalid_syntax(value, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    before = _tree(tmp_path)
    assert case.run(capsys, number=None, extra=(f"--repair={value}",)) == (2, _SYNTAX)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("number", [None, 2])
def test_exactly_one_command_is_given(number, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    extra = () if number is None else ("--repair", _confirmed(case))
    assert case.run(capsys, number=number, extra=extra) == (2, _SYNTAX)


def test_a_confirmation_cannot_be_used_twice(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.restore((case.initial[0], case.before[1]))
    used = _confirmed(case)
    _repair(case, capsys)
    repaired = case.state()
    case.restore((case.initial[0], repaired[1]))
    again = ":".join((*used.split(":")[:2], _confirmed(case).split(":")[2]))
    output = _repair(case, capsys, 1, "RESTORE_UNCONFIRMED", confirmation=again)
    assert "detail confirmation" in output.splitlines() and case.state() == (case.initial[0], repaired[1])


def test_a_repair_never_lowers_the_export_number(tmp_path, monkeypatch, capsys):
    """Store and marker are both old, the journal is newer: its numbers still count."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    _expect(case, capsys, 0, "OK", number=5)
    case.restore(case.initial)
    _repair(case, capsys)
    assert _numbers(case, "store") == (5, 1)
    _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=5)
    _expect(case, capsys, 0, "OK", number=6)


def test_store_and_marker_both_restored_old_keep_the_accepted_withdrawal(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    _withdraw(case)
    _publish_remaining(case, capsys, number=2)
    served = _folder(case.public)
    case.restore(case.initial)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=3)
    assert "detail rollback" in output.splitlines() and _folder(case.public) == served  # clean, so it stays
    _repair(case, capsys)
    assert _held(case) == {REMOVED} and _numbers(case, "store")[0] == 2
    assert case.journal_record()["held"] == [REMOVED] and case.journal_record()["pending"] == []
    _publish_remaining(case, capsys, number=3)


def test_a_store_folder_put_back_from_its_backup_is_repaired(tmp_path, monkeypatch, capsys):
    """The whole store folder is replaced by an older copy; the marker is kept."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    backup = case.root / "invented-backup"
    shutil.copytree(case.controls, backup, ignore=shutil.ignore_patterns(".portable.lock"))
    _withdraw(case)
    _publish_remaining(case, capsys, number=2)
    case.controls.rename(case.root / "invented-replaced")
    shutil.copytree(backup, case.controls)
    marker = case.state()[1]
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=3)
    assert "detail differs" in output.splitlines() and case.state()[1] == marker
    _repair(case, capsys)
    assert _held(case) == {REMOVED}
    _publish_remaining(case, capsys, number=3)


@pytest.mark.parametrize("other", ["older", "foreign"])
def test_a_refused_run_remembers_nothing_from_a_record_that_does_not_continue(other, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.restore(case.initial)
    if other == "foreign":
        _withdraw(case)
        case.restore((case.withdrawn[0], case.before[1]))
    else:
        case.restore((case.initial[0], case.before[1]))
    _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert case.journal_record()["seen"] == []
    case.restore(case.before)
    _expect(case, capsys, 0, "OK", number=2)
    assert _held(case) == set()


def test_an_open_entry_refuses_the_older_pair_until_a_repair_records_it(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore(case.before)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert "detail rollback" in output.splitlines()
    assert case.state() == case.before and case.journal_record()["seen"] == [REMOVED]
    _repair(case, capsys)
    assert _held(case) == {REMOVED}
    _publish_remaining(case, capsys, number=2)


def test_a_pair_that_records_the_seen_withdrawal_is_accepted(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore(case.withdrawn)
    _publish_remaining(case, capsys, number=2)
    assert case.journal_record()["seen"] == [] and case.journal_record()["held"] == [REMOVED]


def test_a_pair_that_reinstates_the_seen_entry_gets_no_withdrawal(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore(case.withdrawn)
    extra = _reinstate(case)
    _expect(case, capsys, 0, "OK", number=2, extra=extra)
    assert _held(case) == set() and case.journal_record()["seen"] == []
    _published(case, case.expected, number=2, revision=2)


def test_a_repair_keeps_what_only_a_refused_run_saw(tmp_path, monkeypatch, capsys):
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore((case.before[0], case.withdrawn[1]))
    _repair(case, capsys)
    assert _held(case) == {REMOVED}
    _publish_remaining(case, capsys, number=2)


def test_recording_moves_the_floor_to_the_new_pair(tmp_path, monkeypatch, capsys):
    """After the repair recorded it, the pair without the record is a rollback."""
    case = _seen_only(tmp_path, monkeypatch, capsys)
    case.restore((case.before[0], case.withdrawn[1]))
    _repair(case, capsys)
    record = json.loads(case.state()[0])
    assert case.journal.read_bytes() == _journal(
        record["export_number"], record["policy_revision"], record["history"], held=[REMOVED])
    case.paths["store"].write_bytes(_canonical(
        {**record, "policy_revision": record["policy_revision"] - 1, "history": record["history"][:-1]}))
    case.paths["marker"].write_bytes(_canonical({
        "marker_version": "hw-1", "export_number": record["export_number"],
        "policy_revision": record["policy_revision"] - 1,
        "history_digest": _sha(_canonical(record["history"][:-1]))}))
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert "detail rollback" in output.splitlines()


def test_a_pending_entry_that_the_record_reinstated_is_not_withdrawn_again(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    history = json.loads(case.state()[0])["history"]
    case.journal.write_bytes(_journal(1, 0, history, pending=[REMOVED]))
    _withdraw(case)
    extra = _reinstate(case)
    _expect(case, capsys, 0, "OK", number=2, extra=extra)
    assert _held(case) == set() and case.journal_record()["pending"] == []
    _published(case, case.expected, number=2, revision=2)


def test_an_empty_store_with_the_kept_marker_is_repaired(tmp_path, monkeypatch, capsys):
    """No store backup: the written step, then a repair that carries what the journal held."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    _withdraw(case)
    _publish_remaining(case, capsys, number=2)
    case.paths["store"].unlink()
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=3)
    assert _BLOCKED + _NO_COPY in output.splitlines()
    case.paths["store"].write_bytes(b'{"store_version":"hd-1","export_number":0,"policy_revision":0,"history":[]}')
    _repair(case, capsys)
    assert _held(case) == {REMOVED} and _numbers(case, "store")[0] == 2
    _publish_remaining(case, capsys, number=3)


@pytest.mark.parametrize("state", ["accepted", "new"])
def test_a_repair_with_nothing_to_repair_is_refused(state, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    if state == "accepted":
        case = _accepted(tmp_path, monkeypatch, capsys)
    else:
        case = _Case(tmp_path, monkeypatch, command)
        _seed_pair(case)
    before = _tree(tmp_path)
    output = _repair(case, capsys, 1, "NOTHING_TO_REPAIR")
    assert output.splitlines()[0] == "NOTHING_TO_REPAIR"
    assert output.splitlines()[-1] == "Run the ordinary command; it records what is still pending."
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("journal,code", [("damaged", "JOURNAL_INVALID"), ("lost", "JOURNAL_MISSING")])
def test_a_repair_rebuilds_a_damaged_or_lost_journal(journal, code, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    if journal == "lost":
        case.journal.unlink()
    else:
        case.journal.write_bytes(b"{")
    output = _expect(case, capsys, 1, code, number=2)
    assert any("run --repair E:R:D" in line for line in output.splitlines())
    _repair(case, capsys)
    _expect(case, capsys, 0, "OK", number=2)


def test_a_repair_cannot_pass_an_unreadable_journal(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.journal.unlink()
    case.journal.mkdir()
    before = _tree(tmp_path)
    output = _repair(case, capsys, 1, "JOURNAL_UNREADABLE")
    assert _tree(tmp_path) == before
    assert any("keep it under another name" in line and _REPAIR in line for line in output.splitlines())
    case.journal.rename(case.root / "invented-journal-aside")  # access could not make it readable
    _repair(case, capsys)


def test_a_withdrawal_that_the_store_refuses_writes_nothing(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    history = json.loads(case.state()[0])["history"]
    case.journal.write_bytes(_journal(1, 0, history, pending=[REMOVED]))

    def refused(*args, **kwargs):
        raise decisions.DecisionRefused("WITHDRAWAL_REFUSED", "new history")

    with monkeypatch.context() as fault:
        fault.setattr(decisions.DecisionStore, "withdraw", refused)
        output = _expect(case, capsys, 1, "WITHDRAWAL_REFUSED", number=2)
    assert output.splitlines()[1] == f"The store cannot record a withdrawal. Keep a copy of the store, then {_EMPTY_STORE}."
    assert case.state() == case.before and case.journal_record()["pending"] == [REMOVED]
    assert not case.public.exists()


@pytest.mark.parametrize("role", ["marker", "store"])
def test_a_refused_pair_write_of_a_repair_says_how_to_go_on(role, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.restore((case.initial[0], case.before[1]))
    replace = os.replace

    def held_open(source, target):
        if Path(target) == case.paths[role]:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        output = _repair(case, capsys, 1, "DECISION_UNWRITABLE")
    lines = output.splitlines()
    assert lines[1] == _line(case) and lines[2].endswith(_DIFFERS)
    _repair(case, capsys)


def _request(case, capsys, *ids, code=0, diagnostic="OK", extra=(), **kwargs):
    extra = (*(value for ident in ids for value in ("--withdraw", ident)), *extra)
    return _expect(case, capsys, code, diagnostic, number=None, extra=extra, **kwargs)


_NOT_STORED = "The withdrawal request is not stored. Repeat it once this is resolved."


def test_a_withdrawal_retires_then_records_without_a_build(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.paths["source-list"].unlink()
    with _observe_files(monkeypatch, case) as access:
        output = _request(case, capsys, REMOVED)
    assert not access.discovery and not access.source_reads
    assert output.splitlines() == ["OK", _line(case), _RESTART]
    _assert_retired(case, output)
    assert _held(case) == {REMOVED} and _numbers(case, "store") == (1, 1)
    record = json.loads(case.state()[0])
    assert record["history"][-1]["reservation"] is False and set(record["history"][-1]["inventory"]) == {REMOVED}
    assert case.journal.read_bytes() == _journal(1, 1, record["history"], held=[REMOVED])


def test_a_repeated_withdrawal_changes_neither_pair_nor_export(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    _request(case, capsys, REMOVED)
    _publish_remaining(case, capsys, number=2)
    served, state = _folder(case.public), case.state()
    output = _request(case, capsys, REMOVED, REMOVED)
    assert output.splitlines() == ["OK", _line(case)]
    assert case.state() == state and _folder(case.public) == served


def test_two_withdrawals_in_one_call(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    _request(case, capsys, REMOVED, CITING)
    assert _held(case) == {REMOVED, CITING} and _numbers(case, "store")[1] == 2
    assert case.journal_record()["pending"] == []


@pytest.mark.parametrize("ids", [("invented-unknown",), (REMOVED, "invented-unknown"), ("",)])
def test_an_unknown_id_stores_nothing(ids, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    state, journal = case.state(), case.journal.read_bytes()
    output = _request(case, capsys, *ids, code=1, diagnostic="WITHDRAWAL_UNKNOWN")
    assert output.splitlines()[:2] == ["WITHDRAWAL_UNKNOWN", (
        "An ID is in neither the store history nor the journal, so none was stored. Check the IDs and run again.")]
    assert case.state() == state and case.journal.read_bytes() == journal
    assert case.public.exists() is (REMOVED not in ids)  # what was asked leaves the folder all the same


def test_an_unknown_id_does_not_keep_stored_work_waiting(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    history = json.loads(case.state()[0])["history"]
    case.journal.write_bytes(_journal(1, 0, history, pending=[REMOVED]))
    _request(case, capsys, "invented-unknown", code=1, diagnostic="WITHDRAWAL_UNKNOWN")
    assert _held(case) == {REMOVED} and case.journal_record()["pending"] == []


@pytest.mark.parametrize("kind", ["refused", "cut"])
@pytest.mark.parametrize("step", ["journal", "retirement", "marker", "store", "floor"])
def test_a_withdrawal_stopped_at_any_step_still_keeps_the_entry_out(step, kind, tmp_path, monkeypatch, capsys):
    """Steps 3 to 6: once the journal holds the request, no later publication serves the ID."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    replace, rename, stopped = os.replace, Path.rename, []
    wanted = {"journal": (case.journal, 1), "marker": (case.paths["marker"], 1),
              "store": (case.paths["store"], 1), "floor": (case.journal, 2)}
    writes = []

    def stop():
        stopped.append(True)
        raise PermissionError(PRIVATE) if kind == "refused" else _Cut

    def replacing(source, target):
        if step != "retirement":
            path, occurrence = wanted[step]
            writes.append(Path(target))
            if Path(target) == path and writes.count(path) == occurrence and not stopped:
                stop()
        return replace(source, target)

    def renaming(source, target):
        if step == "retirement" and source == case.public and not stopped:
            stop()
        return rename(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", replacing)
        fault.setattr(Path, "rename", renaming)
        try:
            exit_code, output = case.run(capsys, number=None, extra=("--withdraw", REMOVED))
        except _Cut:
            capsys.readouterr()
        else:
            assert exit_code == 1, output
    assert stopped
    if step == "journal":  # the request is not stored: only repeating it helps
        _request(case, capsys, REMOVED)
    _only_remaining(case)
    exit_code, output = case.run(capsys, number=2)
    if exit_code:
        assert not case.public.exists() or REMOVED not in (case.public / "export.jsonl").read_text("utf-8")
        _repair(case, capsys)
        _publish_remaining(case, capsys, number=3)
    else:
        _published(case, case.paths["inventory"].read_bytes(), number=2, revision=_numbers(case, "store")[1],
                   withheld=1)
    assert _held(case) == {REMOVED}


def test_a_refused_retirement_leaves_the_pair(tmp_path, monkeypatch, capsys):
    """The ID is recorded only once the served folder cannot give it."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    with monkeypatch.context() as fault:
        _hold_open(fault, case)
        output = _request(case, capsys, REMOVED, code=1, diagnostic="WITHDRAWAL_STILL_SERVING")
    assert output.splitlines() == ["WITHDRAWAL_STILL_SERVING", _STILL]
    assert case.state() == case.before and case.journal_record()["pending"] == [REMOVED]


@pytest.mark.parametrize("fault", ["damaged-journal", "unwritable-journal", "differs"])
def test_requested_ids_retire_though_the_request_cannot_be_stored(fault, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    replace = os.replace
    code = "JOURNAL_UNWRITABLE"
    if fault == "damaged-journal":
        case.journal.write_bytes(b"{")
        code = "JOURNAL_INVALID"
    elif fault == "differs":
        case.restore((case.initial[0], case.before[1]))
        code = "RESTORE_UNCONFIRMED"
    journal, state = case.journal.read_bytes(), case.state()

    def held_open(source, target):
        if fault == "unwritable-journal" and Path(target) == case.journal:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as blocked:
        blocked.setattr(os, "replace", held_open)
        output = _request(case, capsys, REMOVED, code=1, diagnostic=code)
    assert _NOT_STORED in output.splitlines()
    assert case.journal.read_bytes() == journal and case.state() == state
    _assert_retired(case, output)


def test_a_withdrawal_before_anything_was_recorded_is_unknown(tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    state = case.state()
    _request(case, capsys, REMOVED, code=1, diagnostic="WITHDRAWAL_UNKNOWN")
    assert case.state() == state


def test_an_id_that_only_the_journal_knows_gets_the_rules_of_the_run(tmp_path, monkeypatch, capsys):
    """An empty history: the ID has no grade, so the strictest one of the run's rules."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    case.journal.write_bytes(_journal(0, 0, [], pending=[REMOVED]))
    _request(case, capsys, REMOVED)
    event, = json.loads(case.state()[0])["history"]
    assert event["decision"] == {"id": REMOVED, "grade": "sensitive", "withdrawn": True}
    assert event["rule_data"] == case.paths["grade-rules"].read_bytes().hex()


@pytest.mark.parametrize("other", [("--repair", "1:0:" + "0" * 64), ("--export-number", "2")])
def test_a_withdrawal_runs_alone(other, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    before = _tree(tmp_path)
    extra = ("--withdraw", REMOVED, *other)
    assert case.run(capsys, number=None, extra=extra) == (2, _SYNTAX)
    assert _tree(tmp_path) == before


_LIMIT = 10**18 - 1  # the largest export number and policy revision that --repair reads


def _edit(path, **fields):
    record = {**json.loads(path.read_bytes()), **fields}
    path.write_bytes(_canonical({key: value for key, value in record.items() if value is not None}))


@pytest.mark.parametrize("after", ["first-publication", "withdrawal"])
def test_a_marker_that_lost_its_digest_is_not_repaired_over(after, tmp_path, monkeypatch, capsys):
    """Only the virgin marker, export number 0 and policy revision 0, has no digest."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    if after == "withdrawal":
        _request(case, capsys, REMOVED)
    _edit(case.paths["marker"], history_digest=None)
    state = case.state()
    output = _repair(case, capsys, 1, "RESTORE_UNCONFIRMED")
    assert "detail marker" in output.splitlines() and case.state() == state


def test_the_highest_export_number_survives_a_lost_journal(tmp_path, monkeypatch, capsys):
    """Whatever a run can print, --repair reads."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    state = case.state()
    _expect(case, capsys, 1, "DECISION_INVALID", number=_LIMIT + 1)
    assert case.state() == state
    _expect(case, capsys, 0, "OK", number=_LIMIT)
    case.journal.unlink()
    _expect(case, capsys, 1, "JOURNAL_MISSING", number=_LIMIT)
    _repair(case, capsys)
    output = _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=_LIMIT)
    assert "No higher export number exists." in output.splitlines()


@pytest.mark.parametrize("role", ["store", "marker"])
def test_a_stored_number_out_of_range_is_damage(role, tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    for name in ("store", "marker") if role == "store" else ("marker",):
        _edit(case.paths[name], export_number=_LIMIT + 1)
    state = case.state()
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=2)
    assert f"detail {'record' if role == 'store' else 'marker'}" in output.splitlines()
    assert case.state() == state


def test_a_floor_revision_above_its_history_length_is_accepted(tmp_path, monkeypatch, capsys):
    """A repair states the revision it reaches, so a sound floor can hold more than its history counts."""
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    _edit(case.paths["marker"], policy_revision=10**12)
    _repair(case, capsys)
    _publish_remaining(case, capsys, number=2)
    floor = case.journal_record()["floor"]
    assert floor["policy_revision"] == 10**12 + 1 > floor["history_length"]
    _publish_remaining(case, capsys, number=3)


def _history(case):
    return json.loads(case.paths["store"].read_bytes())["history"]


def _repaired_by_one_event(case, capsys, *, floor=(0, 0), recorded=0):
    """--repair adds one event that reaches a revision above all three; the numbers then go on.

    `floor` is the journal's export number and policy revision; `recorded` counts the pending
    withdrawals that the same run writes after the repair.
    """
    history, marker, store = _history(case), _numbers(case, "marker"), _numbers(case, "store")
    confirmation = _confirmed(case)
    _repair(case, capsys, confirmation=confirmation)
    after = _history(case)
    reached = max(marker[1], store[1], floor[1]) + 1
    assert len(after) == len(history) + 1 + recorded and after[:len(history)] == history
    assert after[len(history)]["revision"] == reached
    spent = max(marker[0], store[0], floor[0])
    assert _numbers(case, "store") == _numbers(case, "marker") == (spent, reached + recorded)
    _repair(case, capsys, 1, "NOTHING_TO_REPAIR", confirmation=confirmation)
    _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=spent)
    _publish_remaining(case, capsys, number=spent + 1)


@pytest.mark.parametrize("journal", ["readable", "lost", "damaged"])
def test_a_marker_far_ahead_is_reached_by_one_event(journal, tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    if journal == "lost":
        case.journal.unlink()
    elif journal == "damaged":
        case.journal.write_bytes(b"{")
    _edit(case.paths["marker"], policy_revision=10**12)
    _repaired_by_one_event(case, capsys, floor=(1, 0) if journal == "readable" else (0, 0))


def test_a_floor_far_ahead_of_an_older_pair_is_reached_by_one_event(tmp_path, monkeypatch, capsys):
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    _edit(case.paths["marker"], policy_revision=10**12)
    _repair(case, capsys)
    floor = _numbers(case, "store")
    case.restore(case.before_withdrawal)
    _repaired_by_one_event(case, capsys, floor=floor, recorded=1)  # the journal's held entry
    assert _held(case) == {REMOVED}


def test_large_rules_and_several_revisions_are_reached_by_one_event(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys, padding=_LARGE_RULES)
    older = case.state()
    _request(case, capsys, REMOVED)
    case.store.set_decision(case.policy(), CITING, grade="internal")
    _only_remaining(case)
    _expect(case, capsys, 0, "OK", number=2)
    floor = _numbers(case, "store")
    assert floor[1] == 2
    case.restore(older)
    _repaired_by_one_event(case, capsys, floor=floor, recorded=1)


def test_a_backup_without_a_journal_never_leads_to_a_used_number(tmp_path, monkeypatch, capsys):
    """The store and the whole publication folder come from before the first publication; the marker stayed."""
    case = _accepted(tmp_path, monkeypatch, capsys, padding=_LARGE_RULES)
    marker = case.paths["marker"]
    _request(case, capsys, REMOVED)
    _publish_remaining(case, capsys, number=5)
    latest = marker.read_bytes()
    case.restore(case.initial)
    marker.write_bytes(latest)
    for entry in case.publication_root.iterdir():
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=5)
    assert _DIFFERS in output.splitlines() and marker.read_bytes() == latest
    printed = next(line.split() for line in output.splitlines() if line.startswith("marker "))
    assert _REPAIRED in _repair(case, capsys, confirmation=f"{printed[1]}:{printed[3]}").splitlines()
    _request(case, capsys, REMOVED, code=1, diagnostic="WITHDRAWAL_UNKNOWN")  # lost everywhere, as the line says
    source = json.loads(case.paths["source-list"].read_bytes())
    source["items"] = [row for row in source["items"] if row["id"] != REMOVED]
    case.pin(_json(source))
    (case.checkout / "notes" / f"{REMOVED}.txt").unlink()
    _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=5)
    _expect(case, capsys, 0, "OK", number=6)
    assert not any(REMOVED.encode() in _folder(case.public)[name] for name in ("allowlist.json", "export.jsonl"))


def test_an_older_journal_never_leads_to_an_older_marker(tmp_path, monkeypatch, capsys):
    """Only the journal from before a repair came back: the pair on disk is newer than every saved one."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    case.store.set_decision(case.policy(), CITING, grade="internal")
    _expect(case, capsys, 0, "OK", number=2)
    journal = case.journal.read_bytes()
    case.restore(case.before)
    _repair(case, capsys)
    _request(case, capsys, REMOVED)
    _publish_remaining(case, capsys, number=3)
    marker = _numbers(case, "marker")
    case.journal.write_bytes(journal)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=4)
    assert "detail rollback" in output.splitlines() and _ROLLBACK in output.splitlines()
    assert _numbers(case, "marker") == marker
    printed = next(line.split() for line in output.splitlines() if line.startswith("marker "))
    _repair(case, capsys, confirmation=f"{printed[1]}:{printed[3]}")
    _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=3)
    assert _held(case) == {REMOVED} and _numbers(case, "marker")[1] > marker[1]
    _publish_remaining(case, capsys, number=4)


def test_a_withdrawal_no_record_kept_is_asked_for_after_a_rollback_repair(tmp_path, monkeypatch, capsys):
    """Withdrawn directly in the store, then the pair of an older run was put back: the journal never saw it."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    _expect(case, capsys, 0, "OK", number=2)
    _withdraw(case)
    case.restore(case.before)
    output = _expect(case, capsys, 1, "RESTORE_UNCONFIRMED", number=3)
    assert "detail rollback" in output.splitlines()
    assert _ROLLBACK in output.splitlines()
    assert _REPAIRED in _repair(case, capsys).splitlines() and _held(case) == set()
    _request(case, capsys, REMOVED)
    _publish_remaining(case, capsys, number=3)
    assert not any(REMOVED.encode() in _folder(case.public)[name] for name in ("allowlist.json", "export.jsonl"))


def test_a_withdrawal_only_the_journal_knows_stays_out_after_the_repair(tmp_path, monkeypatch, capsys):
    """An older pair was put back; only the journal knows the withdrawal that was cut."""
    case = _accepted(tmp_path, monkeypatch, capsys, padding=_LARGE_RULES)
    case.store.set_decision(case.policy(), CITING, grade="internal")
    _expect(case, capsys, 0, "OK", number=2)
    newer, replace = case.state(), os.replace

    def held_open(source, target):
        if Path(target) == case.paths["marker"]:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        _request(case, capsys, REMOVED, code=1, diagnostic="DECISION_UNWRITABLE")
    assert case.journal_record()["pending"] == [REMOVED] and case.state() == newer
    case.restore(case.before)
    _repaired_by_one_event(case, capsys, floor=(2, 1), recorded=1)
    assert _held(case) == {REMOVED}


def test_a_revision_at_the_end_of_the_range_is_not_repaired(tmp_path, monkeypatch, capsys):
    """Only a damaged or hand-written file holds it."""
    case = _served_then_withdrawn(tmp_path, monkeypatch, capsys)
    _edit(case.paths["marker"], policy_revision=_LIMIT)
    state = case.state()
    output = _repair(case, capsys, 1, "RESTORE_UNCONFIRMED")
    lines = output.splitlines()
    assert "detail revision" in lines and _BLOCKED in lines and case.state() == state
    _assert_retired(case, output)


@pytest.mark.parametrize("name", sorted(READER_FILES))
def test_a_generated_file_gone_before_the_read_back_is_a_failed_write(name, tmp_path, monkeypatch, capsys):
    import cognia.application.hermes_link_command as command

    case = _accepted(tmp_path, monkeypatch, capsys)
    write = command.write

    def lose(stage, export):
        write(stage, export)
        (stage / name).unlink()

    monkeypatch.setattr(command, "write", lose)
    output = _expect(case, capsys, 1, "EXPORT_IO_REFUSED", number=2)
    assert output.splitlines() == [
        "EXPORT_IO_REFUSED",
        ("The export could not be written. Free space or restore write access at the publication folder, "
         "then run again with an export number of at least 3.")]


def test_a_repair_may_always_append_its_first_event(tmp_path, monkeypatch, capsys):
    """Rules that a publication accepted do not keep a lost journal from being rebuilt."""
    import cognia.application.hermes_link_command as command

    case = _Case(tmp_path, monkeypatch, command)
    _seed_pair(case)
    rules = case.paths["grade-rules"]
    rules.write_bytes(rules.read_bytes() + b" " * (9 * 1024 * 1024))  # in an event, hex makes it over 16 MiB
    _expect(case, capsys, 0, "OK")
    case.journal.unlink()
    _repair(case, capsys)


@pytest.mark.parametrize("command,role", [(c, r) for c in ("publish", "withdraw") for r in ("marker", "store")])
def test_a_refused_pair_write_says_what_is_on_disk(command, role, tmp_path, monkeypatch, capsys):
    """Nothing written: run again. Cut between the files: confirm and repair."""
    case = _accepted(tmp_path, monkeypatch, capsys)
    replace = os.replace

    def held_open(source, target):
        if Path(target) == case.paths[role]:
            raise PermissionError(PRIVATE)
        return replace(source, target)

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", held_open)
        if command == "publish":
            output = _expect(case, capsys, 1, "DECISION_UNWRITABLE", number=2)
        else:
            output = _request(case, capsys, REMOVED, code=1, diagnostic="DECISION_UNWRITABLE")
    lines = output.splitlines()
    assert _line(case) in lines
    way, = (line for line in lines if line.startswith("Restore write access"))
    assert (_REPAIR in way) is (role == "store") and ("run again" in way) is (role == "marker")


def test_a_number_that_is_too_low_names_the_next_one(tmp_path, monkeypatch, capsys):
    case = _accepted(tmp_path, monkeypatch, capsys)
    _expect(case, capsys, 0, "OK", number=5)
    output = _expect(case, capsys, 1, "EXPORT_NUMBER_NOT_INCREASING", number=3)
    assert "Use an export number of at least 6." in output.splitlines()


# ---- every refusal names a way out that works when followed literally -------


def _way_out_row(case, capsys, monkeypatch, row, fault):
    """Break what `row` names; give the files a copy holds, the first command and what restores access."""
    store, marker = case.paths["store"], case.paths["marker"]
    copies, command, release = {}, "publish", lambda: None
    if row.startswith(("withdraw-", "held-open")):
        command = "withdraw"
    else:  # the usual start: one entry withdrawn, the others published again
        _request(case, capsys, REMOVED)
        _publish_remaining(case, capsys, number=2)
    _only_remaining(case)

    def keep(*paths):
        copies.update({path: path.read_bytes() for path in paths})

    def refuse_replace(*targets):
        replace = os.replace

        def refused(source, target):
            if Path(target) in targets:
                raise PermissionError(PRIVATE)
            return replace(source, target)

        fault.setattr(os, "replace", refused)
        return fault.undo

    if row == "store-lost":
        keep(store)
        store.unlink()
    elif row == "store-damaged":
        keep(store)
        store.write_bytes(b"{")
    elif row == "store-does-not-replay":
        keep(store)
        _edit(store, policy_revision=7)
    elif row == "store-old":
        keep(store)
        store.write_bytes(case.initial[0])
    elif row == "pair-old":
        keep(store, marker)
        case.restore(case.initial)
    elif row in ("marker-lost", "marker-without-digest", "marker-too-far"):
        keep(marker)
        if row == "marker-lost":
            marker.unlink()
        elif row == "marker-without-digest":
            _edit(marker, history_digest=None)
        else:
            _edit(marker, policy_revision=10**12)
    elif row.startswith("journal-"):
        if row == "journal-lost":
            case.journal.unlink()
        elif row == "journal-damaged":
            case.journal.write_bytes(b"{")
        else:
            case.journal.unlink()
            case.journal.mkdir()
    elif row == "approval-not-passed":
        _withdraw(case)
        passed = _reinstate(case)
        case.store.set_decision(case.policy(), REMOVED, grade="general", withdrawn=True,
                                approvals=[(case.controls / "approval.json").read_bytes()])
        copies["approvals"] = passed
    elif row == "state-lock":
        lock = case.controls / ".portable.lock"
        lock.unlink(missing_ok=True)
        lock.mkdir()
        release = lock.rmdir
    elif row.endswith(("-marker-refused", "-store-cut")) and not row.startswith("repair"):
        release = refuse_replace(marker if "marker" in row else store)
    elif row == "repair-store-cut":
        store.write_bytes(case.initial[0])
        release = refuse_replace(store)
        command = "repair"
    elif row == "write-journal-refused":
        release = refuse_replace(case.journal)
    elif row == "withdraw-unrecordable":
        def refused(*args, **kwargs):
            raise decisions.DecisionRefused("WITHDRAWAL_REFUSED", "new history")

        fault.setattr(decisions.DecisionStore, "withdraw", refused)
        release = fault.undo  # once the store that the line names is written
    elif row == "stage-write-refused":
        def refused(*args, **kwargs):
            raise PermissionError(PRIVATE)

        fault.setattr(sys.modules["cognia.application.hermes_link_command"], "write", refused)
        release = fault.undo
    elif row == "install-refused":
        rename = Path.rename

        def refused(source, target):
            if target == case.public:
                raise PermissionError(PRIVATE)
            return rename(source, target)

        fault.setattr(Path, "rename", refused)
        release = fault.undo
    elif row == "held-open":
        _hold_open(fault, case)
        release = fault.undo
    else:
        path = case.paths[row]
        keep(path)
        path.write_bytes(b"{")
        if row == "source-list":
            path.unlink()
    return copies, command, release


@pytest.mark.parametrize("row,code,has_copy", [
    ("store-lost", "RESTORE_UNCONFIRMED", True),
    ("store-lost", "RESTORE_UNCONFIRMED", False),
    ("store-damaged", "RESTORE_UNCONFIRMED", False),
    ("store-does-not-replay", "RESTORE_UNCONFIRMED", False),
    ("store-old", "RESTORE_UNCONFIRMED", True),
    ("store-old", "RESTORE_UNCONFIRMED", False),
    ("pair-old", "RESTORE_UNCONFIRMED", True),
    ("pair-old", "RESTORE_UNCONFIRMED", False),
    ("marker-lost", "RESTORE_UNCONFIRMED", True),
    ("marker-without-digest", "RESTORE_UNCONFIRMED", True),
    ("marker-too-far", "RESTORE_UNCONFIRMED", False),
    ("journal-lost", "JOURNAL_MISSING", False),
    ("journal-damaged", "JOURNAL_INVALID", False),
    ("journal-directory", "JOURNAL_UNREADABLE", False),
    ("state-lock", "RESTORE_UNCONFIRMED", False),
    ("approval-not-passed", "APPROVAL_REQUIRED", True),
    ("publish-marker-refused", "DECISION_UNWRITABLE", False),
    ("publish-store-cut", "DECISION_UNWRITABLE", False),
    ("withdraw-marker-refused", "DECISION_UNWRITABLE", False),
    ("withdraw-store-cut", "DECISION_UNWRITABLE", False),
    ("repair-store-cut", "DECISION_UNWRITABLE", False),
    ("write-journal-refused", "JOURNAL_UNWRITABLE", False),
    ("withdraw-unrecordable", "WITHDRAWAL_REFUSED", False),
    ("held-open", "WITHDRAWAL_STILL_SERVING", False),
    ("source-list", "SOURCE_LIST_UNREADABLE", True),
    ("stage-write-refused", "EXPORT_IO_REFUSED", False),
    ("install-refused", "EXPORT_IO_REFUSED", False),
    ("grade-rules", "INPUT", True),
    ("inventory", "INVENTORY_COMPARISON_MISMATCH", True),
])
def test_every_refusal_names_a_way_out_that_works(row, code, has_copy, tmp_path, monkeypatch, capsys):
    """Only what the output says is done, until a publication answers OK without the withdrawn entry."""
    import cognia.application.hermes_link_command as command_module

    case = _accepted(tmp_path, monkeypatch, capsys)
    with monkeypatch.context() as fault:
        copies, command, release = _way_out_row(case, capsys, monkeypatch, row, fault)
        number, confirmation, seen = 3, _confirmed(case) if command == "repair" else None, []
        approvals = ()
        for _ in range(8):
            if command == "publish":
                exit_code, output = case.run(capsys, number=number, extra=approvals)
            elif command == "withdraw":
                exit_code, output = case.run(capsys, number=None, extra=("--withdraw", REMOVED))
            else:
                exit_code, output = case.run(capsys, number=None, extra=("--repair", confirmation))
            lines = output.splitlines()
            if exit_code == 0:
                if command == "publish":
                    break
                command = "publish"
                continue
            if not seen and code != "INPUT":
                assert lines[0] == code, output
            seen.append(lines[0])
            said = " ".join(lines[1:])
            printed = next((line.split() for line in lines if line.startswith("marker ")), None)
            if row in ("stage-write-refused", "install-refused"):  # the first line alone leads to OK
                assert len(seen) == 1, f"refused again after the instruction: {output}"
                assert "write access at the publication folder" in said, output
                assert f"an export number of at least {number + 1}." in said, output
                release()
                number += 1
                continue
            if "access" in said or "Close every program" in said:
                release()
            written = re.search(r"write (\{.*?\}) as the store", said)
            floor = re.search(r"at least ([0-9]+)", said)
            if floor:
                number = int(floor[1])
            elif "pass the required approvals" in said and "approvals" in copies:
                approvals = copies.pop("approvals")
            elif has_copy and copies and ("cop" in said or "Put " in said):
                for path, data in copies.items():
                    path.write_bytes(data)
                copies, command = {}, "publish"
            elif written:
                case.paths["store"].write_bytes(written[1].encode("ascii"))
                release()
                command = "publish"  # "run again"
            elif "--repair" in said and printed and printed[1] != "-" and printed[3] != "-":
                if "under another name" in said:
                    if seen.count(lines[0]) < 2:
                        continue  # first restore access, as the line says
                    case.journal.rename(case.root / "invented-journal-aside")
                command, confirmation = "repair", f"{printed[1]}:{printed[3]}"
            else:
                assert "run again" in said.casefold(), f"no way out in: {output}"
        else:
            pytest.fail(f"no end: {seen}")
    assert seen, "the row did not refuse"
    assert not case.public.exists() or command_module._clean(case.public, frozenset({REMOVED}))
    assert case.public.exists()
