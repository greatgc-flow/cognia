from collections.abc import Mapping

import pytest

from cognia.lab.experiments import score as experiment_score


def _score_ranked_pool(
    qrels: Mapping[str, int], *, slots: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, object]:
    # The literal match ranks first even though dense retrieval prefers second.
    return experiment_score.score(
        {"second": "garden", "first": "orchard", "third": "forest"},
        "orchard",
        {"second": (1.0, 0.0), "first": (0.0, 1.0), "third": (-1.0, 0.0)},
        (1.0, 0.0),
        qrels,
        expected_ids=frozenset({"first", "second", "third"}),
        slots={} if slots is None else slots,
    )


def test_ui10_recall_one() -> None:
    assert _score_ranked_pool({"second": 1})["recall@1"] == 0.0


def test_ui10_recall_two() -> None:
    assert _score_ranked_pool({"second": 1})["recall@2"] == 1.0


def test_ui10_ndcg() -> None:
    assert _score_ranked_pool({"first": 1})["ndcg@10"] == 1.0


def test_ui21_unscored() -> None:
    result = _score_ranked_pool({})
    metric_keys = ("recall@1", "recall@2", "recall@20", "ndcg@10", "slot_accuracy")
    assert tuple(result[key] for key in metric_keys) == (None,) * len(metric_keys)


def test_ui10_tie() -> None:
    result = experiment_score.score(
        {"z": "orchard", "a": "orchard"},
        "orchard",
        {"z": (1.0, 0.0), "a": (1.0, 0.0)},
        (1.0, 0.0),
        {},
        expected_ids=frozenset({"a", "z"}),
        slots={},
    )
    assert result["hybrid"] == ["a", "z"]


def test_ui10_pool() -> None:
    with pytest.raises(ValueError) as exc:
        experiment_score.score(
            {"first": "orchard"},
            "orchard",
            {"first": (1.0, 0.0)},
            (1.0, 0.0),
            {},
            expected_ids=frozenset({"other"}),
            slots={},
        )
    assert exc.value.args[0] == "POOL_MISMATCH"


def test_ui10_cosine() -> None:
    assert _score_ranked_pool({})["cosine_scores"] == {
        "second": 1.0, "first": 0.0, "third": -1.0,
    }


def test_ui10_slot() -> None:
    result = _score_ranked_pool({}, slots={"fruit": ("apple", "apple"), "color": ("red", "green")})
    assert result["slot_accuracy"] == 0.5


def test_dense_invalid() -> None:
    with pytest.raises(ValueError) as exc:
        experiment_score.score(
            {"first": "orchard"},
            "orchard",
            {"first": (float("nan"), 0.0)},
            (1.0, 0.0),
            {},
            expected_ids=frozenset({"first"}),
            slots={},
        )
    assert exc.value.args[0] == "INVALID_VECTOR"


def test_ui10_pair() -> None:
    assert _score_ranked_pool({"first": 1, "second": 0})["labeled_pairs"] == 2
