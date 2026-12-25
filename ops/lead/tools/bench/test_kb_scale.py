from functools import partial
import json
import os
from pathlib import Path
import py_compile
import re
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace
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
            shutil.rmtree(root)


def run(*args, progress_every=None):
    entry = [str(BENCH)]
    if ACL_FIXTURE:
        entry = ["-c", ACL_FIXTURE + "import runpy, sys; sys.argv.pop(0); "
                 "runpy.run_path(sys.argv[0], run_name='__main__')", str(BENCH)]
    if progress_every is not None:
        entry = ["-c", ACL_FIXTURE + "import runpy, sys; sys.argv.pop(0); "
                 "command = runpy.run_path(sys.argv[0])['command']; "
                 "command.__globals__['PREPARE_PROGRESS_INTERVAL'] = int(sys.argv.pop(1)); command()",
                 str(BENCH), str(progress_every)]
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
    assert root.name not in result.stdout
    assert all("root" not in row and "root_name" not in row and row["record_format"] == 2
               for row in records)
    assert {row["fixture_id"] for row in records} == {entry["fixture_id"]}
    assert re.fullmatch(r"[0-9a-f]{32}", entry["fixture_id"])
    return entry["fixture_id"]


def test_two_file_reuse(run_root, tmp_path):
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
    prepared = run("prepare", "--root", run_root, "--files", 2, "--lines", 60, "--seed", 7,
                   progress_every=2)
    assert prepared.returncode == 0, prepared.stderr
    progress, = [row for row in map(json.loads, prepared.stdout.splitlines())
                 if row["event"] == "prepare_progress"]
    assert progress["completed"] == progress["files"] == 2
    fixture_id = assert_public_records(prepared, run_root, "prepared")
    build = json.loads(prepared.stdout.splitlines()[-1])
    print(f'{build["event"]} files={build["files"]}')
    before = inventory(run_root)
    results_file = tmp_path / "results.jsonl"
    baseline_text = ""
    for _ in range(2):
        measured = run("measure", "--root", run_root, "--smoke", "--samples", 2, "--results-file", results_file)
        assert measured.returncode == 0, measured.stderr
        assert assert_public_records(measured, run_root, "run") == fixture_id
        records = [json.loads(line) for line in measured.stdout.splitlines()]
        print(measured.stdout.splitlines()[-1])
        assert records[-1]["files"] == 2
        assert records[-1]["unchanged"] and records[-1]["ingest_calls"] == 0
        assert inventory(run_root) == before
        baseline_text += measured.stdout
        assert results_file.read_text(encoding="utf-8") == baseline_text
    profiled = run("profile", "--root", run_root, "--samples", 2, "--results-file", results_file)
    assert profiled.returncode == 0, profiled.stderr
    assert assert_public_records(profiled, run_root, "run") == fixture_id
    assert results_file.read_text(encoding="utf-8") == baseline_text + profiled.stdout
    queries = [row for row in map(json.loads, profiled.stdout.splitlines()) if row["event"] == "query"]
    assert len(queries) == 4
    for row in queries:
        profile = row["profile"]
        buckets = profile["buckets"]
        assert buckets["initial_visibility"]["root_calls"] == 2
        assert buckets["final_visibility"]["root_calls"] == 2
        # Each lexical open contributes one timed context entry and one exit in each sample.
        assert buckets["source_open_setup"]["root_calls"] == 4 * row["diagnostics"]["lexical_opens"]
        total = profile["total_cpu_s"]
        assert total > 0
        assert [sum(run.values()) for run in profile["cpu_samples_s"]] == pytest.approx(
            profile["total_cpu_samples_s"], rel=0, abs=1e-12)
        assert sum(bucket["exclusive_cpu_s"] for bucket in buckets.values()) == pytest.approx(total, rel=0, abs=1e-12)
        assert sum(bucket["share_of_total"] for bucket in buckets.values()) == pytest.approx(1, rel=0, abs=1e-12)
        for group in ("removable", "retained", "other"):
            assert sum(b["exclusive_cpu_s"] for b in buckets.values() if b["group"] == group) == pytest.approx(
                profile[f"{group}_cpu_s"], rel=0, abs=1e-12)
        assert profile["residual_estimate_cpu_s"] == pytest.approx(
            row["cpu_median_s"] * (1 - profile["removable_cpu_s"] / total), rel=0, abs=1e-12)
    checked = run("measure", "--root", run_root, "--smoke", "--catalogue-check", "--samples", 1,
                  "--results-file", results_file)
    assert checked.returncode == 0, checked.stderr
    probe, = [row for row in map(json.loads, checked.stdout.splitlines()) if row["event"] == "catalogue_check"]
    assert probe["eligible_generations"] == 2 and probe["slow_path"]["explain_query_plan"]
    rare, = [row for row in records if row.get("query") == "rare00"]
    assert probe["budget_cpu_s"] == 0.05 * rare["cpu_median_s"]
    assert results_file.read_text(encoding="utf-8") == baseline_text + profiled.stdout
    assert set(probe["variants"]) == {"A", "B"}
    assert all(variant["totals"] == {"member_rows": 122, "units": 122, "fts": 122}
               for variant in probe["variants"].values())
    memory = run("_memory-worker", "--root", run_root, "--query", "morado")
    assert memory.returncode == 0, memory.stderr
    assert json.loads(memory.stdout)["peak_working_set_mib"] > 0
    measured_r1 = run("measure", "--root", run_root, "--smoke", "--samples", 2, "--repeats", 1)
    assert measured_r1.returncode == 0, measured_r1.stderr
    assert assert_public_records(measured_r1, run_root, "run") == fixture_id
    r1_records = [json.loads(line) for line in measured_r1.stdout.splitlines()]
    assert [set(row) for row in r1_records] == [set(row) for row in records]
    assert "repeats" not in r1_records[0]
    measured_r2 = run("measure", "--root", run_root, "--smoke", "--samples", 1, "--repeats", 2)
    assert measured_r2.returncode == 0, measured_r2.stderr
    assert assert_public_records(measured_r2, run_root, "run") == fixture_id
    r2_records = [json.loads(line) for line in measured_r2.stdout.splitlines()]
    assert r2_records[0]["repeats"] == 2
    assert inventory(run_root) == before


