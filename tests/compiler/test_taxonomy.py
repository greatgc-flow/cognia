from hashlib import sha256
from typing import cast
from unittest.mock import Mock

import pytest

from cognia.compiler.atoms import Atom
from cognia.compiler.taxonomy import plan_membership
from cognia.domain.anchors import Anchor


ITEM_ID = "item-opc-ua"


@pytest.fixture
def opc_atom() -> Atom:
    quote = b"Industrial controllers must use OPC UA."
    evidence = cast(
        Anchor,
        Mock(
            spec=Anchor,
            start_byte=0,
            end_byte=len(quote),
            quote_hash=sha256(quote).hexdigest(),
            parser_fp=sha256(b"synthetic parser").hexdigest(),
        ),
    )
    return Atom(
        action="use OPC UA",
        scope="industrial controllers",
        polarity="positive",
        modality="requirement",
        evidence=evidence,
    )


def test_mfx06_opc(opc_atom: Atom) -> None:
    """AT05/AT25 slice: one deepest owner and one facet reference."""
    parents = {"industrial": None, "opc-ua": "industrial", "network": None}
    primary_matches = {"industrial", "opc-ua"}
    secondary_facets = {"network", "opc-ua"}

    placements = plan_membership(
        ITEM_ID, opc_atom, parents,
        primary_matches=primary_matches, secondary_facets=secondary_facets,
    )

    assert sorted((p.item_id, p.kind, p.node_id) for p in placements) == [
        (ITEM_ID, "primary", "opc-ua"),
        (ITEM_ID, "secondary", "network"),
    ]
    assert parents == {"industrial": None, "opc-ua": "industrial", "network": None}
    assert placements == plan_membership(
        ITEM_ID, opc_atom, dict(reversed(parents.items())),
        primary_matches=primary_matches, secondary_facets=secondary_facets,
    )


@pytest.mark.parametrize(
    "primary_matches",
    [frozenset(), frozenset({"industrial", "opc-ua", "automation"})],
    ids=["undefined-scope", "deepest-tie"],
)
def test_mfx06_ambiguous(opc_atom: Atom, primary_matches: frozenset[str]) -> None:
    """AT05/AT25 slice: ambiguous eligible ownership stays pending."""
    parents = {"industrial": None, "opc-ua": "industrial", "automation": "industrial"}

    placements = plan_membership(
        ITEM_ID, opc_atom, parents,
        primary_matches=primary_matches, secondary_facets=frozenset(),
    )

    assert [(p.item_id, p.kind, p.node_id) for p in placements] == [
        (ITEM_ID, "pending", None),
    ]


def test_mfx06_ambiguous_owner_returns_only_pending_placement(opc_atom: Atom) -> None:
    parents = {
        "industrial": None,
        "opc-ua": "industrial",
        "automation": "industrial",
        "network": None,
    }

    placements = plan_membership(
        ITEM_ID,
        opc_atom,
        parents,
        primary_matches={"opc-ua", "automation"},
        secondary_facets={"network"},
    )

    assert [(p.item_id, p.kind, p.node_id) for p in placements] == [
        (ITEM_ID, "pending", None),
    ]


def test_mfx07_cycle(opc_atom: Atom) -> None:
    """AT05 slice: reject a cycle anywhere in the supplied catalog."""
    parents = {"industrial": None, "network": None, "A": "B", "B": "A"}
    primary_matches = {"industrial"}
    secondary_facets = {"network"}

    with pytest.raises(ValueError, match="^CYCLE$"):
        plan_membership(
            ITEM_ID, opc_atom, parents,
            primary_matches=primary_matches, secondary_facets=secondary_facets,
        )

    assert parents == {"industrial": None, "network": None, "A": "B", "B": "A"}
    assert primary_matches == {"industrial"}
    assert secondary_facets == {"network"}
