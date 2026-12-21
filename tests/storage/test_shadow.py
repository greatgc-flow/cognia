from dataclasses import replace
from typing import TypedDict
from unittest.mock import Mock, call

import pytest

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion
from cognia.storage.dependencies import StageInputs, source_fingerprints
from cognia.storage.reference import StageOutput, compare_builds
from cognia.storage.shadow import ShadowSourceRecord, run_shadow_rebuild


def _source_ref(index: int) -> RefV1:
    return RefV1(namespace="test", kind="source", id=f"source-{index:03d}", revision=1)


def _ref_key(ref: RefV1) -> tuple[str, str, str, int]:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def _record(ref: RefV1) -> ShadowSourceRecord:
    source_id = ref["id"]
    inputs = StageInputs(
        namespace=ref["namespace"],
        raw_digest=f"raw-{source_id}",
        normalized_text_digest=f"text-{source_id}",
        parser="parser-v1",
        embedding_profile="embedding-v1",
        trust="trusted",
        policy_epoch=7,
        effective_scope_ids=("team",),
    )
    origin = SourceOrigin(kind="file", root_id="registered", key=f"{source_id}.md")
    raw_ref = RefV1(namespace=ref["namespace"], kind="raw", id=source_id, revision=1)
    return ShadowSourceRecord(
        source=SourceVersion(source_ref=ref, origin=origin, raw_ref=raw_ref),
        normalized_text_digest=inputs["normalized_text_digest"],
        origin_valid_until=None,
        stage_inputs=inputs,
        vector=(1.0, 0.0),
    )


def _edited(record: ShadowSourceRecord) -> ShadowSourceRecord:
    inputs = record.stage_inputs.copy()
    inputs["raw_digest"] += "-edited"
    inputs["normalized_text_digest"] += "-edited"
    return replace(
        record, normalized_text_digest=inputs["normalized_text_digest"], stage_inputs=inputs
    )


class RebuildInputs(TypedDict):
    shadow_generation: str
    policy_epoch: int
    after_revision: int
    target_revision: int
    inventory: tuple[RefV1, ...]
    prior_outputs: tuple[StageOutput, ...]
    prior_records: dict[tuple[str, str, str, int], ShadowSourceRecord]
    current_records: dict[tuple[str, str, str, int], ShadowSourceRecord]
    aliases: dict[SourceOrigin, RefV1]
    is_authorized: Mock
    parse_source: Mock
    embed_source: Mock
    build_stage: Mock


def _build_stage(ref: RefV1, *, use_cache: bool, record: ShadowSourceRecord) -> StageOutput:
    assert use_cache is False
    assert record.source.source_ref == ref
    assert record.vector is not None
    return StageOutput(ref=ref, owner="current-owner", edges=())


def _rebuild_inputs(refs: tuple[RefV1, ...]) -> RebuildInputs:
    records = {_ref_key(ref): _record(ref) for ref in refs}
    return RebuildInputs(
        shadow_generation="shadow-1",
        policy_epoch=7,
        after_revision=10,
        target_revision=11,
        inventory=refs[::-1],
        prior_outputs=tuple(StageOutput(ref=ref, owner="prior-owner", edges=()) for ref in refs),
        prior_records=records,
        current_records=records.copy(),
        aliases={record.source.origin: record.source.source_ref for record in records.values()},
        is_authorized=Mock(return_value=True),
        parse_source=Mock(),
        embed_source=Mock(return_value=(0.0, 1.0)),
        build_stage=Mock(side_effect=_build_stage),
    )


def _register_move(inputs: RebuildInputs, ref: RefV1) -> tuple[SourceOrigin, SourceOrigin]:
    key = _ref_key(ref)
    prior = inputs["prior_records"][key]
    old = prior.source.origin
    new = replace(old, key=f"archive/{old.key}")
    inputs["current_records"][key] = replace(prior, source=replace(prior.source, origin=new))
    return old, new


