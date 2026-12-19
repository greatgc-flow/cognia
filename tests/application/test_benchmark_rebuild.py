from collections.abc import Callable

from cognia.application.benchmark import Cell, CellDisposition, plan_matrix
from cognia.application.benchmark_rebuild import probe_rebuild


def _mixed_cells() -> tuple[CellDisposition, CellDisposition]:
    def admit(cell: Cell) -> str | None:
        return "fixture refuses N=8" if cell[2] == 8 else None

    dispositions = {item.cell: item for item in plan_matrix(admit)}
    return (
        dispositions[(10_000, 2, 1, 1, "uniform", "cold", "mixed")],
        dispositions[(10_000, 2, 8, 1, "uniform", "cold", "mixed")],
    )


class _RebuildDouble:
    def __init__(self) -> None:
        self.staged: list[int] = []
        self.published: list[int] = []

    def __call__(self, checkpoint: Callable[[], None]) -> None:
        repeat = len(self.staged) + 1
        self.staged.append(repeat)
        checkpoint()
        self.published.append(repeat)


def test_at35_rebuild_fault() -> None:
    admitted, _ = _mixed_cells()
    rebuild = _RebuildDouble()

    outcomes = probe_rebuild(admitted, rebuild, fault_repeat=2)

    assert rebuild.staged == [1, 2, 3]
    assert rebuild.published == [1, 3]
    assert outcomes == ("success", "fault", "success")
    assert outcomes.count("fault") == 1


def test_at35_rebuild_control() -> None:
    admitted, refused = _mixed_cells()
    rebuild = _RebuildDouble()

    outcomes = probe_rebuild(admitted, rebuild)

    assert rebuild.staged == [1, 2, 3]
    assert rebuild.published == [1, 2, 3]
    assert outcomes == ("success", "success", "success")
    assert outcomes.count("fault") == 0

    refused_rebuild = _RebuildDouble()
    assert probe_rebuild(refused, refused_rebuild) == ()
    assert refused_rebuild.staged == []
    assert refused_rebuild.published == []
