from typing import get_type_hints

from cognia.application.benchmark import CellDisposition, plan_matrix
from cognia.application.benchmark_resources import ResourcePeaks, sample_peaks


def _admit_all(_cell):
    return None


def _refuse_all(_cell):
    return "fixture refusal"


def test_at35_resource_return_contract():
    assert get_type_hints(sample_peaks)["return"] is ResourcePeaks


def test_at35_peaks():
    disposition = next(item for item in plan_matrix(_admit_all))
    samples = iter(((10, 400, 5, 60), (80, 200, 9, 30), (20, 300, 2, 90)))
    reads = 0

    def read_sample():
        nonlocal reads
        reads += 1
        return next(samples)

    result = sample_peaks(disposition, read_sample)

    assert reads == 3
    assert result.count == 3
    assert result.peaks == (80, 400, 9, 90)


def test_mfx35_no_samples():
    disposition = next(item for item in plan_matrix(_refuse_all))
    reads = 0

    def read_sample():
        nonlocal reads
        reads += 1
        return (1, 2, 3, 4)

    result = sample_peaks(disposition, read_sample)

    assert reads == 0
    assert result.count == 0
    assert result.peaks == (0, 0, 0, 0)
