from collections import Counter

import pytest

from cognia.contracts.ports import RefV1
from cognia.storage.dependencies import DirtyCursor, DirtyPlan, LineageEdge, StageInputs, plan_dirty
from cognia.storage.rebuild import catch_up, run_dirty_plan, run_source_update
from cognia.storage.reference import StageOutput, build_reference, compare_builds


def _ref(kind: str, identifier: str, revision: int = 1) -> RefV1:
    return {"namespace": "workspace", "kind": kind, "id": identifier, "revision": revision}


def test_mfx11_resume() -> None:
    source = _ref("source", "manual")
    units = tuple(_ref("parse", f"unit-{index:03d}") for index in range(100))
    edges: tuple[LineageEdge, ...] = tuple(
        LineageEdge(from_ref=unit, to_ref=source, relation="parsed_from") for unit in units
    )
    view_token = "manual-snapshot-1"
    first_page = plan_dirty(edges, (source,), budget=25, visible_refs=tuple, view_token=view_token)
    assert first_page.cursor is not None

    def next_page(cursor: DirtyCursor) -> DirtyPlan:
        return plan_dirty(cursor=cursor, budget=25, view_token=view_token)

    class ParseInterrupted(RuntimeError):
        pass

    attempts: Counter[str] = Counter()
    parsed: Counter[str] = Counter()
    completed: dict[tuple[str, str, str, int], StageOutput] = {}
    interrupted_unit = units[-1]["id"]

    def parse(ref: RefV1) -> StageOutput:
        if ref["kind"] == "parse":
            identifier = ref["id"]
            attempts[identifier] += 1
            if identifier == interrupted_unit and attempts[identifier] == 1:
                raise ParseInterrupted(identifier)
            parsed[identifier] += 1
        return StageOutput(ref, "manual", ())

    with pytest.raises(ParseInterrupted, match=interrupted_unit):
        run_dirty_plan(first_page, next_page=next_page, completed=completed, run_stage=parse)

    assert attempts == Counter(unit["id"] for unit in units)
    assert parsed == Counter(unit["id"] for unit in units[:-1])

    before_resume = attempts.copy()
    run_dirty_plan(first_page, next_page=next_page, completed=completed, run_stage=parse)

    assert attempts - before_resume == Counter({interrupted_unit: 1})
    assert parsed == Counter(unit["id"] for unit in units)


def test_mfx36_move() -> None:
    source = _ref("source", "safety-guide")
    before: StageInputs = {
        "namespace": "workspace",
        "raw_digest": "a" * 64,
        "normalized_text_digest": "b" * 64,
        "parser": "markdown-v1",
        "embedding_profile": "test-v1",
        "trust": "trusted",
        "policy_epoch": 1,
        "effective_scope_ids": ("library",),
    }
    new_path = "library/handbooks/safety.md"
    calls: list[tuple[str, RefV1, str]] = []

    def run_stage(stage: str, ref: RefV1, path: str) -> None:
        calls.append((stage, ref, path))

    run_source_update(
        source,
        before=before,
        after=before.copy(),
        old_path="library/guides/safety.md",
        new_path=new_path,
        run_stage=run_stage,
    )

    assert sum(stage == "embed" for stage, _, _ in calls) == 0
    assert ("lineage", source, new_path) in calls


def test_mfx39_journal() -> None:
    first = _ref("parse", "first")
    shared = _ref("visibility", "shared")
    last = _ref("parse", "last")
    deltas = {11: (first, shared), 12: (shared, last)}
    inventory = (first, shared, last)
    stale_output = StageOutput(shared, "previous-owner", ())
    cache = {("workspace", "visibility", "shared", 1): stale_output}
    calls: Counter[str] = Counter()
    builds: Counter[str] = Counter()

    def pinned_stage(ref: RefV1, *, use_cache: bool) -> StageOutput:
        assert not use_cache
        return StageOutput(ref, "manual", ())

    def run_stage(ref: RefV1, *, use_cache: bool) -> StageOutput:
        calls[ref["id"]] += 1
        key = (ref["namespace"], ref["kind"], ref["id"], ref["revision"])
        if use_cache and key in cache:
            return cache[key]
        builds[ref["id"]] += 1
        return pinned_stage(ref, use_cache=False)

    reference = build_reference(DirtyPlan((), None), inventory=inventory, build_stage=pinned_stage)
    prior_outputs = (stale_output,)
    result = catch_up(
        after_revision=10, target_revision=12, deltas=deltas, prior_outputs=prior_outputs,
        inventory=inventory, build_stage=run_stage,
    )
    assert calls == Counter({"first": 1, "shared": 1, "last": 1})
    assert result.revision == 12
    assert Counter(output.ref["id"] for output in result.outputs) == calls
    assert compare_builds(reference=reference, incremental=result.outputs) == ()
    assert builds == calls

    before_resume = calls.copy()
    replay = catch_up(
        after_revision=result.revision, target_revision=12, deltas=deltas, prior_outputs=result.outputs,
        inventory=inventory, build_stage=run_stage,
    )

    assert calls == before_resume
    assert replay == result


def test_rebuild_gap() -> None:
    existing = _ref("parse", "existing")
    missing = _ref("parse", "missing")
    latest = _ref("parse", "latest")
    inventory = (existing, missing, latest)
    deltas = {12: (latest,)}

    def pinned_stage(ref: RefV1, *, use_cache: bool) -> StageOutput:
        assert not use_cache
        return StageOutput(ref, "manual", ())

    reference = build_reference(DirtyPlan((), None), inventory=inventory, build_stage=pinned_stage)
    prior_outputs = (StageOutput(existing, "manual", ()),)
    replay_without_gap_check = (*prior_outputs, StageOutput(latest, "manual", ()))
    mismatches = compare_builds(reference=reference, incremental=replay_without_gap_check)
    assert [(item.kind, item.ref) for item in mismatches] == [("missing_output", missing)]

    rebuilt: Counter[str] = Counter()

    def rebuild_stage(ref: RefV1, *, use_cache: bool) -> StageOutput:
        rebuilt[ref["id"]] += 1
        return pinned_stage(ref, use_cache=use_cache)

    result = catch_up(
        after_revision=10, target_revision=12, deltas=deltas, prior_outputs=prior_outputs,
        inventory=inventory, build_stage=rebuild_stage,
    )

    assert result.revision == 12
    assert rebuilt == Counter(ref["id"] for ref in inventory)
    assert compare_builds(reference=reference, incremental=result.outputs) == ()
