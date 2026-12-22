"""Count observed parse and embedding work for an independent source update."""

from collections.abc import Hashable, Iterable


def count_updates(
    source_ids: Iterable[Hashable],
    changed_ids: Iterable[Hashable],
    parse_ids: Iterable[Hashable],
    embedding_ids: Iterable[Hashable],
) -> dict[str, int | float | None]:
    """Return independent update counts for the supplied source and stage IDs.

    ``changed_fraction`` is None when there are no sources (not measured). Changed
    IDs must be a subset of the source IDs.
    """
    sources_set = set(source_ids)
    changed = set(changed_ids)
    if not changed <= sources_set:
        raise ValueError("changed ids not in sources")
    parses = tuple(parse_ids)
    embeddings = tuple(embedding_ids)
    source_count = len(sources_set)
    changed_count = len(changed)
    return {
        "source_count": source_count,
        "changed_count": changed_count,
        "changed_fraction": changed_count / source_count if source_count else None,
        "parse_calls": len(parses),
        "embedding_calls": len(embeddings),
        "unrelated_parse_calls": sum(item not in changed for item in parses),
        "unrelated_embedding_calls": sum(item not in changed for item in embeddings),
    }
