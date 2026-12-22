from copy import deepcopy

import pytest

from cognia.compiler import wiki
from cognia.compiler.taxonomy import Placement
from cognia.compiler.wiki import plan_wiki_maintenance


def test_mfx06_wiki_and_mfx07_page():
    parents = {"industrial": None, "network": "industrial"}
    items = {
        "opc-ua": "Use OPC UA for industrial telemetry.",
        "mqtt": "Use MQTT for alerts.",
    }
    placements = (
        Placement("opc-ua", "primary", "industrial"),
        Placement("opc-ua", "secondary", "network"),
        Placement("mqtt", "primary", "industrial"),
    )

    pages = wiki.render_wiki_pages(parents, items, {}, placements)
    assert set(pages) == set(parents)
    assert "opc-ua" in pages["industrial"]
    assert "mqtt" in pages["industrial"]
    assert "opc-ua" in pages["network"]
    assert "industrial" in pages["network"]
    for text in items.values():
        assert [page_id for page_id, markdown in pages.items() if text in markdown] == [
            "industrial"
        ]
    assert pages == wiki.render_wiki_pages(
        dict(reversed(tuple(parents.items()))),
        dict(reversed(tuple(items.items()))),
        {},
        tuple(reversed(placements)),
    )

    duplicate = (*placements, Placement("opc-ua", "primary", "network"))
    with pytest.raises(ValueError, match="^DUPLICATE_OWNER$"):
        wiki.render_wiki_pages(parents, items, {}, duplicate)

    rendered = {}
    with pytest.raises(ValueError, match="^CYCLE$"):
        rendered.update(wiki.render_wiki_pages({"a": "b", "b": "a"}, {}, {}, ()))
    assert rendered == {}

    with pytest.raises(ValueError, match="^UNKNOWN_PARENT$"):
        wiki.render_wiki_pages({"a": "missing"}, {}, {}, ())


def test_mfx08_split_and_alias():
    items = {
        "policy-rule": "Review every change before release.",
        "policy-exception": "Emergency fixes may be reviewed after release.",
    }
    exception_links = {"policy-exception": "policy-rule"}
    placements = tuple(Placement(item_id, "primary", "old-policy") for item_id in items)

    split, aliases = wiki.split_and_rename_page(
        "old-policy",
        "release-policy",
        placements,
        {"policy-exception": "exceptions"},
    )

    assert len(split) == 2
    assert set(split) == {
        Placement("policy-rule", "primary", "release-policy"),
        Placement("policy-exception", "primary", "exceptions"),
    }
    assert aliases == {"old-policy": "release-policy"}
    page_id = wiki.resolve_alias("old-policy", aliases)
    assert page_id == "release-policy"
    assert page_id not in aliases

    pages = wiki.render_wiki_pages(
        {"release-policy": None, "exceptions": "release-policy"},
        items,
        exception_links,
        split,
    )
    assert "policy-rule" in pages[page_id]
    assert items["policy-rule"] in pages[page_id]
    # The rule's link expands to the exception on its new owning page.
    assert "](exceptions#policy-exception)" in pages[page_id]
    assert "policy-exception" in pages["exceptions"]
    assert items["policy-exception"] in pages["exceptions"]


def test_dto06_patch_and_edges():
    page = {
        "page_id": "policy", "revision": 2, "title": "Draft", "text": "Old",
        "items": ["a", "b"],
    }
    ops = (
        {"op": "set_title", "value": "Release policy"},
        {"op": "set_text", "value": "Updated text"},
        {"op": "reorder_items", "value": ["b", "a"]},
    )
    patch = wiki.build_wiki_patch("policy", 2, ops)
    updated = wiki.apply_wiki_patch(page, patch, approved_digest=patch.digest)
    assert (updated["title"], updated["text"], updated["items"]) == (
        "Release policy",
        "Updated text",
        ["b", "a"],
    )
    with pytest.raises(ValueError, match="^INVALID_PATCH_OP$"):
        wiki.build_wiki_patch("policy", 2, ({"op": "delete_page", "value": None},))

    source = ("source_version", "source", 1)
    span = ("span", "span", 1)
    chunk = ("chunk", "chunk", 1)
    atom = ("atom", "atom", 1)
    knowledge = ("knowledge_rev", "rule", 2)
    derived = ("knowledge_rev", "summary", 1)
    section = ("wiki_section", "section", 1)
    index = ("index_unit", "index", 1)
    edges = (
        (span, "parsed_from", source),
        (chunk, "chunk_of", span),
        (atom, "extracted_from", span),
        (knowledge, "represents", atom),
        (derived, "derived_from", knowledge),
        (section, "renders", derived),
        (index, "indexes", section),
    )
    wiki.validate_lineage_edges(edges)
    for relation in (
        "equivalent", "contradicts", "entails", "overlaps", "complements", "exception_to",
        "supersedes", "exact", "unrelated", "uncertain",
    ):
        with pytest.raises(ValueError, match="^INVALID_LINEAGE_EDGE$"):
            wiki.validate_lineage_edges((*edges, (derived, relation, knowledge)))


@pytest.mark.parametrize(
    "item_ids",
    (["a"], ["a", "a"], ["a", "unknown"]),
    ids=("omitted-item", "duplicate-item", "unknown-id"),
)
def test_dto06_rejects_non_permutation_and_preserves_page(item_ids: list[str]):
    page = {"page_id": "policy", "revision": 2, "title": "Draft", "items": ["a", "b"]}
    original = deepcopy(page)
    patch = wiki.build_wiki_patch(
        "policy",
        2,
        (
            {"op": "set_title", "value": "Release policy"},
            {"op": "reorder_items", "value": item_ids},
        ),
    )

    with pytest.raises(ValueError, match="^INVALID_PATCH_OP$"):
        wiki.apply_wiki_patch(page, patch, approved_digest=patch.digest)
    assert page == original