def test_shared_helper_cpu_follows_the_active_root():
    timer_type = runpy.run_path(str(BENCH))["BucketTimer"]
    ticks = 0

    def helper(cost):
        nonlocal ticks
        ticks += cost

    timer = timer_type(clock=lambda: ticks)

    def removable():
        helper(30)
        timer.call("path_and_stamp_checks", helper, 7)
        helper(50)

    timer.call("source_open_setup", removable)
    timer.call("path_and_stamp_checks", helper, 11)
    assert timer.cpu["source_open_setup"] == 80
    assert timer.cpu["path_and_stamp_checks"] == 18
    assert sum(timer.cpu.values()) == ticks


def test_profile_counts_only_single_resolves_repeated_after_warnings(monkeypatch):
    harness = runpy.run_path(str(BENCH))
    profile_queries = harness["profile_queries"]
    settings = profile_queries.__globals__
    ticks = 0
    source = dict(namespace="local", kind="source_version", id="path", revision=1)
    fallback = dict(source, revision=2)
    reader = harness["SQLiteCaptureStore"](lambda: None)
    evidence = object.__new__(harness["LocalEvidence"])

    def batch_resolve(store, ctx, refs):
        nonlocal ticks
        ticks += 10
        return {(ref["namespace"], ref["kind"], ref["id"], ref["revision"]): object() for ref in refs}

    def single_resolve(store, ctx, ref):
        nonlocal ticks
        ticks += 20

    def warn(evidence):
        reader.resolve_sources(None, (source,))

    def decorate(evidence):
        nonlocal ticks
        reader.resolve_source(None, source)
        reader.resolve_source(None, fallback)
        ticks += 30  # Raw read and line mapping stay in display_resolution.

    def search(root, query):
        reader.resolve_sources(None, (source, fallback))  # Earlier visibility lookup.
        reader.resolve_source(None, source)  # Outside display.
        evidence._warn_missing_files()
        evidence._with_origin()
        return 0, 0, {}

    monkeypatch.setattr(type(reader), "resolve_sources", batch_resolve)
    monkeypatch.setattr(type(reader), "resolve_source", single_resolve)
    monkeypatch.setattr(type(evidence), "_warn_missing_files", warn)
    monkeypatch.setattr(type(evidence), "_with_origin", decorate)
    monkeypatch.setitem(settings, "search", search)
    monkeypatch.setitem(settings, "BucketTimer", partial(harness["BucketTimer"], clock=lambda: ticks))
    monkeypatch.setitem(settings, "measure", lambda *args: {"rare00": {"cpu_median_s": 110e-9}})
    monkeypatch.setitem(settings, "check_output", lambda *args: None)
    monkeypatch.setitem(settings, "QUERIES", ("rare00",))

    profile = profile_queries(None, None, 3)["rare00"]["profile"]
    duplicate = profile["duplicate_origin_resolution"]
    assert duplicate["calls"] == 3
    assert duplicate["exclusive_cpu_s"] == pytest.approx(20e-9)
    assert duplicate["samples"] == [{"calls": 1, "exclusive_cpu_s": 20e-9}] * 3
    display = profile["buckets"]["display_resolution"]
    assert display["root_calls"] == 6
    assert display["exclusive_cpu_s"] == pytest.approx(80e-9)
    assert profile["retained_cpu_s"] == pytest.approx(80e-9)
    assert profile["total_cpu_s"] == pytest.approx(110e-9)