def test_mfx11_shadow():
    refs = tuple(_source_ref(index) for index in range(100))
    changed = refs[42]
    inputs = _rebuild_inputs(refs)
    inputs["current_records"][_ref_key(changed)] = _edited(inputs["prior_records"][_ref_key(changed)])

    result = run_shadow_rebuild(**inputs, deltas={11: (changed,)})

    assert result.completed is True
    assert result.parsed_refs == (changed,)
    inputs["parse_source"].assert_called_once_with(changed)
    projected = replace(
        inputs["current_records"][_ref_key(changed)], vector=inputs["embed_source"].return_value
    )
    inputs["build_stage"].assert_called_once_with(changed, use_cache=False, record=projected)
    assert tuple(output.ref for output in result.outputs) == refs
    assert result.outputs[:42] + result.outputs[43:] == (
        inputs["prior_outputs"][:42] + inputs["prior_outputs"][43:]
    )


def test_mfx36_move():
    ref, other = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((ref, other))
    old, new = _register_move(inputs, ref)
    before = inputs["prior_records"][_ref_key(ref)]
    after = inputs["current_records"][_ref_key(ref)]
    original = source_fingerprints(
        before.source,
        normalized_text_digest=before.normalized_text_digest,
        origin_valid_until=before.origin_valid_until,
    )
    moved = source_fingerprints(
        after.source,
        normalized_text_digest=after.normalized_text_digest,
        origin_valid_until=after.origin_valid_until,
    )

    result = run_shadow_rebuild(**inputs, deltas={11: ()}, moves=((old, new),))

    assert result.aliases[new]["id"] == result.aliases[old]["id"] == ref["id"]
    receipt = next(receipt for receipt in result.receipts if receipt.source_ref == ref)
    assert receipt.content_fingerprint == original.content == moved.content
    assert receipt.provenance_fingerprint == moved.provenance
    assert receipt.provenance_fingerprint != original.provenance
    inputs["build_stage"].assert_called_once_with(ref, use_cache=False, record=after)

    inputs["build_stage"].reset_mock()
    destination = inputs["prior_records"][_ref_key(other)].source.origin
    with pytest.raises(ValueError):
        run_shadow_rebuild(**inputs, deltas={11: ()}, moves=((old, destination),))
    inputs["build_stage"].assert_not_called()


def test_mfx36_vector():
    ref = _source_ref(0)
    inputs = _rebuild_inputs((ref,))
    move = _register_move(inputs, ref)

    reused = run_shadow_rebuild(**inputs, deltas={11: ()}, moves=(move,))

    assert reused.embedded_refs == ()
    assert reused.reused_vector_refs == (ref,)
    (receipt,) = reused.receipts
    assert receipt.source_ref == ref
    assert receipt.vector_reused is True
    inputs["embed_source"].assert_not_called()

    inputs["is_authorized"].return_value = False
    inputs["build_stage"].reset_mock()
    denied = run_shadow_rebuild(**inputs, deltas={11: ()}, moves=(move,))

    assert denied.reused_vector_refs == denied.outputs == denied.receipts == ()
    inputs["parse_source"].assert_not_called()
    inputs["embed_source"].assert_not_called()
    inputs["build_stage"].assert_not_called()

    inputs["is_authorized"].return_value = True
    current = inputs["current_records"][_ref_key(ref)]
    stage_inputs = current.stage_inputs.copy()
    stage_inputs["embedding_profile"] = "embedding-v2"
    inputs["current_records"][_ref_key(ref)] = replace(current, stage_inputs=stage_inputs)
    reembedded = run_shadow_rebuild(**inputs, deltas={11: ()}, moves=(move,))

    assert reembedded.reused_vector_refs == ()
    assert reembedded.embedded_refs == (ref,)
    (receipt,) = reembedded.receipts
    assert receipt.vector_reused is False
    assert receipt.embedding_profile == "embedding-v2"
    inputs["embed_source"].assert_called_once_with(ref)


