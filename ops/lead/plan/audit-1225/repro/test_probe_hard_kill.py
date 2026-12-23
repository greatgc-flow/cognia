"""Probe: kill the ingest process at each step, then ingest again in a new process state.

A passing case means the next run recovers and the file is searchable.
"""

import subprocess
import sys

import pytest
from conftest import HERE


@pytest.mark.parametrize("same_key", [True, False])
@pytest.mark.parametrize("step", ["after-capture", "stage", "swap", "after-swap"])
def test_a_run_after_a_hard_kill_recovers(kb, base, step, same_key):
    from cognia.storage import publish

    service = base / "service"
    service.mkdir(mode=0o700)
    publish._qualify_tree(service)
    kb.configure(service)
    assert kb.ingest("first.txt", "older note\n")["status"] == "ACCEPTED"
    (kb.documents / "second.txt").write_text("marmalade ledger\n", encoding="utf-8")

    killed = subprocess.run([sys.executable, str(HERE / "killed_ingest.py"), str(base), step],
                            capture_output=True, text=True, timeout=120)
    assert killed.returncode == 9, killed.stdout + killed.stderr

    again = kb.kb("ingest", "--root-id", "documents", "--relative-path", "second.txt",
                  "--idempotency-key", "key-1" if same_key else "key-2")
    assert again["status"] == "ACCEPTED", again["error"]
    hits = kb.kb("search", "marmalade")
    assert len(hits["data"]["hits"]) == 1, hits  # only second.txt holds this word
    assert len(kb.kb("search", "older")["data"]["hits"]) == 1  # the earlier file is still there
