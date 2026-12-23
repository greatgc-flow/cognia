"""The CLI lists backup, restore and relocate; the service it runs on refuses all three.

Expected to FAIL today: each command answers FAILED / DENIED for the configured owner.
"""

import json

import pytest


@pytest.mark.parametrize("command", [
    ("backup", "--destination-id", "usb"),
    ("restore", "backup-1", "--destination-id", "usb", "--verify-only"),
    ("relocate", "--destination-id", "usb"),
])
def test_owner_is_not_refused_a_listed_maintenance_command(kb, base, command):
    from cognia.storage import publish

    service = base / "service"
    service.mkdir(mode=0o700)
    publish._qualify_tree(service)
    kb.configure(service)
    assert kb.ingest("note.txt", "the north gate closes at nine\n")["status"] == "ACCEPTED"

    code, out, _ = kb.run(*command, "--idempotency-key", "maintenance-1")
    outcome = json.loads(out)
    print(command[0], code, outcome)

    error = outcome.get("error") or {}
    assert error.get("code") != "DENIED", f"kb {command[0]} exit={code}: {outcome}"
