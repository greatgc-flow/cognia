"""Freeze comparison inputs and the ordered case ledger keys."""

import re
from collections.abc import Mapping

from cognia.contracts.lab import ErrorInfo, LabError, RunSpec, canonical_digest

_REQUIRED_PINS = frozenset({
    "revision", "tokenizer", "pooling", "prefix", "chunk",
    "prompt", "evaluator", "code", "device", "limits",
})
_REVISION = re.compile(r"[0-9a-f]{40}")


def _error(code: str, message: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage="freeze_run", retryable=False, message=message))


def freeze_run(
    spec: RunSpec, pins: Mapping[str, str], case_ids: tuple[str, ...],
) -> tuple[str, str, tuple[str, ...]]:
    """Return the lab/1 digest, resolved companion pin digest, and ordered keys.

    RunSpec materializes its field defaults. Callers supply the resolved
    companion pin values, including an explicit empty prefix if unused.
    """
    if len(set(case_ids)) != len(case_ids):
        raise _error("DUPLICATE_CASE", "Case IDs must be unique.")
    if case_ids != spec.dataset.row_ids:
        raise _error("SAMPLE_MISMATCH", "Case IDs must match the sample in order.")

    companion = dict(pins)
    if not _REQUIRED_PINS.issubset(companion):
        raise _error("UNPINNED", "Required companion pins are missing.")
    if any(not isinstance(companion[name], str) for name in _REQUIRED_PINS):
        raise _error("UNPINNED", "Required companion pins must be strings.")
    if any(not companion[name].strip() for name in _REQUIRED_PINS if name != "prefix"):
        raise _error("UNPINNED", "Required companion pins must have resolved values.")
    if not _REVISION.fullmatch(companion["revision"]):
        raise _error("UNPINNED", "Revision must be a full commit SHA.")

    return spec.spec_digest, canonical_digest(companion), case_ids
