from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from struct import iter_unpack

import pytest

from cognia.contracts.ports import Lease
from cognia.retrieval.catalog import CatalogVerification, verify_generation
from cognia.retrieval.exact_dense import scan_exact_dense
from cognia.retrieval.materialize import (
    materialize_generation,
    MaterializationResult,
    read_dense_placement,
)
from cognia.retrieval.view_units import ViewName, ViewUnit, ViewUnitMap, build_view_units
from cognia.runtime.profiles import DevicePolicy, ProfileSpec


GENERATION = "generation-2"
NAMESPACE = "workspace"
REQUIRED = (("north", "dense-north"), ("south", "dense-south"))
PRIOR_POINTER = b'{"generation":"generation-1"}\n'
PREFIX = "passage: "
ROWS = {
    "evidence-north": (1.0, 0.0, 0.0, 0.0),
    "atom-north": (0.0, 1.0, 0.0, 0.0),
    "knowledge-south": (0.0, 0.0, 1.0, 0.0),
    "wiki-south": (0.0, 0.0, 0.0, 1.0),
    "evidence-south": (-1.0, 0.0, 0.0, 0.0),
}


@dataclass
class FakePolicy:
    epoch: int = 7
    denied: set[str] = field(default_factory=set)

    def allows(self, ref: str) -> bool:
        return ref not in self.denied


@dataclass
class FakeLeaseGuard:
    fence: int = 2
    cancelled: bool = False
    active: bool = False
    calls: list[Lease] = field(default_factory=list)

    @contextmanager
    def guard(self, lease: Lease) -> Iterator[None]:
        self.calls.append(lease)
        if lease.fence != self.fence:
            raise RuntimeError("STALE_LEASE")
        if self.cancelled:
            raise RuntimeError("CANCELLED_LEASE")
        self.active = True
        try:
            yield
        finally:
            self.active = False


def _embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
    return [tuple(5.0 * value for value in ROWS[text.removeprefix(PREFIX)]) for text in texts]


@dataclass
class Build:
    root: Path
    unit_map: ViewUnitMap
    catalog: CatalogVerification
    profile: ProfileSpec
    policy: FakePolicy
    lease: Lease
    guard: FakeLeaseGuard

    @property
    def pointer(self) -> Path:
        return self.root / "ACTIVE_GENERATION.json"

    def materialize(
        self,
        *,
        embed: Callable[[Sequence[str]], Sequence[Sequence[float]]] = _embed,
        required: tuple[tuple[str, str], ...] = REQUIRED,
        before_swap: Callable[[str], None] | None = None,
    ) -> MaterializationResult:
        return materialize_generation(
            root=self.root,
            unit_map=self.unit_map,
            catalog=self.catalog,
            profile=self.profile,
            policy=self.policy,
            lease=self.lease,
            lease_guard=self.guard,
            embed=embed,
            required_placements=iter(required),
            before_swap=before_swap,
        )


def _unit(view: ViewName, partition: str, leaf: str) -> ViewUnit:
    unit_id = f"{view}-{partition}"
    ref = {"namespace": NAMESPACE, "kind": "leaf", "id": leaf, "revision": 3}
    return ViewUnit(unit_id, view, partition, leaf, ref, unit_id, (ref,))


@pytest.fixture
def build(tmp_path: Path) -> Build:
    # Candidate, leaf and view traversal orders differ across the two stores.
    candidates = (
        _unit("wiki", "south", "leaf-5"),
        _unit("evidence", "north", "leaf-2"),
        _unit("knowledge", "south", "leaf-3"),
        _unit("atom", "north", "leaf-1"),
        _unit("evidence", "south", "leaf-4"),
    )
    catalog = verify_generation(
        GENERATION,
        ((partition, frozenset(unit.leaf_id for unit in candidates if unit.partition == partition))
         for partition, _ in REQUIRED),
        REQUIRED,
        ((GENERATION, partition, placement) for partition, placement in REQUIRED),
    )
    policy = FakePolicy()
    unit_map = build_view_units(
        generation=GENERATION,
        namespace=NAMESPACE,
        revision=3,
        catalog=catalog,
        policy=policy,
        candidates=candidates,
        valid_lineage_refs={(NAMESPACE, "leaf", unit.leaf_id, 3) for unit in candidates},
    )
    profile = ProfileSpec(
        profile_id="fixture-embed",
        repo_id="fixture/embed",
        device_policy=DevicePolicy(("cpu",), ram_cap=1),
        required_ram=1,
        dimensions=4,
        passage_prefix=PREFIX,
    )
    expiry = datetime(2030, 1, 1, tzinfo=timezone.utc)
    lease = Lease(task="materialize", epoch=1, fence=2, expires_utc=expiry, deadline_utc=expiry)
    build = Build(tmp_path, unit_map, catalog, profile, policy, lease, FakeLeaseGuard())
    build.pointer.write_bytes(PRIOR_POINTER)
    return build


