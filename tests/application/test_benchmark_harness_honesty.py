"""Benchmark harness reports only what was measured: warm-up, samples, resources, probes."""

from cognia.application.benchmark import plan_matrix
from cognia.application.benchmark_run import run_benchmark
from cognia.application.benchmark_workload import plan_queries


METHODS = ("exact/FTS", "exact dense", "hybrid")
COLD_QUERY_CELL = (10_000, 2, 1, 1, "uniform", "cold", "query")
WARM_QUERY_CELL = (10_000, 2, 1, 1, "uniform", "warm", "query")
MIXED_CELL = (10_000, 2, 1, 1, "80:20", "cold", "mixed")


def _admit_only(*cells):
    def admit(cell):
        return None if cell in cells else f"fixture refuses {cell!r}"

    return admit


def _resources(_disposition, _repeat):
    return (1, 2, 3, 4)


def _full_measure(_disposition, _method, _repeat, query_ids):
    return tuple(query_ids)


def test_cold_cell_is_not_warmed_with_the_measured_queries():
    warmed = []

    def warmup(disposition, method, query_ids):
        warmed.append((disposition.cell, method))

    reports = run_benchmark(
        _admit_only(COLD_QUERY_CELL),
        seed=17,
        warmup=warmup,
        measure=_full_measure,
        read_resources=_resources,
    )

    report = next(report for report in reports if report.cell == COLD_QUERY_CELL)
    assert warmed == []
    assert report.warmup_policy == "skipped_cold"


def test_warm_cell_is_warmed_and_policy_recorded():
    warmups = []
    measured_ids = []

    def warmup(disposition, method, query_ids):
        warmups.append((method, query_ids))

    def measure(disposition, method, repeat, query_ids):
        measured_ids.append(query_ids)
        return tuple(query_ids)

    reports = run_benchmark(
        _admit_only(WARM_QUERY_CELL),
        seed=17,
        warmup=warmup,
        measure=measure,
        read_resources=_resources,
    )

    report = next(report for report in reports if report.cell == WARM_QUERY_CELL)
    expected_ids = measured_ids[0]
    assert [method for method, _ in warmups] == list(METHODS)
    assert all(query_ids == expected_ids for _, query_ids in warmups)
    assert report.warmup_policy == "measured_queries"


def test_missing_query_samples_are_reported():
    disposition = next(
        item for item in plan_matrix(_admit_only(COLD_QUERY_CELL)) if item.cell == COLD_QUERY_CELL
    )
    assert len(plan_queries(disposition, seed=17)) == 1_000

    def short_measure(_disposition, _method, _repeat, query_ids):
        return tuple(query_ids[:334])

    reports = run_benchmark(
        _admit_only(COLD_QUERY_CELL),
        seed=17,
        warmup=lambda *_args: (),
        measure=short_measure,
        read_resources=_resources,
    )

    report = next(report for report in reports if report.cell == COLD_QUERY_CELL)
    for method in METHODS:
        latency = report.latency_by_method[method]
        assert latency["count"] == 3 * 334
        assert latency["missing_samples"] == 3 * 666 == 1_998
        assert latency["insufficient_samples"] is True


def test_full_samples_are_sufficient():
    reports = run_benchmark(
        _admit_only(COLD_QUERY_CELL),
        seed=17,
        warmup=lambda *_args: (),
        measure=_full_measure,
        read_resources=_resources,
    )

    report = next(report for report in reports if report.cell == COLD_QUERY_CELL)
    for method in METHODS:
        latency = report.latency_by_method[method]
        assert latency["count"] == 3_000
        assert latency["missing_samples"] == 0
        assert latency["insufficient_samples"] is False


def test_repeats_with_samples():
    reports = run_benchmark(
        _admit_only(COLD_QUERY_CELL),
        seed=17,
        warmup=lambda *_args: (),
        measure=lambda *_args: (),
        read_resources=_resources,
    )

    report = next(report for report in reports if report.cell == COLD_QUERY_CELL)
    assert report.observed_repeats == 3
    assert report.repeats_with_samples == 0


def test_resource_basis_label():
    reports = run_benchmark(
        _admit_only(COLD_QUERY_CELL),
        seed=17,
        warmup=lambda *_args: (),
        measure=_full_measure,
        read_resources=_resources,
    )

    admitted = next(report for report in reports if report.cell == COLD_QUERY_CELL)
    refused = next(report for report in reports if report.refusal_reason is not None)
    assert admitted.resource_basis == "post_repeat_snapshot"
    assert refused.resource_basis == "not_measured"
    assert refused.resource_peaks == (0, 0, 0, 0)


def test_report_carries_seed_plan_hash_environment():
    environment = {"runtime": "fixture-runtime"}

    def run(seed):
        return run_benchmark(
            _admit_only(COLD_QUERY_CELL),
            seed=seed,
            warmup=lambda *_args: (),
            measure=_full_measure,
            read_resources=_resources,
            environment=environment,
        )

    first = next(report for report in run(17) if report.cell == COLD_QUERY_CELL)
    again = next(report for report in run(17) if report.cell == COLD_QUERY_CELL)
    other = next(report for report in run(18) if report.cell == COLD_QUERY_CELL)
    assert first.seed == 17
    assert first.environment == environment
    assert first.query_plan_sha256 is not None
    assert first.query_plan_sha256 == again.query_plan_sha256
    assert other.query_plan_sha256 != first.query_plan_sha256

    refused = next(report for report in run(17) if report.refusal_reason is not None)
    assert refused.seed == 17
    assert refused.environment == environment
    assert refused.query_plan_sha256 is None


def test_mixed_cell_honesty_flags():
    def rebuild(_disposition, checkpoint):
        checkpoint()

    def run(cell, fault_repeat):
        reports = run_benchmark(
            _admit_only(cell),
            seed=17,
            warmup=lambda *_args: (),
            measure=_full_measure,
            read_resources=_resources,
            rebuild=rebuild,
            fault_repeat=fault_repeat,
        )
        return next(report for report in reports if report.cell == cell)

    no_fault = run(MIXED_CELL, None)
    assert no_fault.mixed_latency_concurrent_ingest is False
    assert no_fault.fault_probe == "not_run"

    with_fault = run(MIXED_CELL, 2)
    assert with_fault.mixed_latency_concurrent_ingest is False
    assert with_fault.fault_probe == "run"

    query = run(COLD_QUERY_CELL, 2)
    assert query.fault_probe == "not_run"

