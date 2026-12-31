"""lane_guards.py picks the repository guard tests of a change from the test sources alone; pt_shards.py runs them by node id."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent

HEAD = "from pathlib import Path\nimport os, shutil, subprocess, sys\nROOT = Path(__file__).resolve().parents[2]\nSRC = ROOT / 'src' / 'pkg'\n"

REPO = {
    "tests/unit/__init__.py": "",
    "tests/unit/test_walks.py": HEAD + """
def _scan(folder):
    return sorted(folder.rglob('*.py'))

def test_layering():
    assert _scan(SRC)

def test_plain():
    assert 1
""",
    "tests/unit/test_reads.py": HEAD + """
def test_project():
    assert (ROOT / 'pyproject.toml').read_text()

def test_runs_the_code(tmp_path):
    env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
    subprocess.run([sys.executable, '-c', ''], cwd=ROOT, env=env)
    list(tmp_path.rglob('*'))
""",
    "tests/unit/helpers.py": "def names(tree):\n    from hatchling.builders.wheel import WheelBuilder\n    return WheelBuilder(str(tree))\n",
    "tests/unit/test_wheel.py": HEAD + """
import pytest
from tests.unit.helpers import names

def test_through_a_helper():
    names(ROOT)

@pytest.fixture
def artifact(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    return build_wheel(str(tmp_path))

class TestArtifact:
    def test_through_a_fixture(self, artifact):
        assert artifact

def test_invented_tree(tmp_path):
    names(tmp_path)
""",
}


def put(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "core.autocrlf=false", "-c", f"core.hooksPath={root / 'none'}", *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for name, text in REPO.items():
        put(root, name, text)
    put(root, "src/pkg/a.py", "")
    put(root, "pyproject.toml", "")
    git(root, "init", "-q", "-b", "dev")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    git(root, "switch", "-q", "-c", "lane/x")
    return root


def guards(root, *skip):
    done = subprocess.run([sys.executable, "-B", str(TOOLS / "lane_guards.py"), "--root", str(root), "--base", "dev", *skip],
                          capture_output=True, text=True, check=True)
    return sorted(line.removeprefix("tests/unit/") for line in done.stdout.split())


WHEEL = ["test_wheel.py::TestArtifact::test_through_a_fixture", "test_wheel.py::test_through_a_helper"]


def test_new_source_file_selects_tree_walkers_and_package_builds(repo):
    put(repo, "src/pkg/new.py", "")  # not committed yet: the green run comes before the commit
    assert guards(repo) == ["test_walks.py::test_layering", *WHEEL]


def test_committed_change_of_a_named_file_selects_its_reader(repo):
    put(repo, "pyproject.toml", "[project]\n")
    git(repo, "commit", "-q", "-am", "p")
    assert guards(repo) == ["test_reads.py::test_project", *WHEEL]


def test_test_only_change_selects_no_guard(repo):
    put(repo, "tests/unit/test_new.py", "def test_x(): pass\n")
    assert guards(repo) == []


def test_files_already_run_whole_are_left_out(repo):
    put(repo, "src/pkg/a.py", "x = 1\n")
    assert guards(repo, "tests/unit/test_wheel.py") == ["test_walks.py::test_layering"]


def test_pt_shards_runs_node_ids_beside_whole_files(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    shutil.copyfile(TOOLS / "pt_shards.py", tools / "pt_shards.py")  # its durations file stays in the copy
    (tools / "pt_durations.json").write_text(json.dumps({"tests/test_two.py": 9.0}), encoding="utf-8")
    root = tmp_path / "repo"
    put(root, "tests/test_one.py", "def test_a(): pass\n")
    put(root, "tests/test_two.py", "def test_a(): pass\ndef test_b(): raise AssertionError\n")
    log = tmp_path / "run.log"
    done = subprocess.run([sys.executable, "-B", str(tools / "pt_shards.py"), "--root", str(root), "--log", str(log),
                           str(root / "tests/test_one.py"), "tests/test_two.py::test_a"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.startswith("2 passed")
    assert json.loads((tools / "pt_durations.json").read_text(encoding="utf-8"))["tests/test_two.py"] == 9.0