def test_legacy_baseline_matches_by_fixture_fingerprints(tmp_path):
    harness = runpy.run_path(str(BENCH))
    path = tmp_path / "results.jsonl"
    metadata = {"generation": "generation", "inventory": "inventory"}
    old_run = dict(metadata, event="run", mode="measure", root_name="invented-old-name")
    query = {"event": "query", "query": "rare00", "cpu_median_s": 1.0}
    path.write_text("".join(json.dumps(row) + "\n" for row in (old_run, query)), encoding="utf-8")
    budget = harness["catalogue_budget"]
    assert budget(path, metadata) == {"budget_cpu_s": 0.05}
    assert budget(path, dict(metadata, inventory="other")) == {}
    assert budget(path, dict(metadata, fixture_id="unrelated")) == {}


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


def test_compare_verdict_rules():
    harness = runpy.run_path(str(BENCH))
    verdict = partial(harness["compare_verdict"], gate=True)
    order = harness["round_orders"](7, "baseline")
    step10 = harness["CPU_CLOCK_STEP_S"] / 10
    step20 = harness["CPU_CLOCK_STEP_S"] / 20
    cutoff = 1.10 * 0.300

    passed = verdict([0.300] * 7, [0.320] * 7, order, 10)
    assert passed["verdict"] == "pass"
    assert passed["cutoff_cpu_s"] == pytest.approx(cutoff)
    assert passed["effective_clock_step_s"] == pytest.approx(step10)

    failed = verdict([0.300] * 7, [0.340] * 7, order, 10)
    assert failed["verdict"] == "fail"

    # Clock-step boundary at K = 10 and K = 20 (clock-step cause alone).
    for offset in (-0.9 * step10, 0.9 * step10):
        near = verdict([0.300] * 7, [cutoff + offset] * 7, order, 10)
        assert near["verdict"] == "inconclusive"
        assert near["reason"] == "within_clock_step"
    assert verdict([0.300] * 7, [cutoff - 1.1 * step10] * 7, order, 10)["verdict"] == "pass"
    assert verdict([0.300] * 7, [cutoff + 1.1 * step10] * 7, order, 10)["verdict"] == "fail"

    assert verdict([0.300] * 7, [cutoff - 0.9 * step10] * 7, order, 20)["verdict"] == "pass"
    for offset in (-0.9 * step20, 0.9 * step20):
        near = verdict([0.300] * 7, [cutoff + offset] * 7, order, 20)
        assert near["verdict"] == "inconclusive"
        assert near["reason"] == "within_clock_step"
        assert near["effective_clock_step_s"] == pytest.approx(step20)
    assert verdict([0.300] * 7, [cutoff + 1.1 * step20] * 7, order, 20)["verdict"] == "fail"

    # Order groups disagree alone.
    order_split = verdict([1.0] * 7, [1.05, 1.15, 1.05, 1.15, 1.05, 1.15, 1.05], order, 10)
    assert order_split["verdict"] == "inconclusive"
    assert order_split["reason"] == "order_groups_disagree"
    assert order_split["order_group_ratios"]["baseline_first"] <= 1.10
    assert order_split["order_group_ratios"]["candidate_first"] > 1.10

    # Ratio of medians and median of per-round ratios disagree alone.
    ratio_split = verdict([1.00, 1.00, 1.00, 1.50, 2.00, 2.00, 2.00],
                          [1.15, 1.15, 1.15, 1.70, 1.90, 1.50, 1.90], order, 10)
    assert ratio_split["verdict"] == "inconclusive"
    assert ratio_split["reason"] == "ratio_estimators_disagree"
    assert ratio_split["ratio_of_cpu_medians"] <= 1.10 < ratio_split["median_of_cpu_ratios"]
    assert all(value <= 1.10 for value in ratio_split["order_group_ratios"].values())

    zero_tick = [0.0] * 7
    with pytest.raises(harness["Refusal"], match="baseline CPU must be positive"):
        verdict(zero_tick, zero_tick, order, 1)
    non_gate = verdict(zero_tick, zero_tick, order, 1, protocol_fixture=False, gate=False)
    assert non_gate["verdict"] == "not_a_gate_run"
    assert non_gate["ratio_of_cpu_medians"] is None and non_gate["median_of_cpu_ratios"] is None
    assert non_gate["order_group_ratios"] == {"baseline_first": None, "candidate_first": None}


