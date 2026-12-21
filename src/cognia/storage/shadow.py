"""Offline shadow rebuild and registered source moves."""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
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
    input_digest: str = ""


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


def _origin_key(origin: SourceOrigin) -> tuple[str, str, str]:
    return origin.kind, origin.root_id, origin.key


def _same_embedding_inputs(
    prior: ShadowSourceRecord, record: ShadowSourceRecord, stages: frozenset[str], policy_epoch: int
) -> bool:
    return (
        "embed" not in stages
        and prior.normalized_text_digest == record.normalized_text_digest
        and prior.stage_inputs["policy_epoch"] == record.stage_inputs["policy_epoch"] == policy_epoch
        and prior.stage_inputs["effective_scope_ids"] == record.stage_inputs["effective_scope_ids"]
    )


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
    """Project a pinned inventory with deterministic stage callbacks.

    A checkpoint from a different shadow generation, target revision, or policy
    epoch raises STALE_CHECKPOINT. Resume requires identical rebuild inputs,
    including the pre-move alias registry and moves. Within the same generation,
    target revision, and epoch, changed inputs start a fresh rebuild with the
    supplied inputs and normal validation. Omitting moves requests a rebuild
    with no moves. Callback behavior is pinned by the supplied stage inputs.
    """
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

    refs = {_ref_key(ref): ref for ref in inventory}
    ordered_refs = sorted(refs.items())
    registry = dict(aliases)
    moves_by_source: dict[tuple[str, str, str], tuple[_RefKey, SourceOrigin]] = {}
    for old, new in moves:
        registry = move_source_alias(registry, old, new)
        key = _ref_key(registry[old])
        moves_by_source[key[:3]] = key, new

    active_move_keys: dict[tuple[str, str, str], list[_RefKey]] = {}
    for key, _ in ordered_refs:
        if key[:3] in moves_by_source:
            active_move_keys.setdefault(key[:3], []).append(key)

    for identity, (registered_key, destination) in moves_by_source.items():
        for key in active_move_keys.get(identity, [registered_key]):
            record = current_records.get(key)
            if record is not None and record.source.origin != destination:
                raise ValueError("current record origin must match move destination")

    for origin, ref in registry.items():
        keys = active_move_keys.get(_ref_key(ref)[:3])
        if keys:
            registry[origin] = refs[keys[-1]]

    revisions = range(after_revision + 1, target_revision + 1)
    journal_gap = any(revision not in deltas for revision in revisions)
    changed = set() if journal_gap else {_ref_key(ref) for rev in revisions for ref in deltas[rev]}
    allowed = {key: ref for key, ref in ordered_refs if is_authorized(ref)}
    prior_by_key = {} if journal_gap else {_ref_key(output.ref): output for output in prior_outputs}
    # Earlier checkpoints may contain projections embedded before move reuse was supported.
    payload = (
        "shadow-rebuild-v2", shadow_generation, policy_epoch, after_revision, target_revision,
        sorted((_origin_key(origin), ref) for origin, ref in aliases.items()),
        [(_origin_key(old), _origin_key(new)) for old, new in moves],
        [(rev, sorted({_ref_key(ref) for ref in delta})) for rev, delta in sorted(deltas.items())],
        ordered_refs, list(allowed),
        [(key, asdict(output)) for key, output in sorted(prior_by_key.items())],
        [(key, asdict(record)) for key, record in sorted(prior_records.items())],
        [(key, asdict(record)) for key, record in sorted(current_records.items())],
    )
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    input_digest = sha256(encoded).hexdigest()
    if checkpoint is not None and checkpoint.input_digest != input_digest:
        checkpoint = None

    outputs = (
        {_ref_key(output.ref): output for output in checkpoint.completed_outputs}
        if checkpoint is not None else {}
    )
    receipts = (
        {_ref_key(receipt.source_ref): receipt for receipt in checkpoint.receipts}
        if checkpoint is not None else {}
    )

    pending: list[tuple[RefV1, ShadowSourceRecord, bool, tuple[float, ...] | None]] = []
    for key, ref in allowed.items():
        record = current_records[key]
        if record.stage_inputs["policy_epoch"] != policy_epoch:
            raise ValueError("INVALID_REQUEST")
        if key in outputs:
            continue
        prior = None if journal_gap else prior_records.get(key)
        stages = (
            _ALL_STAGES if prior is None else dirty_stages(prior.stage_inputs, record.stage_inputs)
        )
        same_embedding_inputs = (
            prior is not None
            and _same_embedding_inputs(prior, record, stages, policy_epoch)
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
            continue

        vector = prior.vector if prior is not None and same_embedding_inputs else None
        move = moves_by_source.get(key[:3])
        if not journal_gap and move is not None and key[3] > move[0][3]:
            vector_prior = prior_records.get(move[0])
            vector = None
            if vector_prior is not None:
                move_stages = dirty_stages(vector_prior.stage_inputs, record.stage_inputs)
                if _same_embedding_inputs(vector_prior, record, move_stages, policy_epoch):
                    vector = vector_prior.vector
        pending.append((ref, record, "parse" in stages, vector))

    parsed: list[RefV1] = []
    embedded: list[RefV1] = []
    reused: list[RefV1] = []
    batch = pending[:max_units]
    for ref, record, needs_parse, vector in batch:
        key = _ref_key(ref)
        vector_reused = vector is not None
        if needs_parse:
            parse_source(ref)
            parsed.append(ref)
        if vector is None:
            vector = embed_source(ref)
            embedded.append(ref)
        else:
            reused.append(ref)
        projected = replace(record, vector=vector)
        outputs[key] = build_stage(ref, use_cache=False, record=projected)
        receipts[key] = _receipt(ref, projected, policy_epoch, vector_reused=vector_reused)

    ordered_outputs = tuple(outputs[key] for key in allowed if key in outputs)
    ordered_receipts = tuple(receipts[key] for key in allowed if key in receipts)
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
            aliases=tuple(sorted(registry.items(), key=lambda item: _origin_key(item[0]))),
            completed_outputs=ordered_outputs,
            receipts=ordered_receipts,
            input_digest=input_digest,
        ),
        completed=len(batch) == len(pending),
    )
