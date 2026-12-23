"""The evidence config accepts two optional keys that switch search by meaning on."""

import pytest

from cognia.application.evidence import load_local_config
from tests.application.test_evidence_config import entry


@pytest.fixture
def folders(tmp_path, monkeypatch):
    service, documents = tmp_path / "service", tmp_path / "documents"
    service.mkdir()
    documents.mkdir()
    config = tmp_path / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return config, service, documents


def _load(folders, **changes):
    config, service, documents = folders
    config.write_text(entry(service, documents, **changes), encoding="utf-8")
    return load_local_config(service)


def test_config_keys_parse_and_validate(folders):
    from cognia.retrieval.semantic import DEFAULT_FLOOR, SemanticSettings

    both = _load(folders, semantic_profile="e5-small", semantic_floor=0.5)
    assert both is not None and both.semantic == SemanticSettings("e5-small", 0.5)
    only_profile = _load(folders, semantic_profile="e5-small")
    assert only_profile is not None
    assert only_profile.semantic == SemanticSettings("e5-small", DEFAULT_FLOOR)
    neither = _load(folders)
    assert neither is not None and neither.semantic is None and neither.model_profiles == ()
    assert _load(folders, semantic_profile="e5-small", semantic_floor=1.5) is None
    assert _load(folders, semantic_floor=0.5) is None
    assert _load(folders, semantic_profile="x") is None


@pytest.mark.parametrize("floor", [0, 1, 0.0, -0.2, True, "0.5"])
def test_floor_outside_open_interval_or_not_a_number_is_refused(folders, floor):
    assert _load(folders, semantic_profile="e5-small", semantic_floor=floor) is None


def test_unknown_extra_key_is_still_refused(folders):
    assert _load(folders, semantic_hook=True) is None
    assert _load(folders, semantic_profile=5) is None
