"""Plan query selection for a benchmark cell."""

from random import Random

from cognia.application.benchmark import CellDisposition


_QUERIES_PER_CELL = 1_000
_FIRST_FIFTH_QUERIES = 800


def plan_queries(disposition: CellDisposition, seed: int) -> tuple[int, ...]:
    """Return one seeded query sequence for all retrieval methods in a cell."""
    if disposition.refusal_reason is not None:
        return ()

    unit_count, _, _, _, distribution, _, _ = disposition.cell
    generator = Random(seed)
    if distribution == "uniform":
        return tuple(generator.randrange(unit_count) for _ in range(_QUERIES_PER_CELL))

    first_fifth_end = unit_count // 5
    queries = [generator.randrange(first_fifth_end) for _ in range(_FIRST_FIFTH_QUERIES)]
    queries.extend(
        generator.randrange(first_fifth_end, unit_count)
        for _ in range(_QUERIES_PER_CELL - _FIRST_FIFTH_QUERIES)
    )
    generator.shuffle(queries)
    return tuple(queries)
