from dataclasses import replace
from hashlib import sha256
import socket
from unittest.mock import Mock, sentinel
from urllib import request

import pytest

from cognia.contracts.lab import GpuInfo, HostCapabilities, LabError, SamplingParams
import cognia.runtime.profiles as profiles


GIB = 1024**3
QW2_PROMPT = (
    b"/no_think\nExtract one named entity or identifier from the passage. "
    b"Reply with its text only.\n{source_text}"
)


def _digest(payload):
    return sha256(payload).hexdigest()


@pytest.fixture
def host():
    return HostCapabilities(
        os="Windows", python="3.12", cpu_logical=12,
        ram_total_bytes=32 * GIB, ram_free_bytes=24 * GIB,
        disk_free_bytes=64 * GIB,
        gpus=(GpuInfo(index=0, name="Fake CUDA GPU", backend="cuda",
                      vram_total_bytes=12 * GIB, vram_free_bytes=10 * GIB),),
    )


def _specs(tmp_path):
    payloads = {
        "llm-extract": {
            "weights": ("Qwen3-1.7B-Q4_K_M.gguf", b"synthetic GGUF"),
            "prompt": ("extract.txt", b"/no_think\n{source_text}"),
            "runtime": ("llama-b13171-bin-win-cuda-13.5-x64.zip", b"synthetic runtime"),
            "cuda_dll": ("cudart-llama-bin-win-cuda-13.5-x64.zip", b"synthetic CUDA DLLs"),
        },
        "e5-small": {
            "weights": ("model.safetensors", b"synthetic safetensors"),
            "tokenizer": ("tokenizer.json", b'{"synthetic":true}'),
        },
    }
    result = {}
    for profile_id, files in payloads.items():
        root = tmp_path / profile_id
        root.mkdir()
        assets = []
        for role, (name, payload) in files.items():
            (root / name).write_bytes(payload)
            assets.append(profiles.PinnedAsset(
                role=role, relative_path=name, size_bytes=len(payload), sha256=_digest(payload),
            ))
        digests = {asset.role: asset.sha256 for asset in assets}
        result[profile_id] = replace(
            profiles.DEFAULT_PROFILES[profile_id], revision="1" * 40, assets=tuple(assets),
            tokenizer_sha256=digests.get("tokenizer"), prompt_sha256=digests.get("prompt"),
            runtime_sha256=digests.get("runtime"), cuda_dll_sha256=digests.get("cuda_dll"),
            required_vram=6 * GIB if profile_id == "llm-extract" else 0,
            required_ram=9 * GIB if profile_id == "llm-extract" else 2 * GIB,
        )
    return result


@pytest.fixture
def loader():
    return Mock(return_value=sentinel.loaded)


def _verify(profile_id, specs, tmp_path, device, host, loader, **options):
    registry = profiles.ProfileRegistry(profiles=tuple(specs.values()))
    return registry.verify_and_load(
        profile_id, asset_root=tmp_path / profile_id, device=device,
        host=host, loader=loader, **options,
    )


def _assert_loaded(profile_id, specs, tmp_path, device, host, loader):
    assert _verify(profile_id, specs, tmp_path, device, host, loader) is sentinel.loaded
    loader.assert_called_once()
    spec, verified_paths = loader.call_args.args
    assert spec == specs[profile_id]
    assert set(verified_paths.values()) == {
        (tmp_path / profile_id / asset.relative_path).resolve(strict=True) for asset in spec.assets
    }
    assert len(verified_paths) == len(spec.assets)


def _assert_blocked(code, profile_id, specs, tmp_path, device, host, loader, **options):
    with pytest.raises(LabError) as error:
        _verify(profile_id, specs, tmp_path, device, host, loader, **options)
    assert error.value.info.code == code
    loader.assert_not_called()


def _flip_byte(payload):
    return bytes([payload[0] ^ 1]) + payload[1:]


