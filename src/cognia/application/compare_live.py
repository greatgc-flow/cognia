"""Application boundary for the guarded offline comparison surface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cognia.application import reports

if TYPE_CHECKING:
    from cognia.application.lab_compare import LabCompare

Vote = Literal["accept", "reject", "uncertain"]
ReportFormat = Literal["jsonl", "csv", "html"]


@dataclass(frozen=True)
class CompareLive:
    """Bind registered offline callbacks to the LabCompare used for execution.

    History returns ``runs`` without an ID and ``cases`` with an ID. Rankings
    returns ``arms`` with an ``arm_id`` and ordered ``rows`` per arm. Evidence
    supplies source text and optional byte bounds. The vote sink authorizes the
    target and appends one lab event per call.
    """

    lab: LabCompare
    preview: Callable[[dict], dict]
    start: Callable[[dict], dict]
    status: Callable[[str], dict]
    history: Callable[[str | None], dict]
    rankings: Callable[[str], dict]
    evidence: Callable[[str, str], dict]
    append_vote: Callable[[str, str, Vote], None]

    def cancel(self, job_id: str) -> dict:
        return self.lab.cancel(job_id).model_dump(mode="json")

    def export(self, job_id: str, format: ReportFormat) -> str:
        return self.lab.report(job_id, format)

    def feedback(self, request: dict) -> dict:
        reports.annotate(request["run_id"], request["case_id"], request["vote"], append=self.append_vote)
        return {"ok": True}
