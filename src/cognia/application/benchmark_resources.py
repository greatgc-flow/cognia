"""Collect resource peaks for a planned benchmark disposition."""

from collections.abc import Callable
from dataclasses import dataclass

from cognia.application.benchmark import CellDisposition


@dataclass(frozen=True)
class ResourcePeaks:
    count: int
    peaks: tuple[float | int, float | int, float | int, float | int]


def sample_peaks(
    disposition: CellDisposition,
    read_sample: Callable[[], tuple[float, int, int, int]],
) -> ResourcePeaks:
    """Collect one resource sample per measured repeat and report independent peaks."""
    count = 0
    cpu_peak: float | int = 0
    ram_peak: float | int = 0
    vram_peak: float | int = 0
    disk_peak: float | int = 0
    for _ in range(disposition.measured_repeats):
        cpu, ram, vram, disk = read_sample()
        count += 1
        cpu_peak = max(cpu_peak, cpu)
        ram_peak = max(ram_peak, ram)
        vram_peak = max(vram_peak, vram)
        disk_peak = max(disk_peak, disk)
    return ResourcePeaks(
        count=count,
        peaks=(cpu_peak, ram_peak, vram_peak, disk_peak),
    )
