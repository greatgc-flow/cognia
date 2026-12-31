import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from cognia.contracts.lab import (
    CaseResult, ChatMessage, ErrorInfo, InstalledArtifact, LabError, LoadedModel,
    ModelProfile, PinnedRepo, PlannedFile, ResourceRequest, RunSpec, SamplingParams,
)
from cognia.lab.datasets.sample import build_sample
from cognia.lab.engines.transformers_engine import TransformersEngine
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.lab.experiments.score import _fts_ranking, score
from cognia.lab.experiments.smoke import lab_data_root
from cognia.runtime.jobs import SQLiteJobStore


SYNTHETIC = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic_cks"
REVISION = "1" * 40
CASE_FAILURE = "The fixture could not be evaluated."


class LexicalEngine:
    """Provide a deterministic local handle for the model-free retrieval arm."""

    engine_id = "none"

    def load(self, profile, artifact):
        return LoadedModel(handle=artifact.artifact_id, profile_id=profile.profile_id,
                           engine=self.engine_id, device="cpu")

    def unload(self, model):
        pass


@pytest.fixture
def sources():
    digest = json.loads((SYNTHETIC / "MANIFEST.json").read_text(encoding="utf-8"))[
        "files"
    ]["examples.jsonl"]["sha256"]
    repo = PinnedRepo(kind="dataset", repo_id="cognia/synthetic-cks", commit=REVISION)
    return read_sources(SYNTHETIC / "examples.jsonl", digest, repo, "synthetic", "test")


def read_sources(path, digest, repo, config, split, *, required_languages=()):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        pytest.fail("The dataset fixture does not match its pinned digest.")
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    sample = build_sample(repo, config, split, 7, [(path.name, rows)], {"text": "source_text"},
                          n=20, id_column="id", stratify_by="language")
    by_id = {f"id:{row['id']}": row for row in rows}
    if not set(required_languages) <= {by_id[case_id]["language"] for case_id in sample.row_ids}:
        pytest.fail("The pinned sample does not cover the required languages.")
    pool = {case_id: by_id[case_id]["source_text"] for case_id in sample.row_ids}
    return sample, pool, data, digest


@pytest.fixture
def smoke_workspace(request):
    scratch = os.environ.get("COGNIA_Q4_TEST_SCRATCH")
    if not scratch:
        yield request.getfixturevalue("tmp_path")
        return
    root = Path(scratch).resolve(strict=True)
    directory = root / f"q4-{uuid4().hex}"
    directory.mkdir()
    try:
        yield directory
    finally:
        if directory.resolve() != directory:
            raise RuntimeError("The smoke workspace moved outside its registered path.")
        shutil.rmtree(directory)


@pytest.fixture
def lexical_profile(smoke_workspace, sources):
    _, _, data, digest = sources
    artifact_dir = smoke_workspace / "lexical"
    artifact_dir.mkdir()
    (artifact_dir / "examples.jsonl").write_bytes(data)
    artifact = InstalledArtifact(
        artifact_id="lexical", plan_digest=digest, pinned=True, verified="local",
        repo=PinnedRepo(kind="model", repo_id="cognia/lexical", commit=REVISION),
        files=(PlannedFile(path="examples.jsonl", size=len(data), sha256=digest,
                           digest_source="local", role="data"),),
        local_dir=str(artifact_dir), installed_at="2026-12-13T00:00:00Z",
    )
    return LexicalEngine(), ModelProfile(profile_id="lexical", artifact_id="lexical", engine="none"), artifact


@pytest.fixture
def run(smoke_workspace, sources):
    jobs = SQLiteJobStore(smoke_workspace / "jobs.sqlite3")
    evidence_root = smoke_workspace / "evidence"
    runner = ExperimentRunner(jobs, evidence_root)

    def execute(key, task, profiles, evaluate, *, device="cpu", budget=30, asset_pins=None,
                dataset=None, **options):
        # Import at execution so each offline oracle reports its own red result.
        from cognia.lab.experiments.smoke import run_smoke

        sample, _, _, digest = dataset if dataset is not None else sources
        spec = RunSpec(
            task=task, profiles=tuple(profile.profile_id for _, profile, _ in profiles),
            dataset=sample, prompt_version="q4-smoke-v1", seed=7, max_output_tokens=32,
            evaluator="q4-smoke-v1", network_policy="offline", budget_seconds=budget,
        )
        pins = {
            "revision": REVISION, "tokenizer": "profile", "pooling": "profile", "prefix": "",
            "chunk": "whole-source", "prompt": spec.prompt_version, "evaluator": spec.evaluator,
            "code": "q4-smoke-v1", "device": device, "dataset_sha256": digest,
            "limits": json.dumps({"budget_seconds": budget, "max_output_tokens": spec.max_output_tokens}),
        }
        pins.update(asset_pins or {})
        receipt, manifest = run_smoke(
            jobs, runner, spec, pins, profiles, evaluate=evaluate,
            idempotency_key=key, resources=ResourceRequest(), **options,
        )
        return receipt, manifest, runner.read_evidence(receipt.job_id), evidence_root

    try:
        yield execute
    finally:
        jobs.close()


