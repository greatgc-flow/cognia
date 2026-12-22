"""Offline oracles for the exact dense scan and its placement reader seam."""

import math
import random
import struct
import tracemalloc
from array import array
from sys import getsizeof
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any

import pytest

from cognia.retrieval import exact_dense

_CAP = 67_108_864
_PROFILE = "fixture-profile"
_AUTHORIZED = frozenset({"visible"})
_QUERY = (1.0, 0.0)


@dataclass(frozen=True)
class _Placement:
    """Synthetic completion receipt for one authorized profile and dimension."""

    batches: Callable[[int], Iterable[Mapping[str, memoryview]]]
    committed_fence: int = 7
    expected_fence: int = 7
    complete: bool = True
    byte_cap: int = _CAP
    authorized_ids: AbstractSet[str] = _AUTHORIZED

    def read_batches(
        self, ids: AbstractSet[str], profile_id: str, dimension: int, max_batch_bytes: int
    ) -> Iterable[Mapping[str, memoryview]]:
        if not self.complete or self.committed_fence != self.expected_fence:
            raise AssertionError("Fixture requires placement completion under the current fence")
        if (ids, profile_id, dimension, max_batch_bytes) != (
            self.authorized_ids, _PROFILE, 2, self.byte_cap,
        ):
            raise AssertionError("Reader request differs from the authorized fixture scope")
        return self.batches(max_batch_bytes)


class _UnexpectedRow(Mapping[str, memoryview]):
    def __getitem__(self, key: str) -> memoryview:
        if key == "forbidden":
            raise AssertionError("The scanner fetched a forbidden vector before filtering")
        if key != "visible":
            raise KeyError(key)
        return memoryview(array("f", (9.0, 0.0)))

    def __iter__(self) -> Iterator[str]:
        return iter(("forbidden", "visible"))

    def __len__(self) -> int:
        return 2


def _scan(query: Sequence[float], placement: _Placement, **options: int):
    return exact_dense.scan_exact_dense(
        query, profile_id=_PROFILE, dimension=2, authorized_ids=placement.authorized_ids,
        read_batches=placement.read_batches, limit=2, **options,
    )


def _error_code(query: Sequence[float], placement: _Placement, **options: int) -> str | None:
    try:
        _scan(query, placement, **options)
    except ValueError as error:
        return str(error)
    return None


def _rows(*vectors: tuple[float, ...]) -> _Placement:
    rows = tuple((f"row-{index}", vector) for index, vector in enumerate(vectors))

    def batches(_byte_cap: int) -> Iterator[Mapping[str, memoryview]]:
        for row_id, vector in rows:
            yield {row_id: memoryview(array("f", vector))}

    return _Placement(batches, authorized_ids=frozenset(row_id for row_id, _ in rows))


def test_mfx16_prefilter():
    placement = _Placement(lambda _cap: (_UnexpectedRow(),))

    assert _scan(_QUERY, placement) == (("visible", 1.0),)


def test_mfx22_dimension():
    errors = (
        _error_code((1.0, 0.0, 0.0), _rows(_QUERY)),
        _error_code(_QUERY, _rows(_QUERY, (1.0, 0.0, 0.0))),
    )

    assert errors == ("INVALID_REQUEST",) * 2


def test_dense_zero():
    zero = (0.0, 0.0)
    errors = (_error_code(zero, _rows(_QUERY)), _error_code(_QUERY, _rows(zero)))

    assert errors == ("INVALID_REQUEST",) * 2


@pytest.mark.parametrize("profile_id", ["", None, 17])
def test_dense_rejects_invalid_profile_before_reading(profile_id: Any):
    def unexpected_read(*args):
        pytest.fail("The reader was called with an invalid profile ID.")

    with pytest.raises(ValueError, match="^INVALID_REQUEST$"):
        exact_dense.scan_exact_dense(
            _QUERY, profile_id=profile_id, dimension=2, authorized_ids=_AUTHORIZED,
            read_batches=unexpected_read, limit=2,
        )


