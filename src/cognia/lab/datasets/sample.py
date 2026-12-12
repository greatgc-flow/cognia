"""Deterministic seeded sampler producing a SampleManifest."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence

from cognia.contracts.lab import ErrorInfo, LabError, PinnedRepo, SampleManifest

_ROLE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def _err(code: str, msg: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage="sample", retryable=False, message=msg[:2000]))


def _rank(seed: int, row_id: str) -> str:
    return hashlib.sha256(f"{seed}\x00{row_id}".encode()).hexdigest()


def _quotas(sizes: dict[str, int], n: int) -> dict[str, int]:
    total = sum(sizes.values())
    base = {k: n * v // total for k, v in sizes.items()}
    left = n - sum(base.values())
    order = sorted(sizes, key=lambda k: (-(n * sizes[k] % total), k))
    for k in order[:left]:
        base[k] += 1
    return base


def build_sample(
    repo: PinnedRepo,
    config: str | None,
    split: str,
    seed: int,
    sources: Sequence[tuple[str, Sequence[Mapping]]],
    field_map: Mapping[str, str],
    *,
    n: int,
    id_column: str | None = None,
    stratify_by: str | None = None,
) -> SampleManifest:
    if repo.kind != "dataset":
        raise _err("SAMPLE_REPO_KIND", "sampling requires a dataset repo")
    if n < 1:
        raise _err("SAMPLE_SIZE_INVALID", "n must be >= 1")
    columns: set[str] = set()
    for _, rows in sources:
        for row in rows:
            columns.update(row)
    if not field_map:
        raise _err("FIELD_MAP_INVALID", "field_map must not be empty")
    for role, col in field_map.items():
        if not _ROLE.match(role):
            raise _err("FIELD_MAP_INVALID", "invalid field role name")
        if col not in columns:
            raise _err("FIELD_MAP_INVALID", f"column for role '{role}' not found in data")
    for col in (id_column, stratify_by):
        if col is not None and col not in columns:
            raise _err("FIELD_MAP_INVALID", "id/stratify column not found in data")

    ids: dict[str, str | None] = {}  # row_id -> stratum
    for path, rows in sources:
        for idx, row in enumerate(rows):
            if id_column is not None:
                if row.get(id_column) is None:
                    raise _err("ROW_ID_MISSING", "row lacks id column value")
                rid = f"id:{row[id_column]}"
            else:
                rid = f"{path}#{idx}"
            if rid in ids:
                raise _err("ROW_ID_DUPLICATE", "duplicate row id")
            ids[rid] = str(row.get(stratify_by)) if stratify_by else None

    n = min(n, len(ids))
    if stratify_by:
        groups: dict[str, list[str]] = defaultdict(list)
        for rid, s in ids.items():
            groups[s or ""].append(rid)
        quotas = _quotas({k: len(v) for k, v in groups.items()}, n)
        chosen: list[str] = []
        for k, members in groups.items():
            chosen += sorted(members, key=lambda r: _rank(seed, r))[: quotas[k]]
    else:
        chosen = sorted(ids, key=lambda r: _rank(seed, r))[:n]
    chosen.sort(key=lambda r: _rank(seed, r))
    return SampleManifest(
        repo=repo, config=config, split=split, seed=seed,
        row_ids=tuple(chosen), field_map=dict(field_map),
    )
