from dataclasses import replace
from typing import TypedDict
from unittest.mock import Mock, call

import pytest

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion
from cognia.storage.dependencies import StageInputs, source_fingerprints
from cognia.storage.reference import StageOutput, compare_builds
from cognia.storage.shadow import run_shadow_rebuild, ShadowSourceRecord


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


def _build_stage(ref: RefV1, *, use_cache: bool) -> StageOutput:
    assert use_cache is False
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
    inputs["build_stage"].assert_called_once_with(changed, use_cache=False)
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
    inputs["build_stage"].assert_called_once_with(ref, use_cache=False)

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

    resumed = run_shadow_rebuild(**inputs, deltas=deltas, checkpoint=first.checkpoint, max_units=2)

    assert resumed.completed is True
    assert compare_builds(reference=uninterrupted.outputs, incremental=resumed.outputs) == ()
    assert resumed.receipts == uninterrupted.receipts
    assert tuple(output.ref for output in resumed.outputs) == refs
    assert tuple(receipt.source_ref for receipt in resumed.receipts) == refs
    assert resumed.parsed_refs == resumed.embedded_refs == refs[2:]
    assert inputs["parse_source"].call_args_list == [call(ref) for ref in refs]
    assert inputs["embed_source"].call_args_list == [call(ref) for ref in refs]
    assert inputs["build_stage"].call_args_list == [call(ref, use_cache=False) for ref in refs]

    stale_epoch = inputs.copy()
    stale_epoch["policy_epoch"] += 1
    with pytest.raises(ValueError, match="^STALE_CHECKPOINT$"):
        run_shadow_rebuild(**stale_epoch, deltas=deltas, checkpoint=first.checkpoint)
    stale_target = inputs.copy()
    stale_target["target_revision"] += 1
    with pytest.raises(ValueError, match="^STALE_CHECKPOINT$"):
        run_shadow_rebuild(**stale_target, deltas={11: refs, 12: ()}, checkpoint=first.checkpoint)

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
    assert gap["build_stage"].call_args_list == [call(ref, use_cache=False) for ref in refs[:3]]
