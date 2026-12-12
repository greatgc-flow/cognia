"""Deterministic seeded sampler producing a SampleManifest."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cognia.contracts.lab import ErrorInfo, LabError, PinnedRepo, SampleManifest

_ROLE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


@dataclass(frozen=True)
class IndexedRow:
    """A record with its zero-based ordinal in the pinned file."""

    ordinal: int
    values: Mapping


def _err(code: str, msg: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage="sample", retryable=False, message=msg[:2000]))


def _rank(seed: int, row_id: str) -> str:
    return hashlib.sha256(f"{seed}\x00{row_id}".encode()).hexdigest()


def _stratum(row: Mapping, column: str) -> tuple[str, str]:
    if column not in row:
        return ("", "")  # Missing labels form their own stratum.
    value = row[column]
    return (
        type(value).__name__,
        value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str),
    )


def _quotas(sizes: dict[tuple[str, str], int], n: int) -> dict[tuple[str, str], int]:
    total = sum(sizes.values())
    base = {k: n * v // total for k, v in sizes.items()}
    left = n - sum(base.values())
    # Break tied remainders by label type and then by label value.
    order = sorted(sizes, key=lambda k: (-(n * sizes[k] % total), k))
    for k in order[:left]:
        base[k] += 1
    return base


def build_sample(
    repo: PinnedRepo,
    config: str | None,
    split: str,
    seed: int,
    sources: Sequence[tuple[str, Sequence[Mapping | IndexedRow]]],
    field_map: Mapping[str, str],
    *,
    n: int,
    id_column: str | None = None,
    stratify_by: str | None = None,
) -> SampleManifest:
    """Sample pinned records. Plain mappings must be in original file order when
    no ID column is supplied. Attach an IndexedRow ordinal before reordering or
    filtering records that use path#index IDs.
    """
    if repo.kind != "dataset":
        raise _err("SAMPLE_REPO_KIND", "sampling requires a dataset repo")
    if n < 1:
        raise _err("SAMPLE_SIZE_INVALID", "n must be >= 1")
    columns: set[str] = set()
    for _, rows in sources:
        for row in rows:
            columns.update(row.values if isinstance(row, IndexedRow) else row)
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

    records: dict[str, Mapping] = {}
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for path, rows in sources:
        for idx, item in enumerate(rows):
            ordinal, row = (item.ordinal, item.values) if isinstance(item, IndexedRow) else (idx, item)
            if id_column is not None:
                if row.get(id_column) is None:
                    raise _err("ROW_ID_MISSING", "row lacks id column value")
                rid = f"id:{row[id_column]}"
            else:
                if ordinal < 0:
                    raise _err("ROW_ID_INVALID", "row ordinal must be nonnegative")
                rid = f"{path}#{ordinal}"
            if rid in records:
                raise _err("ROW_ID_DUPLICATE", "duplicate row id")
            records[rid] = row
            if stratify_by is not None:
                groups[_stratum(row, stratify_by)].append(rid)

    n = min(n, len(records))
    if groups:
        quotas = _quotas({k: len(v) for k, v in groups.items()}, n)
        chosen: list[str] = []
        for k, members in groups.items():
            chosen += sorted(members, key=lambda r: _rank(seed, r))[: quotas[k]]
    else:
        chosen = sorted(records, key=lambda r: _rank(seed, r))[:n]
    chosen.sort(key=lambda r: _rank(seed, r))
    for rid in chosen:
        for role, column in field_map.items():
            if column not in records[rid]:
                raise _err("FIELD_MAP_INVALID", f"selected row lacks column for role '{role}'")
    return SampleManifest(
        repo=repo, config=config, split=split, seed=seed,
        row_ids=tuple(chosen), field_map=dict(field_map),
    )
