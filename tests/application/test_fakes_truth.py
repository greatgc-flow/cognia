"""L6: the fake engine answers estimate and compatibility exactly like the real llama.cpp engine."""
from pathlib import Path

import pytest

from cognia.contracts.lab import ModelProfile, PlannedFile
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.testing.fakes import FakeEngine, FakeHostProbe


def _pf(path: str, size: int, role: str = "weights") -> PlannedFile:
    return PlannedFile(path=path, size=size, sha256=None, digest_source="none", role=role)


def _profile(gpu_layers: int | None) -> ModelProfile:
    return ModelProfile(profile_id="p1", artifact_id="a1", engine="llama.cpp", entry_file="model.gguf",
                        gpu_layers=gpu_layers)


@pytest.mark.parametrize("variant", ["cpu", "cuda13"])
@pytest.mark.parametrize("gpu_layers", [None, 0, 12, 30, -1])
def test_fake_estimate_equals_real(tmp_path: Path, variant, gpu_layers):
    files = [_pf("model.gguf", 5_030_000_000), _pf("mmproj-model.gguf", 1_300_000_000, "auxiliary")]
    host = FakeHostProbe().probe()
    real = LlamaCppEngine(tmp_path, tmp_path / "llama-server", "fake", variant=variant, host=lambda: host)
    fake = FakeEngine(variant=variant)
    profile = _profile(gpu_layers)
    assert fake.estimate(files, profile, host) == real.estimate(files, profile, host)


@pytest.mark.parametrize("projectors", [0, 2])
def test_fake_compat_matches_real(tmp_path: Path, projectors):
    files = [_pf("model.gguf", 5_000_000_000)]
    files += [_pf(f"mmproj-{i}.gguf", 1_000_000, "auxiliary") for i in range(projectors)]
    card = {"pipeline_tag": "image-text-to-text"}
    real = LlamaCppEngine(tmp_path, tmp_path / "llama-server", "fake")
    fake = FakeEngine()
    got = fake.compatibility(files, card)
    assert got.status == "UNSUPPORTED"
    assert got == real.compatibility(files, card)
