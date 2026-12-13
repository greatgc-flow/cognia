"""Execute frozen lab comparisons and publish fenced evidence."""

import hashlib
import json
import math
import os
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, cast
from uuid import uuid4

from cognia.contracts.lab import (
    CancelToken,
    CaseResult,
    ChatMessage,
    Engine,
    ErrorInfo,
    GenerateEvent,
    InstalledArtifact,
    JobKind,
    JobReceipt,
    JobState,
    JobStore,
    LabError,
    LoadedModel,
    ModelProfile,
    RunSpec,
    SamplingParams,
    StaleFenceError,
)
from cognia.lab.experiments.spec import freeze_run


_Profile = tuple[Engine, ModelProfile, InstalledArtifact]
_Case = tuple[CaseResult, bytes | None]
_Evaluator = Callable[[Engine, LoadedModel, str, CancelToken], _Case]
_CASE_CODES = {"BAD_REQUEST", "CANCELLED", "INSUFFICIENT_MEMORY", "INSUFFICIENT_VRAM", "INTEGRITY_FAILED"}
_RECEIPT = "receipt.json"


def _error(code: str, message: str, *, retryable: bool = False) -> ErrorInfo:
    return ErrorInfo(code=code, stage="experiment", retryable=retryable, message=message)


def _case_error(exc: Exception) -> ErrorInfo:
    if isinstance(exc, LabError) and exc.info.code in _CASE_CODES:
        return exc.info
    if isinstance(exc, MemoryError):
        return _error("INSUFFICIENT_MEMORY", "The experiment exhausted system memory.", retryable=True)
    return _error("BAD_REQUEST", "The experiment could not evaluate the case.")


def _error_case(case_id: str, profile_id: str, info: ErrorInfo) -> _Case:
    result = CaseResult(
        case_id=case_id, profile_id=profile_id, status="ERROR", reason=f"{info.code}: {info.message}",
    )
    return result, None


def _same_claim(current: JobReceipt, claimed: JobReceipt) -> bool:
    return (current.job_id, current.attempt, current.fence) == (claimed.job_id, claimed.attempt, claimed.fence)


@dataclass(frozen=True)
class _JobCancel:
    jobs: JobStore
    claimed: JobReceipt

    def cancelled(self) -> bool:
        current = self.jobs.get(self.claimed.job_id)
        return current.state != JobState.RUNNING or not _same_claim(current, self.claimed)


