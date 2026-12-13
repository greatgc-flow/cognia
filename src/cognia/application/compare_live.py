"""Application boundary for the guarded offline comparison surface."""

from __future__ import annotations

import json
from _thread import LockType
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Literal, Protocol

from cognia.application import reports
from cognia.contracts.lab import ErrorInfo, LabError
from cognia.lab.artifacts.store import BlobStore

Vote = Literal["accept", "reject", "uncertain"]
ReportFormat = Literal["jsonl", "csv", "html"]


class CompareRunner(Protocol):
    """Own the run lifecycle and its committed case evidence."""

    def start(self, spec: dict) -> dict: ...
    def status(self, job_id: str) -> dict: ...
    def cancel(self, job_id: str) -> dict: ...
    def export(self, job_id: str, format: ReportFormat) -> str: ...
    def history(self, job_id: str | None) -> dict: ...
    def rankings(self, job_id: str) -> dict: ...
    def evidence(self, job_id: str, case_id: str) -> dict: ...


class LocalPreviewCache:
    """Read previews and pinned samples from registered in-memory snapshots."""

    def __init__(self, entries: Iterable[tuple[dict, dict]]) -> None:
        self._entries = {self._key(request): deepcopy(preview) for request, preview in entries}

    @staticmethod
    def _key(request: dict) -> str:
        return json.dumps({
            "repo": request["repo"], "split": request["split"], "config": request.get("config"),
            "seed": request.get("seed"), "field_map": request.get("field_map"),
        }, sort_keys=True)

    def lookup(self, request: dict) -> dict:
        preview = self._entries.get(self._key(request))
        if preview is None:
            raise LabError(ErrorInfo(
                code="OFFLINE", stage="preview", retryable=False,
                message="No local preview is registered for this dataset selection.",
            ))
        return deepcopy(preview)


@dataclass(frozen=True)
class CompareLive:
    """Serve one offline runner, registered previews, and a lab-only vote ledger.

    History returns ``runs`` without an ID and ``cases`` with an ID. Rankings
    returns ``arms`` with an ``arm_id`` and ordered ``rows`` per arm. Evidence
    supplies source text and optional byte bounds. The runner's case ledger
    authorizes feedback targets.
    """

    runner: CompareRunner
    previews: LocalPreviewCache
    lab_root: Path
    _store: BlobStore = field(init=False, repr=False, compare=False)
    _votes_lock: LockType = field(default_factory=Lock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_store", BlobStore(self.lab_root))

    def start(self, spec: dict) -> dict:
        if spec["network_policy"] != "offline":
            raise LabError(ErrorInfo(
                code="OFFLINE", stage="start", retryable=False, message="Comparison requires offline execution.",
            ))
        return self.runner.start(spec)

    def feedback(self, request: dict) -> dict:
        reports.annotate(request["run_id"], request["case_id"], request["vote"], append=self._append_vote)
        return {"ok": True}

    def _append_vote(self, run_id: str, case_id: str, vote: Vote) -> None:
        history = self.runner.history(run_id)
        if not any(row["case_id"] == case_id for row in history["cases"]):
            raise LookupError
        event = json.dumps({"run_id": run_id, "case_id": case_id, "vote": vote}, ensure_ascii=False)
        with self._votes_lock:
            path = self._store.child(self._store.root, "feedback.jsonl")
            with path.open("a", encoding="utf-8", newline="\n") as ledger:
                ledger.write(event + "\n")
