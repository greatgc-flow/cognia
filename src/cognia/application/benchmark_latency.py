"""Summarize measured benchmark latency observations."""

from collections.abc import Iterable
from math import ceil


def summarize_latency(
    measured_batches_ms: Iterable[Iterable[float]], warmup_ms: Iterable[float]
) -> dict[str, int | float | None]:
    """Summarize measured latency batches, excluding separate warm-ups."""
    del warmup_ms
    samples = sorted(value for batch in measured_batches_ms for value in batch)
    count = len(samples)

    def percentile(percent: int) -> float | None:
        if not samples:
            return None
        return samples[ceil(percent * count / 100) - 1]

    return {
        "count": count,
        "p50_ms": percentile(50),
        "p95_ms": percentile(95),
        "p99_ms": percentile(99),
    }
