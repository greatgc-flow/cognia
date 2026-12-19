"""Probe a synthetic rebuild for a planned benchmark cell."""

from collections.abc import Callable
from typing import Literal

from cognia.application.benchmark import CellDisposition


class _SyntheticRebuildFault(Exception):
    """Fault raised by the probe's selected checkpoint."""


def probe_rebuild(
    disposition: CellDisposition,
    rebuild: Callable[[Callable[[], None]], None],
    fault_repeat: int | None = None,
) -> tuple[Literal["success", "fault"], ...]:
    """Record outcomes for measured repeats in an admitted mixed cell."""
    if disposition.refusal_reason is not None or disposition.cell[-1] != "mixed":
        return ()

    def checkpoint() -> None:
        pass

    def fault_checkpoint() -> None:
        raise _SyntheticRebuildFault

    outcomes: list[Literal["success", "fault"]] = []
    for repeat in range(1, disposition.measured_repeats + 1):
        try:
            rebuild(fault_checkpoint if repeat == fault_repeat else checkpoint)
        except _SyntheticRebuildFault:
            outcomes.append("fault")
        else:
            outcomes.append("success")
    return tuple(outcomes)
