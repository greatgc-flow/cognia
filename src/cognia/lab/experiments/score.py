"""Score a frozen retrieval pool and labeled extraction slots offline."""

import math
import sqlite3
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import closing


def _unit_vector(vector: Sequence[float], dimensions: int | None = None) -> tuple[float, ...]:
    if isinstance(vector, (str, bytes, bool)):
        raise ValueError("INVALID_VECTOR")
    size = len(vector)
    if not size or (dimensions is not None and size != dimensions):
        raise ValueError("INVALID_VECTOR")
    if any(isinstance(value, bool) for value in vector):
        raise ValueError("INVALID_VECTOR")
    try:
        values = tuple(map(float, vector))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("INVALID_VECTOR") from exc
    if not all(map(math.isfinite, values)):
        raise ValueError("INVALID_VECTOR")

    # Scale first so finite nonzero vectors can be normalized at any magnitude.
    scale = max(map(abs, values))
    if not scale:
        raise ValueError("INVALID_VECTOR")
    scaled = tuple(value / scale for value in values)
    norm = math.hypot(*scaled)
    return tuple(value / norm for value in scaled)


def _fts_ranking(pool: Mapping[str, str], query: str) -> list[str]:
    terms = query.replace("\0", " ").split()
    if not pool or not terms:
        return []

    # Quote each term for the FTS query parser, in addition to binding the SQL parameter.
    phrases = ['"' + term.replace('"', '""') + '"' for term in terms]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE corpus USING fts5(doc_id UNINDEXED, body)")
        db.executemany("INSERT INTO corpus(doc_id, body) VALUES (?, ?)", pool.items())
        rows = db.execute(
            "SELECT doc_id FROM corpus WHERE corpus MATCH ? ORDER BY bm25(corpus), doc_id",
            (" OR ".join(phrases),),
        )
        return [doc_id for (doc_id,) in rows]


def _hybrid_ranking(exact: list[str], fts5: list[str], cosine: list[str]) -> list[str]:
    # Literal matches get a priority bucket. FTS5 and cosine each contribute one vote.
    literal = set(exact)
    votes = dict.fromkeys(cosine, 0.0)
    for ranking in (fts5, cosine):
        for rank, doc_id in enumerate(ranking, start=1):
            votes[doc_id] += 1 / (60 + rank)
    return sorted(votes, key=lambda doc_id: (doc_id not in literal, -votes[doc_id], doc_id))


def _ndcg_at_ten(ranking: Sequence[str], positive: Mapping[str, int]) -> float | None:
    if not positive:
        return None
    ideal = sorted(positive.values(), reverse=True)[:10]
    highest = ideal[0]

    # Scale all gains by the same power of two to avoid overflow for large grades.
    baseline = math.ldexp(1.0, -highest)
    gains = {grade: math.ldexp(1.0, grade - highest) - baseline for grade in positive.values()}
    dcg = math.fsum(
        gains.get(positive.get(doc_id, 0), 0.0) / math.log2(rank + 1)
        for rank, doc_id in enumerate(ranking[:10], start=1)
    )
    ideal_dcg = math.fsum(
        gains[grade] / math.log2(rank + 1) for rank, grade in enumerate(ideal, start=1)
    )
    return dcg / ideal_dcg


def _slot_accuracy(slots: Mapping[str, tuple[str, str]]) -> float | None:
    if not slots:
        return None
    matches = 0
    for slot in slots.values():
        if (
            not isinstance(slot, tuple)
            or len(slot) != 2
            or not all(isinstance(value, str) for value in slot)
        ):
            raise ValueError("INVALID_SLOT")
        expected, actual = slot
        matches += expected == actual
    return matches / len(slots)


def score(
    pool: Mapping[str, str],
    query: str,
    vectors: Mapping[str, Sequence[float]],
    query_vector: Sequence[float],
    qrels: Mapping[str, int],
    *,
    expected_ids: AbstractSet[str],
    slots: Mapping[str, tuple[str, str]],
) -> dict[str, object]:
    """Return rankings, hybrid retrieval metrics, slot accuracy and qrel count.

    Literal matches use a case-sensitive substring of document text. Recall and
    nDCG score the hybrid ranking only. nDCG uses gain 2^g - 1 for grade g.
    Both retrieval metrics are None when there are no positive qrels. Each qrel
    labels one query-document pair.

    Each slot contains an expected and predicted string. Slot accuracy is None
    when no slots are supplied.
    """
    if (
        pool.keys() != expected_ids
        or vectors.keys() != expected_ids
        or not qrels.keys() <= expected_ids
    ):
        raise ValueError("POOL_MISMATCH")

    unit_query = _unit_vector(query_vector)
    unit_vectors = (
        (doc_id, _unit_vector(vector, len(unit_query))) for doc_id, vector in vectors.items()
    )
    cosine_scores = {
        doc_id: max(
            -1.0,
            min(1.0, math.fsum(left * right for left, right in zip(unit_query, vector, strict=True))),
        )
        for doc_id, vector in unit_vectors
    }
    cosine = sorted(cosine_scores, key=lambda doc_id: (-cosine_scores[doc_id], doc_id))
    exact = sorted(doc_id for doc_id, body in pool.items() if query and query in body)
    fts5 = _fts_ranking(pool, query)
    hybrid = _hybrid_ranking(exact, fts5, cosine)

    positive = {doc_id: grade for doc_id, grade in qrels.items() if grade > 0}
    recalls = {
        f"recall@{k}": (
            sum(doc_id in positive for doc_id in hybrid[:k]) / len(positive) if positive else None
        )
        for k in (1, 2, 20)
    }
    return {
        "exact": exact,
        "fts5": fts5,
        "cosine": cosine,
        "cosine_scores": cosine_scores,
        "hybrid": hybrid,
        **recalls,
        "ndcg@10": _ndcg_at_ten(hybrid, positive),
        "slot_accuracy": _slot_accuracy(slots),
        "labeled_pairs": len(qrels),
    }