def query_for(text):
    return re.search(r"[^\W_]+", text).group()


def outcome(case_id, payload, metrics=None):
    result = CaseResult(case_id=case_id, status="PASS", metrics=metrics or {})
    return result, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def output(root, row):
    return json.loads((root / row.output_ref).read_bytes())


@pytest.fixture
def lexical(sources):
    _, pool, _, _ = sources

    def evaluate(engine, model, case_id, cancel):
        query = query_for(pool[case_id])
        exact = sorted(doc_id for doc_id, text in pool.items() if query in text)
        return outcome(case_id, {"exact": exact, "fts5": _fts_ranking(pool, query)})

    return evaluate


def test_ui10_baseline(run, lexical_profile, lexical):
    _, _, rows, root = run("baseline", "retrieval", [lexical_profile], lexical)
    actual_cases = []
    for row in rows:
        if row.status == "PASS" and row.output_ref:
            rankings = output(root, row)
            if row.case_id in rankings["exact"] and row.case_id in rankings["fts5"]:
                actual_cases.append(row.case_id)
    assert len(actual_cases) >= 1


def test_ui10_smoke_reads_dataset_from_supplied_root(run, lexical_profile, lexical, sources, smoke_workspace):
    sample, _, data, _ = sources
    (smoke_workspace / "dataset.jsonl").write_bytes(data)
    pins = {"dataset_path": "dataset.jsonl", "dataset_license": "CC0-1.0",
            "dataset_revision": sample.repo.commit}

    _, manifest, _, _ = run("custom-root", "retrieval", [lexical_profile], lexical,
                            asset_pins=pins, data_root=smoke_workspace)

    assert manifest["cases"] == list(sample.row_ids)


def test_ui10_smoke_default_root_is_the_service_folder(
    run, lexical_profile, lexical, sources, smoke_workspace, monkeypatch,
):
    sample, _, data, _ = sources
    (smoke_workspace / "dataset.jsonl").write_bytes(data)
    pins = {"dataset_path": "dataset.jsonl", "dataset_license": "CC0-1.0",
            "dataset_revision": sample.repo.commit}
    monkeypatch.setenv("COGNIA_HOME", str(smoke_workspace))

    _, manifest, _, _ = run("default-root", "retrieval", [lexical_profile], lexical, asset_pins=pins)

    assert manifest["cases"] == list(sample.row_ids)


def test_ui21_repeat(run, lexical_profile, lexical, sources):
    first, first_manifest, first_rows, _ = run("first", "retrieval", [lexical_profile], lexical)
    second, second_manifest, second_rows, _ = run("second", "retrieval", [lexical_profile], lexical)
    ordered_cases = list(sources[0].row_ids)
    assert (
        first.job_id != second.job_id, first_manifest, first_manifest["cases"],
        [row.case_id for row in first_rows], [row.case_id for row in second_rows],
    ) == (True, second_manifest, ordered_cases, ordered_cases, ordered_cases)


def test_ui22_reads_only_canonical_manifest_bytes(run, lexical_profile, lexical, smoke_workspace):
    from cognia.lab.experiments.manifest import manifest_bytes, read_manifest

    _, manifest, _, _ = run("manifest", "retrieval", [lexical_profile], lexical)
    frozen = manifest_bytes(manifest)
    path = smoke_workspace / "smoke.json"
    path.write_bytes(frozen)
    loaded = read_manifest(path)
    path.write_bytes(frozen + b"\n")

    with pytest.raises(LabError) as error:
        read_manifest(path)

    assert (loaded, error.value.info.code) == (frozen, "BAD_REQUEST")


