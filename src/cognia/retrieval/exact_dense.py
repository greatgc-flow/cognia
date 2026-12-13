"""Scan complete, fenced placement batches supplied by an authorized reader."""

import math
from bisect import insort
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from sys import getsizeof


def _scaled_norm(vector: Sequence[float]) -> tuple[float, float]:
    scale = 0.0
    try:
        for value in vector:
            if isinstance(value, (bool, str, bytes)):
                raise ValueError("INVALID_REQUEST")
            magnitude = abs(float(value))
            if not math.isfinite(magnitude):
                raise ValueError("INVALID_REQUEST")
            scale = max(scale, magnitude)
    except (TypeError, OverflowError, ValueError):
        raise ValueError("INVALID_REQUEST") from None
    if not scale:
        raise ValueError("INVALID_REQUEST")
    norm = math.sqrt(math.fsum((float(value) / scale) ** 2 for value in vector))
    return scale, norm


def _batch_scores(
    batch: Mapping[str, memoryview],
    authorized_ids: AbstractSet[str],
    query: Sequence[float],
    query_normalization: tuple[float, float],
    dimension: int,
    max_batch_bytes: int,
) -> Iterator[tuple[float, str]]:
    query_scale, query_norm = query_normalization
    batch_bytes = getsizeof(batch, 0)
    seen_backings: set[int] = set()
    for row_id in batch:
        if row_id not in authorized_ids:
            continue
        vector = batch[row_id]
        try:
            valid_view = (
                isinstance(vector, memoryview)
                and vector.ndim == 1 and vector.c_contiguous
                and vector.format in ("f", "@f") and vector.itemsize == 4
                and len(vector) == dimension
            )
        except ValueError:
            valid_view = False
        if not valid_view:
            raise ValueError("INVALID_REQUEST")

        batch_bytes += getsizeof(row_id) + getsizeof(vector)
        backing = vector.obj
        if backing is None:
            batch_bytes += vector.nbytes
        else:
            backing_id = id(backing)
            if backing_id not in seen_backings:
                seen_backings.add(backing_id)
                with memoryview(backing) as backing_view:
                    batch_bytes += getsizeof(backing_id) + max(
                        getsizeof(backing, 0), backing_view.nbytes,
                    )
        if batch_bytes + getsizeof(seen_backings) > max_batch_bytes:
            raise ValueError("BUDGET_EXHAUSTED")

        # Normalize scalar by scalar to avoid allocating a copy of either vector.
        vector_scale, vector_norm = _scaled_norm(vector)
        score = math.fsum(
            ((float(left) / query_scale) / query_norm) * ((right / vector_scale) / vector_norm)
            for left, right in zip(query, vector, strict=True)
        )
        yield -max(-1.0, min(1.0, score)), row_id


def scan_exact_dense(
    query: Sequence[float],
    *,
    profile_id: str,
    dimension: int,
    authorized_ids: AbstractSet[str],
    read_batches: Callable[[AbstractSet[str], str, int, int], Iterable[Mapping[str, memoryview]]],
    limit: int,
    max_batch_bytes: int = 67_108_864,
) -> tuple[tuple[str, float], ...]:
    """Rank authorized rows by normalized dot product, breaking ties by ID.

    The reader owns placement validation and must check the budget before
    allocating each batch. It must release its batch before producing another.
    """
    if (
        type(profile_id) is not str or not profile_id
        or type(dimension) is not int or dimension < 1
        or type(limit) is not int or limit < 0
        or type(max_batch_bytes) is not int or max_batch_bytes < 1
        or not isinstance(query, Sequence) or isinstance(query, (str, bytes, bytearray))
        or len(query) != dimension
    ):
        raise ValueError("INVALID_REQUEST")
    query_normalization = _scaled_norm(query)
    if not limit or not authorized_ids:
        return ()

    best: list[tuple[float, str]] = []
    for batch in read_batches(authorized_ids, profile_id, dimension, max_batch_bytes):
        for candidate in _batch_scores(
            batch, authorized_ids, query, query_normalization, dimension, max_batch_bytes,
        ):
            if len(best) < limit:
                insort(best, candidate)
            elif candidate < best[-1]:
                best.pop()
                insort(best, candidate)
        # A for loop otherwise keeps the previous batch alive during next().
        del batch

    return tuple((row_id, -negative_score) for negative_score, row_id in best)
