"""Acceptance tests for the R1a retrieval inventory."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from types import MappingProxyType

import pytest

from cognia.contracts.ports import RefV1
from cognia.retrieval.catalog import CatalogVerification, verify_generation
from cognia.retrieval.view_units import build_view_units
from cognia.retrieval.view_units import VIEW_NAMES, ViewName, ViewUnit, ViewUnitMap


GENERATION = "generation-7"
NAMESPACE = "workspace"
REVISION = 7
EXPECTED_VIEWS = ("evidence", "atom", "knowledge", "wiki")
VALID_LINEAGE = {
    (NAMESPACE, "source", "source-1", 6),
    (NAMESPACE, "source", "source-2", REVISION),
}


@dataclass
class FakePolicy:
    epoch: int = 12
    denied: frozenset[str] = frozenset()

    def allows(self, ref: str) -> bool:
        return ref not in self.denied


@pytest.fixture
def catalog() -> CatalogVerification:
    return verify_generation(
        GENERATION,
        owners=(
            ("partition-a", frozenset({"leaf-b", "leaf-c", "leaf-denied"})),
            ("partition-z", frozenset({"leaf-a"})),
        ),
        required=(("partition-a", "store-a"), ("partition-z", "store-z")),
        receipts=(
            (GENERATION, "partition-a", "store-a"),
            (GENERATION, "partition-z", "store-z"),
        ),
    )


def _unit(
    unit_id: str,
    view: ViewName = "evidence",
    *,
    partition: str = "partition-a",
    leaf_id: str = "leaf-b",
) -> ViewUnit:
    source = RefV1(namespace=NAMESPACE, kind="source", id="source-1", revision=6)
    supporting = RefV1(namespace=NAMESPACE, kind="source", id="source-2", revision=REVISION)
    return ViewUnit(
        unit_id=unit_id,
        view=view,
        partition=partition,
        leaf_id=leaf_id,
        source_ref=source,
        text=f"Text for {unit_id}",
        lineage_refs=(source, supporting),
    )


@pytest.mark.parametrize("bump_epoch", [False, True], ids=["stable-policy", "epoch-changed"])
def test_mfx16_units(catalog: CatalogVerification, bump_epoch: bool) -> None:
    policy = FakePolicy(denied=frozenset({"denied-unit", "leaf-denied"}))
    allowed = _unit("allowed-unit")
    denied_unit = replace(_unit("denied-unit", "atom"), lineage_refs=())
    denied_leaf = replace(_unit("denied-by-leaf", "knowledge", leaf_id="leaf-denied"), lineage_refs=())
    external = _unit("external-unit", "wiki")
    cross_namespace = replace(
        external, source_ref={**external.source_ref, "namespace": "external"}, lineage_refs=()
    )

    def candidates() -> Iterator[ViewUnit]:
        yield allowed
        if bump_epoch:
            policy.epoch += 1
        yield from (denied_unit, denied_leaf, cross_namespace)

    inventory = build_view_units(
        generation=GENERATION,
        namespace=NAMESPACE,
        revision=REVISION,
        catalog=catalog,
        policy=policy,
        candidates=candidates(),
        valid_lineage_refs=VALID_LINEAGE,
    )

    assert inventory.units_by_view == {
        "evidence": () if bump_epoch else (allowed,),
        "atom": (),
        "knowledge": (),
        "wiki": (),
    }
    assert inventory.fts_map == ({} if bump_epoch else {allowed.unit_id: allowed.text})
    assert inventory.lineage_by_unit == (
        {} if bump_epoch else {allowed.unit_id: allowed.lineage_refs}
    )
    assert isinstance(inventory.units_by_view, MappingProxyType)
    assert isinstance(inventory.fts_map, MappingProxyType)
    assert isinstance(inventory.lineage_by_unit, MappingProxyType)


def test_mfx23_views(catalog: CatalogVerification) -> None:
    first = _unit("evidence-2")
    second = _unit("evidence-3")
    third = _unit("evidence-1", leaf_id="leaf-c")
    fourth = _unit("evidence-0", partition="partition-z", leaf_id="leaf-a")
    atom = _unit("atom-1", "atom")
    knowledge = _unit("knowledge-1", "knowledge")
    wiki = _unit("wiki-1", "wiki")
    candidates = (wiki, fourth, second, knowledge, third, atom, first)
    policy = FakePolicy()
    inventories = [
        build_view_units(
            generation=GENERATION,
            namespace=NAMESPACE,
            revision=REVISION,
            catalog=catalog,
            policy=policy,
            candidates=permutation,
            valid_lineage_refs=VALID_LINEAGE,
        )
        for permutation in (candidates, tuple(reversed(candidates)))
    ]

    assert VIEW_NAMES == EXPECTED_VIEWS
    expected_units = {
        "evidence": (first, second, third, fourth),
        "atom": (atom,),
        "knowledge": (knowledge,),
        "wiki": (wiki,),
    }
    inventory, reversed_inventory = inventories
    assert inventory == reversed_inventory
    assert inventory.generation == GENERATION
    assert inventory.namespace == NAMESPACE
    assert inventory.revision == REVISION
    assert inventory.policy_epoch == policy.epoch
    assert inventory.units_by_view == expected_units
    assert inventory.fts_map == {unit.unit_id: unit.text for unit in candidates}


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("owned", None),
        ("unknown-leaf", "OWNER_MISMATCH"),
        ("wrong-partition", "OWNER_MISMATCH"),
        ("duplicate-id", "DUPLICATE_UNIT"),
    ],
    ids=["owned", "unknown-leaf", "wrong-partition", "duplicate-id"],
)
def test_view_owner(catalog: CatalogVerification, case: str, error: str | None) -> None:
    first = _unit("first")
    second = _unit("second", "atom", partition="partition-z", leaf_id="leaf-a")
    candidate = {
        "owned": second,
        "unknown-leaf": replace(second, leaf_id="unknown"),
        "wrong-partition": replace(second, partition="partition-a"),
        "duplicate-id": replace(second, unit_id=first.unit_id),
    }[case]

    def build() -> ViewUnitMap:
        return build_view_units(
            generation=GENERATION,
            namespace=NAMESPACE,
            revision=REVISION,
            catalog=catalog,
            policy=FakePolicy(),
            candidates=(first, candidate),
            valid_lineage_refs=VALID_LINEAGE,
        )

    if error is not None:
        with pytest.raises(ValueError, match=f"^{error}$"):
            build()
        return

    inventory = build()
    staged = tuple(unit for units in inventory.units_by_view.values() for unit in units)
    assert {unit.unit_id for unit in staged} == {first.unit_id, second.unit_id}
    assert len(staged) == 2
    for unit in staged:
        assert catalog.owners_by_leaf[unit.leaf_id] == unit.partition


@pytest.mark.parametrize("case", ["resolved", "empty", "dangling"])
def test_view_lineage(catalog: CatalogVerification, case: str) -> None:
    first = _unit("first")
    second = _unit("second", "wiki")
    dangling = RefV1(namespace=NAMESPACE, kind="source", id="source-2", revision=REVISION + 1)
    refs = {
        "resolved": second.lineage_refs,
        "empty": (),
        "dangling": (second.lineage_refs[0], dangling),
    }[case]
    candidate = replace(second, lineage_refs=refs)

    def build() -> ViewUnitMap:
        return build_view_units(
            generation=GENERATION,
            namespace=NAMESPACE,
            revision=REVISION,
            catalog=catalog,
            policy=FakePolicy(),
            candidates=(first, candidate),
            valid_lineage_refs=VALID_LINEAGE,
        )

    if case != "resolved":
        with pytest.raises(ValueError, match="^UNRESOLVED_LINEAGE$"):
            build()
        return

    inventory = build()
    assert inventory.lineage_by_unit == {
        first.unit_id: first.lineage_refs,
        second.unit_id: second.lineage_refs,
    }
    staged = tuple(unit for units in inventory.units_by_view.values() for unit in units)
    assert {unit.unit_id for unit in staged} == {first.unit_id, second.unit_id}
    for unit in staged:
        assert inventory.lineage_by_unit[unit.unit_id] == unit.lineage_refs
        assert unit.lineage_refs
        for ref in unit.lineage_refs:
            assert (ref["namespace"], ref["kind"], ref["id"], ref["revision"]) in VALID_LINEAGE


def _build_snapshot_inventory(
    catalog: CatalogVerification, candidates: Iterable[ViewUnit], policy: FakePolicy | None = None
) -> ViewUnitMap:
    return build_view_units(
        generation=GENERATION,
        namespace=NAMESPACE,
        revision=REVISION,
        catalog=catalog,
        policy=FakePolicy() if policy is None else policy,
        candidates=candidates,
        valid_lineage_refs=VALID_LINEAGE,
    )


def test_mfx16_units_preserves_source_namespace_after_yield(catalog: CatalogVerification) -> None:
    source = RefV1(namespace=NAMESPACE, kind="source", id="source-1", revision=6)
    first = replace(_unit("first"), source_ref=source)
    second = replace(_unit("second"), source_ref=source)

    def candidates() -> Iterator[ViewUnit]:
        yield first
        source["namespace"] = "external"
        yield second

    inventory = _build_snapshot_inventory(catalog, candidates())
    (staged,) = inventory.units_by_view["evidence"]
    assert staged.unit_id == first.unit_id
    assert staged.source_ref["namespace"] == NAMESPACE
    assert set(inventory.fts_map) == set(inventory.lineage_by_unit) == {first.unit_id}


def test_view_lineage_preserves_resolved_ref_after_yield(catalog: CatalogVerification) -> None:
    ref = RefV1(namespace=NAMESPACE, kind="source", id="source-1", revision=6)
    expected = dict(ref)
    first = replace(_unit("first"), lineage_refs=(ref,))
    second = _unit("second", "wiki")

    def candidates() -> Iterator[ViewUnit]:
        yield first
        ref["namespace"] = "external"
        ref["revision"] = REVISION + 1
        yield second

    inventory = _build_snapshot_inventory(catalog, candidates())
    (staged,) = inventory.units_by_view["evidence"]
    assert staged.lineage_refs == (expected,)
    assert inventory.lineage_by_unit[first.unit_id] == (expected,)
    assert inventory.units_by_view["wiki"] == (second,)


@pytest.mark.parametrize("location", ["source", "unit-lineage", "lineage-map"])
def test_staged_refs_are_read_only_copies(catalog: CatalogVerification, location: str) -> None:
    candidate = _unit("first")
    inventory = _build_snapshot_inventory(catalog, (candidate,))
    (staged,) = inventory.units_by_view["evidence"]
    refs, originals = {
        "source": ((staged.source_ref,), (candidate.source_ref,)),
        "unit-lineage": (staged.lineage_refs, candidate.lineage_refs),
        "lineage-map": (inventory.lineage_by_unit[candidate.unit_id], candidate.lineage_refs),
    }[location]
    for ref, original in zip(refs, originals, strict=True):
        with pytest.raises(TypeError):
            ref["namespace"] = "external"  # type: ignore[index]
        assert ref is not original
        assert ref == original


def test_view_lineage_snapshots_refs_before_policy_checks(catalog: CatalogVerification) -> None:
    source = RefV1(namespace=NAMESPACE, kind="source", id="source-1", revision=6)
    lineage = RefV1(namespace=NAMESPACE, kind="source", id="source-2", revision=REVISION)
    candidate = replace(_unit("first"), source_ref=source, lineage_refs=(lineage,))

    class MutatingPolicy(FakePolicy):
        def allows(self, ref: str) -> bool:
            source["namespace"] = "external"
            lineage["namespace"] = "external"
            return True

    inventory = _build_snapshot_inventory(catalog, (candidate,), MutatingPolicy())
    (staged,) = inventory.units_by_view["evidence"]
    assert staged.source_ref["namespace"] == NAMESPACE
    assert staged.lineage_refs[0]["namespace"] == NAMESPACE