def test_ui10_failures(run, lexical_profile, lexical, sources):
    failed_ids = sources[0].row_ids[::2]

    def evaluate(engine, model, case_id, cancel):
        if case_id in failed_ids:
            raise LabError(ErrorInfo(code="BAD_REQUEST", stage="evaluate", retryable=False,
                                     message=CASE_FAILURE))
        return lexical(engine, model, case_id, cancel)

    _, _, rows, _ = run("failures", "retrieval", [lexical_profile], evaluate)
    assert [(row.case_id, row.reason) for row in rows if row.status == "ERROR"] == [
        (case_id, f"BAD_REQUEST: {CASE_FAILURE}") for case_id in failed_ids
    ]


@pytest.fixture
def approved_profiles():
    config = os.environ.get("COGNIA_Q4_APPROVED_PINS")
    if not config:
        pytest.skip("X-ASSETS owner-approved local profile pins are required.")
    config_path = Path(config).resolve(strict=True)
    dataset_root = lab_data_root().resolve()
    if not config_path.is_relative_to(dataset_root):
        pytest.fail("The approved pin file must be inside the registered lab data root.")
    document = json.loads(config_path.read_text(encoding="utf-8"))
    dataset_pin = document["dataset"]
    dataset_repo = PinnedRepo.model_validate(dataset_pin["repo"])
    dataset_path = dataset_root / dataset_pin["path"]
    if dataset_path.resolve(strict=True) != dataset_path or not dataset_path.is_relative_to(dataset_root):
        pytest.fail("The dataset must be inside the registered lab data root.")
    dataset = read_sources(dataset_path, dataset_pin["sha256"], dataset_repo,
                           dataset_pin["config"], dataset_pin["split"], required_languages=("ko", "en"))
    profiles = []
    pins = {"dataset_path": dataset_pin["path"], "dataset_revision": dataset_repo.commit,
            "dataset_license": dataset_pin["license"]}
    cards = {}
    engine = TransformersEngine(dataset_root, card_for=lambda artifact: cards[artifact.artifact_id])
    for entry in document["profiles"]:
        profile = ModelProfile.model_validate(entry["profile"])
        artifact = InstalledArtifact.model_validate(entry["artifact"])
        cards[artifact.artifact_id] = entry["card"]
        key = f"profile.{profile.profile_id}"
        pins[f"{key}.license"] = entry["card"]["license"]
        pins[f"{key}.revision"] = artifact.repo.commit
        pins[f"{key}.asset_sha256"] = entry["asset_sha256"]
        profiles.append((engine, profile, artifact))
    return profiles, pins, document["device"], document["budget_seconds"], dataset


@pytest.mark.live
def test_ui10_embedding(run, approved_profiles):
    profiles, pins, device, budget, dataset = approved_profiles
    profiles = [item for item in profiles if item[1].task == "embedding"]
    _, pool, _, _ = dataset
    vectors_by_profile = {}

    def evaluate(engine, model, case_id, cancel):
        if model.profile_id not in vectors_by_profile:
            vectors_by_profile[model.profile_id] = dict(zip(pool, engine.embed(model, list(pool.values())), strict=True))
        query = query_for(pool[case_id])
        rankings = score(
            pool, query, vectors_by_profile[model.profile_id], engine.embed(model, [query])[0],
            {}, expected_ids=pool.keys(), slots={},
        )
        return outcome(case_id, {key: value for key, value in rankings.items() if value is not None})

    _, _, rows, root = run("embedding", "retrieval", profiles, evaluate,
                           device=device, budget=budget, asset_pins=pins, dataset=dataset)
    assert len({row.profile_id for row in rows
                if row.status == "PASS" and row.output_ref and output(root, row)["cosine"]}) >= 2


@pytest.mark.live
def test_ui10_llm(run, approved_profiles):
    profiles, pins, device, budget, dataset = approved_profiles
    profiles = [item for item in profiles if item[1].task == "chat"]
    _, pool, _, _ = dataset

    def evaluate(engine, model, case_id, cancel):
        messages = [ChatMessage(role="user", content=(
            "Extract one named entity or identifier from the passage. Reply with its text only.\n"
            f"{pool[case_id]}"
        ))]
        params = SamplingParams(temperature=0, max_tokens=32, seed=7)
        events = list(engine.generate(model, messages, params, cancel))
        text = "".join(event.text for event in events if event.type == "delta").strip()
        if not text or not any(event.type == "done" for event in events):
            return CaseResult(case_id=case_id, status="FAIL", reason="Incomplete extraction."), None
        return outcome(case_id, {"extraction": text})

    _, _, rows, root = run("extraction", "extraction", profiles, evaluate,
                           device=device, budget=budget, asset_pins=pins, dataset=dataset)
    assert len({row.profile_id for row in rows
                if row.status == "PASS" and row.output_ref and output(root, row)["extraction"]}) >= 1
