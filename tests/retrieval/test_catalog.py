"""Offline oracles for catalog verification within one generation."""

from dataclasses import dataclass
from typing import NamedTuple

import pytest

from cognia.retrieval import catalog


class _Receipt(NamedTuple):
    generation: str
    partition: str
    placement: str


_OWNERS = (
    ("P1", frozenset({"leaf-1"})),
    ("P2", frozenset({"leaf-2"})),
)
_REQUIRED = (
    ("P1", "fts"),
    ("P2", "fts"),
    ("P2", "dense-v3"),
)

_PRIOR = "generation-1"
_CANDIDATE = "generation-2"
_P1_FTS = _Receipt(_CANDIDATE, "P1", "fts")
_P2_FTS = _Receipt(_CANDIDATE, "P2", "fts")
_P2_DENSE = _Receipt(_CANDIDATE, "P2", "dense-v3")


@dataclass
class _FakePointer:
    active_generation: str

    def advance_if_complete(self, generation: str, *, complete: bool) -> None:
        if complete:
            self.active_generation = generation


def test_mfx22_partial():
    # The prior dimension-2 dense placement cannot fill the dimension-3 requirement.
    receipts = (_P1_FTS, _P2_FTS, _Receipt(_PRIOR, "P2", "dense-v2"))

    result = catalog.verify_generation(_CANDIDATE, _OWNERS, _REQUIRED, receipts)

    assert result.complete is False


def test_x16_overlap():
    # P1 claims the leaf owned by P2, even though all placements have receipts.
    overlapping_owners = (
        ("P1", frozenset({"leaf-1", "leaf-2"})),
        _OWNERS[1],
    )

    with pytest.raises(ValueError, match="(?i)overlap"):
        catalog.verify_generation(
            _CANDIDATE, overlapping_owners, _REQUIRED, (_P1_FTS, _P2_FTS, _P2_DENSE),
        )


def test_mfx38_fake():
    pointer = _FakePointer(_PRIOR)
    prior_dense = _Receipt(_PRIOR, "P2", "dense-v3")
    incomplete = catalog.verify_generation(
        _CANDIDATE, _OWNERS, _REQUIRED, (_P1_FTS, _P2_FTS, prior_dense),
    )
    pointer.advance_if_complete(_CANDIDATE, complete=incomplete.complete)
    after_failure = pointer.active_generation

    complete = catalog.verify_generation(
        _CANDIDATE, _OWNERS, _REQUIRED, (_P1_FTS, _P2_FTS, _P2_DENSE),
    )
    pointer.advance_if_complete(_CANDIDATE, complete=complete.complete)

    assert (after_failure, pointer.active_generation) == (_PRIOR, _CANDIDATE)


def test_mfx20_inventory():
    result = catalog.verify_generation(_CANDIDATE, _OWNERS, _REQUIRED, (_P1_FTS,))

    # None denotes a partition-level gap that accounts for all its placements.
    assert (result.complete, result.gaps) == (False, (("P2", None),))