def test_dense_nan():
    nan = (float("nan"), 1.0)
    errors = (_error_code(nan, _rows(_QUERY)), _error_code(_QUERY, _rows(nan)))

    assert errors == ("INVALID_REQUEST",) * 2


def _batch(row_id: str, backing_bytes: int) -> Mapping[str, memoryview]:
    backing = bytearray(backing_bytes)
    vector = memoryview(backing)[:8].cast("f")
    vector[0] = 1.0
    return {row_id: vector}


def _planned_batches(*sizes: int) -> _Placement:
    plan = tuple((f"row-{index}", size) for index, size in enumerate(sizes))

    def batches(byte_cap: int) -> Iterator[Mapping[str, memoryview]]:
        for row_id, size in plan:
            if size > byte_cap:
                raise ValueError("BUDGET_EXHAUSTED")
            yield _batch(row_id, size)

    return _Placement(batches, authorized_ids=frozenset(row_id for row_id, _ in plan))


def test_dense_cap():
    # Each 8-byte view owns a large backing buffer. Retaining two breaks the cap.
    backing_bytes = 40 * 1024 * 1024
    tracemalloc.start()
    try:
        result = _scan(_QUERY, _planned_batches(backing_bytes, backing_bytes))
        producer_error = _error_code(_QUERY, _planned_batches(_CAP + 1))
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    small_cap = 4096
    oversized = _batch("visible", small_cap + 1)
    consumer_error = _error_code(
        _QUERY, _Placement(lambda _cap: (oversized,), byte_cap=small_cap), max_batch_bytes=small_cap,
    )

    assert (len(result), backing_bytes <= peak_bytes <= _CAP, producer_error, consumer_error) == (
        2, True, "BUDGET_EXHAUSTED", "BUDGET_EXHAUSTED",
    )


# --- D8a: vector-path pins (DESIGN §1.7) -------------------------------------------------

_BIG_CAP = 1 << 30
_Rows = Mapping[str, memoryview]


def _f32(*values: float) -> memoryview:
    return memoryview(array("f", values))


def _oracle_norm(vector: Iterable[Any]) -> tuple[float, float]:
    values = [float(value) for value in vector]
    scale = max(abs(value) for value in values)
    return scale, math.sqrt(math.fsum((value / scale) ** 2 for value in values))


def _oracle_score(query: Sequence[Any], row: memoryview) -> float:
    # Today's formula, copied inline: never routed through exact_dense._scalar_score.
    query_scale, query_norm = _oracle_norm(query)
    row_scale, row_norm = _oracle_norm(row)
    score = math.fsum(
        ((float(left) / query_scale) / query_norm) * ((float(right) / row_scale) / row_norm)
        for left, right in zip(query, row, strict=True)
    )
    return max(-1.0, min(1.0, score))


def _oracle(query: Sequence[Any], rows: _Rows, limit: int) -> tuple[tuple[str, float], ...]:
    ranked = sorted((-_oracle_score(query, rows[row_id]), row_id) for row_id in rows)
    return tuple((row_id, -negative) for negative, row_id in ranked[:limit])


def _ids(result: Sequence[tuple[str, float]]) -> tuple[str, ...]:
    return tuple(row_id for row_id, _ in result)


def _max_diff(left: Sequence[tuple[str, float]], right: Sequence[tuple[str, float]]) -> float:
    return max(abs(a - b) for (_, a), (_, b) in zip(left, right, strict=True))


def _tuple_scan(
    query: Sequence[Any], rows: _Rows, limit: int, dim: int,
    cap: int = _BIG_CAP, authorized: AbstractSet[str] | None = None,
):
    return exact_dense.scan_exact_dense(
        query, profile_id=_PROFILE, dimension=dim,
        authorized_ids=frozenset(rows) if authorized is None else authorized,
        read_batches=lambda *_: (rows,), limit=limit, max_batch_bytes=cap,
    )