def test_mfx36_move_rejects_unmoved_projection_record():
    ref = _source_ref(0)
    inputs = _rebuild_inputs((ref,))
    old = inputs["current_records"][_ref_key(ref)].source.origin
    new = replace(old, key=f"archive/{old.key}")

    with pytest.raises(ValueError, match="move destination"):
        run_shadow_rebuild(**inputs, deltas={11: ()}, moves=((old, new),))

    inputs["build_stage"].assert_not_called()


def test_mfx36_resume_rejects_new_alias_collision_before_projection():
    moved, other = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((moved, other))
    deltas = {11: (moved, other)}
    move = _register_move(inputs, moved)
    first = run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), max_units=1)
    assert first.completed is False
    inputs["aliases"][move[1]] = other
    callbacks = (inputs["parse_source"], inputs["embed_source"], inputs["build_stage"])
    for callback in callbacks:
        callback.reset_mock()

    with pytest.raises(ValueError, match="destination alias belongs to another source") as fresh:
        run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,))
    with pytest.raises(ValueError) as resumed:
        run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), checkpoint=first.checkpoint)

    assert resumed.value.args == fresh.value.args
    for callback in callbacks:
        callback.assert_not_called()


def test_mfx39_resume_without_checkpointed_moves_rebuilds_from_supplied_inputs():
    moved, other = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((moved, other))
    old, destination = _register_move(inputs, moved)
    deltas = {11: (moved, other)}
    first = run_shadow_rebuild(**inputs, deltas=deltas, moves=((old, destination),), max_units=1)
    assert first.completed is False
    assert tuple(output.ref for output in first.outputs) == (moved,)
    assert first.aliases[destination] == moved

    fresh = run_shadow_rebuild(**inputs, deltas=deltas)
    inputs["build_stage"].reset_mock()

    resumed = run_shadow_rebuild(**inputs, deltas=deltas, checkpoint=first.checkpoint)

    assert resumed == fresh
    assert resumed.completed is True
    assert resumed.aliases == inputs["aliases"]
    assert destination not in resumed.aliases
    assert [item.args[0] for item in inputs["build_stage"].call_args_list] == [moved, other]


