from hashlib import sha256
from typing import cast
from unittest.mock import Mock

import pytest

from cognia.compiler.atoms import Atom
from cognia.compiler.taxonomy import plan_maintenance, plan_membership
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


def test_mfx30_hysteresis() -> None:
    parents = {"root": None, "leaf": "root"}
    token_counts = {"root": 2000, "leaf": 2990}
    cooldown_active: set[str] = set()

    assert not plan_maintenance(
        parents, token_counts, cooldown_active=cooldown_active,
    ).proposals

    token_counts["leaf"] = 3010
    split = plan_maintenance(parents, token_counts, cooldown_active=cooldown_active)
    assert [(proposal.kind, proposal.node_id) for proposal in split.proposals] == [
        ("split", "leaf"),
    ]

    cooldown_active.add("leaf")
    token_counts["leaf"] = 2990
    assert not plan_maintenance(
        parents, token_counts, cooldown_active=cooldown_active,
    ).proposals

    token_counts["leaf"] = 1000
    assert not plan_maintenance(
        parents, token_counts, cooldown_active=cooldown_active,
    ).proposals
    assert token_counts == {"root": 2000, "leaf": 1000}
    assert cooldown_active == {"leaf"}

    cooldown_active.clear()
    merge = plan_maintenance(parents, token_counts, cooldown_active=cooldown_active)
    assert [(proposal.kind, proposal.node_id) for proposal in merge.proposals] == [
        ("merge", "leaf"),
    ]


def test_at24_subtree() -> None:
    node_ids = [f"node-{index:02}" for index in range(65)]
    root = node_ids[0]
    parents = {node_id: None if node_id == root else root for node_id in reversed(node_ids)}
    original_parents = parents.copy()
    token_counts = dict.fromkeys(node_ids, 2000)
    token_counts[node_ids[1]] = 3000
    token_counts[node_ids[2]] = 1250
    token_counts[node_ids[-1]] = 3010

    plan = plan_maintenance(parents, token_counts, cooldown_active=set())

    assert len(plan.touched_nodes) == 64
    assert list(plan.touched_nodes) == node_ids[:64]
    assert len(plan.deferred_nodes) == 1
    assert list(plan.deferred_nodes) == node_ids[64:]
    assert not plan.proposals
    assert parents == original_parents


def test_at24_resumable_cursor() -> None:
    node_ids = [f"node-{index:02}" for index in range(65)]
    root = node_ids[0]
    parents = {node_id: None if node_id == root else root for node_id in reversed(node_ids)}
    token_counts = dict.fromkeys(node_ids, 2000)
    token_counts["node-64"] = 3010

    plan1 = plan_maintenance(parents, token_counts, cooldown_active=set())

    assert len(plan1.touched_nodes) == 64
    assert plan1.deferred_nodes == ("node-64",)
    assert plan1.next_cursor == "node-63"
    assert plan1.proposals == ()

    plan2 = plan_maintenance(
        parents, token_counts, cooldown_active=set(), start_after=plan1.next_cursor,
    )

    assert plan2.touched_nodes == ("node-64",)
    assert plan2.deferred_nodes == ()
    assert plan2.next_cursor is None
    assert [(proposal.kind, proposal.node_id) for proposal in plan2.proposals] == [
        ("split", "node-64"),
    ]
    assert plan2.proposals[0].requires_review is True
    assert plan2.applied_moves == ()


def test_at24_approval() -> None:
    parents = {"split-root": None, "merge-leaf": "split-root", "small-root": None}
    token_counts = {"split-root": 3001, "merge-leaf": 1249, "small-root": 1000}

    plan = plan_maintenance(parents, token_counts, cooldown_active=set())

    assert sorted((proposal.kind, proposal.node_id) for proposal in plan.proposals) == [
        ("merge", "merge-leaf"),
        ("split", "split-root"),
    ]
    assert all(proposal.requires_review is True for proposal in plan.proposals)
    assert plan.applied_moves == ()


def test_nk1_taxonomy_negative_coverage(opc_atom: Atom) -> None:
    invalid_catalogs = [
        ({"A": "missing"}, "UNKNOWN_PARENT"),
        ({"A": "A"}, "CYCLE"),
        ({"A": "B", "B": "A"}, "CYCLE"),
    ]
    for parents, cause in invalid_catalogs:
        with pytest.raises(ValueError, match=f"^{cause}$"):
            plan_membership(
                ITEM_ID, opc_atom, parents,
                primary_matches=set(), secondary_facets=set(),
            )

        maintenance_parents = {"0-root": None, **parents}
        token_counts = dict.fromkeys(maintenance_parents, 2000)
        with pytest.raises(ValueError, match=f"^{cause}$"):
            plan_maintenance(
                maintenance_parents, token_counts,
                cooldown_active=set(), max_nodes=1,
            )
        assert maintenance_parents == {"0-root": None, **parents}

    chain = {"root": None, "mid": "root", "leaf": "mid", "facet": None}
    owned = plan_membership(
        ITEM_ID, opc_atom, chain,
        primary_matches={"root", "mid", "leaf"}, secondary_facets=set(),
    )
    assert [(p.item_id, p.kind, p.node_id) for p in owned] == [
        (ITEM_ID, "primary", "leaf"),
    ]

    pending = plan_membership(
        ITEM_ID, opc_atom, chain,
        primary_matches=set(), secondary_facets={"facet"},
    )
    assert [(p.item_id, p.kind, p.node_id) for p in pending] == [
        (ITEM_ID, "pending", None),
    ]


def test_nk1_unknown_primary_id_with_eligible_facet(opc_atom: Atom) -> None:
    placements = plan_membership(
        ITEM_ID, opc_atom, {"facet": None},
        primary_matches={"unknown-scope"}, secondary_facets={"facet"},
    )

    assert [(p.item_id, p.kind, p.node_id) for p in placements] == [
        (ITEM_ID, "pending", None),
    ]