class _CaseEngine:
    """Adapt streamed engine failures to the evaluator's exception boundary."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self.engine_id = engine.engine_id
        self.failure: ErrorInfo | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    def generate(
        self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams,
        cancel: CancelToken,
    ) -> Iterator[GenerateEvent]:
        events = self._engine.generate(model, messages, params, cancel)
        try:
            for event in events:
                if event.type == "error":
                    if self.failure is None:
                        error = event.error or _error("BAD_REQUEST", "The engine returned an error event.")
                        self.failure = _case_error(LabError(error))
                    raise LabError(self.failure)
                yield event
        finally:
            close = getattr(events, "close", None)
            if close is not None:
                close()


def _evaluate_case(
    evaluate: _Evaluator, engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken,
) -> _Case:
    case_engine = _CaseEngine(engine)
    try:
        result, payload = evaluate(cast(Engine, case_engine), model, case_id, cancel)
        if case_engine.failure is not None:
            return _error_case(case_id, model.profile_id, case_engine.failure)
        if result.case_id != case_id or result.profile_id not in (None, model.profile_id):
            raise ValueError("Case result identity differs from the frozen input.")
        if payload is not None and not isinstance(payload, bytes):
            raise ValueError("Case output must be bytes.")
        metrics = {name: value for name, value in result.metrics.items() if value is not None}
        if not all(math.isfinite(value) for value in metrics.values()):
            raise ValueError("Case metrics must be finite.")
        result = CaseResult(
            case_id=case_id, profile_id=model.profile_id, status=result.status, reason=result.reason,
            elapsed_ms=result.elapsed_ms, metrics=metrics,
        )
        return result, payload
    except Exception as exc:
        return _error_case(case_id, model.profile_id, case_engine.failure or _case_error(exc))


def _evidence_dir(job: JobReceipt) -> str:
    job_key = hashlib.sha256(job.job_id.encode()).hexdigest()
    return f"{job_key}-{job.attempt}-{job.fence}"


def _prepare_evidence(
    job: JobReceipt, frozen: dict[str, object], cases: Sequence[_Case],
) -> dict[str, bytes]:
    directory = _evidence_dir(job)
    files: dict[str, bytes] = {}
    rows = []
    for result, payload in cases:
        ref = None
        if payload is not None:
            name = f"{hashlib.sha256(payload).hexdigest()}.bin"
            files.setdefault(name, payload)
            ref = f"{directory}/{name}"
        row = result.model_dump(mode="json", exclude={"output_ref", "attempt"})
        rows.append({**row, "output_ref": ref, "attempt": job.attempt})
    manifest = {
        **frozen, "job_id": job.job_id, "attempt": job.attempt, "fence": job.fence, "cases": rows,
    }
    files[_RECEIPT] = json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return files


def _write_file(path: Path, data: bytes) -> None:
    with path.open("xb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _install_directory(source: Path, target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise FileExistsError(target.name)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        move_file = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move_file.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
        move_file.restype = wintypes.BOOL
        movefile_write_through = 0x8
        if not move_file(str(source), str(target), movefile_write_through):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        source.rename(target)
        _sync_directory(target.parent)


class ExperimentRunner:
    """One owner coordinates cancellation and evidence publication for experiment jobs.

    The job store owner reconciles interrupted claims on startup before retrying.
    """

    def __init__(self, jobs: JobStore, evidence_root: Path) -> None:
        self._jobs = jobs
        self._root = evidence_root.resolve()
        self._gate = Lock()
        self._inference = Lock()

    def run(
        self, job_id: str, spec: RunSpec, pins: Mapping[str, str], profiles: Sequence[_Profile],
        *, evaluate: _Evaluator,
    ) -> JobReceipt:
        spec_digest, pins_digest, case_ids = freeze_run(spec, pins, spec.dataset.row_ids)
        profiles = tuple(profiles)
        profile_ids = tuple(profile.profile_id for _, profile, _ in profiles)
        if (
            not profile_ids
            or profile_ids != spec.profiles
            or len(set(profile_ids)) != len(profile_ids)
            or any(
                engine.engine_id != profile.engine or artifact.artifact_id != profile.artifact_id
                for engine, profile, artifact in profiles
            )
        ):
            raise LabError(_error("BAD_REQUEST", "Profiles must match the frozen run in order."))

        with self._gate:
            self._experiment(job_id)
            request = self._jobs.request(job_id)
            frozen: dict[str, object] = {
                "spec_digest": spec_digest, "pins_digest": pins_digest, "case_ids": list(case_ids),
            }
            if any(request.get(key) != value for key, value in frozen.items()):
                raise LabError(_error("BAD_REQUEST", "The queued request differs from the frozen run."))
            claimed = self._jobs.claim(job_id)

        cancel = _JobCancel(self._jobs, claimed)
        cases: list[_Case] = []
        failure = None
        files: dict[str, bytes] = {}
        try:
            with self._inference:
                for engine, profile, artifact in profiles:
                    if cancel.cancelled():
                        break
                    cases.extend(self._run_profile(engine, profile, artifact, case_ids, cancel, evaluate))
            if not cancel.cancelled():
                files = _prepare_evidence(claimed, frozen, cases)
        except Exception as exc:
            failure = _case_error(exc)

        with self._gate:
            current = self._jobs.get(job_id)
            if not _same_claim(current, claimed):
                raise StaleFenceError(_error("STALE_FENCE", "The experiment claim is no longer current."))
            if current.state == JobState.CANCEL_REQUESTED:
                return self._jobs.transition(
                    job_id, claimed.fence, JobState.CANCELLED,
                    error=_error("CANCELLED", "The experiment was cancelled."),
                )
            if current.state != JobState.RUNNING:
                raise LabError(_error("INVALID_TRANSITION", "The experiment is no longer running."))
            if failure is None:
                try:
                    result_ref = self._publish_evidence(claimed, files)
                except (OSError, ValueError):
                    failure = _error("INTEGRITY_FAILED", "The experiment evidence could not be published.")
                else:
                    return self._jobs.transition(job_id, claimed.fence, JobState.SUCCEEDED, result_ref=result_ref)
            return self._jobs.transition(job_id, claimed.fence, JobState.FAILED, error=failure)

    def cancel(self, job_id: str) -> JobReceipt:
        with self._gate:
            self._experiment(job_id)
            return self._jobs.request_cancel(job_id)

    def _experiment(self, job_id: str) -> JobReceipt:
        receipt = self._jobs.get(job_id)
        if receipt.kind != JobKind.EXPERIMENT:
            raise LabError(_error("BAD_REQUEST", "The job is not an experiment."))
        return receipt

    @staticmethod
    def _run_profile(
        engine: Engine, profile: ModelProfile, artifact: InstalledArtifact, case_ids: tuple[str, ...],
        cancel: CancelToken, evaluate: _Evaluator,
    ) -> Iterator[_Case]:
        try:
            model = engine.load(profile, artifact)
        except Exception as exc:
            info = _case_error(exc)
            for case_id in case_ids:
                if cancel.cancelled():
                    return
                yield _error_case(case_id, profile.profile_id, info)
            return

        try:
            if model.profile_id != profile.profile_id or model.engine != profile.engine:
                raise LabError(_error("INTEGRITY_FAILED", "The engine loaded an unexpected profile."))
            for case_id in case_ids:
                if cancel.cancelled():
                    return
                yield _evaluate_case(evaluate, engine, model, case_id, cancel)
        finally:
            engine.unload(model)

    def _publish_evidence(self, job: JobReceipt, files: Mapping[str, bytes]) -> str:
        if _RECEIPT not in files or self._root.resolve() != self._root:
            raise ValueError("Invalid experiment evidence.")
        self._root.mkdir(parents=True, exist_ok=True)
        _sync_directory(self._root.parent)
        directory = _evidence_dir(job)
        target = self._root / directory
        stage = self._root / f".pending-{uuid4().hex}"
        stage.mkdir()
        try:
            for name, data in files.items():
                if name != _RECEIPT:
                    _write_file(stage / name, data)
            self._publish_receipt(stage, target, files[_RECEIPT])
            if not (target / _RECEIPT).is_file():
                raise FileNotFoundError("Missing experiment receipt.")
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        return f"{directory}/{_RECEIPT}"

    @staticmethod
    def _publish_receipt(stage: Path, target: Path, data: bytes) -> None:
        _write_file(stage / _RECEIPT, data)
        _sync_directory(stage)
        _install_directory(stage, target)

    def read_evidence(self, job_id: str) -> tuple[CaseResult, ...]:
        """Read ordered cases from the receipt referenced by a successful job."""
        job = self._experiment(job_id)
        if job.state != JobState.SUCCEEDED:
            raise LabError(_error("INVALID_TRANSITION", "The experiment has no committed evidence."))

        result_ref = f"{_evidence_dir(job)}/{_RECEIPT}"
        path = self._root / result_ref
        try:
            if job.result_ref != result_ref or path.resolve(strict=True) != path:
                raise ValueError("Invalid experiment receipt reference.")
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if (manifest["job_id"], manifest["attempt"], manifest["fence"]) != (
                job.job_id, job.attempt, job.fence,
            ):
                raise ValueError("Experiment receipt identity mismatch.")
            return tuple(CaseResult.model_validate(row) for row in manifest["cases"])
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            raise LabError(_error("INTEGRITY_FAILED", "The committed experiment evidence is invalid.")) from None
