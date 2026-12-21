"""Offline shadow rebuild and registered source moves."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from cognia.contracts.ports import RefV1, SourceOrigin, SourceVersion
from cognia.storage.dependencies import StageInputs, dirty_stages, move_source_alias, source_fingerprints
from cognia.storage.reference import StageOutput


_RefKey = tuple[str, str, str, int]
_ALL_STAGES = frozenset({"parse", "visibility", "lineage", "embed"})


@dataclass(frozen=True)
class ShadowSourceRecord:
    source: SourceVersion
    normalized_text_digest: str
    origin_valid_until: str | None
    stage_inputs: StageInputs
    vector: tuple[float, ...] | None = None


class ShadowStageBuilder(Protocol):
    def __call__(
        self, ref: RefV1, *, use_cache: bool, record: ShadowSourceRecord
    ) -> StageOutput: ...


@dataclass(frozen=True)
class ShadowProjectionReceipt:
    source_ref: RefV1
    content_fingerprint: str
    provenance_fingerprint: str
    embedding_profile: str
    policy_epoch: int
    effective_scope_ids: tuple[str, ...]
    vector_reused: bool
    vector: tuple[float, ...] | None = None


@dataclass(frozen=True)
class ShadowCheckpoint:
    shadow_generation: str
    target_revision: int
    policy_epoch: int
    aliases: tuple[tuple[SourceOrigin, RefV1], ...]
    completed_outputs: tuple[StageOutput, ...]
    receipts: tuple[ShadowProjectionReceipt, ...]
    fully_rebuilt_keys: tuple[_RefKey, ...] = ()
    completed_stage_inputs: tuple[tuple[_RefKey, StageInputs], ...] = ()


@dataclass(frozen=True)
class ShadowRebuildResult:
    shadow_generation: str
    target_revision: int
    policy_epoch: int
    aliases: dict[SourceOrigin, RefV1]
    outputs: tuple[StageOutput, ...]
    receipts: tuple[ShadowProjectionReceipt, ...]
    parsed_refs: tuple[RefV1, ...]
    embedded_refs: tuple[RefV1, ...]
    reused_vector_refs: tuple[RefV1, ...]
    checkpoint: ShadowCheckpoint
    completed: bool


def _ref_key(ref: RefV1) -> _RefKey:
    return ref["namespace"], ref["kind"], ref["id"], ref["revision"]


def _receipt(
    ref: RefV1, record: ShadowSourceRecord, policy_epoch: int, *, vector_reused: bool
) -> ShadowProjectionReceipt:
    fingerprints = source_fingerprints(
        record.source,
        normalized_text_digest=record.normalized_text_digest,
        origin_valid_until=record.origin_valid_until,
    )
    return ShadowProjectionReceipt(
        source_ref=ref,
        content_fingerprint=fingerprints.content,
        provenance_fingerprint=fingerprints.provenance,
        embedding_profile=record.stage_inputs["embedding_profile"],
        policy_epoch=policy_epoch,
        effective_scope_ids=tuple(record.stage_inputs["effective_scope_ids"]),
        vector_reused=vector_reused,
        vector=record.vector,
    )


def run_shadow_rebuild(
    *,
    shadow_generation: str,
    policy_epoch: int,
    after_revision: int,
    target_revision: int,
    deltas: Mapping[int, Sequence[RefV1]],
    inventory: Iterable[RefV1],
    prior_outputs: Iterable[StageOutput],
    prior_records: Mapping[_RefKey, ShadowSourceRecord],
    current_records: Mapping[_RefKey, ShadowSourceRecord],
    aliases: Mapping[SourceOrigin, RefV1],
    is_authorized: Callable[[RefV1], bool],
    parse_source: Callable[[RefV1], None],
    embed_source: Callable[[RefV1], tuple[float, ...]],
    build_stage: ShadowStageBuilder,
    moves: Sequence[tuple[SourceOrigin, SourceOrigin]] = (),
    checkpoint: ShadowCheckpoint | None = None,
    max_units: int | None = None,
) -> ShadowRebuildResult:
    """Project a pinned inventory and resume completed work within its policy epoch."""
    if (
        not isinstance(shadow_generation, str)
        or not shadow_generation.strip()
        or type(policy_epoch) is not int
        or policy_epoch < 0
        or type(after_revision) is not int
        or type(target_revision) is not int
        or target_revision < after_revision
        or (max_units is not None and (type(max_units) is not int or max_units < 1))
    ):
        raise ValueError("INVALID_REQUEST")

    if checkpoint is not None and (
        checkpoint.shadow_generation != shadow_generation
        or checkpoint.target_revision != target_revision
        or checkpoint.policy_epoch != policy_epoch
    ):
        raise ValueError("STALE_CHECKPOINT")

    registry = dict(checkpoint.aliases) if checkpoint is not None else dict(aliases)
    move_destinations: dict[_RefKey, SourceOrigin] = {}
    for old, new in moves:
        registry = move_source_alias(registry, old, new)
        move_destinations[_ref_key(registry[old])] = new

    revisions = range(after_revision + 1, target_revision + 1)
    journal_gap = any(revision not in deltas for revision in revisions)
    changed = set() if journal_gap else {_ref_key(ref) for rev in revisions for ref in deltas[rev]}
    refs = {_ref_key(ref): ref for ref in inventory}
    allowed = {key: ref for key, ref in sorted(refs.items()) if is_authorized(ref)}
    for key in allowed.keys() & move_destinations.keys():
        if current_records[key].source.origin != move_destinations[key]:
            raise ValueError("current record origin must match move destination")

    prior_by_key = {} if journal_gap else {_ref_key(output.ref): output for output in prior_outputs}
    outputs: dict[_RefKey, StageOutput] = {}
    receipts: dict[_RefKey, ShadowProjectionReceipt] = {}
    fully_rebuilt: set[_RefKey] = set()
    checkpoint_outputs = (
        {_ref_key(output.ref): output for output in checkpoint.completed_outputs}
        if checkpoint is not None else {}
    )
    checkpoint_receipts = (
        {_ref_key(receipt.source_ref): receipt for receipt in checkpoint.receipts}
        if checkpoint is not None else {}
    )
    checkpoint_inputs = dict(checkpoint.completed_stage_inputs) if checkpoint is not None else {}
    checkpoint_rebuilt = set(checkpoint.fully_rebuilt_keys) if checkpoint is not None else set()

    pending: list[tuple[RefV1, ShadowSourceRecord, frozenset[str], tuple[float, ...] | None]] = []
    for key, ref in allowed.items():
        record = current_records[key]
        if record.stage_inputs["policy_epoch"] != policy_epoch:
            raise ValueError("INVALID_REQUEST")
        receipt = checkpoint_receipts.get(key)
        # The receipt covers provenance and content. Stage inputs also cover parser and trust.
        if (
            key in checkpoint_outputs
            and (not journal_gap or key in checkpoint_rebuilt)
            and checkpoint_inputs.get(key) == record.stage_inputs
            and receipt is not None
            and receipt == _receipt(
                ref,
                replace(record, vector=receipt.vector),
                policy_epoch,
                vector_reused=receipt.vector_reused,
            )
        ):
            outputs[key] = checkpoint_outputs[key]
            receipts[key] = receipt
            if key in checkpoint_rebuilt:
                fully_rebuilt.add(key)
            continue

        prior = None if journal_gap else prior_records.get(key)
        stages = (
            _ALL_STAGES if prior is None else dirty_stages(prior.stage_inputs, record.stage_inputs)
        )
        same_embedding_inputs = (
            prior is not None
            and "embed" not in stages
            and prior.normalized_text_digest == record.normalized_text_digest
            and prior.stage_inputs["policy_epoch"] == record.stage_inputs["policy_epoch"] == policy_epoch
            and prior.stage_inputs["effective_scope_ids"] == record.stage_inputs["effective_scope_ids"]
        )
        if (
            prior is not None
            and key in prior_by_key
            and key not in changed
            and not stages
            and same_embedding_inputs
            and prior.source == record.source
            and prior.origin_valid_until == record.origin_valid_until
        ):
            outputs[key] = prior_by_key[key]
            receipts[key] = _receipt(
                ref, replace(record, vector=prior.vector), policy_epoch, vector_reused=False
            )
        else:
            vector = prior.vector if prior is not None and same_embedding_inputs else None
            pending.append((ref, record, stages, vector))

    parsed: list[RefV1] = []
    embedded: list[RefV1] = []
    reused: list[RefV1] = []
    batch = pending[:max_units]
    for ref, record, stages, vector in batch:
        key = _ref_key(ref)
        vector_reused = vector is not None
        if "parse" in stages:
            parse_source(ref)
            parsed.append(ref)
        if vector is None:
            vector = embed_source(ref)
            embedded.append(ref)
            if "parse" in stages:
                fully_rebuilt.add(key)
        else:
            reused.append(ref)
        projected = replace(record, vector=vector)
        outputs[key] = build_stage(ref, use_cache=False, record=projected)
        receipts[key] = _receipt(ref, projected, policy_epoch, vector_reused=vector_reused)

    ordered_outputs = tuple(outputs[key] for key in allowed if key in outputs)
    ordered_receipts = tuple(receipts[key] for key in allowed if key in receipts)
    ordered_aliases = tuple(
        sorted(registry.items(), key=lambda item: (item[0].kind, item[0].root_id, item[0].key))
    )
    return ShadowRebuildResult(
        shadow_generation=shadow_generation,
        target_revision=target_revision,
        policy_epoch=policy_epoch,
        aliases=registry,
        outputs=ordered_outputs,
        receipts=ordered_receipts,
        parsed_refs=tuple(parsed),
        embedded_refs=tuple(embedded),
        reused_vector_refs=tuple(reused),
        checkpoint=ShadowCheckpoint(
            shadow_generation=shadow_generation,
            target_revision=target_revision,
            policy_epoch=policy_epoch,
            aliases=ordered_aliases,
            completed_outputs=ordered_outputs,
            receipts=ordered_receipts,
            fully_rebuilt_keys=tuple(sorted(fully_rebuilt)),
            completed_stage_inputs=tuple(
                (key, current_records[key].stage_inputs.copy()) for key in allowed if key in outputs
            ),
        ),
        completed=len(batch) == len(pending),
    )
