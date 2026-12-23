"""Probe: inject disk-full or a hard stop at each step of an ingest, then run it again.

A passing case means the second run recovers and the file is searchable.
"""

import errno
import sqlite3

import pytest


class PowerCut(BaseException):
    """Not an Exception, so no product handler cleans up after it."""


FAILURES = {
    "disk-full-os": lambda: OSError(errno.ENOSPC, "No space left on device"),
    "disk-full-sqlite": lambda: sqlite3.OperationalError("database or disk is full"),
    "power-cut": PowerCut,
}


def _steps():
    from cognia.application import ingest
    from cognia.storage import publish

    return {
        "stage": (publish, "_sync_stage"),
        "swap": (publish.Publisher, "_swap"),
        "after-capture": (ingest.EvidenceWorkflow, "prepare_capture"),
    }


@pytest.mark.parametrize("same_key", [True, False])
@pytest.mark.parametrize("step", ["after-capture", "stage", "swap"])
@pytest.mark.parametrize("failure", list(FAILURES))
def test_a_second_run_recovers(kb, base, monkeypatch, failure, step, same_key):
    from cognia.storage import publish

    service = base / "service"
    service.mkdir(mode=0o700)
    publish._qualify_tree(service)
    kb.configure(service)
    assert kb.ingest("first.txt", "older note\n")["status"] == "ACCEPTED"
    (kb.documents / "second.txt").write_text("marmalade ledger\n", encoding="utf-8")
    command = ("ingest", "--root-id", "documents", "--relative-path", "second.txt",
               "--idempotency-key")

    owner, name = _steps()[step]

    def fail(*args, **kwargs):
        raise FAILURES[failure]()

    with monkeypatch.context() as broken:
        broken.setattr(owner, name, fail)
        try:
            first = kb.kb(*command, "key-1")
        except PowerCut:
            first = None
    again = kb.kb(*command, "key-1" if same_key else "key-2")
    assert again["status"] == "ACCEPTED", again["error"]
    hits = kb.kb("search", "marmalade")
    assert len(hits["data"]["hits"]) == 1, hits  # only second.txt holds this word
    if first is not None:
        kb.capsys.readouterr()
        print("first run answered:", first["status"], first["error"])