def test_compare_order_and_group_sizes(tmp_path, monkeypatch):
    harness = runpy.run_path(str(BENCH))
    order = harness["round_orders"](7, "candidate")
    assert [pair[0] for pair in order] == ["candidate", "baseline", "candidate", "baseline",
                                           "candidate", "baseline", "candidate"]
    assert sum(pair[0] == "candidate" for pair in order) == 4
    assert sum(pair[0] == "baseline" for pair in order) == 3

    base, cand = tmp_path / "base", tmp_path / "cand"
    base.mkdir()
    cand.mkdir()
    monkeypatch.setitem(harness, "host_load", lambda: {"busy_fraction": 0.0, "interval_s": 0.1, "logical_cpus": 4})
    seen = []

    def fake_runner(root, source_dir, query, repeats):
        side = "baseline" if source_dir == base.resolve() else "candidate"
        seen.append(side)
        return {"cpu_s": 0.30 if side == "baseline" else 0.31, "wall_s": 0.32,
                "output": "a" * 64, "package_dir": str(source_dir / "cognia")}

    results = harness["compare_queries"](tmp_path, base, cand, 7, 10, "candidate", ["rare00"], runner=fake_runner)
    assert seen == [side for pair in order for side in pair]
    assert results["rare00"]["order"] == [list(pair) for pair in order]
    assert results["rare00"]["rounds"] == 7 and results["rare00"]["repeats"] == 10
    assert results["rare00"]["verdict"] == "not_a_gate_run"