@pytest.mark.parametrize(
    "case", ["fresh", "changed-checkpoint", "resume", "changed-profile", "same-revision-prior"]
)
def test_mfx36_move_checks_and_projects_active_source_revision(case):
    earlier, old_ref = _source_ref(0), _source_ref(1)
    active_ref = old_ref.copy()
    active_ref["revision"] = 2
    inputs = _rebuild_inputs((earlier, old_ref) if case == "resume" else (old_ref,))
    old, new = _register_move(inputs, old_ref)
    moves = ((old, new),)
    checkpoint = None
    if case == "changed-checkpoint":
        first = run_shadow_rebuild(**inputs, deltas={11: (old_ref,)}, moves=moves)
        checkpoint = first.checkpoint

    active = _record(active_ref)
    if case == "same-revision-prior":
        inputs["prior_records"][_ref_key(active_ref)] = replace(active, vector=(0.6, 0.8))
        inputs["prior_records"][_ref_key(old_ref)] = _edited(inputs["prior_records"][_ref_key(old_ref)])
    inputs["inventory"] = (earlier, active_ref) if case == "resume" else (active_ref,)
    deltas = {11: inputs["inventory"]}
    inputs["current_records"][_ref_key(active_ref)] = active
    callbacks = (inputs["parse_source"], inputs["embed_source"], inputs["build_stage"])
    for callback in callbacks:
        callback.reset_mock()

    with pytest.raises(ValueError, match="move destination"):
        run_shadow_rebuild(**inputs, deltas=deltas, moves=moves, checkpoint=checkpoint)

    for callback in callbacks:
        callback.assert_not_called()

    moved = replace(active, source=replace(active.source, origin=new), vector=None)
    if case == "changed-profile":
        moved.stage_inputs["embedding_profile"] = "embedding-v2"
    inputs["current_records"][_ref_key(active_ref)] = moved
    if case == "resume":
        first = run_shadow_rebuild(**inputs, deltas=deltas, moves=moves, max_units=1)
        assert first.completed is False
        assert tuple(output.ref for output in first.outputs) == (earlier,)
        checkpoint = first.checkpoint
        for callback in callbacks:
            callback.reset_mock()
    result = run_shadow_rebuild(**inputs, deltas=deltas, moves=moves, checkpoint=checkpoint)

    assert result.completed is True
    assert result.aliases[new] == result.aliases[old] == active_ref
    assert tuple(output.ref for output in result.outputs) == inputs["inventory"]
    receipt = result.receipts[-1]
    assert receipt.source_ref == active_ref
    assert receipt.provenance_fingerprint == source_fingerprints(
        moved.source,
        normalized_text_digest=moved.normalized_text_digest,
        origin_valid_until=moved.origin_valid_until,
    ).provenance
    if case == "changed-profile":
        inputs["embed_source"].assert_called_once_with(active_ref)
        assert result.embedded_refs == (active_ref,)
        assert result.reused_vector_refs == ()
        assert receipt.vector_reused is False
        vector = inputs["embed_source"].return_value
    else:
        inputs["embed_source"].assert_not_called()
        assert result.embedded_refs == ()
        assert result.reused_vector_refs == (active_ref,)
        assert receipt.vector_reused is True
        prior_ref = active_ref if case == "same-revision-prior" else old_ref
        vector = inputs["prior_records"][_ref_key(prior_ref)].vector
    assert receipt.vector == vector
    inputs["build_stage"].assert_called_once_with(
        active_ref, use_cache=False, record=replace(moved, vector=vector)
    )


def test_mfx36_projection_receipt_tracks_validity_change():
    ref = _source_ref(0)
    key = _ref_key(ref)
    inputs = _rebuild_inputs((ref,))
    current = replace(inputs["current_records"][key], origin_valid_until="2027-01-01")
    inputs["current_records"][key] = current
    expected = source_fingerprints(
        current.source,
        normalized_text_digest=current.normalized_text_digest,
        origin_valid_until=current.origin_valid_until,
    )

    result = run_shadow_rebuild(**inputs, deltas={11: ()})

    (receipt,) = result.receipts
    assert (receipt.content_fingerprint, receipt.provenance_fingerprint) == (
        expected.content,
        expected.provenance,
    )
    assert result.outputs != inputs["prior_outputs"]


def test_mfx36_move_refreshes_projection_when_resuming():
    ref, pending = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((ref, pending))
    deltas = {11: (ref, pending)}
    first = run_shadow_rebuild(**inputs, deltas=deltas, max_units=1)
    old, new = _register_move(inputs, ref)

    resumed = run_shadow_rebuild(
        **inputs, deltas=deltas, moves=((old, new),), checkpoint=first.checkpoint
    )

    current = inputs["current_records"][_ref_key(ref)]
    expected = source_fingerprints(
        current.source,
        normalized_text_digest=current.normalized_text_digest,
        origin_valid_until=current.origin_valid_until,
    )
    assert resumed.receipts[0].provenance_fingerprint == expected.provenance
    assert resumed.receipts[0].provenance_fingerprint != first.receipts[0].provenance_fingerprint


def test_mfx36_resume_rejects_old_origin_after_checkpointed_move():
    moved, pending = _source_ref(0), _source_ref(1)
    key = _ref_key(moved)
    inputs = _rebuild_inputs((moved, pending))
    move = _register_move(inputs, moved)
    deltas = {11: (moved, pending)}
    first = run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), max_units=1)
    assert first.completed is False
    assert tuple(output.ref for output in first.outputs) == (moved,)
    assert first.aliases[move[1]] == moved
    inputs["current_records"][key] = inputs["prior_records"][key]
    callbacks = (
        inputs["is_authorized"], inputs["parse_source"], inputs["embed_source"], inputs["build_stage"]
    )
    for callback in callbacks:
        callback.reset_mock()

    with pytest.raises(ValueError, match="move destination"):
        run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), checkpoint=first.checkpoint)

    for callback in callbacks:
        callback.assert_not_called()


