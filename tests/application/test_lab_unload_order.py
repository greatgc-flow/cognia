"""T-E1 (RQ-E1, Low 9): a failed engine unload must not make the service forget a loaded model."""
from __future__ import annotations

from hashlib import sha256

import pytest

from cognia.contracts.lab import InstalledArtifact, ModelProfile, PinnedRepo, PlannedFile
from cognia.testing.fakes import FakeEngine, build_fake_service

WEIGHTS = b"model"


class ScriptedUnloadEngine(FakeEngine):
    """FakeEngine whose next `fail_unloads` unload calls raise RuntimeError."""

    def __init__(self, fail_unloads: int) -> None:
        super().__init__()
        self.fail_unloads = fail_unloads
        self.unload_calls = 0
        self.load_calls = 0

    def load(self, profile, artifact):
        self.load_calls += 1
        return super().load(profile, artifact)

    def unload(self, model) -> None:
        self.unload_calls += 1
        if self.fail_unloads:
            self.fail_unloads -= 1
            raise RuntimeError("engine unload failed")
        super().unload(model)


def _service(tmp_path, engine: ScriptedUnloadEngine):
    svc = build_fake_service(tmp_path, engine=engine)
    artifact = InstalledArtifact(
        artifact_id="art-1",
        plan_digest="a" * 64,
        repo=PinnedRepo(kind="model", repo_id="synthetic/model", commit="b" * 40),
        files=(PlannedFile(path="model.gguf", size=len(WEIGHTS), sha256=sha256(WEIGHTS).hexdigest(),
                           digest_source="upstream", role="weights"),),
        local_dir=str(tmp_path / "artifacts" / "art-1"),
        verified="upstream",
        installed_at="2026-12-13T00:00:00Z",
    )
    svc.registry.register(artifact)
    profile = ModelProfile(profile_id="p1", artifact_id="art-1", engine="llama.cpp", entry_file="model.gguf")
    return svc, profile


def _loaded_flags(svc) -> list[bool]:
    return [m.loaded for m in svc.list_models()]


def test_t_e1_failed_unload_keeps_model_reported_loaded_and_retries(tmp_path):
    eng = ScriptedUnloadEngine(fail_unloads=1)
    svc, profile = _service(tmp_path, eng)
    svc.load(profile)

    with pytest.raises(RuntimeError):
        svc.unload()
    assert _loaded_flags(svc) == [True]  # red before: _loaded was cleared before eng.unload

    svc.unload()  # retry reaches the engine again and succeeds
    assert eng.unload_calls == 2
    assert _loaded_flags(svc) == [False]


def test_t_e1_second_failure_in_a_row_is_reported_and_does_not_block_load(tmp_path):
    eng = ScriptedUnloadEngine(fail_unloads=2)
    svc, profile = _service(tmp_path, eng)
    svc.load(profile)

    with pytest.raises(RuntimeError):
        svc.unload()
    with pytest.raises(RuntimeError):  # second failure is reported, not swallowed
        svc.unload()

    assert _loaded_flags(svc) == [False]
    svc.load(profile)  # next load is not blocked
    assert eng.load_calls == 2


def test_t_e1_load_after_one_failed_unload_unloads_the_old_model_first(tmp_path):
    eng = ScriptedUnloadEngine(fail_unloads=1)
    svc, profile = _service(tmp_path, eng)
    svc.load(profile)

    with pytest.raises(RuntimeError):
        svc.unload()

    svc.load(profile)  # the kept model is not returned; the engine unload is retried first
    assert eng.unload_calls == 2  # red before: no retry, unload_calls stays 1
    assert eng.load_calls == 2
