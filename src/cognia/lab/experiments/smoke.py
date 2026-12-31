"""Run a task-specific offline comparison through the durable experiment runner."""

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from cognia.contracts.lab import (
    CancelToken, CaseResult, Engine, ErrorInfo, InstalledArtifact, JobKind, JobReceipt,
    JobState, JobStore, LabError, LoadedModel, ModelProfile, ResourceRequest, RunSpec,
    canonical_digest, check_relative_path,
)
from cognia.lab.experiments.manifest import manifest_digest
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.lab.experiments.spec import freeze_run


_SHA256 = re.compile(r"[0-9a-f]{64}")
_HASH_CHUNK_SIZE = 1024 * 1024
_Profile = tuple[Engine, ModelProfile, InstalledArtifact]


def _error(code: str, message: str) -> LabError:
    return LabError(ErrorInfo(code=code, stage="smoke", retryable=False, message=message))


def lab_data_root() -> Path:
    """The service folder, chosen as the command line chooses it: COGNIA_HOME, else ~/.cognia."""
    return Path(os.environ.get("COGNIA_HOME", str(Path.home() / ".cognia")))


def _require_pin(pins: Mapping[str, str], key: str) -> str:
    value = pins.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _error("UNPINNED", "A required smoke input pin is missing.")
    return value


def _verify_license(pins: Mapping[str, str], key: str) -> None:
    if _require_pin(pins, key).strip().lower() in {"unknown", "none", "noassertion", "unlicensed", "n/a"}:
        raise _error("UNPINNED", "A license must be resolved in the approved pins.")