def test_compare_refusals(tmp_path, monkeypatch):
    harness = runpy.run_path(str(BENCH))
    compare_queries = harness["compare_queries"]
    refusal = harness["Refusal"]
    base, cand = tmp_path / "base", tmp_path / "cand"
    base.mkdir()
    cand.mkdir()
    monkeypatch.setitem(harness, "host_load", lambda: {"busy_fraction": 0.0, "interval_s": 0.1, "logical_cpus": 4})

    def ok_runner(root, source_dir, query, repeats):
        return {"cpu_s": 0.30, "wall_s": 0.31, "output": "a" * 64, "package_dir": str(source_dir / "cognia")}

    with pytest.raises(refusal, match="at least 5"):
        compare_queries(tmp_path, base, cand, 4, 10, "baseline", ["rare00"], runner=ok_runner)
    with pytest.raises(refusal, match="repeats"):
        compare_queries(tmp_path, base, cand, 5, 0, "baseline", ["rare00"], runner=ok_runner)
    with pytest.raises(refusal, match="missing"):
        compare_queries(tmp_path, tmp_path / "missing", cand, 5, 10, "baseline", ["rare00"], runner=ok_runner)
    with pytest.raises(refusal, match="must differ"):
        compare_queries(tmp_path, base, base, 5, 10, "baseline", ["rare00"], runner=ok_runner)

    def wrong_import(root, source_dir, query, repeats):
        pkg = tmp_path / "other" / "cognia" if source_dir == cand.resolve() else source_dir / "cognia"
        return {"cpu_s": 0.30, "wall_s": 0.31, "output": "a" * 64, "package_dir": str(pkg)}

    with pytest.raises(refusal, match="wrong folder"):
        compare_queries(tmp_path, base, cand, 5, 10, "baseline", ["rare00"], runner=wrong_import)

    def differing_outputs(root, source_dir, query, repeats):
        digest = "a" * 64 if source_dir == base.resolve() else "b" * 64
        return {"cpu_s": 0.30, "wall_s": 0.31, "output": digest, "package_dir": str(source_dir / "cognia")}

    with pytest.raises(refusal, match="output digest mismatch"):
        compare_queries(tmp_path, base, cand, 5, 10, "baseline", ["rare00"], runner=differing_outputs)


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Bench Test", "-c", "user.email=bench@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def test_ss3_gate_protocol_and_retry(tmp_path, monkeypatch, capsys):
    harness = runpy.run_path(str(BENCH))
    run_compare = harness["run_compare"]
    functions = run_compare.__globals__
    fixture_root = tmp_path / "fixture"
    fixture_root.mkdir()
    baseline, candidate = tmp_path / "base", tmp_path / "cand"
    baseline.mkdir()
    candidate.mkdir()
    baseline_tree, candidate_tree = "a" * 40, "b" * 40
    baseline_revision = "79afa1a" + "0" * 33
    candidate_revision = "c" * 40
    before = dict(inventory="inventory", service_bytes=0)
    metadata = dict(format=1, namespace="local", build_commit=baseline_revision,
                    fixture_id="0" * 32, files=1000, lines=60, seed=7, generation="generation",
                    outputs=dict.fromkeys(harness["QUERIES"], "a" * 64), **before)
    artifact = {"source": {"namespace": "local"}}
    monkeypatch.setitem(functions, "inventory", lambda _: before)
    monkeypatch.setitem(functions, "load_marker", lambda _: (metadata, b"marker"))
    monkeypatch.setitem(functions, "publication", lambda _: (
        metadata["generation"], dict.fromkeys(range(metadata["files"]), artifact)))
    monkeypatch.setitem(functions, "host_load", lambda: {})
    (fixture_root / "service.toml").write_text(harness["config_text"](fixture_root), encoding="utf-8")

    def provenance(source, expected, *, label):
        if source == baseline:
            assert expected in ("79afa1a", baseline_revision)
            tree = pinned_tree if expected == "79afa1a" else baseline_tree
            return dict(head_commit=baseline_revision, expected_commit=baseline_revision, tree_id=tree, clean=True)
        return dict(head_commit=candidate_revision, expected_commit=candidate_revision, tree_id=candidate_tree, clean=True)

    monkeypatch.setitem(functions, "source_provenance", provenance)
    pinned_tree = baseline_tree
    args = dict(baseline_src=baseline, candidate_src=candidate, baseline_rev=baseline_revision,
                candidate_rev=candidate_revision, allow_nonprotocol_fixture=True, rounds=7, repeats=10,
                first="baseline", queries=None, results_file=None, gate="ss3", retry_of=None)
    seen = []

    def fake_worker(root, source, query, repeats):
        seen.append(source)
        cpu = 0.300 if source == baseline else (0.330 if repeats == 10 else 0.320)
        return dict(cpu_s=cpu, wall_s=0.350, output=metadata["outputs"][query], package_dir=str(source / "cognia"))

    def run_records(**overrides):
        seen.clear()
        run_compare(fixture_root, SimpleNamespace(**(args | overrides)), runner=fake_worker)
        return [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    def unexpected_worker(*_):
        pytest.fail("refused SS-3 compare started a worker")

    def refuse(message, **overrides):
        with pytest.raises(harness["Refusal"], match=message):
            run_compare(fixture_root, SimpleNamespace(**(args | overrides)), runner=unexpected_worker)
        assert capsys.readouterr().out == ""

    for key, value in (("files", 2), ("lines", 1), ("seed", 31)):
        with monkeypatch.context() as patch_metadata:
            patch_metadata.setitem(metadata, key, value)
            refuse("requires protocol fixture")
    refuse("requires 7 rounds", rounds=5)
    refuse("requires K=10 baseline first", repeats=1)
    refuse("requires K=10 baseline first", first="candidate")
    refuse("requires K=10 baseline first", repeats=20)
    refuse("requires --retry-of", repeats=20, first="candidate")
    refuse("requires --queries rare00", queries=["morado"])
    refuse("requires --queries rare00", queries=["rare00", "morado"])
    refuse("results file must be outside the fixture", results_file=fixture_root / "results.jsonl")
    refuse("invalid results file directory", results_file=tmp_path / "missing" / "results.jsonl")
    refuse("invalid results file", results_file=baseline)
    refuse("results file must be outside the source folders", results_file=baseline / "results.jsonl")
    denied = tmp_path / "denied.jsonl"
    open_path = Path.open

    def deny_append(path, mode="r", *args, **kwargs):
        if path == denied and mode == "a+b":
            raise PermissionError
        return open_path(path, mode, *args, **kwargs)

    with monkeypatch.context() as denied_open:
        denied_open.setattr(Path, "open", deny_append)
        refuse("results file is not writable", results_file=denied)
    assert not denied.exists() and not (fixture_root / "results.jsonl").exists()
    prior = tmp_path / "k10.jsonl"
    refuse("--retry-of requires SS-3 K=20", retry_of=prior)
    refuse("--retry-of requires SS-3 K=20", gate=None, retry_of=prior)
    pinned_tree = "d" * 40
    refuse("SS-3 baseline", baseline_rev=baseline_revision)
    pinned_tree = baseline_tree

    generic = run_records(gate=None, queries=["morado"], rounds=5, repeats=1)
    assert generic[0]["protocol_fixture"] is True and generic[0]["gate_mode"] is None
    assert generic[1]["query"] == "morado" and generic[1]["verdict"] == "not_a_gate_run"
    generic_default = run_records(gate=None, rounds=5, repeats=1)
    assert generic_default[0]["queries"] == list(harness["QUERIES"])
    initial = run_records(results_file=prior)
    assert seen[0] == baseline
    assert initial[0]["gate_mode"] == "ss3" and initial[0]["retry_of"] is None
    assert initial[0]["queries"] == ["rare00"] and initial[1]["query"] == "rare00"
    assert initial[1]["verdict"] == "inconclusive"

    retry_args = dict(repeats=20, first="candidate", retry_of=prior)
    refuse("retry must use its parent results file", results_file=tmp_path / "other.jsonl", **retry_args)
    for row_index, field, value in (
        (0, "gate_mode", None), (0, "rounds", 5), (0, "repeats", 20), (0, "first", "candidate"),
        (0, "baseline_tree_id", candidate_tree), (0, "candidate_tree_id", baseline_tree),
        (0, "top_k", 10), (1, "candidate_source_clean", False),
        (0, "queries", ["morado"]), (1, "verdict", "pass"), (1, "order", []), (2, "unchanged", False),
        (0, "inventory", "other"), (0, "generation", "other"), (2, "generation", "other"),
        (0, "outputs", dict.fromkeys(harness["QUERIES"], "b" * 64)), (1, "output", "b" * 64),
        (1, "baseline_cpu_samples_s", [0.3] * 6), (1, "candidate_cpu_samples_s", [True] * 7),
        (1, "baseline_cpu_samples_s", [0.0] * 7),
        (1, "candidate_wall_samples_s", [float("inf")] * 7),
        (1, "baseline_wall_samples_s", [float("nan")] * 7),
        # The saved label still says inconclusive when the actual samples pass or fail.
        (1, "candidate_cpu_samples_s", [0.32] * 7), (1, "candidate_cpu_samples_s", [0.35] * 7),
    ):
        rows = [dict(row) for row in initial]
        rows[row_index][field] = value
        prior.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        refuse("SS-3 retry requires", **retry_args)
    rows = [dict(row, fixture_id="1" * 32) for row in initial]
    prior.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    refuse("complete verified run", **retry_args)
    query_without_samples = dict(initial[1])
    del query_without_samples["candidate_cpu_samples_s"]
    prior.write_text("\n".join(map(json.dumps, [initial[0], query_without_samples, initial[2]])), encoding="utf-8")
    refuse("seven valid CPU and wall sample pairs", **retry_args)
    prior.write_text("not JSONL", encoding="utf-8")
    refuse("cannot read SS-3 retry record", **retry_args)
    prior.write_text("\n".join(map(json.dumps, generic + initial)), encoding="utf-8")
    original = prior.read_bytes()
    parent = harness["fingerprint"](initial)

    def during_retry(*worker_args):
        if not seen:
            # The claim must already be visible before the first retry worker.
            refuse("parent has already been retried", **retry_args)
        return fake_worker(*worker_args)

    seen.clear()
    run_compare(fixture_root, SimpleNamespace(**(args | retry_args)), runner=during_retry)
    retried = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert seen[0] == candidate
    assert retried[0]["retry_of"] == retried[1]["retry_of"] == parent
    assert retried[0]["gate_mode"] == "ss3" and retried[0]["first"] == "candidate"
    assert retried[1]["verdict"] == "pass"
    assert prior.read_bytes().startswith(original + b"\n")
    history = [json.loads(line) for line in prior.read_text(encoding="utf-8").splitlines()]
    assert history[:6] == generic + initial
    assert history[6]["event"] == "retry_started" and history[6]["retry_of"] == parent
    assert history[7:] == retried
    refuse("parent has already been retried", **retry_args)
    with prior.open("a", encoding="utf-8") as stream:
        stream.write("\n".join(map(json.dumps, initial)) + "\n")
    refuse("parent has already been retried", **retry_args)


def test_worker_ignores_stale_source_bytecode(tmp_path, monkeypatch):
    harness = runpy.run_path(str(BENCH))
    run_compare_worker = harness["run_compare_worker"]
    source = tmp_path / "src"
    package = source / "cognia"
    package.mkdir(parents=True)
    module = package / "__init__.py"
    # A direct invocation reports which package source its first import executed.
    probe = (
        "import json, sys\n"
        "VALUE = {!r}\n"
        "if sys.argv[1:2] == ['prepare']:\n"
        "    print(json.dumps(dict(value=VALUE, cache=sys.pycache_prefix)))\n"
        "    raise SystemExit(0)\n"
    )
    module.write_bytes(probe.format("stale").encode())
    stamp = module.stat()
    with monkeypatch.context() as compile_env:
        compile_env.setattr(sys, "pycache_prefix", None)
        cache = Path(py_compile.compile(str(module), doraise=True,
                                        invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP))
    module.write_bytes(probe.format("fresh").encode())
    os.utime(module, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    driver = tmp_path / "worker.py"
    driver.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent / 'src'))\n"
        "from cognia import VALUE\n"
        "print(json.dumps(dict(value=VALUE, cache=sys.pycache_prefix)))\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    control = subprocess.run([sys.executable, "-B", str(driver)], capture_output=True, text=True, check=True)
    assert json.loads(control.stdout)["value"] == "stale"
    monkeypatch.setitem(run_compare_worker.__globals__, "__file__", str(driver))
    result = run_compare_worker(tmp_path, source, "rare00", 1)
    assert result["value"] == "fresh"
    assert result["cache"] and not Path(result["cache"]).exists()
    monkeypatch.setenv("PYTHONPATH", str(source))
    direct = subprocess.run(
        [sys.executable, "-B", str(BENCH), "prepare", "--root", str(tmp_path / "unused"), "--files", "1"],
        capture_output=True, text=True, check=True,
    )
    result = json.loads(direct.stdout)
    assert result["value"] == "fresh"
    assert result["cache"] and not Path(result["cache"]).exists()
    assert cache.is_file()

    storage = package / "storage"
    storage.mkdir()
    (storage / "catalogue.py").write_text("VALUE = 'fresh'\n", encoding="utf-8")
    (storage / "catalogue").mkdir()
    for relative in ("storage/catalogue/__init__.pyc", "storage/orphan.pyc"):
        bytecode = package / relative
        shutil.copyfile(cache, bytecode)
        refused = subprocess.run(direct.args, capture_output=True, text=True, check=False)
        assert refused.returncode == 1
        assert not refused.stdout
        assert refused.stderr == f"kb_scale: imported source tree contains sourceless bytecode: {relative}\n"
        assert not (tmp_path / "unused").exists()
        bytecode.unlink()


