"""Inspect dataset files and pin deterministic comparison samples."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from cognia.contracts.lab import ErrorInfo, HubCatalog, LabError, PinnedRepo, SampleManifest
from cognia.lab.datasets.inspect import _classify, inspect_dataset
from cognia.lab.datasets.readers import Preview, read_preview
from cognia.lab.datasets.sample import build_sample


_MISSING_SPLIT = "The requested config and split are not available."


def _error(stage: str, code: str, message: str, *, action: str | None = None) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, retryable=False, message=message, action=action))


def preview(
    catalog: HubCatalog,
    repo: PinnedRepo,
    config: str | None,
    split: str,
    *,
    approved: bool,
    resolve: Callable[[str], Path],
) -> Preview:
    """Read the first shard through the registered resolver using trusted session approval."""
    inspection = inspect_dataset(catalog, repo, credential_approved=approved)
    if inspection.status == "BLOCKED":
        raise _error("preview", "GATED", inspection.reasons[0], action=inspection.remediation[0])
    if inspection.status == "UNSUPPORTED":
        raise _error("preview", "UNSUPPORTED_FORMAT", inspection.reasons[0])

    paths = inspection.files.get(("default" if config is None else config, split))
    if not paths:
        raise _error("preview", "SPLIT_MISSING", _MISSING_SPLIT)

    result = read_preview(resolve(paths[0]))
    if result.status == "UNSUPPORTED":
        raise _error("preview", "UNSUPPORTED_FORMAT", result.reason, action=result.remediation or None)
    if result.status == "OK" and len(paths) > 1:
        return replace(result, truncated=True)
    return result


def pin_sample(
    repo: PinnedRepo,
    config: str | None,
    split: str,
    seed: int,
    sources: Sequence[tuple[str, Sequence[Mapping]]],
    field_map: Mapping[str, str],
    *,
    n: int,
) -> SampleManifest:
    """Pin original rows supplied by the dataset gateway for the selected split."""
    key = ("default" if config is None else config, split)
    selected = [(path, rows) for path, rows in sources if _classify(path) == key]
    if not any(rows for _, rows in selected):
        raise _error("sample", "SPLIT_MISSING", _MISSING_SPLIT)
    try:
        return build_sample(repo, config, split, seed, selected, field_map, n=n)
    except LabError as exc:
        if exc.info.code == "FIELD_MAP_INVALID":
            raise LabError(exc.info.model_copy(update={"code": "INVALID_MAPPING"})) from None
        raise
