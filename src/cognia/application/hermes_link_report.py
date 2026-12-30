"""Serialize the public audit receipt and bind it to the staged export."""

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from cognia.application.hermes_link_audit import AuditedExport
from cognia.application.hermes_link_decisions import DecisionResult
from cognia.application.hermes_link_source import strict_json


INPUT_KEYS = ("source_list", "forms", "grade_rules", "locator_rules")
HANDOFF_FILES = MappingProxyType({
    "snapshot_sha256": "export.jsonl",
    "allowlist_sha256": "allowlist.json",
    "audit_receipt_sha256": "audit-report",
})


class ReportRefused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _encode(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n").encode()


def build_report(
    audited: AuditedExport, *, source: str, commit: str, inputs: Mapping[str, bytes],
    source_list_sha256: str | None = None,
) -> bytes:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", source) or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit):
        raise ReportRefused("REPORT_BINDING_MISMATCH")
    input_digests = {key: sha256(inputs[key]) for key in INPUT_KEYS if key != "source_list"}
    input_digests["source_list"] = source_list_sha256 if source_list_sha256 is not None else sha256(inputs["source_list"])
    return _encode({
        "binding": {
            "source": source,
            "commit": commit,
            "snapshot_sha256": sha256(audited.export.snapshot),
            "allowlist_sha256": sha256(audited.export.allowlist),
            "input_sha256": input_digests,
        },
        "rounds": audited.rounds,
        "withheld_counts": dict(audited.withheld_counts),
        "notes": [
            {"id": item.id, "code": note.code, "place": note.place}
            for item in audited.items for note in audited.notes.get(item.id, ())
            if note.code == "equivalent_spelling" and type(note.place) is int and note.place > 0
        ],
    })


def verify_report(evidence: bytes, expected: bytes) -> None:
    try:
        if _encode(strict_json(evidence)) == expected:
            return
    except (ValueError, RecursionError):
        pass
    raise ReportRefused("REPORT_BINDING_MISMATCH")


def write_handoff(folder: Path, *, commit: str, decision: DecisionResult) -> None:
    handoff = {
        "export_number": decision.export_number,
        "policy_revision": str(decision.policy_revision),
        "commit": commit,
        **{key: sha256((folder / name).read_bytes()) for key, name in HANDOFF_FILES.items()},
    }
    with (folder / "handoff.json").open("xb") as stream:
        stream.write(_encode(handoff))
