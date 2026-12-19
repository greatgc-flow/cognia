from random import Random

import pytest

from cognia.application.benchmark import plan_matrix
from cognia.application.benchmark_run import run_benchmark
from cognia.application.benchmark_workload import plan_queries


METHODS = ("exact/FTS", "exact dense", "hybrid")
MIXED_CELL = (10_000, 2, 1, 1, "80:20", "cold", "mixed")
QUERY_CELL = (10_000, 2, 1, 1, "80:20", "cold", "query")


def _admit_only(*cells):
    def admit(cell):
        return None if cell in cells else f"fixture refuses {cell!r}"

    return admit


def _quiet_queries():
    return {
        "warmup": lambda _disposition, _method, _query_ids: (),
        "measure": lambda _disposition, _method, _repeat, _query_ids: (),
        "read_resources": lambda _disposition, _repeat: (0, 0, 0, 0),
    }


class _RebuildDouble:
    def __init__(self):
        self.staged = []
        self.published = []

    def __call__(self, disposition, checkpoint):
        repeat = len(self.staged) + 1
        entry = (disposition.cell, repeat)
        self.staged.append(entry)
        checkpoint()
        self.published.append(entry)


def test_at35_orchestrates_admitted_and_refused_cells():
    admission = _admit_only(MIXED_CELL)
    planned = plan_matrix(admission)
    expected_dispositions = {item.cell: item for item in planned}
    admitted_cells = []
    events = []
    warmup_queries = []
    measured_queries = []
    rebuild_double = _RebuildDouble()
    permutation = list(range(1, 1_001))
    Random(41).shuffle(permutation)
    latency_batches = (permutation[:334], permutation[334:667], permutation[667:])
    resource_samples = ((10, 400, 5, 60), (80, 200, 9, 30), (20, 300, 2, 90))

    def admit(cell):
        admitted_cells.append(cell)
        return admission(cell)

    def record(disposition, *event):
        assert disposition == expected_dispositions[MIXED_CELL]
        events.append(event)

    def warmup(disposition, method, query_ids):
        record(disposition, "warmup", method)
        warmup_queries.append((method, query_ids))
        return (9_000,) * 100

    def measure(disposition, method, repeat, query_ids):
        record(disposition, "measure", repeat, method)
        measured_queries.append(query_ids)
        if method == "exact/FTS":
            return latency_batches[repeat - 1]
        if method == "exact dense":
            return (2,) * 333
        return (3,) * 334

    def read_resources(disposition, repeat):
        record(disposition, "resources", repeat)
        return resource_samples[repeat - 1]

    def rebuild(disposition, checkpoint):
        record(disposition, "rebuild")
        rebuild_double(disposition, checkpoint)

    def observe_update(disposition):
        record(disposition, "update")
        return range(1, 101), (42,), (42,), (42,)

    reports = run_benchmark(
        admit,
        seed=17,
        warmup=warmup,
        measure=measure,
        read_resources=read_resources,
        rebuild=rebuild,
        fault_repeat=2,
        observe_update=observe_update,
    )

    expected_cells = [item.cell for item in planned]
    assert admitted_cells == expected_cells
    assert [report.cell for report in reports] == expected_cells
    assert len({report.cell for report in reports}) == 384
    refused = [report for report in reports if report.refusal_reason is not None]
    assert len(refused) == 383
    for report in refused:
        assert report.refusal_reason == expected_dispositions[report.cell].refusal_reason
        assert report.planned_repeats == report.observed_repeats == 0
        assert report.latency_by_method == {}
        assert report.resource_peaks == (0, 0, 0, 0)
        assert report.rebuild_outcomes == ()
        assert report.update_counts is None

    report = next(report for report in reports if report.cell == MIXED_CELL)
    assert report.refusal_reason is None
    assert report.planned_repeats == report.observed_repeats == 3
    assert report.resource_peaks == (80, 400, 9, 90)
    expected_query_events = [("warmup", method) for method in METHODS]
    for repeat in (1, 2, 3):
        repeat_events = [("measure", repeat, method) for method in METHODS]
        repeat_events.append(("resources", repeat))
        start = events.index(repeat_events[0])
        assert events[start : start + len(repeat_events)] == repeat_events
        expected_query_events.extend(repeat_events)
    probe_events = {"rebuild", "update"}
    assert [event for event in events if event[0] not in probe_events] == expected_query_events
    assert events.count(("rebuild",)) == 3
    assert events.count(("update",)) == 1

    queries = measured_queries[0]
    assert len(measured_queries) == 9
    assert all(query_ids is queries for query_ids in measured_queries)
    assert [method for method, _ in warmup_queries] == list(METHODS)
    assert len(warmup_queries) == 3
    assert all(query_ids == queries for _, query_ids in warmup_queries)
    assert all(len(query_ids) == 1_000 for _, query_ids in warmup_queries)
    assert queries == plan_queries(expected_dispositions[MIXED_CELL], seed=17)
    assert len(queries) == 1_000
    assert sum(0 <= unit_id < 2_000 for unit_id in queries) == 800
    assert sum(2_000 <= unit_id < 10_000 for unit_id in queries) == 200
    first_outside = next(index for index, unit_id in enumerate(queries) if unit_id >= 2_000)
    assert any(unit_id < 2_000 for unit_id in queries[first_outside + 1 :])

    assert set(report.latency_by_method) == set(METHODS)
    assert report.latency_by_method["exact/FTS"] == {
        "count": 1_000,
        "p50_ms": 500,
        "p95_ms": 950,
        "p99_ms": 990,
        "insufficient_samples": False,
    }
    assert report.latency_by_method["exact dense"]["count"] == 999
    assert report.latency_by_method["exact dense"]["insufficient_samples"] is True
    assert report.latency_by_method["hybrid"]["count"] == 1_002
    assert report.latency_by_method["hybrid"]["insufficient_samples"] is False

    assert rebuild_double.staged == [(MIXED_CELL, repeat) for repeat in (1, 2, 3)]
    assert rebuild_double.published == [(MIXED_CELL, repeat) for repeat in (1, 3)]
    assert report.rebuild_outcomes == ("success", "fault", "success")
    assert report.update_counts == {
        "source_count": 100,
        "changed_count": 1,
        "changed_fraction": 0.01,
        "parse_calls": 1,
        "embedding_calls": 1,
        "unrelated_parse_calls": 0,
        "unrelated_embedding_calls": 0,
    }


