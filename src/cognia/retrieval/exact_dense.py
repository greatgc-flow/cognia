"""Scan complete, fenced placement batches supplied by an authorized reader."""

import math
from bisect import insort
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from sys import getsizeof

import numpy as np
import numpy.typing as npt

# Rows converted to float64 at a time on the vector path (bounds scratch memory).
_CHUNK_ROWS = 1024
# Adjacent numpy scores within this gap are re-scored exactly (DESIGN §1.4).
_TIE_MARGIN = 1e-9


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


def _check_view(vector: object, dimension: int) -> None:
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


class _Budget:
    """Charge a batch's rows against ``max_batch_bytes`` in row order."""

    def __init__(self, batch: Mapping[str, memoryview], max_batch_bytes: int) -> None:
        self._max_batch_bytes = max_batch_bytes
        self._batch_bytes = getsizeof(batch, 0)
        self._seen_backings: set[int] = set()

    def add(self, row_id: str, vector: memoryview) -> None:
        self._batch_bytes += getsizeof(row_id) + getsizeof(vector)
        backing = vector.obj
        if backing is None:
            self._batch_bytes += vector.nbytes
        else:
            backing_id = id(backing)
            if backing_id not in self._seen_backings:
                self._seen_backings.add(backing_id)
                with memoryview(backing) as backing_view:
                    self._batch_bytes += getsizeof(backing_id) + max(
                        getsizeof(backing, 0), backing_view.nbytes,
                    )
        if self._batch_bytes + getsizeof(self._seen_backings) > self._max_batch_bytes:
            raise ValueError("BUDGET_EXHAUSTED")


def _scalar_score(
    vector: memoryview, query: Sequence[float], query_normalization: tuple[float, float],
) -> float:
    query_scale, query_norm = query_normalization
    # Normalize scalar by scalar to avoid allocating a copy of either vector.
    vector_scale, vector_norm = _scaled_norm(vector)
    score = math.fsum(
        ((float(left) / query_scale) / query_norm) * ((right / vector_scale) / vector_norm)
        for left, right in zip(query, vector, strict=True)
    )
    return max(-1.0, min(1.0, score))


def _vector_scan(
    batch: Mapping[str, memoryview],
    authorized_ids: AbstractSet[str],
    query: Sequence[float],
    query_normalization: tuple[float, float],
    dimension: int,
    max_batch_bytes: int,
    limit: int,
) -> tuple[tuple[str, float], ...]:
    """Score one materialised batch with numpy; re-score near-tied kept rows exactly.

    Rows are checked (authorization, view, budget) one by one in batch order as
    in the scalar loop; only the finite and non-zero value checks are deferred
    to the chunk flush, which runs before a later row's budget error propagates.
    """
    query_scale, query_norm = query_normalization
    q = np.array(
        [(float(value) / query_scale) / query_norm for value in query], dtype=np.float64,
    )
    budget = _Budget(batch, max_batch_bytes)
    ids: list[str] = []
    views: list[memoryview] = []
    parts: list[npt.NDArray[np.float64]] = []
    pending: list[memoryview] = []

    def flush() -> None:
        rows = np.stack(
            [np.frombuffer(view, dtype=np.float32) for view in pending],
        ).astype(np.float64)
        pending.clear()
        if not np.isfinite(rows).all():
            raise ValueError("INVALID_REQUEST")
        norms = np.sqrt(np.einsum("ij,ij->i", rows, rows))
        if not (norms > 0).all():
            raise ValueError("INVALID_REQUEST")
        parts.append(np.clip(np.einsum("ij,j->i", rows, q) / norms, -1.0, 1.0))

    for row_id in batch:
        if row_id not in authorized_ids:
            continue
        vector = batch[row_id]
        _check_view(vector, dimension)
        try:
            budget.add(row_id, vector)
        except ValueError:
            if pending:
                flush()  # An earlier row's value error wins, as in the scalar order.
            raise
        ids.append(row_id)
        views.append(vector)
        pending.append(vector)
        if len(pending) == _CHUNK_ROWS:
            flush()
    if pending:
        flush()
    if not ids:
        return ()

    scores = np.concatenate(parts)
    order = np.argsort(-scores, kind="stable")
    sorted_scores = scores[order]
    k = min(limit, len(ids))
    # Cluster ends: positions after which the next sorted score is more than
    # _TIE_MARGIN lower. Order across clusters equals the legacy order.
    breaks = [int(b) for b in np.flatnonzero(sorted_scores[:-1] - sorted_scores[1:] > _TIE_MARGIN)]
    end = next((b + 1 for b in breaks if b >= k - 1), len(ids))
    kept_views = {int(i): views[int(i)] for i in order[:end]}
    del views

    out: list[tuple[str, float]] = []
    start = 0
    for stop in [*(b + 1 for b in breaks if b + 1 < end), end]:
        members = [int(i) for i in order[start:stop]]
        if len(members) == 1:
            out.append((ids[members[0]], float(scores[members[0]])))
        else:
            exact = sorted(
                (-_scalar_score(kept_views[i], query, query_normalization), ids[i])
                for i in members
            )
            out.extend((row_id, -negative_score) for negative_score, row_id in exact)
        start = stop
        if len(out) >= limit:
            break
    return tuple(out[:limit])


def _batch_scores(
    batch: Mapping[str, memoryview],
    authorized_ids: AbstractSet[str],
    query: Sequence[float],
    query_normalization: tuple[float, float],
    dimension: int,
    max_batch_bytes: int,
) -> Iterator[tuple[float, str]]:
    budget = _Budget(batch, max_batch_bytes)
    for row_id in batch:
        if row_id not in authorized_ids:
            continue
        vector = batch[row_id]
        _check_view(vector, dimension)
        budget.add(row_id, vector)
        yield -_scalar_score(vector, query, query_normalization), row_id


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

    batches = read_batches(authorized_ids, profile_id, dimension, max_batch_bytes)
    # Only an already materialised single batch is vectorised; lazy readers
    # keep the one-batch-at-a-time scalar loop.
    if (
        isinstance(batches, (tuple, list)) and type(batches) in (tuple, list)
        and len(batches) == 1
    ):
        batch = batches[0]
        del batches
        return _vector_scan(
            batch, authorized_ids, query, query_normalization, dimension, max_batch_bytes, limit,
        )

    best: list[tuple[float, str]] = []
    for batch in batches:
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
