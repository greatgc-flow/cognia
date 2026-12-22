import json
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import cast

import pytest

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
    LabError,
    LoadedModel,
    ModelProfile,
    PinnedRepo,
    ResourceRequest,
    RunSpec,
    SampleManifest,
    SamplingParams,
)
from cognia.lab.experiments.score import score
from cognia.lab.experiments.spec import freeze_run
from cognia.runtime.jobs import SQLiteJobStore
from cognia.testing.fakes import FakeEngine


PINS = {
    "revision": "b" * 40,
    "tokenizer": "c" * 64,
    "pooling": "mean",
    "prefix": "",
    "chunk": "tokens-128-v1",
    "prompt": "prompt-v1",
    "evaluator": "d" * 64,
    "code": "e" * 40,
    "device": "cpu",
    "limits": '{"max_output_tokens":32}',
}


class ScriptedEngine(FakeEngine):
    def __init__(self) -> None:
        super().__init__(token_delay=0)
        self.active: set[str] = set()
        self.peak_loaded = 0

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        model = super().load(profile, artifact)
        self.active.add(model.handle)
        self.peak_loaded = max(self.peak_loaded, len(self.active))
        return model

    def unload(self, model: LoadedModel) -> None:
        self.active.remove(model.handle)
        super().unload(model)

    def generate(
        self, model: LoadedModel, messages: list[ChatMessage],
        params: SamplingParams, cancel: CancelToken,
    ) -> Iterator[GenerateEvent]:
        yield GenerateEvent(seq=0, type="delta", text="partial output")
        yield GenerateEvent(
            seq=1,
            type="error",
            error=ErrorInfo(
                code="INSUFFICIENT_MEMORY",
                stage="generate",
                retryable=True,
                message="The model exhausted system memory.",
            ),
        )


class RecordingJobStore(SQLiteJobStore):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.claims: list[JobReceipt] = []

    def claim(self, job_id: str) -> JobReceipt:
        receipt = super().claim(job_id)
        self.claims.append(receipt)
        return receipt


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[RecordingJobStore]:
    store = RecordingJobStore(tmp_path / "jobs.sqlite3")
    try:
        yield store
    finally:
        store.close()


def _inputs(
    tmp_path: Path, engine: Engine, profile_ids: tuple[str, ...] = ("baseline",),
    *, chat: bool = False,
) -> tuple[RunSpec, list[tuple[Engine, ModelProfile, InstalledArtifact]]]:
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()
    artifact = InstalledArtifact(
        artifact_id="test-model",
        plan_digest="f" * 64,
        repo=PinnedRepo(kind="model", repo_id="test/model", commit=PINS["revision"]),
        files=(),
        local_dir=str(artifact_dir),
        verified="local",
        pinned=True,
        installed_at="2026-12-13T00:00:00Z",
    )
    profiles = [
        (
            engine,
            ModelProfile(
                profile_id=profile_id,
                artifact_id=artifact.artifact_id,
                engine=engine.engine_id,
                task="chat" if chat else "embedding",
            ),
            artifact,
        )
        for profile_id in profile_ids
    ]
    spec = RunSpec(
        task="chat" if chat else "retrieval",
        profiles=profile_ids,
        dataset=SampleManifest(
            repo=PinnedRepo(kind="dataset", repo_id="test/data", commit="a" * 40),
            config=None,
            split="test",
            seed=7,
            row_ids=("case-1",),
            field_map={"query": "text"},
        ),
        prompt_version=PINS["prompt"],
        seed=7,
        max_output_tokens=32,
        evaluator=PINS["evaluator"],
        network_policy="offline",
    )
    return spec, profiles


def _queue(jobs: SQLiteJobStore, spec: RunSpec) -> JobReceipt:
    spec_digest, pins_digest, case_ids = freeze_run(spec, PINS, spec.dataset.row_ids)
    return jobs.submit(
        JobKind.EXPERIMENT,
        "experiment",
        {"spec_digest": spec_digest, "pins_digest": pins_digest, "case_ids": list(case_ids)},
        ResourceRequest(),
    )