@pytest.mark.parametrize(
    "change", ["record_text", "policy_epoch", "effective_scope_ids", "scope_order"]
)
def test_mfx36_vector_rejects_changed_inputs_on_move(change):
    ref = _source_ref(0)
    key = _ref_key(ref)
    inputs = _rebuild_inputs((ref,))
    if change == "scope_order":
        prior = inputs["prior_records"][key]
        before = prior.stage_inputs.copy()
        before["effective_scope_ids"] = ("team", "project")
        inputs["prior_records"][key] = replace(prior, stage_inputs=before)
    move = _register_move(inputs, ref)
    current = inputs["current_records"][key]
    stage_inputs = current.stage_inputs.copy()
    if change == "policy_epoch":
        stage_inputs["policy_epoch"] = inputs["policy_epoch"] = 8
    elif change == "effective_scope_ids":
        stage_inputs["effective_scope_ids"] = ("project",)
    elif change == "scope_order":
        stage_inputs["effective_scope_ids"] = ("project", "team")
    else:
        current = replace(current, normalized_text_digest="new-text")
    inputs["current_records"][key] = replace(current, stage_inputs=stage_inputs)

    result = run_shadow_rebuild(**inputs, deltas={11: ()}, moves=(move,))

    assert result.reused_vector_refs == ()
    assert result.embedded_refs == (ref,)
    inputs["embed_source"].assert_called_once_with(ref)


def test_mfx36_vector_rebuilds_clean_output_at_new_policy_epoch():
    ref = _source_ref(0)
    inputs = _rebuild_inputs((ref,))
    inputs["policy_epoch"] = 8
    key = _ref_key(ref)
    current = inputs["current_records"][key]
    stage_inputs = current.stage_inputs.copy()
    stage_inputs["policy_epoch"] = inputs["policy_epoch"]
    inputs["current_records"][key] = replace(current, stage_inputs=stage_inputs)

    result = run_shadow_rebuild(**inputs, deltas={11: ()})

    assert result.outputs != inputs["prior_outputs"]
    assert result.embedded_refs == (ref,)
    assert result.reused_vector_refs == ()
    assert result.receipts[0].vector_reused is False


def test_nd1_rejects_stale_epoch_current_record():
    fresh, stale = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((fresh, stale))
    inputs["policy_epoch"] = 8
    key = _ref_key(fresh)
    current = inputs["current_records"][key]
    stage_inputs = current.stage_inputs.copy()
    stage_inputs["policy_epoch"] = inputs["policy_epoch"]
    inputs["current_records"][key] = replace(current, stage_inputs=stage_inputs)

    with pytest.raises(ValueError, match="^INVALID_REQUEST$"):
        run_shadow_rebuild(**inputs, deltas={11: ()})

    inputs["parse_source"].assert_not_called()
    inputs["embed_source"].assert_not_called()
    inputs["build_stage"].assert_not_called()


def test_mfx39_resume_retains_vectors_delivered_to_projection():
    moved, edited = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((moved, edited))
    move = _register_move(inputs, moved)
    key = _ref_key(edited)
    inputs["current_records"][key] = _edited(inputs["current_records"][key])
    deltas = {11: (edited,)}

    first = run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), max_units=1)
    resumed = run_shadow_rebuild(**inputs, deltas=deltas, moves=(move,), checkpoint=first.checkpoint)

    prior_vector = inputs["prior_records"][_ref_key(moved)].vector
    fresh_vector = inputs["embed_source"].return_value
    assert [
        item.kwargs["record"].vector for item in inputs["build_stage"].call_args_list
    ] == [prior_vector, fresh_vector]
    assert tuple(receipt.vector for receipt in resumed.checkpoint.receipts) == (
        prior_vector, fresh_vector
    )
    assert resumed.receipts[0] == first.receipts[0]
    inputs["embed_source"].assert_called_once_with(edited)


