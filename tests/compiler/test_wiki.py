from copy import deepcopy

import pytest

from cognia.compiler import wiki
from cognia.compiler.taxonomy import Placement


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