def _verify_file(
    root: Path, relative: str, expected: str, *, size: int | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Verify a pinned file, letting the caller raise on cancellation between reads."""
    if not _SHA256.fullmatch(expected):
        raise _error("UNPINNED", "A file needs a pinned SHA-256 digest.")
    try:
        path = root / check_relative_path(relative)
        if ":" in relative or path.resolve(strict=True) != path:
            raise _error("BAD_REQUEST", "A smoke input is outside its registered path.")
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise _error("BAD_REQUEST", "A smoke input must be a regular file.")
        if size is not None and info.st_size != size:
            raise _error("INTEGRITY_FAILED", "A smoke input differs from its registered size.")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                if check_cancelled is not None:
                    check_cancelled()
                chunk = handle.read(_HASH_CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
    except FileNotFoundError:
        raise _error("MISSING_ARTIFACT", "A pinned local file is missing.") from None
    except (OSError, RuntimeError, ValueError):
        raise _error("BAD_REQUEST", "A pinned local file could not be opened safely.") from None
    if digest.hexdigest() != expected:
        raise _error("INTEGRITY_FAILED", "A smoke input differs from its pinned digest.")


def _verify_profiles(
    profiles: Sequence[_Profile], pins: Mapping[str, str], data_root: Path,
    *, check_cancelled: Callable[[], None] | None,
) -> list[dict[str, str]]:
    manifest_profiles = []
    for _, profile, artifact in profiles:
        if not artifact.pinned or not artifact.files or any(item.sha256 is None for item in artifact.files):
            raise _error("UNPINNED", "Smoke profiles require a pinned artifact and file digests.")
        root = Path(artifact.local_dir)
        # InstalledArtifact supplies the server-side registered directory. Model artifacts
        # must also lie under the lab root, while the model-free fixture has its own directory.
        if not root.is_absolute() or (profile.engine != "none" and not root.is_relative_to(data_root)):
            raise _error("BAD_REQUEST", "The artifact directory is outside its registered root.")
        files = sorted(artifact.files, key=lambda item: item.path)
        if len({item.path for item in files}) != len(files):
            raise _error("BAD_REQUEST", "The artifact contains duplicate file paths.")
        revision = artifact.repo.commit
        asset_sha256 = canonical_digest([
            {"path": item.path, "size": item.size, "sha256": item.sha256} for item in files
        ])
        if profile.engine == "none":
            expected_revision = _require_pin(pins, "revision")
        else:
            key = f"profile.{profile.profile_id}"
            _verify_license(pins, f"{key}.license")
            expected_revision = _require_pin(pins, f"{key}.revision")
            if asset_sha256 != _require_pin(pins, f"{key}.asset_sha256"):
                raise _error("INTEGRITY_FAILED", "The profile file inventory differs from its approved pin.")
        if revision != expected_revision:
            raise _error("UNPINNED", "The profile revision differs from its approved pin.")
        for item in files:
            _verify_file(root, item.path, item.sha256 or "", size=item.size, check_cancelled=check_cancelled)
        manifest_profiles.append({"profile_id": profile.profile_id, "asset_sha256": asset_sha256, "revision": revision})
    return manifest_profiles


def _verify_dataset(
    spec: RunSpec, pins: Mapping[str, str], profiles: Sequence[_Profile], data_root: Path,
    *, check_cancelled: Callable[[], None] | None,
) -> None:
    expected = _require_pin(pins, "dataset_sha256")
    if "dataset_path" in pins:
        _verify_license(pins, "dataset_license")
        if _require_pin(pins, "dataset_revision") != spec.dataset.repo.commit:
            raise _error("UNPINNED", "The dataset revision differs from its approved pin.")
        _verify_file(data_root, _require_pin(pins, "dataset_path"), expected, check_cancelled=check_cancelled)
    elif not (
        spec.dataset.repo.repo_id == "cognia/synthetic-cks"
        and all(profile.engine == "none" for _, profile, _ in profiles)
        and any(item.sha256 == expected for _, _, artifact in profiles for item in artifact.files)
    ):
        raise _error("UNPINNED", "A licensed local dataset pin is required.")


def _limits(spec: RunSpec, pins: Mapping[str, str]) -> dict[str, int]:
    try:
        limits = json.loads(_require_pin(pins, "limits"))
    except ValueError:
        raise _error("BAD_REQUEST", "Smoke limits must be a JSON object of integers.") from None
    if (
        not isinstance(limits, dict) or any(type(value) is not int or value < 0 for value in limits.values())
        or limits.get("max_output_tokens") != spec.max_output_tokens
        or limits.get("budget_seconds") != spec.budget_seconds
    ):
        raise _error("BAD_REQUEST", "Smoke limits must match the frozen run specification.")
    return limits


def run_smoke(
    jobs: JobStore, runner: ExperimentRunner, spec: RunSpec, pins: Mapping[str, str],
    profiles: Sequence[tuple[Engine, ModelProfile, InstalledArtifact]], *,
    evaluate: Callable[[Engine, LoadedModel, str, CancelToken], tuple[CaseResult, bytes | None]],
    idempotency_key: str, resources: ResourceRequest, data_root: Path | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[JobReceipt, dict[str, object]]:
    """Verify local pins, execute one arm, and validate its committed case ledger.

    The caller may raise from check_cancelled during verification or before submission.
    """
    if spec.network_policy != "offline" or resources.network:
        raise _error("OFFLINE", "Smoke comparisons require offline execution.")
    pins = dict(pins)
    profiles = tuple(profiles)
    spec_digest, pins_digest, case_ids = freeze_run(spec, pins, spec.dataset.row_ids)
    if not case_ids or not spec.profiles or _require_pin(pins, "evaluator") != spec.evaluator:
        raise _error("BAD_REQUEST", "Smoke requires cases, profiles and the frozen evaluator.")
    if tuple(profile.profile_id for _, profile, _ in profiles) != spec.profiles or any(
        engine.engine_id != profile.engine or artifact.artifact_id != profile.artifact_id
        for engine, profile, artifact in profiles
    ) or len(set(spec.profiles)) != len(spec.profiles):
        raise _error("BAD_REQUEST", "Smoke profiles must match the frozen run in order.")

    limits = _limits(spec, pins)
    device = _require_pin(pins, "device")
    data_root = (data_root or lab_data_root()).resolve()
    _verify_dataset(spec, pins, profiles, data_root, check_cancelled=check_cancelled)
    assets = _verify_profiles(profiles, pins, data_root, check_cancelled=check_cancelled)
    manifest: dict[str, object] = {
        "manifest_version": 1, "spec_digest": spec_digest, "pins_digest": pins_digest,
        "dataset": {"id": spec.dataset.repo.repo_id, "config": spec.dataset.config or "",
                    "split": spec.dataset.split, "sample_digest": spec.dataset.sample_digest},
        "cases": list(case_ids), "profiles": assets, "evaluator": spec.evaluator,
        "device": device, "limits": limits,
    }

    def evaluate_on_device(engine: Engine, model: LoadedModel, case_id: str, cancel: CancelToken):
        if model.device != device:
            raise _error("INTEGRITY_FAILED", "The loaded device differs from the approved pin.")
        return evaluate(engine, model, case_id, cancel)

    request = {"spec_digest": spec_digest, "pins_digest": pins_digest, "case_ids": list(case_ids),
               "manifest_digest": manifest_digest(manifest)}
    if check_cancelled is not None:
        check_cancelled()
    receipt = jobs.submit(JobKind.EXPERIMENT, idempotency_key, request, resources)
    if receipt.state in (JobState.PLANNED, JobState.QUEUED):
        receipt = runner.run(receipt.job_id, spec, pins, profiles, evaluate=evaluate_on_device)
    if receipt.state == JobState.SUCCEEDED:
        rows = runner.read_evidence(receipt.job_id)
        if [(row.profile_id, row.case_id, row.attempt) for row in rows] != [
            (profile_id, case_id, receipt.attempt) for profile_id in spec.profiles for case_id in case_ids
        ]:
            raise _error("INTEGRITY_FAILED", "The committed case ledger differs from the frozen run.")
    return receipt, manifest
