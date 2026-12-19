"""QW2FU4 checks the frozen C1 sample from an offline wheel installation."""

from collections.abc import Iterator
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from uuid import uuid4
import zipfile

import pytest


_ROOT = Path(__file__).resolve().parents[2]

# -S prevents editable .pth hooks. Add dependency directories without processing
# site configuration, with the installed wheel first for every Cognia import.
_PROBE = """
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import sys

target = Path(sys.argv[1]).resolve(strict=True)
sys.path[:0] = sys.argv[1:]
import cognia
from cognia.application import qw2_compare
from cognia.contracts.lab import LabError

assert all(Path(p).resolve().is_relative_to(target) for p in cognia.__path__)
assert Path(qw2_compare.__file__).resolve(strict=True).is_relative_to(target)
assert qw2_compare.ARMS == ("lexical", "e5-small", "e5-large", "llm-extract")
resources = files("cognia.application").joinpath("qw2_data")
manifest = resources.joinpath("MANIFEST.json")
examples = resources.joinpath("examples.jsonl")
for resource in (manifest, examples):
    assert Path(str(resource)).resolve().is_relative_to(target)

try:
    data, rows, sample, pool = qw2_compare._dataset()
except LabError as exc:
    sys.exit(exc.info.code)

metadata = json.loads(manifest.read_bytes())
assert data == examples.read_bytes()
assert sha256(data).hexdigest() == metadata["source_sha256"] == (
    "b2e88559584482c78c8a8c7cef76b25d8d4f54f5ec54b2ede139096097c7383c"
)
assert metadata["license"] == "original, authored for this project"
assert sample.repo.commit == metadata["revision"] == "2856f0919d7c72dee6768c7da214525921ab59ce"
assert sample.seed == 7
ids = {"id:" + row["id"] for row in rows}
assert len(ids) == len(rows) == len(sample.row_ids) == metadata["count"] == 20
assert ids == set(sample.row_ids) == set(pool)
print("OK")
"""


def _probe(target: Path) -> subprocess.CompletedProcess[str]:
    dependencies = [sysconfig.get_path(key) for key in ("purelib", "platlib")]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _PROBE, target, *dict.fromkeys(dependencies)],
        cwd=_ROOT.parent, env=env, capture_output=True, text=True, check=False,
    )


# Contracts() verifies the whole file set in its constructor, so it is built inside the
# typed try. Only ContractIntegrityError is caught; any other failure reaches stderr.
_CKS_PROBE = """
from pathlib import Path
import sys

target = Path(sys.argv[1]).resolve(strict=True)
sys.path[:0] = sys.argv[1:]
from cognia.contracts import cks

module = Path(cks.__file__).resolve(strict=True)
assert module.is_relative_to(target), module
root = cks.default_root().resolve(strict=True)
assert root.is_relative_to(target), root
try:
    contracts = cks.Contracts()
    names = contracts.schema_names()
    for name in names:
        contracts.schema(name)
except cks.ContractIntegrityError:
    print("INTEGRITY_FAILED:0")
    sys.exit(1)
print(f"OK:{len(names)}")
"""


def _cks_probe(target: Path) -> subprocess.CompletedProcess[str]:
    dependencies = [sysconfig.get_path(key) for key in ("purelib", "platlib")]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _CKS_PROBE, target, *dict.fromkeys(dependencies)],
        cwd=_ROOT.parent, env=env, capture_output=True, text=True, check=False,
    )


@pytest.fixture(scope="module")
def wheel_scratch() -> Iterator[Path]:
    repo_root = _ROOT.parent.parent if _ROOT.parent.name == ".worktrees" else _ROOT
    unavailable = "QW2 wheel check needs the workspace _pkg scratch root"
    try:
        workspace_scratch = (repo_root.parent / "_pkg").resolve(strict=True)
        if not workspace_scratch.is_dir():
            pytest.skip(unavailable)
    except (OSError, RuntimeError):
        pytest.skip(unavailable)

    configured_root = os.environ.get("COGNIA_TEST_SCRATCH")
    if configured_root is None:
        try:
            root = (workspace_scratch / "tmp").resolve()
            if not root.is_relative_to(workspace_scratch):
                pytest.skip(unavailable)
        except (OSError, RuntimeError):
            pytest.skip(unavailable)
    else:
        invalid_override = "COGNIA_TEST_SCRATCH must resolve inside the workspace _pkg scratch root"
        try:
            root = Path(configured_root).resolve()
        except (OSError, RuntimeError):
            pytest.skip(invalid_override)
        if not root.is_relative_to(workspace_scratch):
            pytest.skip(invalid_override)

    try:
        if configured_root is None:
            root.mkdir(exist_ok=True)
        # Windows mkdtemp can retry access denials when os.access reports writable.
        for directory in dict.fromkeys((workspace_scratch, root)):
            probe = directory / f"qw2-wheel-write-{uuid4().hex}"
            probe.mkdir()
            probe.rmdir()
        scratch = Path(tempfile.mkdtemp(prefix="qw2-wheel-", dir=root))
    except OSError:
        pytest.skip(unavailable)
    try:
        yield scratch
    finally:
        shutil.rmtree(scratch)


