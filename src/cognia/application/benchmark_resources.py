"""Collect resource peaks for a planned benchmark disposition."""

from collections.abc import Callable
from dataclasses import dataclass

from cognia.application.benchmark import CellDisposition


@dataclass(frozen=True)
class ResourcePeaks:
    count: int
    peaks: tuple[float | int, float | int, float | int, float | int]


def sample_peaks(disposition: CellDisposition, read_sample: Callable[[], tuple[float, int, int, int]]):
    """Collect one resource sample per measured repeat and report independent peaks."""
    count = 0
    peaks = [0, 0, 0, 0]
    for _ in range(disposition.measured_repeats):
        sample = read_sample()
        count += 1
        peaks = [max(peak, value) for peak, value in zip(peaks, sample)]
    return ResourcePeaks(count=count, peaks=tuple(peaks))