def _batches_scan(
    query: Sequence[Any], batches: Sequence[_Rows], limit: int, dim: int, cap: int = _BIG_CAP,
):
    def read(*_args: Any) -> Iterator[_Rows]:
        yield from batches

    return exact_dense.scan_exact_dense(
        query, profile_id=_PROFILE, dimension=dim,
        authorized_ids=frozenset(row_id for batch in batches for row_id in batch),
        read_batches=read, limit=limit, max_batch_bytes=cap,
    )


def _gen_scan(query: Sequence[Any], rows: _Rows, limit: int, dim: int, cap: int = _BIG_CAP):
    return _batches_scan(query, [{row_id: rows[row_id]} for row_id in rows], limit, dim, cap)


def _tuple_error(query: Sequence[Any], rows: _Rows, dim: int, cap: int = _BIG_CAP) -> str | None:
    try:
        _tuple_scan(query, rows, 2, dim, cap)
    except ValueError as error:
        return str(error)
    return None


def _gauss_rows(seed: int, count: int, dim: int) -> tuple[tuple[float, ...], dict[str, memoryview]]:
    rng = random.Random(seed)
    rows = {f"r{index:04d}": _f32(*(rng.gauss(0.0, 1.0) for _ in range(dim))) for index in range(count)}
    return tuple(rng.gauss(0.0, 1.0) for _ in range(dim)), rows


def _near_tie_rows() -> tuple[tuple[float, ...], dict[str, memoryview]]:
    x = array("f", (1e-3,))[0]
    below = struct.unpack("<f", struct.pack("<I", struct.unpack("<I", struct.pack("<f", x))[0] - 1))[0]
    rows = {"a": _f32(1.0, x, 0.0, 0.0), "b": _f32(1.0, below, 0.0, 0.0)}
    for index in range(10):
        rows[f"f{index:02d}"] = _f32(0.05 * index, 0.0, 1.0, 0.0)
    return (1.0, 1e-6, 0.0, 0.0), rows


def _separated_rows() -> tuple[tuple[float, ...], dict[str, memoryview]]:
    rows = {}
    for index in range(1000):
        x = -0.999 + 0.0019 * index
        rows[f"a{index:04d}"] = _f32(x, math.sqrt(1.0 - x * x))
    return (1.0, 0.0), rows


def test_d8_error_precedence_matches_scalar_order():
    small_cap = 4096
    nan_row = _f32(float("nan"), 1.0)
    zero_row = _f32(0.0, 0.0)
    oversized = _batch("x", small_cap + 1)["x"]

    errors = (
        _tuple_error(_QUERY, {"a": nan_row, "b": oversized}, 2, small_cap),
        _tuple_error(_QUERY, {"a": oversized, "b": nan_row}, 2, small_cap),
        _tuple_error(_QUERY, {"a": zero_row, "b": oversized}, 2, small_cap),
    )

    assert errors == ("INVALID_REQUEST", "BUDGET_EXHAUSTED", "INVALID_REQUEST")


def test_d8_rejects_invalid_row_views():
    bad_views: tuple[Any, ...] = (
        b"\0" * 8,
        memoryview(array("d", (1.0, 0.0))),
        memoryview(array("f", (1.0, 0.0, 0.0, 0.0)))[::2],
        _f32(1.0, 0.0, 0.0),
    )

    errors = tuple(_tuple_error(_QUERY, {"x": view}, 2) for view in bad_views)

    assert errors == ("INVALID_REQUEST",) * 4


class _InterleavedForbidden(Mapping[str, memoryview]):
    def __init__(self, visible: Mapping[str, memoryview]):
        self._visible = visible
        self._order = tuple(
            row_id for index in range(len(visible)) for row_id in (f"f{index:04d}", f"v{index:04d}")
        )

    def __getitem__(self, key: str) -> memoryview:
        if key.startswith("f"):
            raise AssertionError("The scanner fetched a forbidden vector before filtering")
        return self._visible[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._order)

    def __len__(self) -> int:
        return len(self._order)


