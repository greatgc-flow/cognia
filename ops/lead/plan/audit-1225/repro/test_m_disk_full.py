"""A full disk during publish must be reported as a storage problem.

Today it answers NOT_FOUND "Not found." or PERMANENT_FAILURE, both not retryable.
"""

import errno
import sqlite3

import pytest


@pytest.mark.parametrize("error", [
    OSError(errno.ENOSPC, "No space left on device"),
    sqlite3.OperationalError("database or disk is full"),
], ids=["file-write", "sqlite-write"])
def test_disk_full_is_not_reported_as_missing_or_permanent(kb, base, monkeypatch, error):
    from cognia.storage import publish

    service = base / "service"
    service.mkdir(mode=0o700)
    publish._qualify_tree(service)
    kb.configure(service)
    assert kb.ingest("first.txt", "older note\n")["status"] == "ACCEPTED"

    def full(*args, **kwargs):
        raise error

    monkeypatch.setattr(publish, "_sync_stage", full)
    answer = kb.ingest("second.txt", "marmalade ledger\n")

    assert answer["status"] == "FAILED"
    assert answer["error"]["code"] not in {"NOT_FOUND", "PERMANENT_FAILURE"}, answer["error"]
