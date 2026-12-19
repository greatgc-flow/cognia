"""Gather authorized local retrieval candidates and compare their bounded overlay."""

from collections.abc import Callable, Iterable, Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path

from cognia.compiler.compare import Candidate, Comparator, ComparisonResult, Overlay
from cognia.contracts.lab import Engine, HostCapabilities, LoadedModel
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
    host: HostCapabilities | None = None,
    asset_root: Path | None = None,
    embed_profile_id: str = "e5-small",
    embed_device: str = "cpu",
    network_policy: str = "offline",
    dense_top_k: int = 32,
    max_batch_bytes: int = 64 * 1024 * 1024,
) -> LocalComparisonResult:
    """Retrieve candidates from injected local ports and compare an authorized overlay."""
    retrieved: list[str] = []
    seen: set[str] = set()

    def add(candidate_id: str) -> None:
        if candidate_id in authorized_ids and candidate_id not in seen:
            seen.add(candidate_id)
            retrieved.append(candidate_id)

    for candidate_id in lexical_search(query_text):
        add(candidate_id)

    batches = iter(dense_batches)
    try:
        first_batch = next(batches)
    except StopIteration:
        first_batch = None

    loaded: LoadedModel | None = None
    embedding_profile_id: str | None = None
    if first_batch is not None:
        if registry is None or embed_engine is None or host is None or asset_root is None:
            raise ValueError("Dense retrieval requires a profile registry, engine, host, and asset root.")
        active_registry = registry

        def loader(spec: ProfileSpec, _paths: Mapping[str, Path]) -> LoadedModel:
            if hasattr(embed_engine, "load_profile"):
                return embed_engine.load_profile(spec, asset_root, embed_device)  # type: ignore[attr-defined,no-any-return]
            # Engine adapters may expose a profile loader while the shared Engine
            # protocol deliberately remains model-agnostic.
            raise ValueError("Embedding engine does not provide a profile loader.")

        spec, loaded = active_registry.verify_and_load(
            embed_profile_id, asset_root=asset_root, device=embed_device, host=host,
            loader=loader, network_policy=network_policy,
        )
        embedding_profile_id = spec.profile_id
        try:
            query_vectors = embed_engine.embed(loaded, [f"{spec.query_prefix or ''}{query_text}"])
            if len(query_vectors) != 1:
                raise ValueError("Embedding engine returned an invalid query batch.")
            scores = scan_exact_dense(
                query_vectors[0], profile_id=spec.profile_id, dimension=spec.dimensions or 0,
                authorized_ids=authorized_ids,
                read_batches=lambda _authorized, _profile, _dimension, _budget: _chain_batches(first_batch, batches),
                limit=dense_top_k, max_batch_bytes=max_batch_bytes,
            )
            for candidate_id, _score in scores:
                add(candidate_id)
        finally:
            embed_engine.unload(loaded)

    selected = [
        overlay_candidates[candidate_id]
        for candidate_id in retrieved
        if candidate_id in overlay_candidates
    ]
    selected_ids = {item["id"] for item in selected}
    for rival in overlay_candidates.values():
        if rival["mandatory"] and rival["id"] not in selected_ids and rival["id"] in authorized_ids:
            selected.append(rival)
            selected_ids.add(rival["id"])

    overlay: Overlay = {
        "candidates": tuple(selected),
        "entity_ids_by_label": dict(entity_ids_by_label),
    }
    comparison = Comparator().compare_overlay(candidate, overlay)
    return LocalComparisonResult(comparison, tuple(retrieved), embedding_profile_id)


def _chain_batches(first: Mapping[str, memoryview], rest: Iterable[Mapping[str, memoryview]]):
    yield first
    yield from rest