def test_mfx39_resume_rebuilds_copied_outputs_when_journal_develops_gap():
    rebuilt, copied, pending = (_source_ref(index) for index in range(3))
    inputs = _rebuild_inputs((rebuilt, copied, pending))
    inputs["target_revision"] = 12
    for ref in (rebuilt, pending):
        key = _ref_key(ref)
        inputs["current_records"][key] = _edited(inputs["current_records"][key])
    first = run_shadow_rebuild(**inputs, deltas={11: (rebuilt, pending), 12: ()}, max_units=1)
    assert first.completed is False
    assert first.parsed_refs == first.embedded_refs == (rebuilt,)
    assert first.outputs[1] == inputs["prior_outputs"][1]

    resumed = run_shadow_rebuild(**inputs, deltas={12: ()}, checkpoint=first.checkpoint)

    assert resumed.completed is True
    assert resumed.parsed_refs == resumed.embedded_refs == (rebuilt, copied, pending)
    assert resumed.reused_vector_refs == ()
    assert inputs["parse_source"].call_args_list == [
        call(ref) for ref in (rebuilt, rebuilt, copied, pending)
    ]
    assert inputs["embed_source"].call_args_list == inputs["parse_source"].call_args_list


def test_mfx39_resume_matches_uninterrupted_run_when_journal_gap_closes():
    copied, reused, rebuilt, pending = tuple(_source_ref(index) for index in range(4))
    refs = (copied, reused, rebuilt, pending)

    def make_inputs() -> RebuildInputs:
        inputs = _rebuild_inputs(refs)
        inputs["target_revision"] = 12
        for ref in (rebuilt, pending):
            key = _ref_key(ref)
            inputs["current_records"][key] = _edited(inputs["current_records"][key])
        return inputs

    inputs = make_inputs()
    first = run_shadow_rebuild(**inputs, deltas={12: ()}, max_units=3)
    assert first.completed is False
    assert first.parsed_refs == first.embedded_refs == refs[:3]

    deltas = {11: (reused, rebuilt, pending), 12: ()}
    uninterrupted = run_shadow_rebuild(**make_inputs(), deltas=deltas)
    resumed = run_shadow_rebuild(**inputs, deltas=deltas, checkpoint=first.checkpoint)

    assert resumed.completed is True
    assert resumed.outputs == uninterrupted.outputs
    assert resumed.receipts == uninterrupted.receipts
    assert inputs["parse_source"].call_args_list == [call(ref) for ref in (*refs[:3], rebuilt, pending)]
    assert inputs["embed_source"].call_args_list == inputs["parse_source"].call_args_list


@pytest.mark.parametrize("change", ["effective_scopes", "parser"])
def test_mfx39_resume_rebuilds_projection_when_inputs_change(change):
    ref, pending = _source_ref(0), _source_ref(1)
    key = _ref_key(ref)
    inputs = _rebuild_inputs((ref, pending))
    current = inputs["current_records"][key]
    before = current.stage_inputs.copy()
    before["effective_scope_ids"] = ("team", "project")
    current = replace(current, stage_inputs=before, vector=None)
    inputs["prior_records"][key] = inputs["current_records"][key] = current
    deltas = {11: (ref, pending)}

    first = run_shadow_rebuild(**inputs, deltas=deltas, max_units=1)
    assert first.completed is False
    assert first.embedded_refs == (ref,)
    assert first.receipts[0].vector == (0.0, 1.0)

    after = before.copy()
    if change == "effective_scopes":
        after["effective_scope_ids"] = ("team",)
    else:
        after["parser"] = "parser-v2"
    current = replace(current, stage_inputs=after)
    inputs["current_records"][key] = current
    fresh_vector = (0.5, 0.5)
    inputs["embed_source"].return_value = fresh_vector
    expected = run_shadow_rebuild(**inputs, deltas=deltas)
    inputs["embed_source"].reset_mock()
    inputs["build_stage"].reset_mock()

    resumed = run_shadow_rebuild(**inputs, deltas=deltas, checkpoint=first.checkpoint)

    assert resumed.completed is True
    inputs["embed_source"].assert_called_once_with(ref)
    inputs["build_stage"].assert_any_call(
        ref, use_cache=False, record=replace(current, vector=fresh_vector)
    )
    assert resumed.parsed_refs == expected.parsed_refs
    assert resumed.receipts == expected.receipts
    assert compare_builds(reference=expected.outputs, incremental=resumed.outputs) == ()