def test_d8_prefilter_large_batch():
    rng = random.Random(8)
    visible = {f"v{index:04d}": _f32(*(rng.gauss(0.0, 1.0) for _ in range(16))) for index in range(1500)}
    query = tuple(rng.gauss(0.0, 1.0) for _ in range(16))
    batch = _InterleavedForbidden(visible)

    result = _tuple_scan(query, batch, 5, 16, authorized=frozenset(visible))

    expected = _oracle(query, visible, 5)
    assert (len(batch), _ids(result)) == (3000, _ids(expected))
    assert _max_diff(result, expected) <= 1e-12


def test_d8_vector_path_cap():
    backing_bytes = 40 * 1024 * 1024
    tracemalloc.start()
    try:
        backing = bytearray(backing_bytes)
        first = memoryview(backing)[:8].cast("f")
        second = memoryview(backing)[8:16].cast("f")
        first[0] = 1.0
        second[1] = 1.0
        result = _tuple_scan(_QUERY, {"a": first, "b": second}, 2, 2, _CAP)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert (_ids(result), backing_bytes <= peak_bytes <= _CAP) == (("a", "b"), True)


def _legacy_budget(batch: _Rows, authorized: AbstractSet[str]) -> int:
    # Recomputes exact_dense's batch accounting; the scan checks `total + set size > cap` per row.
    total = getsizeof(batch, 0)
    seen: set[int] = set()
    peak = 0
    for row_id in batch:
        if row_id not in authorized:
            continue
        vector = batch[row_id]
        total += getsizeof(row_id) + getsizeof(vector)
        backing = vector.obj
        if backing is None:
            total += vector.nbytes
        elif id(backing) not in seen:
            seen.add(id(backing))
            with memoryview(backing) as backing_view:
                total += getsizeof(id(backing)) + max(getsizeof(backing, 0), backing_view.nbytes)
        peak = max(peak, total + getsizeof(seen))
    return peak


def test_d8_budget_boundary_matches_legacy_formula():
    shared = bytearray(64)
    rows = {
        "a": memoryview(shared)[:8].cast("f"),
        "b": memoryview(shared)[8:16].cast("f"),
        "c": _f32(0.0, 1.0),
    }
    rows["a"][0] = 1.0
    rows["b"][0] = 1.0
    rows["b"][1] = 1.0
    cap = _legacy_budget(rows, frozenset(rows))

    result = _tuple_scan(_QUERY, rows, 3, 2, cap)
    error = _tuple_error(_QUERY, rows, 2, cap - 1)

    assert (_ids(result), error) == (("a", "b", "c"), "BUDGET_EXHAUSTED")


def test_d8_parity_with_scalar_reference():
    query, rows = _gauss_rows(1227, 1000, 384)
    names = list(rows)
    thirds = [{row_id: rows[row_id] for row_id in names[start:start + 334]} for start in (0, 334, 668)]

    for limit in (1000, 10):
        expected = _oracle(query, rows, limit)
        result = _tuple_scan(query, rows, limit, 384)
        assert _ids(result) == _ids(expected)
        assert _max_diff(result, expected) <= 1e-12
        assert _ids(_batches_scan(query, thirds, limit, 384)) == _ids(expected)


def test_d8_split_tie_across_batches_matches_legacy():
    row = (0.6, 0.8)
    rows = {"a": _f32(*row), "b": _f32(*row), "z": _f32(*row)}
    split = [{"a": rows["a"], "b": rows["b"]}, {"z": rows["z"]}]

    results = tuple(
        (_batches_scan(_QUERY, split, limit, 2), _tuple_scan(_QUERY, rows, limit, 2))
        for limit in (1, 2)
    )

    assert tuple(tuple(_ids(r) for r in pair) for pair in results) == (
        (("a",), ("a",)), (("a", "b"), ("a", "b")),
    )
    assert results == tuple((_oracle(_QUERY, rows, limit),) * 2 for limit in (1, 2))


