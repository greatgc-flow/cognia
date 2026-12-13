"""Offline oracles for the exact dense scan and its placement reader seam."""

import tracemalloc
from array import array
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
