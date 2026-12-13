import pytest

from cognia.contracts.lab import CaseResult, LabError, PinnedRepo, RunSpec, canonical_digest
from cognia.lab.datasets.sample import build_sample
from cognia.lab.experiments import spec as experiment_spec


@pytest.fixture
def pins() -> dict[str, str]:
    return {
        "revision": "b" * 40,
        "tokenizer": "c" * 64,
        "pooling": "mean",
        "prefix": "query: ",
        "chunk": "tokens-128-v1",
        "prompt": "retrieval-v1",
        "evaluator": "d" * 64,
        "code": "e" * 40,
        "device": "cpu",
        "limits": '{"max_output_tokens":32}',
    }


def _make_spec(seed: int = 7) -> RunSpec:
    dataset = build_sample(
        PinnedRepo(kind="dataset", repo_id="org/data", commit="a" * 40),
        None,
        "test",
        7,
        [("test.jsonl", [{"q": "one"}, {"q": "two"}, {"q": "three"}])],
        {"query": "q"},
        n=3,
    )
    return RunSpec(
        task="retrieval",
        profiles=("test-embedding",),
        dataset=dataset,
        prompt_version="retrieval-v1",
        seed=seed,
        max_output_tokens=32,
        evaluator="recall",
        network_policy="offline",
    )


def test_ui21_replay(pins: dict[str, str]) -> None:
    first = _make_spec()
    second = _make_spec()
    frozen = {
        experiment_spec.freeze_run(first, pins, first.dataset.row_ids),
        experiment_spec.freeze_run(second, dict(reversed(pins.items())), second.dataset.row_ids),
    }
    assert frozen == {(first.spec_digest, canonical_digest(pins), first.dataset.row_ids)}


def test_ui21_seed(pins: dict[str, str]) -> None:
    first = _make_spec(seed=7)
    second = _make_spec(seed=8)
    first_digest, _, _ = experiment_spec.freeze_run(first, pins, first.dataset.row_ids)
    second_digest, _, _ = experiment_spec.freeze_run(second, pins, second.dataset.row_ids)
    assert len({first_digest, second_digest}) == 2


def test_ui21_evaluator(pins: dict[str, str]) -> None:
    spec = _make_spec()
    case_ids = spec.dataset.row_ids
    revised_pins = {**pins, "evaluator": "f" * 64}
    _, first_digest, _ = experiment_spec.freeze_run(spec, pins, case_ids)
    _, second_digest, _ = experiment_spec.freeze_run(spec, revised_pins, case_ids)
    assert len({first_digest, second_digest}) == 2


def test_ui21_duplicate(pins: dict[str, str]) -> None:
    spec = _make_spec()
    first, _, third = spec.dataset.row_ids
    with pytest.raises(LabError) as exc:
        experiment_spec.freeze_run(spec, pins, (first, first, third))
    assert exc.value.info.code == "DUPLICATE_CASE"


def test_ui21_pin(pins: dict[str, str]) -> None:
    spec = _make_spec()
    with pytest.raises(LabError) as exc:
        experiment_spec.freeze_run(spec, {**pins, "revision": "main"}, spec.dataset.row_ids)
    assert exc.value.info.code == "UNPINNED"


def test_ui21_pin_non_string(pins: dict[str, str]) -> None:
    spec = _make_spec()
    with pytest.raises(LabError) as exc:
        experiment_spec.freeze_run(spec, {**pins, "prefix": None}, spec.dataset.row_ids)
    assert exc.value.info.code == "UNPINNED"


def test_ui10_denominator(pins: dict[str, str]) -> None:
    spec = _make_spec()
    first, second, third = spec.dataset.row_ids
    results = {
        first: CaseResult(case_id=first, status="PASS"),
        second: CaseResult(case_id=second, status="ERROR", reason="Model failed"),
        third: CaseResult(case_id=third, status="FAIL"),
    }
    _, _, case_ids = experiment_spec.freeze_run(spec, pins, spec.dataset.row_ids)
    ledger = [results[case_id] for case_id in case_ids]
    assert (len(ledger), len(spec.dataset.row_ids)) == (3, 3)


def test_ui21_order(pins: dict[str, str]) -> None:
    spec = _make_spec()
    first, second, third = spec.dataset.row_ids
    with pytest.raises(LabError) as exc:
        experiment_spec.freeze_run(spec, pins, (second, first, third))
    assert exc.value.info.code == "SAMPLE_MISMATCH"