def test_mfx40_stale_and_digest():
    page = {
        "page_id": "policy", "revision": 2, "title": "Draft", "text": "Old",
        "items": ["a", "b"],
    }
    original = deepcopy(page)
    ops = ({"op": "set_text", "value": "Reviewed text"},)
    stale = wiki.build_wiki_patch("policy", 1, ops)
    with pytest.raises(ValueError, match="^REBASE_REQUIRED$"):
        wiki.apply_wiki_patch(page, stale, approved_digest=stale.digest)
    assert page == original

    approved = wiki.build_wiki_patch("policy", 2, ops)
    assert wiki.build_wiki_patch("policy", 2, ops).digest == approved.digest
    assert stale.digest != approved.digest
    assert wiki.build_wiki_patch("other-page", 2, ops).digest != approved.digest
    revised = wiki.build_wiki_patch("policy", 2, ({"op": "set_text", "value": "Revised text"},))
    assert revised.digest != approved.digest
    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        wiki.apply_wiki_patch(page, revised, approved_digest=approved.digest)
    assert page == original


@pytest.mark.parametrize(("tokens", "kind"), [(3010, "split"), (1000, "merge")])
def test_mfx30_cooldown(tokens: int, kind: str):
    parents = {"policy": None, "exceptions": "policy"}
    token_counts = {"exceptions": tokens}
    cooldown_active = {"exceptions"}

    blocked = plan_wiki_maintenance(parents, token_counts, cooldown_active=cooldown_active)

    assert len(blocked.proposals) == 0
    assert len(blocked.applied_moves) == 0
    assert blocked.blocked_cooldown_nodes == ("exceptions",)
    assert cooldown_active == {"exceptions"}

    cooldown_active.clear()
    eligible = plan_wiki_maintenance(parents, token_counts, cooldown_active=cooldown_active)

    assert len(eligible.proposals) == 1
    proposal = eligible.proposals[0]
    assert (proposal.node_id, proposal.kind) == ("exceptions", kind)
    assert proposal.requires_review is True
    assert len(eligible.blocked_cooldown_nodes) == 0
    assert len(eligible.applied_moves) == 0
    assert parents == {"policy": None, "exceptions": "policy"}
    assert token_counts == {"exceptions": tokens}
    assert cooldown_active == set()


def test_mfx30_cooldown_preserves_budget_and_validation():
    parents: dict[str, str | None] = {"page-00": None}
    parents.update({f"page-{index:02d}": "page-00" for index in range(1, 65)})
    token_counts = {"page-64": 3010}
    cooldown_active = {"page-64"}

    plan = plan_wiki_maintenance(parents, token_counts, cooldown_active=cooldown_active)

    assert len(plan.touched_nodes) == 64
    assert plan.deferred_nodes == ("page-64",)
    assert plan.proposals == ()
    assert plan.blocked_cooldown_nodes == ()

    for invalid_parents, error in (
        ({"a": "b", "b": "a"}, "CYCLE"),
        ({"a": "missing"}, "UNKNOWN_PARENT"),
    ):
        invalid_token_counts = {"a": 3010}
        invalid_cooldown = {"a"}
        original_parents = invalid_parents.copy()

        with pytest.raises(ValueError, match=f"^{error}$"):
            plan_wiki_maintenance(
                invalid_parents, invalid_token_counts, cooldown_active=invalid_cooldown
            )

        assert invalid_parents == original_parents
        assert invalid_token_counts == {"a": 3010}
        assert invalid_cooldown == {"a"}


_EXC_PARENTS: dict[str, str | None] = {"p1": None, "p2": None}


def test_exception_secondary_only_is_counted_not_named():
    items = {"rule-a": "Review every change.", "xq-secondary": "Hotfix text."}
    placements = (
        Placement("rule-a", "primary", "p1"),
        Placement("xq-secondary", "secondary", "p2"),
    )

    pages = wiki.render_wiki_pages(_EXC_PARENTS, items, {"xq-secondary": "rule-a"}, placements)

    assert "Exceptions not placed: 1" in pages["p1"]
    assert not any("xq-secondary" in markdown for markdown in pages.values())


def test_exception_pending_or_unknown_is_counted_not_named():
    items = {"rule-a": "Review every change.", "xq-pending": "Pending text."}
    placements = (
        Placement("rule-a", "primary", "p1"),
        Placement("xq-pending", "pending", None),
    )
    links = {"xq-pending": "rule-a", "xq-unknown": "rule-a"}

    pages = wiki.render_wiki_pages(_EXC_PARENTS, items, links, placements)

    assert "Exceptions not placed: 2" in pages["p1"]
    for markdown in pages.values():
        assert "xq-pending" not in markdown
        assert "xq-unknown" not in markdown


def test_exception_marker_keeps_placed_link():
    items = {
        "rule-a": "Review every change.",
        "xq-placed": "Placed text.",
        "xq-secondary": "Hotfix text.",
    }
    placements = (
        Placement("rule-a", "primary", "p1"),
        Placement("xq-placed", "primary", "p2"),
        Placement("xq-secondary", "secondary", "p2"),
    )
    links = {"xq-placed": "rule-a", "xq-secondary": "rule-a"}

    pages = wiki.render_wiki_pages(_EXC_PARENTS, items, links, placements)

    assert "Exception: [xq-placed](p2#xq-placed)" in pages["p1"]
    assert pages["p1"].count("Exceptions not placed: 1") == 1
    assert "Exceptions not placed: 2" not in pages["p1"]
    assert not any("xq-secondary" in markdown for markdown in pages.values())
