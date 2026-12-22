"""Local WF02 extraction through an approved profile and the S1 compiler."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path
import re
from typing import cast

from cognia.compiler.atoms import Proposal, _GeneratedAtom, compile_proposal
from cognia.compiler.spans import SpanBatch
from cognia.contracts.lab import (
    CancelToken,
    ChatMessage,
    Engine,
    ErrorInfo,
    HostCapabilities,
    InstalledArtifact,
    LabError,
    LoadedModel,
    ModelProfile,
    PinnedRepo,
    PlannedFile,
    SamplingParams,
    canonical_digest,
)
from cognia.runtime.profiles import DEFAULT_PROFILES, S3_EXTRACTION_PROMPT, ProfileRegistry, ProfileSpec


_CONTROL_MARKER = re.compile(
    r"</?think\s*>|<\|[^<>\r\n]*\|>|\[/?INST\]|<</?SYS>>|(?<!\w)/(?:no_)?think\b",
    re.IGNORECASE,
)
_REQUIRED = frozenset({"span_index", "action", "scope", "polarity", "modality"})


@dataclass(frozen=True)
class LocalExtractionResult:
    proposal: Proposal
    profile_id: str
    prompt_sha256: str
    repair_attempts: int
    loaded_device: str


def _safe_text(value: object) -> bool:
    return isinstance(value, str) and not _CONTROL_MARKER.search(value)


def _condition(value: object) -> bool:
    return (
        isinstance(value, dict) and value.keys() == {"term", "relation"}
        and _safe_text(value["term"]) and value["relation"] in ("necessary", "sufficient")
    )


def _group(value: object) -> bool:
    return (
        isinstance(value, dict) and {"operator", "terms"} <= value.keys() <= {"operator", "terms", "relation"}
        and value["operator"] in ("AND", "OR")
        and isinstance(value["terms"], list) and len(value["terms"]) >= 2
        and all(_safe_text(term) for term in value["terms"])
        and value.get("relation", "necessary") in ("necessary", "sufficient")
    )


def _quantity(value: object) -> bool:
    return (
        isinstance(value, dict) and value.keys() == {"value", "unit"} and _safe_text(value["unit"])
        and (type(value["value"]) is int or type(value["value"]) is float and isfinite(value["value"]))
    )


_QUALIFIERS = {"conditions": _condition, "groups": _group, "quantities": _quantity, "exceptions": _safe_text}
_FIELDS = _REQUIRED | _QUALIFIERS.keys()


def _parse_atoms(text: str, batch: SpanBatch) -> list[_GeneratedAtom]:
    if _CONTROL_MARKER.search(text):
        raise ValueError("Control marker in generated text.")
    records = json.loads(text)
    if not isinstance(records, list):
        raise ValueError("Expected a JSON array of atoms.")
    for record in records:
        if not isinstance(record, dict) or not _REQUIRED <= record.keys() <= _FIELDS:
            raise ValueError("Invalid atom fields.")
        index = record["span_index"]
        if type(index) is not int or not 0 <= index < len(batch.primary) or batch.primary[index].anchor is None:
            raise ValueError("Atom must cite an anchored primary span.")
        if record["polarity"] not in ("positive", "negative") or not all(
            _safe_text(record[field]) for field in ("action", "scope", "modality")
        ):
            raise ValueError("Invalid atom values.")
        for field, valid in _QUALIFIERS.items():
            values = record.get(field, [])
            if not isinstance(values, list) or not all(valid(value) for value in values):
                raise ValueError("Invalid atom qualifier.")
    return cast(list[_GeneratedAtom], records)


def _default_artifact(spec: ProfileSpec, paths: Mapping[str, Path], root: Path) -> InstalledArtifact:
    root = root.resolve()
    files = []
    for role, path in sorted(paths.items()):
        path = path.resolve()
        try:
            relative_path = path.relative_to(root)
        except ValueError:
            raise _error("INTEGRITY_FAILED", "A verified asset is outside the asset root.") from None
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
            size = stream.tell()
        files.append(PlannedFile(
            path=relative_path.as_posix(), size=size, sha256=digest, digest_source="local",
            role="weights" if role == "weights" else "tokenizer" if role == "tokenizer" else "auxiliary",
        ))
    digest = canonical_digest([spec.profile_id, spec.revision, [file.model_dump() for file in files]])
    return InstalledArtifact(
        artifact_id=digest, plan_digest=digest,
        repo=PinnedRepo(kind="model", repo_id=spec.repo_id, commit=spec.revision or ""),
        files=tuple(files), local_dir=str(root), verified="local", pinned=True, installed_at="",
    )


def _error(code: str, message: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage="extract", message=message, retryable=False))


def _generate_text(
    engine: Engine, loaded: LoadedModel, messages: list[ChatMessage], params: SamplingParams, cancel: CancelToken,
) -> str:
    if cancel.cancelled():
        raise _error("CANCELLED", "Extraction was cancelled.")
    chunks = []
    for event in engine.generate(loaded, messages, params, cancel):
        if event.type == "delta":
            chunks.append(event.text)
        elif event.type == "error":
            if event.error is None:
                raise _error("INTERNAL", "The extraction engine reported an unspecified error.")
            raise LabError(event.error)
    if cancel.cancelled():
        raise _error("CANCELLED", "Extraction was cancelled.")
    return "".join(chunks)


def extract_local_proposal(
    raw: bytes,
    batch: SpanBatch,
    *,
    registry: ProfileRegistry,
    engine: Engine,
    host: HostCapabilities,
    asset_root: Path,
    runtime_root: Path | None,
    cancel: CancelToken,
    profile_id: str = DEFAULT_PROFILES["llm-compile"].profile_id,
    device: str = "cuda:0",
    network_policy: str = "offline",
    artifact_factory: Callable[[ProfileSpec, Mapping[str, Path]], InstalledArtifact] | None = None,
) -> LocalExtractionResult:
    """Extract and check a proposal with at most one repair on malformed output."""
    try:
        for span in batch.primary:
            if span.anchor is not None:
                raw[span.start_byte:span.end_byte].decode("utf-8")
    except UnicodeDecodeError:
        raise _error("BAD_REQUEST", "An anchored source span is not valid UTF-8.") from None

    def load(spec: ProfileSpec, paths: Mapping[str, Path]) -> tuple[LoadedModel, ProfileSpec, bytes, SamplingParams]:
        prompt_file = paths.get("prompt")
        prompt = prompt_file.read_bytes() if prompt_file is not None else S3_EXTRACTION_PROMPT
        sampling = spec.sampling
        if sampling is None:
            raise _error("UNSUPPORTED", "The verified profile has no extraction sampling parameters.")
        params = SamplingParams(temperature=0, seed=7, max_tokens=sampling.max_tokens, top_p=sampling.top_p)
        artifact = (
            artifact_factory(spec, paths) if artifact_factory is not None
            else _default_artifact(spec, paths, asset_root)
        )
        profile = ModelProfile(
            profile_id=spec.profile_id, artifact_id=artifact.artifact_id, engine=engine.engine_id,
            entry_file=spec.entry_file, quantization=spec.quantization, context_tokens=spec.context_tokens or 4096,
            gpu_layers=-1 if device == "cuda:0" else None, params=params,
        )
        return engine.load(profile, artifact), spec, prompt, params

    loaded, spec, prompt, params = registry.verify_and_load(
        profile_id, asset_root=asset_root, device=device, host=host, loader=load,
        network_policy=network_policy, runtime_root=runtime_root,
    )
    try:
        if loaded.device != device and not (device.startswith("cuda:") and loaded.device == f"{device}+cpu"):
            raise _error("UNSUPPORTED", "The extraction engine loaded on an unapproved device.")
        # Atom citations index batch.primary, including positions skipped here.
        spans = [
            {"span_index": index, "text": raw[span.start_byte:span.end_byte].decode("utf-8")}
            for index, span in enumerate(batch.primary) if span.anchor is not None
        ]
        # The template's source slot is sent separately as untrusted user content.
        try:
            instructions = prompt.decode("utf-8").removesuffix("{source_text}")
        except UnicodeDecodeError:
            raise _error("BAD_REQUEST", "The extraction prompt is not valid UTF-8.") from None
        messages = [
            ChatMessage(role="system", content=instructions),
            ChatMessage(role="user", content=json.dumps(spans, ensure_ascii=False)),
        ]
        repair_attempts = 0
        while True:
            text = _generate_text(engine, loaded, messages, params, cancel)
            try:
                records = _parse_atoms(text, batch)
            except (ValueError, RecursionError) as error:
                if repair_attempts or (spec.max_repairs or 0) <= 0:
                    raise _error("BAD_REQUEST", "The engine did not return a valid extraction array.") from None
                repair_attempts += 1
                messages = [
                    *messages,
                    ChatMessage(role="assistant", content=text),
                    ChatMessage(
                        role="user",
                        content=f"The previous response was invalid. {error} Return only the requested JSON array.",
                    ),
                ]
            else:
                break
        proposal = compile_proposal(raw, batch, generate=lambda _raw, _spans: records)
        return LocalExtractionResult(
            proposal, spec.profile_id, sha256(prompt).hexdigest(), repair_attempts, loaded.device,
        )
    finally:
        engine.unload(loaded)
