"""Run one `kb ingest` in this process and kill it hard at a chosen step.

Used by test_probe_hard_kill.py. No finally block and no handler runs after os._exit.
argv: BASE STEP
"""

import os
import sys
from pathlib import Path

import conftest  # noqa: F401  (sys.path and harness shims)

from cognia.application import ingest
from cognia.cli.main import main
from cognia.storage import _ownership, namespace, publish

base, step = Path(sys.argv[1]), sys.argv[2]
if not conftest.REAL_ACL:
    _ownership._windows_private = lambda path, *, ancestor: True
namespace._REGISTRY = base / "registry"
os.environ["COGNIA_SERVICE_CONFIG"] = str(base / "service.toml")


def die(*args, **kwargs):
    os._exit(9)


if step == "after-capture":
    ingest.EvidenceWorkflow.prepare_capture = die
elif step == "stage":
    publish._sync_stage = die
elif step == "swap":
    publish.Publisher._swap = die
elif step == "after-swap":
    swap = publish.Publisher._swap

    def swap_then_die(*args, **kwargs):
        swap(*args, **kwargs)
        die()

    publish.Publisher._swap = swap_then_die

main(["--data-root", str(base / "service"), "kb", "ingest", "--root-id", "documents",
      "--relative-path", "second.txt", "--idempotency-key", "key-1"])