@pytest.mark.parametrize(
    ("bad_row", "error"),
    [
        pytest.param((1.0, 0.0, 0.0), "DIMENSION_MISMATCH", id="mixed-lengths"),
        pytest.param((0.0, 0.0, 0.0, 0.0), "INVALID_VECTOR", id="zero"),
        pytest.param((float("nan"), 0.0, 0.0, 0.0), "INVALID_VECTOR", id="nan"),
        pytest.param((True, 0.0, 0.0, 0.0), "INVALID_VECTOR", id="bool"),
    ],
)
def test_mfx22_dimension(build: Build, bad_row: tuple[float, ...], error: str) -> None:
    def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [*_embed(texts)[:-1], bad_row]

    with pytest.raises(ValueError, match=rf"^{error}$"):
        build.materialize(embed=embed)

    assert build.guard.calls == []
    assert build.pointer.read_bytes() == PRIOR_POINTER


@pytest.mark.parametrize("failure", ["missing-placement", "embedder-error"])
def test_mfx22_incomplete(build: Build, failure: str) -> None:
    if failure == "missing-placement":
        required = (*REQUIRED, ("missing", "dense-missing"))
        with pytest.raises(ValueError, match="^INCOMPLETE_BUILD$"):
            build.materialize(required=required)
    else:
        batches: list[tuple[str, ...]] = []

        def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
            batches.append(tuple(texts))
            if len(batches) == 2:
                raise RuntimeError("fixture embedder failure")
            return _embed(texts)

        with pytest.raises(RuntimeError, match="^fixture embedder failure$"):
            build.materialize(embed=embed)
        assert len(batches) == 2

    assert build.guard.calls == []
    assert build.pointer.read_bytes() == PRIOR_POINTER


def test_mfx22_rejects_duplicate_partition_placements_before_embedding(build: Build) -> None:
    required = (*REQUIRED, ("north", "dense-north-second"))
    batches: list[Sequence[str]] = []

    def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
        batches.append(texts)
        return _embed(texts)

    with pytest.raises(ValueError, match="^INCOMPLETE_BUILD$"):
        build.materialize(required=required, embed=embed)

    assert build.pointer.read_bytes() == PRIOR_POINTER
    assert build.guard.calls == []
    assert batches == []
    assert not (build.root / "staging").exists()


def test_mfx22_rejects_empty_required_partition_before_embedding(build: Build) -> None:
    assert build.catalog.complete
    build.policy.denied.update(
        leaf for leaf, partition in build.catalog.owners_by_leaf.items() if partition == "south"
    )
    verified = verify_generation(
        GENERATION,
        (("north", frozenset({"leaf-1", "leaf-2"})),
         ("south", frozenset({"leaf-3", "leaf-4", "leaf-5"}))),
        REQUIRED,
        ((GENERATION, "north", "dense-north"),),
    )
    assert not verified.complete
    assert verified.gaps == (("south", None),)
    batches: list[Sequence[str]] = []

    def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
        batches.append(texts)
        return _embed(texts)

    with pytest.raises(ValueError, match="^INCOMPLETE_BUILD$"):
        build.materialize(embed=embed)

    assert build.pointer.read_bytes() == PRIOR_POINTER
    assert build.guard.calls == []
    assert batches == []
    assert not (build.root / "staging").exists()


def test_rerun_rebuilds_stale_staging_without_touching_active_rows(build: Build) -> None:
    staging = build.root / "staging"
    active_row = staging / "generation-1" / "north__dense-north.f32"
    active_row.parent.mkdir(parents=True)
    active_row.write_bytes(b"published rows")
    target = staging / GENERATION
    target.mkdir()
    stale_row = target / "north__dense-north.f32"
    stale_row.write_bytes(b"partial rows")

    result = build.materialize()

    assert result.swapped and result.catalog.complete
    assert json.loads(build.pointer.read_bytes())["generation"] == GENERATION
    assert active_row.read_bytes() == b"published rows"
    assert set(target.iterdir()) == {build.root / item.relative_path for item in result.placements}
    assert set(read_dense_placement(build.root, result.placements[0])) == {
        "atom-north", "evidence-north",
    }


def test_rerun_rejects_active_target_without_touching_published_rows(build: Build) -> None:
    result = build.materialize()
    pointer = build.pointer.read_bytes()
    published_rows = {
        build.root / item.relative_path: (build.root / item.relative_path).read_bytes()
        for item in result.placements
    }

    with pytest.raises(ValueError, match="^STALE_GENERATION$"):
        build.materialize()

    assert build.pointer.read_bytes() == pointer
    assert {path: path.read_bytes() for path in published_rows} == published_rows