def _evaluate(
    engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken,
) -> tuple[CaseResult, bytes]:
    vector, query_vector = engine.embed(model, ["example", "example"])
    scores = score(
        {"doc": "example"}, "example", {"doc": vector}, query_vector,
        {"doc": 1}, expected_ids={"doc"}, slots={},
    )
    metrics = {"recall@1": cast(float, scores["recall@1"])}
    return CaseResult(case_id=case_id, status="PASS", metrics=metrics), b"case output"


def _evidence_files(root: Path) -> dict[Path, bytes]:
    return {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_ui21_oom(tmp_path: Path, jobs: SQLiteJobStore) -> None:
    from cognia.lab.experiments.runner import ExperimentRunner

    evidence_root = tmp_path / "evidence"
    runner = ExperimentRunner(jobs, evidence_root)
    spec, profiles = _inputs(tmp_path, ScriptedEngine(), chat=True)
    job = _queue(jobs, spec)

    def evaluate(engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken):
        for event in engine.generate(
            model, [ChatMessage(role="user", content=case_id)], SamplingParams(), cancel,
        ):
            if event.error is not None:
                raise LabError(event.error)
        return CaseResult(case_id=case_id, status="PASS"), b"partial output"

    runner.run(job.job_id, spec, PINS, profiles, evaluate=evaluate)
    receipt = jobs.get(job.job_id)
    result_ref = receipt.result_ref
    rows = (
        json.loads((evidence_root / result_ref).read_text(encoding="utf-8"))["cases"]
        if receipt.state == JobState.SUCCEEDED and result_ref is not None else []
    )
    assert [(row["case_id"], row["profile_id"], row["status"]) for row in rows] == [
        ("case-1", "baseline", "ERROR"),
    ]


def test_ui20_stale(tmp_path: Path, jobs: SQLiteJobStore) -> None:
    from cognia.lab.experiments.runner import ExperimentRunner

    evidence_root = tmp_path / "evidence"
    runner = ExperimentRunner(jobs, evidence_root)
    spec, profiles = _inputs(tmp_path, ScriptedEngine())
    job = _queue(jobs, spec)
    after_cancel = None

    def evaluate(engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken):
        nonlocal after_cancel
        result = _evaluate(engine, model, case_id, cancel)
        runner.cancel(job.job_id)
        after_cancel = _evidence_files(evidence_root)
        return result

    with suppress(LabError):
        runner.run(job.job_id, spec, PINS, profiles, evaluate=evaluate)
    assert (jobs.get(job.job_id).state, _evidence_files(evidence_root)) == (
        JobState.CANCELLED, after_cancel,
    )


def test_ui20_retry(tmp_path: Path, jobs: RecordingJobStore) -> None:
    from cognia.lab.experiments.runner import ExperimentRunner

    evidence_root = tmp_path / "evidence"
    runner = ExperimentRunner(jobs, evidence_root)
    spec, profiles = _inputs(tmp_path, ScriptedEngine())
    job = _queue(jobs, spec)
    old_fence = None
    linked = None
    after_retry = None

    def evaluate(engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken):
        nonlocal old_fence, linked, after_retry
        result, _ = _evaluate(engine, model, case_id, cancel)
        old_fence = jobs.get(job.job_id).fence
        # Simulate a restarted worker finishing before the old result arrives.
        jobs.reconcile_startup()
        retry = jobs.retry(job.job_id, "experiment-retry")
        restarted = ExperimentRunner(jobs, evidence_root)
        retry_profiles = [(ScriptedEngine(), profile, artifact) for _, profile, artifact in profiles]
        restarted.run(retry.job_id, spec, PINS, retry_profiles, evaluate=_evaluate)
        linked = jobs.get(retry.job_id)
        after_retry = _evidence_files(evidence_root)
        return result, b"old attempt output"

    with suppress(LabError):
        runner.run(job.job_id, spec, PINS, profiles, evaluate=evaluate)
    claim_count = sum(claim.job_id == linked.job_id for claim in jobs.claims) if linked else 0
    assert (
        claim_count,
        linked is not None and linked.job_id != job.job_id and linked.retry_of == job.job_id,
        linked.attempt if linked is not None else None,
        linked.fence if linked is not None else None,
        linked.state if linked is not None else None,
        old_fence,
        jobs.get(job.job_id).state,
        _evidence_files(evidence_root),
    ) == (1, True, 2, 1, JobState.SUCCEEDED, 1, JobState.INTERRUPTED, after_retry)


def test_ui10_serial(tmp_path: Path, jobs: SQLiteJobStore) -> None:
    from cognia.lab.experiments.runner import ExperimentRunner

    runner = ExperimentRunner(jobs, tmp_path / "evidence")
    engine = ScriptedEngine()
    spec, profiles = _inputs(tmp_path, engine, ("baseline", "candidate"))
    job = _queue(jobs, spec)

    runner.run(job.job_id, spec, PINS, profiles, evaluate=_evaluate)
    assert (engine.peak_loaded, engine.loaded, engine.active) == (
        1, ["baseline", "candidate"], set(),
    )


def test_cancel_returns_while_claim_waits(tmp_path: Path) -> None:
    from threading import Event, Thread

    from cognia.lab.experiments.runner import ExperimentRunner

    entered, release = Event(), Event()

    class BlockingJobStore(SQLiteJobStore):
        def claim(self, job_id: str) -> JobReceipt:
            entered.set()
            release.wait(timeout=10)
            return super().claim(job_id)

    store = BlockingJobStore(tmp_path / "jobs.sqlite3")
    outcome: list[BaseException | None] = []
    cancelled: list[JobReceipt] = []
    try:
        runner = ExperimentRunner(store, tmp_path / "evidence")
        spec, profiles = _inputs(tmp_path, ScriptedEngine())
        job = _queue(store, spec)

        def run() -> None:
            try:
                runner.run(job.job_id, spec, PINS, profiles, evaluate=_evaluate)
                outcome.append(None)
            except BaseException as exc:  # noqa: BLE001 - recorded for the assertions below
                outcome.append(exc)

        runner_thread = Thread(target=run, daemon=True)
        runner_thread.start()
        assert entered.wait(timeout=5)
        canceller = Thread(target=lambda: cancelled.append(runner.cancel(job.job_id)), daemon=True)
        canceller.start()
        canceller.join(timeout=1)
        blocked = canceller.is_alive()
        release.set()
        runner_thread.join(timeout=5)
        canceller.join(timeout=5)
        assert not blocked, "cancel is blocked behind a claim that is waiting"
        assert not runner_thread.is_alive()
        assert [receipt.state for receipt in cancelled] == [JobState.CANCELLED]
        assert store.get(job.job_id).state == JobState.CANCELLED
        [error] = outcome
        assert isinstance(error, LabError) and error.info.code == "INVALID_TRANSITION"
    finally:
        release.set()
        store.close()


def test_ui20_evidence(
    tmp_path: Path, jobs: SQLiteJobStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cognia.lab.experiments.runner import ExperimentRunner

    runner = ExperimentRunner(jobs, tmp_path / "evidence")
    spec, profiles = _inputs(tmp_path, ScriptedEngine())
    job = _queue(jobs, spec)
    publish_attempted = False

    def fail_receipt(*args, **kwargs):
        nonlocal publish_attempted
        publish_attempted = True
        raise OSError("scripted receipt publication failure")

    monkeypatch.setattr(runner, "_publish_receipt", fail_receipt)
    with suppress(LabError):
        runner.run(job.job_id, spec, PINS, profiles, evaluate=_evaluate)
    successes = sum(event["state"] == JobState.SUCCEEDED.value for event in jobs.events(job.job_id))
    assert (publish_attempted, successes, jobs.get(job.job_id).result_ref) == (True, 0, None)
