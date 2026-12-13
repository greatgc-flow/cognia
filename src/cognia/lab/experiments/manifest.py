"""Canonical serialization for the version 1 offline comparison manifest."""

import hashlib
import json
from pathlib import Path

from cognia.contracts.lab import ErrorInfo, LabError


def _record(value: object, fields: dict[str, type]) -> bool:
    return (
        isinstance(value, dict) and value.keys() == fields.keys()
        and all(type(value[key]) is expected for key, expected in fields.items())
    )


def manifest_bytes(manifest: dict[str, object]) -> bytes:
    """Validate the exact D4 shape and return its canonical UTF-8 bytes."""
    if (
        not _record(manifest, {
            "manifest_version": int, "spec_digest": str, "pins_digest": str,
            "dataset": dict, "cases": list, "profiles": list,
            "evaluator": str, "device": str, "limits": dict,
        })
        or manifest["manifest_version"] != 1
        or not _record(manifest["dataset"], {"id": str, "config": str, "split": str, "sample_digest": str})
        or not isinstance(cases := manifest["cases"], list)
        or any(type(case_id) is not str for case_id in cases)
        or not isinstance(profiles := manifest["profiles"], list)
        or any(not _record(profile, {"profile_id": str, "asset_sha256": str, "revision": str}) for profile in profiles)
        or not isinstance(limits := manifest["limits"], dict)
        or any(type(key) is not str or type(value) is not int for key, value in limits.items())
    ):
        raise _invalid()
    try:
        return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
    except ValueError:
        raise _invalid() from None


def manifest_digest(manifest: dict[str, object]) -> str:
    return hashlib.sha256(manifest_bytes(manifest)).hexdigest()


def read_manifest(path: Path) -> bytes:
    """Read a checked path and return its bytes only if the manifest is canonical."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise LabError(ErrorInfo(code="NOT_FOUND", stage="manifest", retryable=False,
                                 message="The manifest was not found.")) from None
    except OSError:
        raise LabError(ErrorInfo(code="BAD_REQUEST", stage="manifest", retryable=False,
                                 message="The manifest could not be read.")) from None
    try:
        if manifest_bytes(json.loads(raw)) == raw:
            return raw
    except (LabError, RecursionError, ValueError):
        pass
    raise LabError(ErrorInfo(code="BAD_REQUEST", stage="manifest", retryable=False,
                             message="The manifest must be canonical JSON with the frozen fields."))


def _invalid() -> LabError:
    return LabError(ErrorInfo(code="BAD_REQUEST", stage="manifest", retryable=False,
                              message="Invalid version 1 comparison manifest."))
