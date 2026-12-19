"""Application entry point for synthetic benchmark orchestration."""

from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, field
from typing import Literal, cast

from cognia.application.benchmark import Cell, CellDisposition, plan_matrix
from cognia.application.benchmark_latency import summarize_latency
from cognia.application.benchmark_rebuild import probe_rebuild
from cognia.application.benchmark_resources import sample_peaks
from cognia.application.benchmark_updates import count_updates
from cognia.application.benchmark_workload import plan_queries


_QueryIds = tuple[int, ...]
_ResourceSample = tuple[float, int, int, int]
_ResourcePeaks = tuple[float | int, float | int, float | int, float | int]
_RebuildOutcome = Literal["success", "fault"]
_UpdateIds = tuple[
    Iterable[Hashable], Iterable[Hashable], Iterable[Hashable], Iterable[Hashable]
]
_MIN_LATENCY_SAMPLES = 1_000


@dataclass(frozen=True)
class BenchmarkCellReport:
    """Retain a planned cell and its measured and optional probe observations."""

    cell: Cell
    refusal_reason: str | None
    planned_repeats: int
    observed_repeats: int = 0
    latency_by_method: dict[str, dict[str, int | float | bool | None]] = field(default_factory=dict)
    resource_peaks: _ResourcePeaks = (0, 0, 0, 0)
    rebuild_outcomes: tuple[_RebuildOutcome, ...] = ()
    update_counts: dict[str, int | float] | None = None


def run_benchmark(
    admit: Callable[[Cell], str | None],
    *,
    seed: int,
    warmup: Callable[[CellDisposition, str, _QueryIds], object],
    measure: Callable[[CellDisposition, str, int, _QueryIds], Iterable[float]],
    read_resources: Callable[[CellDisposition, int], _ResourceSample],
    rebuild: Callable[[CellDisposition, Callable[[], None]], None] | None = None,
    fault_repeat: int | None = None,
    observe_update: Callable[[CellDisposition], _UpdateIds] | None = None,
) -> tuple[BenchmarkCellReport, ...]:
    """Run injected callbacks in planner order with one-based repeat numbers.

    Only measured callbacks supply latency samples. An update observation supplies
    source, changed, parsed and embedded IDs in that order.
    """
    reports: list[BenchmarkCellReport] = []
    for disposition in plan_matrix(admit):
        if disposition.refusal_reason is not None:
            reports.append(
                BenchmarkCellReport(
                    cell=disposition.cell,
                    refusal_reason=disposition.refusal_reason,
                    planned_repeats=disposition.measured_repeats,
                )
            )
            continue

        query_ids = plan_queries(disposition, seed)
        methods = disposition.retrieval_methods
        batches: dict[str, list[tuple[float, ...]]] = {method: [] for method in methods}
        for method in methods:
            warmup(disposition, method, query_ids)

        repeats = iter(range(1, disposition.measured_repeats + 1))

        def read_after_repeat() -> _ResourceSample:
            repeat = next(repeats)
            for method in methods:
                batches[method].append(tuple(measure(disposition, method, repeat, query_ids)))
            return read_resources(disposition, repeat)

        resources = sample_peaks(disposition, read_after_repeat)
        latency_by_method: dict[str, dict[str, int | float | bool | None]] = {}
        for method, measured_batches in batches.items():
            summary = summarize_latency(measured_batches, ())
            count = cast(int, summary["count"])
            latency_by_method[method] = {
                **summary,
                "insufficient_samples": count < _MIN_LATENCY_SAMPLES,
            }

        outcomes: tuple[_RebuildOutcome, ...] = ()
        update_counts = None
        if disposition.cell[-1] == "mixed":
            if rebuild is not None:
                outcomes = probe_rebuild(
                    disposition, lambda checkpoint: rebuild(disposition, checkpoint), fault_repeat
                )
            if observe_update is not None:
                update_counts = count_updates(*observe_update(disposition))

        reports.append(
            BenchmarkCellReport(
                cell=disposition.cell,
                refusal_reason=disposition.refusal_reason,
                planned_repeats=disposition.measured_repeats,
                observed_repeats=resources.count,
                latency_by_method=latency_by_method,
                resource_peaks=resources.peaks,
                rebuild_outcomes=outcomes,
                update_counts=update_counts,
            )
        )

    return tuple(reports)
