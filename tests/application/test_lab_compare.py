import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from cognia.contracts.lab import (
    ArtifactRegistry,
    CaseResult,
    Engine,
    InstalledArtifact,
    LabError,
    LoadedModel,
    ModelProfile,
    PinnedRepo,
    PlannedFile,
    ResourceRequest,
    RunSpec,
    SampleManifest,
)
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.runtime.jobs import SQLiteJobStore


def _artifact(path: Path, *, pinned: bool = False, weights: bytes = b"model") -> InstalledArtifact:
    return InstalledArtifact(
        artifact_id=path.name,
        plan_digest="a" * 64,
        repo=PinnedRepo(kind="model", repo_id="synthetic/model", commit="b" * 40),
        files=(PlannedFile(
            path="model.gguf", size=len(weights), sha256=sha256(weights).hexdigest(),
            digest_source="upstream", role="weights",
        ),),
        local_dir=str(path),
        verified="upstream",
        pinned=pinned,
        installed_at="2026-12-13T00:00:00Z",
    )


@pytest.fixture
def lab_tmp_path(request):
    try:
        return request.getfixturevalue("tmp_path")
    except PermissionError:
        root = Path(os.environ["COGNIA_D4_TEST_SCRATCH"]) / f"d4-{uuid4().hex}"
        root.mkdir()
        return root


@pytest.fixture
def lab_dependencies(lab_tmp_path):
    root = lab_tmp_path / "lab"
    root.mkdir()
    jobs = SQLiteJobStore(root / "jobs.sqlite3")
    registry = Mock(spec=ArtifactRegistry)
    runner = ExperimentRunner(jobs, root / "evidence")
    return jobs, registry, runner, root


def test_ui12_pinned(lab_dependencies):
    from cognia.application.lab_compare import LabCompare

    jobs, registry, runner, root = lab_dependencies
    registry.list.return_value = [
        _artifact(root / "artifacts" / "pinned", pinned=True),
        _artifact(root / "artifacts" / "eligible"),
    ]
    lab = LabCompare(jobs=jobs, registry=registry, runner=runner, data_root=root)

    candidates = lab.prune_preview(in_use=frozenset())

    assert (candidates, registry.remove.call_count) == (("eligible",), 0)


def test_ui12_active(lab_dependencies):
    from cognia.application.lab_compare import LabCompare

    jobs, registry, runner, root = lab_dependencies
    registry.list.return_value = [
        _artifact(root / "artifacts" / "active"),
        _artifact(root / "artifacts" / "eligible"),
    ]
    lab = LabCompare(jobs=jobs, registry=registry, runner=runner, data_root=root)

    candidates = lab.prune_preview(in_use=frozenset({"active"}))
    unknown = lab.prune_preview(in_use=None)

    assert (candidates, unknown, registry.remove.call_count) == (("eligible",), (), 0)


def test_ui12_escape(lab_dependencies):
    from cognia.application.lab_compare import LabCompare

    jobs, registry, runner, root = lab_dependencies
    outside = root.parent / "outside"
    outside.mkdir()
    sentinel = outside / "model.gguf"
    sentinel.write_bytes(b"outside the registered root")
    registry.list.return_value = [
        _artifact(outside),
        _artifact(root / "artifacts" / "eligible"),
    ]
    lab = LabCompare(jobs=jobs, registry=registry, runner=runner, data_root=root)

    candidates = lab.prune_preview(in_use=frozenset())

    assert (candidates, registry.remove.call_count, sentinel.read_bytes()) == (
        ("eligible",), 0, b"outside the registered root",
    )


def test_ui21_model(lab_dependencies):
    from cognia.application.lab_compare import LabCompare

    jobs, registry, runner, root = lab_dependencies
    lab = LabCompare(jobs=jobs, registry=registry, runner=runner, data_root=root)
    spec = RunSpec(
        task="extraction",
        profiles=("extractor",),
        dataset=SampleManifest(
            repo=PinnedRepo(kind="dataset", repo_id="synthetic/smoke", commit="c" * 40),
            config="default", split="test", seed=0, row_ids=("smoke-1",),
            field_map={"text": "text"},
        ),
        prompt_version="prompt-v1", seed=0, max_output_tokens=32, evaluator="smoke-v1",
        network_policy="offline",
    )
    pins = {
        "revision": "b" * 40, "tokenizer": "tokenizer-v1", "pooling": "none",
        "prefix": "", "chunk": "whole-case", "prompt": "prompt-v1",
        "evaluator": "smoke-v1", "code": "test-v1", "device": "cpu", "limits": "32",
    }
    engine = Mock(spec=Engine, engine_id="llama.cpp")
    engine.load.return_value = LoadedModel(
        handle="fake", profile_id="extractor", engine="llama.cpp", device="cpu",
    )

    def evaluate(engine, model, case_id, cancel):
        return CaseResult(case_id=case_id, status="PASS"), None

    def compare(artifact, key):
        profile = ModelProfile(profile_id="extractor", artifact_id=artifact.artifact_id, engine="llama.cpp")
        return lab.compare(
            spec, pins, [(engine, profile, artifact)], evaluate=evaluate,
            idempotency_key=key, resources=ResourceRequest(),
        )

    model = root / "artifacts" / "extractor"
    first = compare(_artifact(model, weights=b"model v1"), "first-attempt")
    changed = compare(_artifact(model, weights=b"model v2"), "second-attempt")

    assert (
        first.job_id != changed.job_id,
        jobs.request(first.job_id)["pins_digest"] != jobs.request(changed.job_id)["pins_digest"],
    ) == (True, True)


def test_ui22_rejects_missing_export_parent_before_submitting(lab_dependencies):
    from cognia.application.lab_compare import LabCompare

    _, registry, runner, root = lab_dependencies
    jobs = Mock()
    lab = LabCompare(jobs=jobs, registry=registry, runner=runner, data_root=root)

    with pytest.raises(LabError) as error:
        lab.smoke(task="retrieval", offline=True, fake=True, manifest=None,
                  export_manifest=root / "missing" / "smoke.json")

    assert (error.value.info.code, jobs.submit.call_count) == ("BAD_REQUEST", 0)
