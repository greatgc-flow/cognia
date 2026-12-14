"""IMP-9 early rehearsal on the approved Windows NTFS host."""

import os
import subprocess
import sys
from pathlib import Path
from time import monotonic

import pytest

from cognia.runtime.leases import LeaseStore
from cognia.storage import publish

from .test_commit import _PYTHON, _ROOT, _read_ack, _require_ntfs
from .test_publish import IMP9_POINTS, NOW, Imp9Observation, Lab, _assert_imp9_recovery, _run_imp9
from .test_publish import lab as lab


def _worker_imp9() -> None:
    if Path(publish.__file__).resolve() != Path.cwd() / "src/cognia/storage/publish.py":
        raise RuntimeError("Unexpected publication import root")
    root = Path(sys.argv[1])
    leases = LeaseStore(root / "leases.sqlite", lambda: NOW, lambda: 0.0, lambda _: False, lambda: 0.0)

    def hold(ack: str) -> None:
        print(ack, flush=True)
        sys.stdin.read(1)
        raise RuntimeError("Parent released the worker without terminating it")

    _run_imp9(Lab(root, leases), sys.argv[2], sys.argv[3], hold)


if __name__ == "__main__":
    _worker_imp9()


def _terminate_imp9(lab: Lab, point: str, prior: str, observation: Imp9Observation) -> None:
    deadline = monotonic() + 30
    paths = os.pathsep.join(str(_ROOT / folder) for folder in ("src", "tests"))
    with subprocess.Popen(
        [str(_PYTHON), "-m", __name__, str(lab.root), point, prior],
        cwd=_ROOT, env={**os.environ, "PYTHONPATH": paths},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as child:
        try:
            observation.ack = _read_ack(child.stdout, deadline - 5, f"MFX38 {point} ACK")
            observation.alive_at_ack = child.poll() is None
        finally:
            if child.poll() is None:
                child.kill()
            observation.returncode = child.wait(timeout=max(0, deadline - monotonic()))


@pytest.mark.live
@pytest.mark.parametrize("point", IMP9_POINTS)
@pytest.mark.parametrize("repeat", (1, 2, 3))
def test_imp9_mfx38_ntfs_recovery(
    lab: Lab, point: str, repeat: int, request: pytest.FixtureRequest,
) -> None:
    _require_ntfs(lab.root)
    request.node.add_report_section("call", "MFX38 volume", f"{lab.root.resolve().drive} NTFS {point} #{repeat}")
    _assert_imp9_recovery(lab, point, _terminate_imp9, request, live=True)
