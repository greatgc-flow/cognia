import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

import pytest


BENCH = Path(__file__).with_name("kb_scale.py")
# The sandbox cannot create a fixture under the real LOCALAPPDATA parent.
ACL_FIXTURE = (
    "from cognia.storage import publish; publish._private = lambda *args, **kwargs: True; "
    if os.environ.get("KB_SCALE_TEST_ACL") == "1" else ""
)


@pytest.fixture
def run_root(request, monkeypatch):
    if ACL_FIXTURE:
        tmp_path = request.getfixturevalue("tmp_path")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    local = Path(os.environ["LOCALAPPDATA"])
    base = local / "cognia-search-run"
    base.mkdir(exist_ok=True)
    root = base / uuid4().hex
    try:
        yield root
    finally:
        if root.exists():
            assert root.resolve() == root and root.parent == base
            list(root.iterdir())
            shutil.rmtree(root)


def run(*args):
    entry = [str(BENCH)]
    if ACL_FIXTURE:
        entry = ["-c", ACL_FIXTURE + "import runpy, sys; sys.argv.pop(0); "
                 "runpy.run_path(sys.argv[0], run_name='__main__')", str(BENCH)]
    return subprocess.run([sys.executable, "-B", *entry, *map(str, args)],
                          capture_output=True, text=True, check=False)


def inventory(root):
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*")}


def assert_public_records(result, root, event):
    assert json.dumps(str(root.parent))[1:-1] not in result.stdout
    assert not re.search(r"[A-Za-z]:[\\/]", result.stdout)
    records = [json.loads(line) for line in result.stdout.splitlines()]
    entry, = [row for row in records if row["event"] == event]
    assert entry["root_name"] == root.name
    assert "root" not in entry


def test_two_file_reuse(run_root):
    if os.environ.get("KB_SCALE_LEGACY_RED") == "1":
        code = ("import runpy, sys, uuid; from types import SimpleNamespace; "
                "sys.argv.pop(0); name = sys.argv.pop(1); original = uuid.uuid4; "
                "uuid.uuid4 = lambda: (SimpleNamespace(hex=name) if "
                "sys._getframe(1).f_code.co_filename == sys.argv[0] else original()); "
                + ACL_FIXTURE + "runpy.run_path(sys.argv[0], run_name='__main__')")
        prepared = subprocess.run([sys.executable, "-B", "-c", code, str(BENCH), run_root.name,
                                   "2", "2"], capture_output=True, text=True)
        assert prepared.returncode == 0, prepared.stderr
        loaded = subprocess.run([sys.executable, "-B", "-c",
                                 "from pathlib import Path; import sys; "
                                 "assert len(list(Path(sys.argv[1]).glob('documents/f*.md'))) == 2, "
                                 "'prepared corpus missing after first process exited'", str(run_root)],
                                capture_output=True, text=True)
        assert loaded.returncode == 0, loaded.stderr
        return
    prepared = run("prepare", "--root", run_root, "--files", 2, "--lines", 60, "--seed", 7)
    assert prepared.returncode == 0, prepared.stderr
    build = json.loads(prepared.stdout.splitlines()[-1])
    print(f'{build["event"]} files={build["files"]}')
    before = inventory(run_root)
    for _ in range(2):
        measured = run("measure", "--root", run_root, "--smoke", "--samples", 2)
        assert measured.returncode == 0, measured.stderr
        assert_public_records(prepared, run_root, "prepared")
        assert_public_records(measured, run_root, "run")
        records = [json.loads(line) for line in measured.stdout.splitlines()]
        print(measured.stdout.splitlines()[-1])
        assert records[-1]["files"] == 2
        assert records[-1]["unchanged"] and records[-1]["ingest_calls"] == 0
        assert inventory(run_root) == before
    profiled = run("profile", "--root", run_root, "--samples", 1)
    assert profiled.returncode == 0, profiled.stderr
    queries = [row for row in map(json.loads, profiled.stdout.splitlines()) if row["event"] == "query"]
    assert len(queries) == 4
    for row in queries:
        buckets = row["profile"]["buckets"]
        assert buckets["initial_visibility"]["cpu_median_s"] > 0
        assert buckets["final_visibility"]["cpu_median_s"] > 0
        assert sum(bucket["attributed_share"] for bucket in buckets.values()) == pytest.approx(1)
    checked = run("measure", "--root", run_root, "--smoke", "--catalogue-check", "--samples", 1)
    assert checked.returncode == 0, checked.stderr
    probe, = [row for row in map(json.loads, checked.stdout.splitlines()) if row["event"] == "catalogue_check"]
    assert probe["eligible_generations"] == 2 and probe["slow_path"]["explain_query_plan"]
    assert set(probe["variants"]) == {"A", "B"}
    assert all(variant["totals"] == {"member_rows": 122, "units": 122, "fts": 122}
               for variant in probe["variants"].values())
    memory = run("_memory-worker", "--root", run_root, "--query", "morado")
    assert memory.returncode == 0, memory.stderr
    assert json.loads(memory.stdout)["peak_working_set_mib"] > 0
    assert inventory(run_root) == before


def test_rejects_partial_root_without_writes(run_root):
    run_root.mkdir()
    for marker in ({}, {"format": 1, "root": str(run_root.with_name("other")), "namespace": "local"}):
        (run_root / "complete.json").write_text(json.dumps(marker), encoding="utf-8")
        before = inventory(run_root)
        for mode in ("prepare", "measure", "profile"):
            args = ("--files", 2) if mode == "prepare" else ()
            result = run(mode, "--root", run_root, *args)
            assert result.returncode != 0
            assert not re.search(r"[A-Za-z]:[\\/]", result.stderr)
            assert inventory(run_root) == before
