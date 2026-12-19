from collections import Counter
from itertools import product

from cognia.application import benchmark


EXPECTED_CELLS = set(
    product(
        (10_000, 100_000),  # Units
        (2, 8, 32),  # Partitions
        (1, 2, 4, 8),  # Local slots (N)
        (1, 4),  # Concurrent queries
        ("uniform", "80:20"),
        ("cold", "warm"),
        ("query", "mixed"),
    )
)
EXPECTED_METHODS = Counter(("exact/FTS", "exact dense", "hybrid"))
REFUSAL_REASON = "fixture refuses N=8"


def _admit_all(cell):
    return None


def _refuse_n8(cell):
    if cell[2] == 8:
        return REFUSAL_REASON
    return None


def test_at35_matrix():
    first = tuple(benchmark.plan_matrix(_admit_all))
    second = tuple(benchmark.plan_matrix(_admit_all))
    first_cells = [disposition.cell for disposition in first]

    assert len(first_cells) == 384
    assert set(first_cells) == EXPECTED_CELLS
    assert first_cells == [disposition.cell for disposition in second]
    assert all(disposition.refusal_reason is None for disposition in first)
    for disposition in first:
        assert Counter(disposition.retrieval_methods) == EXPECTED_METHODS


def test_mfx35_skip():
    dispositions = tuple(benchmark.plan_matrix(_refuse_n8))
    expected_refusals = {cell for cell in EXPECTED_CELLS if cell[2] == 8}
    refused = [item for item in dispositions if item.refusal_reason is not None]
    admitted = [item for item in dispositions if item.refusal_reason is None]

    assert len(refused) == 96
    assert len(admitted) == 288
    assert Counter(item.cell for item in dispositions) == Counter(EXPECTED_CELLS)
    assert {item.cell for item in refused} == expected_refusals
    assert all(item.refusal_reason == REFUSAL_REASON for item in refused)
    assert {item.cell for item in admitted} == EXPECTED_CELLS - expected_refusals


def test_at35_repeat():
    dispositions = tuple(benchmark.plan_matrix(_refuse_n8))

    for item in dispositions:
        assert item.measured_repeats == (0 if item.cell[2] == 8 else 3)
    assert sum(item.measured_repeats for item in dispositions) == 864
    warm_cell_repeats = sum(
        item.measured_repeats for item in dispositions if item.cell[5] == "warm"
    )
    assert warm_cell_repeats == 432
