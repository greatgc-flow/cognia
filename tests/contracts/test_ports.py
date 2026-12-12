from contextlib import closing
from dataclasses import fields
from datetime import datetime
from importlib import import_module
import json
from pathlib import Path
import runpy
import sqlite3
from zipfile import ZipFile

import pytest

from cognia.contracts import cks, ports


ROOT = Path(__file__).resolve().parents[2]
ERROR_CODES = {
    "INVALID_REQUEST": (400, False),
    "UNSUPPORTED_VERSION": (400, False),
    "DENIED": (403, False),
    "NOT_FOUND": (404, False),
    "CONFLICT": (409, False),
    "APPROVAL_MISMATCH": (409, False),
    "REBASE_REQUIRED": (409, False),
    "SNAPSHOT_EXPIRED": (410, False),
    "CURSOR_INVALID": (400, False),
    "CURSOR_EXPIRED": (410, False),
    "UNSUPPORTED_CAPABILITY": (400, False),
    "BUDGET_EXHAUSTED": (400, False),
    "INCOMPLETE_COVERAGE": (503, True),
    "QUOTA": (429, True),
    "UNAVAILABLE": (503, True),
    "TIMEOUT": (504, True),
    "CANCELLED": (409, False),
    "PERMANENT_FAILURE": (500, False),
}


def _shape(cls):
    return cls.__dataclass_params__.frozen, tuple((field.name, field.type) for field in fields(cls))


def test_ports_task():
    assert _shape(ports.TaskSpec) == (
        True, (("id", str), ("handler", str), ("parents", tuple[str, ...]), ("required_batches", int)),
    )


def test_ports_handler():
    assert _shape(ports.HandlerSpec) == (True, (("input_type", str), ("output_type", str)))


def test_ports_lease():
    assert _shape(ports.Lease) == (
        True, (("task", str), ("epoch", int), ("fence", int),
               ("expires_utc", datetime), ("deadline_utc", datetime)),
    )


def test_ports_capture():
    missing = [
        name for name in (
            "AuthorityPort", "CaptureContext", "CaptureEvent", "IdempotencyConflict", "NotFound",
            "RawStorePort", "RefV1", "SourceOrigin", "SourceVersion", "StoredResult", "UnitOfWork",
        )
        if not hasattr(ports, name)
    ]
    for module in ("domain.anchors", "domain.capture", "storage.capture", "storage.registered_roots"):
        try:
            import_module(f"cognia.{module}")
        except ImportError as exc:
            missing.append(f"{module}: {exc}")
    assert missing == []


def test_ports_codes():
    operations = cks.default().index["error_codes"]
    accepted = {
        code: (entry["http"], entry["retryable"])
        for code, entry in operations.items()
        if cks.is_valid("common#Error", {
            "code": code, "retryable": entry["retryable"], "safe_message": "Synthetic error.",
        })
    }
    schema_codes = cks.default().schema("common")["$defs"]["ErrorCode"]["enum"]
    assert (accepted, set(operations), sorted(schema_codes)) == (
        ERROR_CODES, set(ERROR_CODES), sorted(ERROR_CODES),
    )


def test_ports_wheel_installed_resource(tmp_path, monkeypatch):
    hatchling = pytest.importorskip("hatchling.build")
    monkeypatch.chdir(ROOT)
    wheel = hatchling.build_wheel(str(tmp_path))
    installed = tmp_path / "site-packages"
    with ZipFile(tmp_path / wheel) as archive:
        archive.extractall(installed)

    package = installed / "cognia" / "contracts"
    loader = runpy.run_path(str(package / "cks.py"))
    contracts = loader["Contracts"](package / "cks" / "v1")
    assert contracts.index == cks.default().index


def test_ports_w1a_upgrade_fixture(tmp_path):
    fixture = ROOT / "tests" / "fixtures" / "w1a_upgrade"
    expected = json.loads((fixture / "expected.json").read_text(encoding="utf-8"))
    with closing(sqlite3.connect(tmp_path / "authority.sqlite")) as db:
        db.executescript((fixture / "authority.sql").read_text(encoding="utf-8"))
        actual = {
            "source_ids": [row[0] for row in db.execute("SELECT source_id FROM source ORDER BY source_id")],
            "source_versions": [list(row) for row in db.execute(
                "SELECT source_id, revision FROM source_version ORDER BY source_id, revision"
            )],
            "receipt_ids": [row[0] for row in db.execute(
                "SELECT receipt_id FROM capture_receipt ORDER BY receipt_id"
            )],
            "outbox_count": db.execute("SELECT count(*) FROM outbox").fetchone()[0],
            "outbox": [list(row) for row in db.execute(
                "SELECT event_id, job_id, source_id, source_revision FROM outbox ORDER BY event_id"
            )],
        }
        assert (actual, db.execute("PRAGMA foreign_key_check").fetchall(),
                db.execute("PRAGMA integrity_check").fetchone()) == (expected, [], ("ok",))
