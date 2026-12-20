"""Gather authorized local retrieval candidates and compare their bounded overlay."""

from collections.abc import Callable, Iterable, Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from cognia.compiler.compare import Candidate, Comparator, ComparisonResult, Overlay
from cognia.contracts.lab import Engine, ErrorInfo, HostCapabilities, LabError, LoadedModel
from cognia.retrieval.exact_dense import scan_exact_dense
from cognia.runtime.profiles import ProfileRegistry, ProfileSpec


@dataclass(frozen=True)
class LocalComparisonResult:
    comparison: ComparisonResult
    retrieved_candidate_ids: tuple[str, ...]
    embedding_profile_id: str | None


def compare_local_candidate(
    candidate: Candidate,
    *,
    query_text: str,
    overlay_candidates: Mapping[str, Candidate],
    authorized_ids: AbstractSet[str],
    entity_ids_by_label: Mapping[str, tuple[str, ...]],
    lexical_search: Callable[[str], Sequence[str]],
    dense_batches: Iterable[Mapping[str, memoryview]] = (),
    registry: ProfileRegistry | None = None,
    embed_engine: Engine | None = None,
    embed_loader: Callable[[ProfileSpec, Mapping[str, Path]], LoadedModel] | None = None,
    host: HostCapabilities | None = None,
    asset_root: Path | None = None,
    embed_profile_id: str = "e5-small",
    embed_device: str = "cpu",
    network_policy: str = "offline",
    dense_top_k: int = 32,
    max_batch_bytes: int = 64 * 1024 * 1024,
) -> LocalComparisonResult:
    """Retrieve local candidates and compare an authorized overlay.

    The dense loader uses the registry's verified paths to load a handle for
    the supplied engine and device.
    """
    authorized_overlay: dict[str, Candidate] = {}
    for lookup_id in overlay_candidates:
        if lookup_id not in authorized_ids:
            continue
        overlay_candidate = overlay_candidates[lookup_id]
        if lookup_id != overlay_candidate["id"]:
            raise ValueError(
                f"Invalid overlay mapping: key {lookup_id!r} does not match candidate id {overlay_candidate['id']!r}."
            )
        authorized_overlay[lookup_id] = overlay_candidate

    retrieved: list[str] = []
    seen: set[str] = set()

    def add(candidate_id: str) -> None:
        if candidate_id in authorized_ids and candidate_id not in seen:
            seen.add(candidate_id)
            retrieved.append(candidate_id)

    for candidate_id in lexical_search(query_text):
        add(candidate_id)

    batch_iterator = (batch for batch in dense_batches if batch)
    first_batch = next(batch_iterator, None)
    embedding_profile_id: str | None = None
    if first_batch is not None:
        if (
            registry is None or embed_engine is None or embed_loader is None
            or host is None or asset_root is None
        ):
            raise LabError(ErrorInfo(
                code="INVALID_ARGUMENT", stage="retrieve", retryable=False,
                message="Dense retrieval requires a profile registry, engine, loader, host, and asset root.",
            ))

        loaded = registry.verify_and_load(
            embed_profile_id, asset_root=asset_root, device=embed_device, host=host,
            loader=embed_loader, network_policy=network_policy,
        )
        try:
            # Successful verification guarantees a unique registered spec for this ID.
            spec = next(profile for profile in registry.profiles if profile.profile_id == embed_profile_id)
            embedding_profile_id = spec.profile_id
            query_vectors = embed_engine.embed(loaded, [f"{spec.query_prefix or ''}{query_text}"])
            if len(query_vectors) != 1:
                raise ValueError("Embedding engine returned an invalid query batch.")
            scores = scan_exact_dense(
                query_vectors[0], profile_id=spec.profile_id, dimension=spec.dimensions or 0,
                authorized_ids=authorized_ids,
                read_batches=lambda _authorized, _profile, _dimension, _budget: chain(
                    (first_batch,), batch_iterator,
                ),
                limit=dense_top_k, max_batch_bytes=max_batch_bytes,
            )
            for candidate_id, _score in scores:
                add(candidate_id)
        finally:
            embed_engine.unload(loaded)

    selected = [
        authorized_overlay[candidate_id]
        for candidate_id in retrieved
        if candidate_id in authorized_overlay
    ]
    selected_ids = {item["id"] for item in selected}
    for lookup_id, rival in authorized_overlay.items():
        if rival["mandatory"] and lookup_id not in selected_ids:
            selected.append(rival)

    overlay: Overlay = {
        "candidates": tuple(selected),
        "entity_ids_by_label": dict(entity_ids_by_label),
    }
    comparison = Comparator().compare_overlay(candidate, overlay)
    return LocalComparisonResult(comparison, tuple(retrieved), embedding_profile_id)