@pytest.mark.parametrize(
    ("profile_id", "device", "role"),
    [
        ("llm-extract", "cuda:0", "weights"),
        ("e5-small", "cpu", "tokenizer"),
        ("llm-extract", "cuda:0", "prompt"),
        ("llm-extract", "cuda:0", "runtime"),
    ],
    ids=["weights-byte", "tokenizer-byte", "prompt-byte", "runtime-sha256-byte"],
)
def test_mfx34_profile(profile_id, device, role, tmp_path, host, loader):
    specs = _specs(tmp_path)
    spec = specs[profile_id]
    if role == "runtime":
        drifted_digest = _flip_byte(bytes.fromhex(spec.runtime_sha256)).hex()
        specs[profile_id] = replace(spec, runtime_sha256=drifted_digest)
    else:
        asset = next(asset for asset in spec.assets if asset.role == role)
        path = tmp_path / profile_id / asset.relative_path
        path.write_bytes(_flip_byte(path.read_bytes()))

    _assert_blocked("INTEGRITY_FAILED", profile_id, specs, tmp_path, device, host, loader)


@pytest.mark.parametrize("relative_path", ["../outside.gguf", "absolute", "wrong-size"])
def test_mfx34_profile_rejects_invalid_asset_pin(relative_path, tmp_path, host, loader):
    specs = _specs(tmp_path)
    profile_id = "llm-extract"
    spec = specs[profile_id]
    weights, *other_assets = spec.assets
    path = tmp_path / profile_id / weights.relative_path
    if relative_path == "wrong-size":
        weights = replace(weights, size_bytes=weights.size_bytes + 1)
    else:
        if relative_path == "absolute":
            relative_path = str(path.resolve(strict=True))
        else:
            (tmp_path / "outside.gguf").write_bytes(path.read_bytes())
        weights = replace(weights, relative_path=relative_path)
    specs[profile_id] = replace(spec, assets=(weights, *other_assets))

    _assert_blocked("INTEGRITY_FAILED", profile_id, specs, tmp_path, "cuda:0", host, loader)


def test_at10_llm(tmp_path, host, loader):
    spec = profiles.DEFAULT_PROFILES["llm-extract"]
    assert spec.repo_id == "unsloth/Qwen3-1.7B-GGUF"
    assert spec.entry_file == "Qwen3-1.7B-Q4_K_M.gguf"
    assert (spec.runtime, spec.runtime_variant, spec.bind_host) == ("llama.cpp/b13171", "cuda13", "127.0.0.1")
    assert spec.runtime_sha256 == "a3dda258640781774c571ad944708a854f8058970c5a64494c8e9af7d13b106a"
    assert spec.cuda_dll_sha256 == "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba"
    assert spec.device_policy.allowlist == ("cuda:0",)
    assert (spec.device_policy.vram_cap, spec.device_policy.ram_cap) == (8 * GIB, 12 * GIB)
    assert spec.context_tokens == 4096
    assert spec.sampling == SamplingParams(temperature=0, seed=7, max_tokens=32)
    assert (spec.ready_timeout, spec.request_timeout, spec.budget_timeout) == (120, 60, 300)
    assert spec.max_repairs == 1
    assert spec.prompt_sha256 == _digest(QW2_PROMPT)
    _assert_loaded("llm-extract", _specs(tmp_path), tmp_path, "cuda:0", host, loader)


@pytest.mark.parametrize("device", ["cpu", "cloud", "cuda:1"])
def test_at10_llm_rejects_disallowed_device(device, tmp_path, host, loader):
    _assert_blocked("UNSUPPORTED", "llm-extract", _specs(tmp_path), tmp_path, device, host, loader)


@pytest.mark.parametrize("profile_id", ["e5-large", "unapproved"])
def test_at10_llm_rejects_unapproved_profile(profile_id, tmp_path, host, loader):
    assert profile_id not in profiles.DEFAULT_PROFILES
    _assert_blocked("UNSUPPORTED", profile_id, _specs(tmp_path), tmp_path, "cpu", host, loader)