@pytest.mark.parametrize(
    "change", ["aliases", "moves", "journal", "scopes", "profile", "authorization", "revision"]
)
def test_mfx39_resume_discards_checkpoint_when_inputs_change_within_same_target(change):
    refs = tuple(_source_ref(index) for index in range(3))
    inputs = _rebuild_inputs(refs)
    inputs["target_revision"] = 12
    inputs["current_records"] = {
        key: _edited(record) for key, record in inputs["current_records"].items()
    }
    deltas = {11: refs, 12: ()}
    moves = ()
    if change == "moves":
        old, new = _register_move(inputs, refs[-1])
        key = _ref_key(refs[-1])
        inputs["current_records"][key] = _edited(inputs["current_records"][key])
        intermediate = replace(new, key=f"staging/{old.key}")
        moves = ((old, intermediate), (intermediate, new))
    first = run_shadow_rebuild(**inputs, deltas=deltas, moves=moves, max_units=1)
    assert first.completed is False
    assert first.parsed_refs == first.embedded_refs == refs[:1]

    if change == "aliases":
        origin = inputs["current_records"][_ref_key(refs[-1])].source.origin
        inputs["aliases"][replace(origin, key="extra.md")] = refs[-1]
    elif change == "moves":
        moves = ((old, new),)
    elif change == "journal":
        deltas = {11: (), 12: refs}
    elif change == "authorization":
        inputs["is_authorized"].side_effect = lambda ref: ref != refs[-1]
    elif change == "revision":
        active = refs[-1].copy()
        active["revision"] = 2
        inputs["inventory"] = (*refs[:-1], active)
        inputs["current_records"][_ref_key(active)] = _edited(_record(active))
    else:
        key = _ref_key(refs[-1])
        record = inputs["current_records"][key]
        stage_inputs = record.stage_inputs.copy()
        if change == "scopes":
            stage_inputs["effective_scope_ids"] = ("project",)
        else:
            stage_inputs["embedding_profile"] = "embedding-v2"
        inputs["current_records"][key] = replace(record, stage_inputs=stage_inputs)

    fresh = run_shadow_rebuild(**inputs, deltas=deltas, moves=moves)
    resumed = run_shadow_rebuild(**inputs, deltas=deltas, moves=moves, checkpoint=first.checkpoint)

    assert resumed == fresh
    assert resumed.parsed_refs[:1] == resumed.embedded_refs[:1] == refs[:1]


