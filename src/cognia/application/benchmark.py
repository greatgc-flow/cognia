"""Plan benchmark cells using an injected admission decision."""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import product


Cell = tuple[int, int, int, int, str, str, str]

_RETRIEVAL_METHODS = ("exact/FTS", "exact dense", "hybrid")
_MEASURED_REPEATS_PER_CELL = 3


@dataclass(frozen=True)
class CellDisposition:
    """A refusal or a cell's comparison plan, with warm-ups excluded from repeats."""

    cell: Cell
    refusal_reason: str | None
    retrieval_methods: tuple[str, ...]
    measured_repeats: int


def plan_matrix(admit: Callable[[Cell], str | None]) -> tuple[CellDisposition, ...]:
    """Plan each cell once. Admission returns None or a refusal reason."""
    dispositions: list[CellDisposition] = []
    for cell in product(
        (10_000, 100_000),  # Units
        (2, 8, 32),  # Partitions
        (1, 2, 4, 8),  # Local slots (N)
        (1, 4),  # Concurrent queries
        ("uniform", "80:20"),
        ("cold", "warm"),
        ("query", "mixed"),
    ):
        reason = admit(cell)
        if reason is None:
            disposition = CellDisposition(
                cell=cell,
                refusal_reason=None,
                retrieval_methods=_RETRIEVAL_METHODS,
                measured_repeats=_MEASURED_REPEATS_PER_CELL,
            )
        else:
            disposition = CellDisposition(cell, reason, (), 0)
        dispositions.append(disposition)
    return tuple(dispositions)