def test_mfx23_placements(build: Build) -> None:
    expected_ids = {
        "north": ("atom-north", "evidence-north"),
        "south": ("knowledge-south", "evidence-south", "wiki-south"),
    }
    batches: list[tuple[str, ...]] = []

    def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
        batches.append(tuple(texts))
        return _embed(texts)

    result = build.materialize(embed=embed)

    assert result.swapped is True
    assert result.pointer_path == build.pointer
    assert json.loads(build.pointer.read_bytes())["generation"] == GENERATION
    assert result.catalog.complete is True
    assert [(item.partition, item.placement_id) for item in result.placements] == list(REQUIRED)
    assert batches == [tuple(PREFIX + unit_id for unit_id in ids) for ids in expected_ids.values()]

    staging = build.root / "staging" / GENERATION
    assert set(staging.glob("*.f32")) == {
        staging / f"{partition}__{placement}.f32" for partition, placement in REQUIRED
    }
    vectors: dict[str, memoryview] = {}
    for placement in result.placements:
        path = staging / f"{placement.partition}__{placement.placement_id}.f32"
        ids = expected_ids[placement.partition]
        assert placement.unit_ids == ids
        assert build.root / placement.relative_path == path
        data = path.read_bytes()
        assert len(data) == len(ids) * 4 * 4
        assert placement.sha256 == sha256(data).hexdigest()
        rows = read_dense_placement(build.root, placement)
        assert set(rows) == set(ids)
        vectors.update(rows)

    query = (1.0, 0.0, 0.0, 0.0)
    ranked = scan_exact_dense(
        query,
        profile_id=build.profile.profile_id,
        dimension=4,
        authorized_ids=set(ROWS),
        read_batches=lambda _ids, _profile, _dimension, _budget: (vectors,),
        limit=len(ROWS),
    )
    assert dict(ranked) == pytest.approx({unit_id: row[0] for unit_id, row in ROWS.items()})
    for unit_id, vector in vectors.items():
        assert vector.tolist() == pytest.approx(ROWS[unit_id])

    assert [(receipt.view, receipt.unit_ids) for receipt in result.view_receipts] == [
        ("evidence", ("evidence-north", "evidence-south")),
        ("atom", ("atom-north",)),
        ("knowledge", ("knowledge-south",)),
        ("wiki", ("wiki-south",)),
    ]
    for receipt in result.view_receipts:
        assert receipt.generation == GENERATION
        assert len(bytes.fromhex(receipt.digest)) == 32


@pytest.mark.parametrize("reason", ["INTERRUPTED", "STALE_LEASE", "CANCELLED_LEASE"])
def test_mfx38_kill(build: Build, reason: str) -> None:
    if reason == "STALE_LEASE":
        build.guard.fence += 1
    elif reason == "CANCELLED_LEASE":
        build.guard.cancelled = True
    callbacks: list[str] = []

    def before_swap(generation: str) -> None:
        assert build.guard.active
        assert build.pointer.read_bytes() == PRIOR_POINTER
        callbacks.append(generation)
        raise RuntimeError("INTERRUPTED")

    with pytest.raises(RuntimeError, match=rf"^{reason}$"):
        build.materialize(before_swap=before_swap)

    assert build.guard.calls == [build.lease]
    assert callbacks == ([GENERATION] if reason == "INTERRUPTED" else [])
    assert build.pointer.read_bytes() == PRIOR_POINTER


@pytest.mark.parametrize(
    ("restriction", "forbidden"),
    [
        ("unit", "atom-north"),
        ("leaf", "knowledge-south"),
        ("namespace", "wiki-south"),
        ("epoch", "wiki-south"),
    ],
)
def test_mfx16_stage(build: Build, restriction: str, forbidden: str) -> None:
    target = next(
        unit for units in build.unit_map.units_by_view.values() for unit in units
        if unit.unit_id == forbidden
    )
    if restriction == "unit":
        build.policy.denied.add(target.unit_id)
    elif restriction == "leaf":
        build.policy.denied.add(target.leaf_id)
    elif restriction == "namespace":
        # Inject a foreign ref after projection to exercise materialization itself.
        units_by_view = dict(build.unit_map.units_by_view)
        units_by_view[target.view] = tuple(
            replace(unit, source_ref={**unit.source_ref, "namespace": "foreign"})
            if unit.unit_id == forbidden else unit
            for unit in units_by_view[target.view]
        )
        build.unit_map = replace(build.unit_map, units_by_view=units_by_view)

    def embed(texts: Sequence[str]) -> list[tuple[float, ...]]:
        if restriction == "epoch" and PREFIX + target.text in texts:
            build.policy.denied.add(target.unit_id)
            build.policy.epoch += 1
        elif restriction != "epoch":
            assert PREFIX + target.text not in texts
        return _embed(texts)

    expected = set(ROWS) - {forbidden}
    if restriction == "epoch":
        with pytest.raises(ValueError, match="^STALE_POLICY$"):
            build.materialize(embed=embed)
        assert build.policy.epoch == build.unit_map.policy_epoch + 1
        assert build.guard.calls == []
        assert build.pointer.read_bytes() == PRIOR_POINTER
    else:
        result = build.materialize(embed=embed)
        assert {unit_id for item in result.placements for unit_id in item.unit_ids} == expected
        assert {unit_id for item in result.view_receipts for unit_id in item.unit_ids} == expected

    physical_rows = [
        row
        for path in (build.root / "staging" / GENERATION).glob("*.f32")
        for row in iter_unpack("=4f", path.read_bytes())
    ]
    assert ROWS[forbidden] not in physical_rows
    if restriction != "epoch":
        assert sorted(physical_rows) == sorted(ROWS[unit_id] for unit_id in expected)
