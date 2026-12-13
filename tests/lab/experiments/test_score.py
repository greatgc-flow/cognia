import math
from collections.abc import Mapping, Sequence
from typing import cast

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


@pytest.mark.parametrize(
    "raw", ["12", b"12", True, (True, 2.0)],
    ids=["str", "bytes", "bool", "bool-component"],
)
@pytest.mark.parametrize("as_query", [True, False], ids=["query", "document"])
def test_dense_invalid_vector_types(raw: object, as_query: bool) -> None:
    malformed = cast(Sequence[float], raw)
    valid = (1.0, 0.0)
    with pytest.raises(ValueError) as exc:
        experiment_score.score(
            {"first": "orchard"},
            "orchard",
            {"first": valid if as_query else malformed},
            malformed if as_query else valid,
            {},
            expected_ids=frozenset({"first"}),
            slots={},
        )
    assert exc.value.args[0] == "INVALID_VECTOR"


@pytest.mark.parametrize(
    "raw", [("apple",), ["apple", "apple"], ("apple", 1), None],
    ids=["short-tuple", "list", "non-string", "non-iterable"],
)
def test_ui10_invalid_slot(raw: object) -> None:
    with pytest.raises(ValueError) as exc:
        _score_ranked_pool({}, slots={"fruit": cast(tuple[str, str], raw)})
    assert exc.value.args[0] == "INVALID_SLOT"


@pytest.mark.parametrize("sign", [1.0, -1.0], ids=["parallel", "antiparallel"])
def test_ui10_cosine_clamps_parallel_vectors(sign: float) -> None:
    result = experiment_score.score(
        {"first": "orchard"},
        "orchard",
        {"first": (sign, sign, sign)},
        (1.0, 1.0, 1.0),
        {},
        expected_ids=frozenset({"first"}),
        slots={},
    )
    assert result["cosine_scores"] == {"first": sign}


def test_ui10_literal_bucket_matches_text() -> None:
    result = experiment_score.score(
        {"orchard": "garden", "first": "orchard"},
        "orchard",
        {"orchard": (1.0, 0.0), "first": (0.0, 1.0)},
        (1.0, 0.0),
        {},
        expected_ids=frozenset({"orchard", "first"}),
        slots={},
    )
    assert result["exact"] == ["first"]


def test_ui10_ndcg_uses_graded_hybrid_ranking() -> None:
    result = _score_ranked_pool({"first": 1, "second": 2})
    discount = math.log2(3)
    assert result["ndcg@10"] == pytest.approx((1 + 3 / discount) / (3 + 1 / discount))


def test_ui21_unscored_without_positive_qrels() -> None:
    result = _score_ranked_pool({"first": 0})
    assert (result["recall@1"], result["ndcg@10"]) == (None, None)
