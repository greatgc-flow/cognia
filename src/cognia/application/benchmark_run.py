"""Application entry point for synthetic benchmark orchestration."""

import hashlib
from collections.abc import Callable, Hashable, Iterable, Mapping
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
    """Retain a planned cell and its measured and optional probe observations.

    ``warmup_policy`` is ``skipped_cold`` or ``measured_queries`` for admitted cells.
    ``resource_basis`` is ``post_repeat_snapshot`` (one reading after each repeat, not
    an in-run peak) for admitted cells; refused cells keep zero peaks and say so.
    ``fault_probe`` is ``run`` only for mixed cells with a rebuild and a fault repeat.
    ``mixed_latency_concurrent_ingest`` is always False: latency is taken before the
    rebuild and update probes, so it is not measured under concurrent ingest.
    """

    cell: Cell
    refusal_reason: str | None
    planned_repeats: int
    observed_repeats: int = 0
    latency_by_method: dict[str, dict[str, int | float | bool | None]] = field(default_factory=dict)
    resource_peaks: _ResourcePeaks = (0, 0, 0, 0)
    rebuild_outcomes: tuple[_RebuildOutcome, ...] = ()
    update_counts: dict[str, int | float | None] | None = None
    seed: int | None = None
    query_plan_sha256: str | None = None
    environment: Mapping[str, str] | None = None
    warmup_policy: str = "not_applicable"
    repeats_with_samples: int = 0
    resource_basis: str = "not_measured"
    mixed_latency_concurrent_ingest: bool = False
    fault_probe: str = "not_run"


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
    environment: Mapping[str, str] | None = None,
) -> tuple[BenchmarkCellReport, ...]:
    """Run injected callbacks in planner order with one-based repeat numbers.

    Cold cells are not warmed; warm cells are warmed with the measured query IDs.
    Each planned query gives one latency sample per repeat; missing samples are
    counted per method and make the cell insufficient. Resources are read once after
    each repeat (``post_repeat_snapshot``). Only measured callbacks supply latency
    samples. An update observation supplies source, changed, parsed and embedded IDs
    in that order. ``seed``, ``environment`` and a SHA-256 of the planned query IDs are
    recorded on every report; ``environment=None`` means "not recorded".
    """
    reports: list[BenchmarkCellReport] = []
    for disposition in plan_matrix(admit):
        if disposition.refusal_reason is not None:
            reports.append(
                BenchmarkCellReport(
                    cell=disposition.cell,
                    refusal_reason=disposition.refusal_reason,
                    planned_repeats=disposition.measured_repeats,
                    seed=seed,
                    environment=environment,
                )
            )
            continue

        query_ids = plan_queries(disposition, seed)
        methods = disposition.retrieval_methods
        is_warm = disposition.cell[5] == "warm"
        batches: dict[str, list[tuple[float, ...]]] = {method: [] for method in methods}
        if is_warm:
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
            missing = sum(max(0, len(query_ids) - len(batch)) for batch in measured_batches)
            latency_by_method[method] = {
                **summary,
                "missing_samples": missing,
                "insufficient_samples": count < _MIN_LATENCY_SAMPLES or missing > 0,
            }
        repeats_with_samples = sum(
            all(i < len(batches[m]) and batches[m][i] for m in methods)
            for i in range(resources.count)
        )

        outcomes: tuple[_RebuildOutcome, ...] = ()
        update_counts = None
        fault_probe = "not_run"
        if disposition.cell[-1] == "mixed":
            if rebuild is not None:
                outcomes = probe_rebuild(
                    disposition, lambda checkpoint: rebuild(disposition, checkpoint), fault_repeat
                )
                if fault_repeat is not None and 1 <= fault_repeat <= disposition.measured_repeats:
                    fault_probe = "run"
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
                seed=seed,
                query_plan_sha256=hashlib.sha256(
                    ",".join(map(str, query_ids)).encode()
                ).hexdigest(),
                environment=environment,
                warmup_policy="measured_queries" if is_warm else "skipped_cold",
                repeats_with_samples=repeats_with_samples,
                resource_basis="post_repeat_snapshot",
                fault_probe=fault_probe,
            )
        )

    return tuple(reports)
