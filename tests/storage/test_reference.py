from dataclasses import replace

import pytest

from cognia.contracts.ports import RefV1
from cognia.storage.dependencies import DirtyPlan, StageInputs, dirty_stages, plan_dirty
from cognia.storage.reference import StageOutput, build_reference, compare_builds


def _ref(kind: str, identifier: str) -> RefV1:
    return {"namespace": "reference", "kind": kind, "id": identifier, "revision": 1}


@pytest.fixture
def stage_outputs() -> tuple[StageOutput, ...]:
    # Allocate both builds' identities before constructing their outputs or edges.
    refs = {
        "handbook": _ref("source", "src-handbook"),
        "handbook_chunk": _ref("chunk", "chunk-handbook"),
        "guide": _ref("source", "src-guide"),
        "guide_chunk": _ref("chunk", "chunk-guide"),
    }
    return (
        StageOutput(ref=refs["handbook"], owner="team-docs", edges=()),
        StageOutput(
            ref=refs["handbook_chunk"],
            owner="team-docs",
            edges=(
                {
                    "from_ref": refs["handbook_chunk"],
                    "to_ref": refs["handbook"],
                    "relation": "chunk_of",
                },
            ),
        ),
        StageOutput(ref=refs["guide"], owner="team-support", edges=()),
        StageOutput(
            ref=refs["guide_chunk"],
            owner="team-support",
            edges=(
                {
                    "from_ref": refs["guide_chunk"],
                    "to_ref": refs["guide"],
                    "relation": "chunk_of",
                },
            ),
        ),
    )


class _StageBuilder:
    def __init__(self, outputs: tuple[StageOutput, ...]) -> None:
        self.fixed_outputs = {output.ref["id"]: output for output in outputs}
        self.cached_outputs = {
            identifier: replace(output, owner="team-previous")
            for identifier, output in self.fixed_outputs.items()
        }
        self.cache_reads: list[str] = []
        self.fresh_builds: list[str] = []

    def __call__(self, ref: RefV1, *, use_cache: bool = True) -> StageOutput:
        identifier = ref["id"]
        if use_cache:
            self.cache_reads.append(identifier)
            return self.cached_outputs[identifier]
        self.fresh_builds.append(identifier)
        return self.fixed_outputs[identifier]


def test_mfx39_order(stage_outputs: tuple[StageOutput, ...]) -> None:
    refs = tuple(output.ref for output in stage_outputs)
    other_order = (*refs[2:], *refs[:2])
    first_builder = _StageBuilder(stage_outputs)
    second_builder = _StageBuilder(stage_outputs)

    first = build_reference(DirtyPlan(refs, None), inventory=refs, build_stage=first_builder)
    second = build_reference(DirtyPlan(other_order, None), inventory=refs, build_stage=second_builder)

    assert first_builder.fresh_builds == [ref["id"] for ref in refs]
    assert second_builder.fresh_builds == [ref["id"] for ref in other_order]
    assert len(first) == len(second) == len(stage_outputs)
    expected = {output.ref["id"]: output for output in stage_outputs}
    assert {output.ref["id"]: output for output in first} == expected
    assert {output.ref["id"]: output for output in second} == expected
    assert compare_builds(reference=first, incremental=second) == ()


def test_mfx39_edge(stage_outputs: tuple[StageOutput, ...]) -> None:
    refs = tuple(output.ref for output in stage_outputs)
    reference = build_reference(
        DirtyPlan(refs, None), inventory=refs, build_stage=_StageBuilder(stage_outputs)
    )
    source, chunk, *remaining = stage_outputs
    incremental = (source, replace(chunk, edges=()), *remaining)

    (mismatch,) = compare_builds(reference=reference, incremental=incremental)

    assert mismatch.kind == "missing_edge"
    assert mismatch.ref == chunk.ref
    assert mismatch.expected == chunk.edges[0]
    assert mismatch.actual is None


def test_mfx39_cache(stage_outputs: tuple[StageOutput, ...]) -> None:
    before: StageInputs = {
        "namespace": "reference",
        "raw_digest": "a" * 64,
        "normalized_text_digest": "b" * 64,
        "parser": "markdown-v1",
        "embedding_profile": "embedding-v1",
        "trust": "internal",
        "policy_epoch": 1,
        "effective_scope_ids": ("docs",),
    }
    after: StageInputs = {**before, "raw_digest": "c" * 64}
    refs = tuple(output.ref for output in stage_outputs)
    plan = plan_dirty(
        (edge for output in stage_outputs for edge in output.edges),
        refs[:1] if dirty_stages(before, after) else (),
        budget=len(refs),
        visible_refs=tuple,
    )
    assert plan == DirtyPlan(refs[:2], None)
    builder = _StageBuilder(stage_outputs)
    assert builder(refs[0]).owner == "team-previous"
    assert builder.cache_reads == [refs[0]["id"]]
    builder.cache_reads.clear()

    rebuilt = build_reference(plan, inventory=refs, build_stage=builder)

    assert builder.cache_reads == []
    assert sorted(builder.fresh_builds) == sorted(ref["id"] for ref in refs)
    assert {output.ref["id"]: output for output in rebuilt} == builder.fixed_outputs


def test_mfx39_owner(stage_outputs: tuple[StageOutput, ...]) -> None:
    refs = tuple(output.ref for output in stage_outputs)
    reference = build_reference(
        DirtyPlan(refs, None), inventory=refs, build_stage=_StageBuilder(stage_outputs)
    )
    source, chunk, *remaining = stage_outputs
    incremental = (source, replace(chunk, owner="team-support"), *remaining)

    (mismatch,) = compare_builds(reference=reference, incremental=incremental)

    assert mismatch.kind == "owner"
    assert mismatch.ref == chunk.ref
    assert mismatch.expected == "team-docs"
    assert mismatch.actual == "team-support"