@pytest.mark.parametrize("case", ["gpu-less", "gpu1-only", "non-cuda", "low-vram", "vram-cap", "low-ram", "ram-cap"])
def test_at10_llm_rejects_insufficient_resources(case, tmp_path, host, loader):
    specs = _specs(tmp_path)
    profile_id = "llm-extract"
    spec = specs[profile_id]
    gpu, = host.gpus
    if case == "gpu-less":
        host = host.model_copy(update={"gpus": ()})
    elif case == "gpu1-only":
        host = host.model_copy(update={"gpus": (gpu.model_copy(update={"index": 1}),)})
    elif case == "non-cuda":
        host = host.model_copy(update={"gpus": (gpu.model_copy(update={"backend": "vulkan"}),)})
    elif case == "low-vram":
        gpu = gpu.model_copy(update={"vram_total_bytes": spec.required_vram - 1, "vram_free_bytes": None})
        host = host.model_copy(update={"gpus": (gpu,)})
    elif case == "vram-cap":
        specs[profile_id] = replace(spec, required_vram=8 * GIB + 1)
    elif case == "low-ram":
        host = host.model_copy(update={"ram_total_bytes": spec.required_ram - 1, "ram_free_bytes": 0})
    else:
        specs[profile_id] = replace(spec, required_ram=12 * GIB + 1)

    code = "INSUFFICIENT_MEMORY" if case in ("low-ram", "ram-cap") else "INSUFFICIENT_VRAM"
    _assert_blocked(code, profile_id, specs, tmp_path, "cuda:0", host, loader)


def test_at10_embedding(tmp_path, host, loader):
    spec = profiles.DEFAULT_PROFILES["e5-small"]
    assert (spec.repo_id, spec.weights_format) == ("intfloat/multilingual-e5-small", "safetensors")
    assert spec.tokenizer_bundled is True
    assert (spec.dimensions, spec.pooling, spec.l2_normalized) == (384, "mean", True)
    assert (spec.query_prefix, spec.passage_prefix) == ("query: ", "passage: ")
    assert (spec.max_length, spec.truncation, spec.batch_size) == (512, True, 16)
    assert spec.device_policy.allowlist == ("cpu",)
    assert spec.device_policy.ram_cap == 12 * GIB
    _assert_loaded("e5-small", _specs(tmp_path), tmp_path, "cpu", host.model_copy(update={"gpus": ()}), loader)


def test_at10_embedding_rejects_cuda(tmp_path, host, loader):
    _assert_blocked("UNSUPPORTED", "e5-small", _specs(tmp_path), tmp_path, "cuda:0", host, loader)


def test_at10_embedding_rejects_insufficient_ram(tmp_path, host, loader):
    specs = _specs(tmp_path)
    ram = specs["e5-small"].required_ram - 1
    host = host.model_copy(update={"ram_total_bytes": ram, "ram_free_bytes": 0})
    _assert_blocked("INSUFFICIENT_MEMORY", "e5-small", specs, tmp_path, "cpu", host, loader)


@pytest.mark.parametrize(("profile_id", "device"), [("llm-extract", "cuda:0"), ("e5-small", "cpu")])
def test_at31_offline(profile_id, device, tmp_path, host, loader, monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected outbound socket connection"))
    urlopen = Mock(side_effect=AssertionError("Unexpected outbound URL request"))
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(request, "urlopen", urlopen)

    specs = _specs(tmp_path)
    _assert_loaded(profile_id, specs, tmp_path, device, host, loader)
    loader.reset_mock()
    _assert_blocked(
        "UNSUPPORTED", profile_id, specs, tmp_path, device, host, loader, network_policy="allow_hub",
    )
    connect.assert_not_called()
    urlopen.assert_not_called()
