"""Plan taxonomy membership against an existing scope catalog."""

from collections.abc import Mapping, Set
from dataclasses import dataclass
from typing import Literal

from cognia.compiler.atoms import Atom


@dataclass(frozen=True)
class Placement:
    item_id: str
    kind: Literal["primary", "secondary", "pending"]
    node_id: str | None


def _catalog_depths(parents: Mapping[str, str | None]) -> dict[str, int]:
    """Validate every parent chain and cache its depth from the root."""
    depths: dict[str, int] = {}
    for node in parents:
        path: list[str] = []
        seen: set[str] = set()
        current: str | None = node
        while current is not None and current not in depths:
            if current in seen:
                raise ValueError("CYCLE")
            if current not in parents:
                raise ValueError("UNKNOWN_PARENT")
            path.append(current)
            seen.add(current)
            current = parents[current]

        start_depth = 0 if current is None else depths[current] + 1
        for depth, descendant in enumerate(reversed(path), start=start_depth):
            depths[descendant] = depth
    return depths


def plan_membership(
    item_id: str,
    atom: Atom,
    parents: Mapping[str, str | None],
    *,
    primary_matches: Set[str],
    secondary_facets: Set[str],
) -> tuple[Placement, ...]:
    """Use the caller's evaluated scope matches for the supplied atom.

    Only catalog nodes can receive placements. The home comes first, followed
    by secondary references in node ID order.
    """
    # Keep atom in the typed API because the caller evaluates matches for it.
    depths = _catalog_depths(parents)
    eligible = primary_matches & depths.keys()
    deepest = max((depths[node] for node in eligible), default=-1)
    deepest_matches = [node for node in eligible if depths[node] == deepest]
    owner = deepest_matches[0] if len(deepest_matches) == 1 else None
    if owner is None:
        return (Placement(item_id, "pending", None),)

    home = Placement(item_id, "primary", owner)
    links = tuple(
        Placement(item_id, "secondary", node)
        for node in sorted(secondary_facets & depths.keys())
        if node != owner
    )
    return (home, *links)