def test_at35_rebuild_controls():
    rebuild = _RebuildDouble()
    update_cells = []

    def observe_update(disposition):
        update_cells.append(disposition.cell)
        return (), (), (), ()

    reports = run_benchmark(
        _admit_only(QUERY_CELL, MIXED_CELL),
        seed=17,
        rebuild=rebuild,
        observe_update=observe_update,
        **_quiet_queries(),
    )

    query_report = next(report for report in reports if report.cell == QUERY_CELL)
    mixed_report = next(report for report in reports if report.cell == MIXED_CELL)
    assert query_report.refusal_reason is None
    assert query_report.observed_repeats == 3
    assert query_report.rebuild_outcomes == ()
    assert query_report.update_counts is None
    assert update_cells == [MIXED_CELL]
    assert rebuild.staged == rebuild.published == [(MIXED_CELL, repeat) for repeat in (1, 2, 3)]
    assert mixed_report.rebuild_outcomes == ("success", "success", "success")

    failure = RuntimeError("fixture rebuild failed outside its checkpoint")
    failed_cells = []

    def fail_rebuild(disposition, checkpoint):
        failed_cells.append(disposition.cell)
        checkpoint()
        raise failure

    with pytest.raises(RuntimeError) as caught:
        run_benchmark(
            _admit_only(MIXED_CELL),
            seed=17,
            rebuild=fail_rebuild,
            fault_repeat=2,
            **_quiet_queries(),
        )

    assert caught.value is failure
    assert failed_cells == [MIXED_CELL]


def test_mfx11_keeps_update_denominators():
    other_mixed = (100_000, 2, 1, 1, "80:20", "cold", "mixed")
    observations = {
        MIXED_CELL: (range(1, 101), (42, 42), (42, 7, 7), (42, 8)),
        other_mixed: ((), (), (), ()),
    }
    update_cells = []

    def observe_update(disposition):
        update_cells.append(disposition.cell)
        return observations[disposition.cell]

    reports = run_benchmark(
        _admit_only(MIXED_CELL, other_mixed),
        seed=17,
        observe_update=observe_update,
        **_quiet_queries(),
    )

    assert update_cells == [MIXED_CELL, other_mixed]
    by_cell = {report.cell: report for report in reports}
    assert by_cell[MIXED_CELL].rebuild_outcomes == by_cell[other_mixed].rebuild_outcomes == ()
    assert by_cell[MIXED_CELL].update_counts == {
        "source_count": 100,
        "changed_count": 1,
        "changed_fraction": 0.01,
        "parse_calls": 3,
        "embedding_calls": 2,
        "unrelated_parse_calls": 2,
        "unrelated_embedding_calls": 1,
    }
    assert by_cell[other_mixed].update_counts == {
        "source_count": 0,
        "changed_count": 0,
        "changed_fraction": 0.0,
        "parse_calls": 0,
        "embedding_calls": 0,
        "unrelated_parse_calls": 0,
        "unrelated_embedding_calls": 0,
    }

    reports = run_benchmark(_admit_only(MIXED_CELL), seed=17, **_quiet_queries())
    disabled_report = next(report for report in reports if report.cell == MIXED_CELL)
    assert disabled_report.refusal_reason is None
    assert disabled_report.rebuild_outcomes == ()
    assert disabled_report.update_counts is None