@pytest.fixture(scope="module")
def installed_wheel(wheel_scratch: Path) -> Path:
    if find_spec("hatchling") is None:
        pytest.skip("Offline wheel build unavailable: Hatchling is missing")

    scratch = wheel_scratch
    env = {key: value for key, value in os.environ.items() if not key.startswith("PIP_")}
    env.pop("PYTHONPATH", None)
    env.update(TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch), PIP_CONFIG_FILE=os.devnull)
    if find_spec("pip") is None:
        ensurepip = find_spec("ensurepip")
        bundled_pip = None
        if ensurepip is not None and ensurepip.origin is not None:
            bundle = Path(ensurepip.origin).parent / "_bundled"
            bundled_pip = next(bundle.glob("pip-*.whl"), None)
        if bundled_pip is None:
            pytest.skip("Offline wheel install unavailable: pip and its ensurepip wheel are missing")
        # Import pip directly from the standard library bundle without bootstrapping it.
        env["PYTHONPATH"] = str(bundled_pip)

    pip = [sys.executable, "-B", "-m", "pip", "--disable-pip-version-check", "--no-cache-dir"]
    target = scratch / "installed"
    target.mkdir()
    subprocess.run(
        [*pip, "wheel", "--no-index", "--no-deps", "--no-build-isolation", "-w", scratch, "."],
        cwd=_ROOT, env=env, check=True,
    )
    wheel, = scratch.glob("*.whl")
    subprocess.run(
        [*pip, "install", "--no-index", "--no-deps", "--no-compile", "--target", target, wheel],
        cwd=_ROOT.parent, env=env, check=True,
    )
    return target


@pytest.mark.parametrize(
    ("damage", "expected"),
    [
        pytest.param(None, (0, "OK", ""), id="intact"),
        pytest.param("missing-manifest", (1, "", "INTEGRITY_FAILED"), id="missing-manifest"),
        pytest.param("changed-byte", (1, "", "INTEGRITY_FAILED"), id="changed-byte"),
    ],
)
def test_qw2_installed_resources(
    installed_wheel: Path, wheel_scratch: Path, damage: str | None, expected: tuple[int, str, str]
):
    target = installed_wheel
    if damage is not None:
        target = shutil.copytree(installed_wheel, wheel_scratch / damage)
        resources = target / "cognia" / "application" / "qw2_data"
        if damage == "missing-manifest":
            (resources / "MANIFEST.json").unlink()
        else:
            examples = resources / "examples.jsonl"
            data = bytearray(examples.read_bytes())
            data[data.index(b"syn-ext-01")] ^= 1
            examples.write_bytes(data)

    result = _probe(target)
    assert (result.returncode, result.stdout.strip(), result.stderr.strip()) == expected


def _outcome(result: subprocess.CompletedProcess[str]) -> str:
    return f"rc={result.returncode}\nstdout={result.stdout!r}\nstderr:\n{result.stderr}"


def test_g4_wheel_loads_cks_schemas(installed_wheel: Path):
    result = _cks_probe(installed_wheel)
    assert (result.returncode, result.stdout, result.stderr) == (0, "OK:47\n", ""), _outcome(result)


def test_g4_wheel_contains_cks_inventory(installed_wheel: Path, wheel_scratch: Path):
    wheel, = wheel_scratch.glob("*.whl")
    prefix = "cognia/contracts/cks/v1/"
    with zipfile.ZipFile(wheel) as archive:
        actual = {n[len(prefix):] for n in archive.namelist() if n.startswith(prefix) and not n.endswith("/")}
    manifest = json.loads((_ROOT / "contracts" / "cks" / "v1" / "MANIFEST.json").read_bytes())
    expected = {*manifest["files"], "MANIFEST.json"}
    assert len(expected) == 73
    assert (len(actual), sorted(expected - actual), sorted(actual - expected)) == (73, [], [])


def test_g4_wheel_rejects_missing_cks_schema(installed_wheel: Path, wheel_scratch: Path):
    intact = _cks_probe(installed_wheel)
    assert (intact.returncode, intact.stdout, intact.stderr) == (0, "OK:47\n", ""), _outcome(intact)

    target = shutil.copytree(installed_wheel, wheel_scratch / "missing-cks-schema")
    (target / "cognia" / "contracts" / "cks" / "v1" / "search.request.schema.json").unlink()
    result = _cks_probe(target)
    assert result.returncode != 0, _outcome(result)
    assert (result.stdout, result.stderr) == ("INTEGRITY_FAILED:0\n", ""), _outcome(result)