def test_compare_end_to_end_provenance(run_root, tmp_path, monkeypatch, capsys):
    harness = runpy.run_path(str(BENCH))
    package = Path(harness["cognia"].__file__).resolve().parent
    checkout = Path(git(package, "rev-parse", "--show-toplevel"))
    # cks resolves schemas relative to the checkout and verifies their exact bytes.
    fixture_paths = ("src", "contracts/cks/v1", ".gitattributes")
    fixture_files = git(checkout, "ls-files", "-z", "--", *fixture_paths).rstrip("\0").split("\0")
    assert "src/cognia/__init__.py" in fixture_files
    assert "contracts/cks/v1/MANIFEST.json" in fixture_files
    baseline, candidate = tmp_path / "invented-baseline", tmp_path / "invented-candidate"
    for repo in (baseline, candidate):
        for relative in fixture_files:
            destination = repo / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checkout / relative, destination)
        (repo / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
        git(repo, "init")
        git(repo, "add", "--force", "--", *fixture_paths, ".gitignore")
        git(repo, "commit", "-m", "Initial benchmark source")

    baseline_rev = git(baseline, "rev-parse", "HEAD")
    candidate_initial = git(candidate, "rev-parse", "HEAD")
    (baseline / "notes.txt").write_text("Invented benchmark notes\n", encoding="utf-8")
    git(baseline, "add", "notes.txt")
    git(baseline, "commit", "-m", "Add notes outside the source tree")
    baseline_head = git(baseline, "rev-parse", "HEAD")
    baseline_tree = git(baseline, "rev-parse", "HEAD:src")
    assert baseline_head != baseline_rev
    assert baseline_tree == git(candidate, "rev-parse", "HEAD:src")

    candidate_src = candidate / "src"
    (candidate_src / "cognia" / "bench-marker.txt").write_text("Invented candidate marker\n", encoding="utf-8")
    git(candidate, "add", "src")
    git(candidate, "commit", "-m", "Distinguish the candidate source")
    candidate_rev = git(candidate, "rev-parse", "HEAD")
    candidate_tree = git(candidate, "rev-parse", "HEAD:src")
    assert baseline_tree != candidate_tree

    baseline_src = baseline / "src"
    monkeypatch.setenv("PYTHONPATH", str(baseline_src))
    # Seed 31 puts "morado" in the single generated body line.
    prepared = run("prepare", "--root", run_root, "--files", 2, "--lines", 1, "--seed", 31)
    assert prepared.returncode == 0, prepared.stderr
    fixture_id = assert_public_records(prepared, run_root, "prepared")
    before = inventory(run_root)

    with monkeypatch.context() as measure_env:
        measure_env.setenv("PYTHONPATH", str(candidate_src))
        measured = run("measure", "--root", run_root, "--smoke", "--samples", 1)
    assert measured.returncode == 0, measured.stderr
    assert assert_public_records(measured, run_root, "run") == fixture_id
    measure_header = json.loads(measured.stdout.splitlines()[0])
    assert measure_header["build_commit"] == measure_header["fixture_build_commit"] == baseline_head
    assert measure_header["build_tree_id"] == git(baseline, "rev-parse", "HEAD:src/cognia")
    assert measure_header["tested_commit"] == candidate_rev
    assert measure_header["tested_tree_id"] == git(candidate, "rev-parse", "HEAD:src/cognia")
    assert measure_header["tested_tree_id"] != measure_header["build_tree_id"]
    assert measure_header["build_source_clean"] is measure_header["tested_source_clean"] is True
    assert inventory(run_root) == before

    results_file = tmp_path / "compare.jsonl"
    args = SimpleNamespace(baseline_src=baseline_src, candidate_src=candidate_src,
                           baseline_rev=baseline_rev[:12], candidate_rev=candidate_rev,
                           allow_nonprotocol_fixture=True, rounds=5, repeats=1,
                           first="baseline", queries=["morado"], results_file=results_file, gate=None, retry_of=None)
    result = run("compare", "--root", run_root, "--baseline-src", args.baseline_src,
                 "--candidate-src", args.candidate_src, "--baseline-rev", args.baseline_rev,
                 "--candidate-rev", args.candidate_rev, "--rounds", args.rounds, "--repeats", args.repeats,
                 "--queries", *args.queries, "--results-file", results_file, "--allow-nonprotocol-fixture")
    assert result.returncode == 0, result.stderr
    assert assert_public_records(result, run_root, "run") == fixture_id
    assert str(tmp_path).replace("\\", "\\\\") not in result.stdout
    assert baseline.name not in result.stdout and candidate.name not in result.stdout
    assert "package_dir" not in result.stdout
    assert results_file.read_text(encoding="utf-8") == result.stdout
    header, query, verified = map(json.loads, result.stdout.splitlines())
    assert header["build_commit"] == baseline_head
    for row in (header, query):
        assert row["protocol_fixture"] is False
        assert row["baseline_expected_commit"] == baseline_rev
        assert row["baseline_commit"] == baseline_head
        assert row["baseline_tree_id"] == baseline_tree
        assert row["baseline_source_clean"] is True
        assert row["candidate_expected_commit"] == row["candidate_commit"] == candidate_rev
        assert row["candidate_tree_id"] == candidate_tree
        assert row["candidate_source_clean"] is True
    assert query["verdict"] == "not_a_gate_run"
    assert query["output"] == header["outputs"][args.queries[0]]
    assert header["cpu_clock_step_s"] == 1 / 64
    samples = sorted(set(query["baseline_cpu_samples_s"] + query["candidate_cpu_samples_s"]))
    observed_step = min((b - a for a, b in zip(samples, samples[1:])), default=None)
    assert header["observed_cpu_clock_step_s"] == query["observed_cpu_clock_step_s"] == observed_step
    assert verified["unchanged"] is True
    assert inventory(run_root) == before

    def assert_refusal(message, runner, **overrides):
        with pytest.raises(harness["Refusal"], match=message) as failed:
            harness["run_compare"](run_root, SimpleNamespace(**(vars(args) | overrides)), runner=runner)
        captured = capsys.readouterr()
        assert not captured.out and not captured.err
        assert not re.search(r"[A-Za-z]:[\\/]", str(failed.value))
        assert results_file.read_text(encoding="utf-8") == result.stdout
        assert inventory(run_root) == before

    def unexpected_worker(*_):
        pytest.fail("refused compare started a worker")

    assert_refusal("requires protocol fixture", unexpected_worker, allow_nonprotocol_fixture=False)
    outside = tmp_path / "outside-checkout"
    outside.mkdir()
    assert_refusal("not inside a Git checkout", unexpected_worker, candidate_src=outside)
    assert_refusal("source tree does not match expected revision", unexpected_worker, candidate_rev=candidate_initial)
    dirty_file = candidate_src / "untracked.txt"
    dirty_file.write_text("Invented local change\n", encoding="utf-8")
    assert_refusal("candidate source folder is dirty", unexpected_worker)
    dirty_file.unlink()
    for side, source in (("baseline", baseline_src), ("candidate", candidate_src)):
        relative = "cognia/storage/orphan.pyc"
        bytecode = source / relative
        bytecode.write_bytes(b"standalone bytecode pathname")
        assert_refusal(f"^{side} source tree contains sourceless bytecode: {re.escape(relative)}$",
                       unexpected_worker)
        bytecode.unlink()
    git(candidate, "checkout", "--detach", candidate_initial)
    assert_refusal("source trees must differ", unexpected_worker, candidate_rev=candidate_initial)
    git(candidate, "checkout", "--detach", candidate_rev)

    # Replay the accepted samples through compare_queries with a real Git HEAD move.
    samples_taken = 0

    def move_head_after_sampling(root, source_dir, search_query, batch_repeats):
        nonlocal samples_taken
        side = "baseline" if source_dir == baseline_src.resolve() else "candidate"
        round_index = samples_taken // 2
        samples_taken += 1
        if samples_taken == 2 * args.rounds:
            git(baseline, "commit", "--allow-empty", "-m", "Move HEAD during sampling")
        return {"cpu_s": query[f"{side}_cpu_samples_s"][round_index],
                "wall_s": query[f"{side}_wall_samples_s"][round_index],
                "output": query["output"], "package_dir": str(source_dir / "cognia")}

    assert_refusal("baseline source changed during compare", move_head_after_sampling)
    assert samples_taken == 2 * args.rounds
    assert git(baseline, "rev-parse", "HEAD") != baseline_head
    assert git(baseline, "rev-parse", "HEAD:src") == baseline_tree


def test_observed_cpu_step_from_distinct_samples():
    observed_step = runpy.run_path(str(BENCH))["observed_cpu_step"]
    assert observed_step([0.0625, 0.03125, 0.015625, 0.03125]) == 1 / 64
    assert observed_step([0.03125, 0.03125]) is None
    assert observed_step([]) is None
