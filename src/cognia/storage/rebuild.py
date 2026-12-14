"""Schedule rebuild stages and catch up from a revision journal."""

from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass

from cognia.contracts.ports import RefV1
from cognia.storage.dependencies import DirtyCursor, DirtyPlan, StageInputs, dirty_stages
from cognia.storage.reference import StageBuilder, StageOutput, build_reference


_StageKey = tuple[str, str, str, int]


@dataclass(frozen=True)
class CatchUpResult:
    revision: int
    outputs: tuple[StageOutput, ...]


def _stage_key(ref: RefV1) -> _StageKey:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def run_dirty_plan(
    page: DirtyPlan,
    *,
    next_page: Callable[[DirtyCursor], DirtyPlan],
    completed: MutableMapping[_StageKey, StageOutput],
    run_stage: Callable[[RefV1], StageOutput],
) -> None:
    """Run dirty pages with a caller-owned checkpoint scoped to the pinned view."""
    while True:
        for ref in page.ordered:
            key = _stage_key(ref)
            if key not in completed:
                completed[key] = run_stage(ref)
        if page.cursor is None:
            return
        page = next_page(page.cursor)


def run_source_update(
    source: RefV1,
    *,
    before: StageInputs,
    after: StageInputs,
    old_path: str,
    new_path: str,
    run_stage: Callable[[str, RefV1, str], None],
) -> None:
    """Schedule changed stage inputs and refresh lineage for a registered move."""
    stages = dirty_stages(before, after)
    if old_path != new_path:
        stages |= {"lineage"}
    for stage in ("parse", "visibility", "lineage", "embed"):
        if stage in stages:
            run_stage(stage, source, new_path)


def catch_up(
    *,
    after_revision: int,
    target_revision: int,
    deltas: Mapping[int, Sequence[RefV1]],
    prior_outputs: Iterable[StageOutput],
    inventory: Iterable[RefV1],
    build_stage: StageBuilder,
) -> CatchUpResult:
    """Build target outputs from a pinned journal, or rebuild when it has a gap.

    The caller pins the journal and target inventory and commits the returned
    outputs and revision together. Resume from that committed revision.
    Revisions with no work have an empty delta.
    """
    if target_revision < after_revision:
        raise ValueError("target revision precedes the checkpoint")

    revisions = range(after_revision + 1, target_revision + 1)
    if any(revision not in deltas for revision in revisions):
        outputs = build_reference(DirtyPlan((), None), inventory=inventory, build_stage=build_stage)
        return CatchUpResult(target_revision, outputs)

    target_keys = {_stage_key(ref) for ref in inventory}
    outputs_by_key: dict[_StageKey, StageOutput] = {}
    for output in prior_outputs:
        key = _stage_key(output.ref)
        if key in target_keys:
            outputs_by_key[key] = output

    rebuilt_keys: set[_StageKey] = set()
    for revision in revisions:
        for ref in deltas[revision]:
            key = _stage_key(ref)
            if key in target_keys and key not in rebuilt_keys:
                outputs_by_key[key] = build_stage(ref, use_cache=False)
                rebuilt_keys.add(key)

    return CatchUpResult(target_revision, tuple(outputs_by_key.values()))
