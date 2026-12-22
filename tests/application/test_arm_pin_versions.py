"""T-D4 / T-D5: the e5 arm pin names the transformers and torch versions."""
from importlib import metadata

import pytest

from cognia.application import wiring
from cognia.contracts.lab import LabError
from cognia.lab.artifacts.store import BlobStore
from tests.application.test_qw2_compare import _register, canonical_bytes

ARM = "e5-small"


def _versions(monkeypatch, transformers="4.50.0", torch="2.6.0"):
    known = {"transformers": transformers, "torch": torch}

    def version(name):
        value = known.get(name)
        if value is None:
            raise metadata.PackageNotFoundError(name)
        return value

    monkeypatch.setattr(metadata, "version", version)


def _registered(tmp_path):
    root = tmp_path.resolve()
    artifact, _ = _register(BlobStore(root), ARM)
    profile = wiring._arm_profile(artifact.artifact_id, artifact.repo, artifact.files)
    assert profile is not None and profile.profile_id == ARM
    return root, artifact, profile


def _write_pin(root, record):
    path = root / "qw2" / "pins" / f"{ARM}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_bytes(record))


def test_runtime_label_names_both_versions(monkeypatch):
    _versions(monkeypatch)
    assert wiring.runtime_label(True) == "transformers/4.50.0+torch/2.6.0"
    assert wiring.runtime_label(False) == "llama.cpp/b13171"


def test_pin_record_changes_with_either_version(tmp_path, monkeypatch):
    _, artifact, profile = _registered(tmp_path)
    _versions(monkeypatch)
    base = wiring._pin_record(profile, artifact, "mit")
    assert base["runtime"] == "transformers/4.50.0+torch/2.6.0"
    _versions(monkeypatch, torch="2.7.0")
    assert wiring._pin_record(profile, artifact, "mit") != base
    _versions(monkeypatch, transformers="4.51.0")
    assert wiring._pin_record(profile, artifact, "mit") != base


def test_unknown_version_is_refused_not_recorded(tmp_path, monkeypatch):
    _, artifact, profile = _registered(tmp_path)
    _versions(monkeypatch, torch=None)
    with pytest.raises(LabError) as caught:
        wiring._pin_record(profile, artifact, "mit")
    assert caught.value.info.code == "INTEGRITY_FAILED"


def test_new_format_pin_is_read_and_a_version_change_invalidates_it(tmp_path, monkeypatch):
    root, artifact, profile = _registered(tmp_path)
    _versions(monkeypatch)
    record = wiring._pin_record(profile, artifact, "mit")
    _write_pin(root, record)
    assert wiring.read_arm_pins(root, ARM) == record
    _versions(monkeypatch, torch="2.7.0")
    with pytest.raises(LabError) as caught:
        wiring.read_arm_pins(root, ARM)
    assert caught.value.info.code == "INTEGRITY_FAILED"


def test_old_runtime_pin_is_refused_with_refresh_message_and_reinstall_fixes_it(tmp_path, monkeypatch):
    root, artifact, profile = _registered(tmp_path)
    _versions(monkeypatch)
    old = {**wiring._pin_record(profile, artifact, "mit"), "runtime": "transformers"}
    _write_pin(root, old)
    with pytest.raises(LabError) as caught:
        wiring.read_arm_pins(root, ARM)
    assert caught.value.info.code == "INTEGRITY_FAILED"
    assert "re-run install to refresh the pin" in caught.value.info.message
    # Re-running install rewrites the pin with the current label; the arm reads again.
    fresh = wiring._pin_record(profile, artifact, "mit")
    _write_pin(root, fresh)
    assert wiring.read_arm_pins(root, ARM) == fresh