@pytest.mark.parametrize("mismatch", ["shadow_generation", "target_revision", "policy_epoch"])
def test_mfx39_resume_rejects_stale_checkpoint_before_callbacks(mismatch):
    ref, pending = _source_ref(0), _source_ref(1)
    inputs = _rebuild_inputs((ref, pending))
    deltas = {11: (ref, pending)}
    first = run_shadow_rebuild(**inputs, deltas=deltas, max_units=1)
    assert first.completed is False

    if mismatch == "shadow_generation":
        inputs["shadow_generation"] = "shadow-2"
    elif mismatch == "target_revision":
        inputs["target_revision"] = 12
        deltas[12] = ()
    else:
        inputs["policy_epoch"] = 8
        inputs["current_records"] = {
            key: replace(record, stage_inputs={**record.stage_inputs, "policy_epoch": 8})
            for key, record in inputs["current_records"].items()
        }
    callbacks = (
        inputs["is_authorized"], inputs["parse_source"], inputs["embed_source"], inputs["build_stage"]
    )
    for callback in callbacks:
        callback.reset_mock()

    with pytest.raises(ValueError, match="^STALE_CHECKPOINT$"):
        run_shadow_rebuild(**inputs, deltas=deltas, checkpoint=first.checkpoint)

    for callback in callbacks:
        callback.assert_not_called()


def test_mfx39_resume():
    refs = tuple(_source_ref(index) for index in range(4))
    inputs = _rebuild_inputs(refs)
    inputs["current_records"] = {
        key: _edited(record) for key, record in inputs["prior_records"].items()
    }
    deltas = {11: refs[::-1]}
    uninterrupted = run_shadow_rebuild(**inputs, deltas=deltas)
    assert uninterrupted.completed is True
    inputs["parse_source"].reset_mock()
    inputs["embed_source"].reset_mock()
    inputs["build_stage"].reset_mock()

    first = run_shadow_rebuild(**inputs, deltas=deltas, max_units=2)
    assert first.completed is False
    assert first.parsed_refs == first.embedded_refs == refs[:2]
    assert inputs["parse_source"].call_args_list == [call(ref) for ref in refs[:2]]
    assert inputs["embed_source"].call_args_list == [call(ref) for ref in refs[:2]]

    reordered = inputs.copy()
    reordered["inventory"] = inputs["inventory"][::-1]
    reordered["aliases"] = dict(reversed(inputs["aliases"].items()))
    resumed = run_shadow_rebuild(
        **reordered, deltas={11: refs[::-1]}, checkpoint=first.checkpoint, max_units=2
    )

    assert resumed.completed is True
    assert compare_builds(reference=uninterrupted.outputs, incremental=resumed.outputs) == ()
    assert resumed.receipts == uninterrupted.receipts
    assert tuple(output.ref for output in resumed.outputs) == refs
    assert tuple(receipt.source_ref for receipt in resumed.receipts) == refs
    assert resumed.parsed_refs == resumed.embedded_refs == refs[2:]
    assert inputs["parse_source"].call_args_list == [call(ref) for ref in refs]
    assert inputs["embed_source"].call_args_list == [call(ref) for ref in refs]
    assert inputs["build_stage"].call_args_list == [
        call(
            ref,
            use_cache=False,
            record=replace(
                inputs["current_records"][_ref_key(ref)], vector=inputs["embed_source"].return_value
            ),
        )
        for ref in refs
    ]

    gap = _rebuild_inputs(refs)
    gap["target_revision"] = 12
    gap["is_authorized"].side_effect = lambda ref: ref != refs[-1]
    rebuilt = run_shadow_rebuild(**gap, deltas={12: ()})

    assert rebuilt.completed is True
    assert rebuilt.parsed_refs == rebuilt.embedded_refs == refs[:3]
    assert rebuilt.reused_vector_refs == ()
    assert tuple(output.ref for output in rebuilt.outputs) == refs[:3]
    assert tuple(receipt.source_ref for receipt in rebuilt.receipts) == refs[:3]
    assert all(receipt.vector_reused is False for receipt in rebuilt.receipts)
    assert gap["parse_source"].call_args_list == [call(ref) for ref in refs[:3]]
    assert gap["embed_source"].call_args_list == [call(ref) for ref in refs[:3]]
    assert gap["build_stage"].call_args_list == [
        call(
            ref,
            use_cache=False,
            record=replace(
                gap["current_records"][_ref_key(ref)], vector=gap["embed_source"].return_value
            ),
        )
        for ref in refs[:3]
    ]
