"""Count observed parse and embedding work for an independent source update."""


def count_updates(source_ids, changed_ids, parse_ids, embedding_ids):
    """Return independent update counts for the supplied source and stage IDs."""
    changed = set(changed_ids)
    parses = tuple(parse_ids)
    embeddings = tuple(embedding_ids)
    source_count = len(set(source_ids))
    changed_count = len(changed)
    return {
        "source_count": source_count,
        "changed_count": changed_count,
        "changed_fraction": changed_count / source_count if source_count else 0.0,
        "parse_calls": len(parses),
        "embedding_calls": len(embeddings),
        "unrelated_parse_calls": sum(item not in changed for item in parses),
        "unrelated_embedding_calls": sum(item not in changed for item in embeddings),
    }