def test_d8_float32_query_components_match_legacy():
    import numpy as np

    query = (np.float32(1.0), np.float32(1.0), *(0.0,) * 6)
    rows = {f"e{axis}": _f32(*(1.0 if index == axis else 0.0 for index in range(8))) for axis in range(8)}

    result = _tuple_scan(query, rows, 8, 8)

    expected = _oracle(query, rows, 8)
    assert _ids(result) == _ids(expected)
    assert _max_diff(result, expected) <= 1e-12


def test_d8_exact_ties_break_by_id():
    rows = {
        "p": _f32(1, 2, 3, 4, 5, 6), "c": _f32(6, 5, 4, 3, 2, 1),
        "a": _f32(3, 1, 4, 6, 5, 2), "d": _f32(1, 2, 3, 4, 5, 6),
    }
    query = (1.0,) * 6

    result = _tuple_scan(query, rows, 4, 6)

    assert _ids(result) == ("a", "c", "d", "p")
    assert len({score for _, score in result}) == 1
    assert result == _oracle(query, rows, 4)


def test_d8_near_ties_use_scalar_order():
    query, rows = _near_tie_rows()
    gap = _oracle_score(query, rows["b"]) - _oracle_score(query, rows["a"])
    assert 0 < gap <= 1e-9

    result = _tuple_scan(query, rows, 2, 4)

    assert _ids(result) == ("b", "a")
    assert result == _oracle(query, rows, 2)
    # The limit cuts through the near-tie group; the group is still ranked as a whole.
    assert _tuple_scan(query, rows, 1, 4) == _oracle(query, rows, 1)


def test_d8_repeatable():
    query, rows = _gauss_rows(1227, 1000, 384)
    rows["t0000"] = _f32(*rows["r0000"])
    rows["t0005"] = _f32(*rows["r0005"])

    results = {_tuple_scan(query, rows, len(rows), 384) for _ in range(5)}

    assert len(results) == 1


def _bulk_tie_rows() -> tuple[tuple[float, ...], dict[str, memoryview]]:
    query = (1.0,) + (0.0,) * 7
    rows = {f"d{index:03d}": _f32(*query) for index in range(51)}
    rng = random.Random(51)
    index = 0
    while len(rows) < 20_000:
        row = _f32(*(rng.gauss(0.0, 1.0) for _ in range(8)))
        if _oracle_score(query, row) <= 0.9:
            rows[f"r{index:05d}"] = row
            index += 1
    return query, rows


@pytest.mark.parametrize("case", ["a", "b", "c", "d"])
def test_d8_single_batch_avoids_scalar_scoring(case: str, monkeypatch: pytest.MonkeyPatch):
    original = exact_dense._scalar_score
    calls = 0

    def counting(*args: Any, **kwargs: Any) -> float:
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(exact_dense, "_scalar_score", counting)

    if case in ("a", "c"):
        query, rows = _separated_rows()
        oracle_scores = sorted(_oracle_score(query, row) for row in rows.values())
        assert min(high - low for low, high in zip(oracle_scores, oracle_scores[1:])) > 1e-6
        scan = _tuple_scan if case == "a" else _gen_scan
        result = scan(query, rows, 1000, 2)
        expected_ids, expected_calls = _ids(_oracle(query, rows, 1000)), (0 if case == "a" else 1000)
    elif case == "b":
        query, rows = _bulk_tie_rows()
        result = _tuple_scan(query, rows, 3, 8)
        expected_ids, expected_calls = ("d000", "d001", "d002"), 51
    else:
        query, rows = _near_tie_rows()
        result = _tuple_scan(query, rows, 2, 4)
        expected_ids, expected_calls = ("b", "a"), 2

    assert (_ids(result), calls) == (expected_ids, expected_calls)
