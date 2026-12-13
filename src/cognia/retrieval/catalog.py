"""Read-only verification for a single catalog generation."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class CatalogVerification:
    """Immutable ownership and placement lookups with gaps ordered by partition."""

    generation: str
    owners_by_leaf: Mapping[str, str]
    placements_by_partition: Mapping[str, frozenset[str]]
    gaps: tuple[tuple[str, str | None], ...]

    @property
    def complete(self) -> bool:
        return not self.gaps


def verify_generation(
    generation: str,
    owners: Iterable[tuple[str, frozenset[str]]],
    required: Iterable[tuple[str, str]],
    receipts: Iterable[tuple[str, str, str]],
) -> CatalogVerification:
    """Verify declared ownership and receipts for the requested generation.

    Receipts count only for the requested generation and expected partitions.
    A partition without receipts has one partition-level gap. Otherwise, each
    missing required placement has its own gap.
    """
    owners_by_leaf: dict[str, str] = {}
    required_by_partition: dict[str, set[str]] = {}
    for partition, leaves in owners:
        required_by_partition.setdefault(partition, set())
        for leaf in leaves:
            if owners_by_leaf.setdefault(leaf, partition) != partition:
                raise ValueError(f"Overlapping ownership for leaf {leaf!r}")
    for partition, placement in required:
        required_by_partition.setdefault(partition, set()).add(placement)

    received: dict[str, set[str]] = {}
    for receipt_generation, partition, placement in receipts:
        if receipt_generation == generation and partition in required_by_partition:
            received.setdefault(partition, set()).add(placement)

    placements_by_partition: dict[str, frozenset[str]] = {}
    gaps: list[tuple[str, str | None]] = []
    for partition, required_placements in sorted(required_by_partition.items()):
        received_placements = received.get(partition)
        if received_placements is None:
            gaps.append((partition, None))
            continue

        placements_by_partition[partition] = frozenset(received_placements)
        gaps.extend(
            (partition, placement)
            for placement in sorted(required_placements - received_placements)
        )

    return CatalogVerification(
        generation=generation,
        owners_by_leaf=MappingProxyType(owners_by_leaf),
        placements_by_partition=MappingProxyType(placements_by_partition),
        gaps=tuple(gaps),
    )
