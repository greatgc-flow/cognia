import ast
from dataclasses import replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import socket
import stat
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock, sentinel
from urllib import request

import pytest

from cognia.application.qw2_compare import EXTRACTION_TEMPLATE
from cognia.compiler.local import _default_artifact
from cognia.contracts.lab import (
    ChatMessage, GpuInfo, HostCapabilities, LabError, ModelProfile, SamplingParams, canonical_digest,
)
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.lab.engines.runtime_bundle import read_bundles
from cognia.lab.engines.transformers_engine import TransformersEngine
import cognia.runtime.profiles as profiles
from cognia.system.host import SystemHostProbe


GIB = 1024**3
SHIPPED_PROFILES = profiles.DEFAULT_PROFILES
QW2_PROMPT = EXTRACTION_TEMPLATE.encode("utf-8")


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


def _write_runtime_receipts(root):
    bundle = read_bundles()["cuda13"]
    release = bundle.release
    destination = root / "runtimes" / "llama.cpp" / f"{release.tag}-{release.variant}"
    destination.mkdir(parents=True)
    (destination / "llama-server.exe").write_bytes(b"synthetic executable")
    (destination / "cudart.dll").write_bytes(b"synthetic DLL")
    (destination / ".cognia-runtime.json").write_text(json.dumps({
        "asset": release.asset, "size": release.size, "sha256": release.sha256,
        "executable": "llama-server.exe",
    }), encoding="utf-8")
    (destination / ".cognia-cuda.json").write_text(json.dumps({
        "sha256": bundle.dll_sha256, "files": ["cudart.dll"],
    }), encoding="utf-8")
    return destination


@pytest.fixture
def specs(tmp_path):
    _write_runtime_receipts(tmp_path / "runtime-data")
    payloads = {
        "llm-extract": {
            "weights": ("Qwen3-1.7B-Q4_K_M.gguf", b"synthetic GGUF"),
            "prompt": ("extract.txt", QW2_PROMPT),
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
            profiles.DEFAULT_PROFILES[profile_id], revision="1" * 40, assets=tuple(assets), asset_sha256=None,
            tokenizer_sha256=digests.get("tokenizer"),
            required_vram=6 * GIB if profile_id == "llm-extract" else 0,
            required_ram=9 * GIB if profile_id == "llm-extract" else 2 * GIB,
        )
    return result


@pytest.fixture
def loader():
    return Mock(return_value=sentinel.loaded)


def _verify(profile_id, specs, tmp_path, device, host, loader, *, approved=None, **options):
    registry = profiles.ProfileRegistry(profiles=tuple(specs.values()), approved=specs if approved is None else approved)
    return registry.verify_and_load(
        profile_id, asset_root=tmp_path / profile_id, device=device,
        host=host, loader=loader, runtime_root=tmp_path / "runtime-data", **options,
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


def _with_synthetic_model_pins(spec, payloads):
    model_files = {spec.entry_file: payloads[spec.entry_file]} if spec.entry_file else payloads
    records = [
        {"path": name, "size": len(payload), "sha256": _digest(payload)}
        for name, payload in sorted(model_files.items())
    ]
    model_digest = canonical_digest(records)
    tokenizer_digest = model_digest if spec.entry_file else canonical_digest([
        record for record in records if record["path"].startswith("tokenizer")
    ])
    digests = {"weights": model_digest, "tokenizer": tokenizer_digest, "prompt": spec.prompt_sha256}
    return replace(
        spec, asset_sha256=model_digest, tokenizer_sha256=tokenizer_digest,
        assets=tuple(
            replace(asset, sha256=digests[asset.role]) if asset.role in digests else asset
            for asset in spec.assets
        ),
    )


def _write_shipped_layout(spec, tmp_path):
    root = tmp_path / spec.profile_id
    root.mkdir()
    if spec.entry_file:
        _write_runtime_receipts(tmp_path / "runtime-data")
        payloads = {spec.entry_file: b"synthetic GGUF", "extract.txt": QW2_PROMPT}
    else:
        payloads = {"model.safetensors": b"synthetic safetensors", "tokenizer.json": b"{}", "config.json": b"{}"}
    for filename, payload in payloads.items():
        (root / filename).write_bytes(payload)
    return payloads


@pytest.mark.parametrize(
    ("profile_id", "device"), [("e5-small", "cpu"), ("llm-extract", "cuda:0")],
)
def test_mfx34_shipped_profile_loads_matching_layout(profile_id, device, tmp_path, host, loader):
    spec = SHIPPED_PROFILES[profile_id]
    payloads = _write_shipped_layout(spec, tmp_path)
    approved = _with_synthetic_model_pins(spec, payloads)

    assert _verify(profile_id, {profile_id: approved}, tmp_path, device, host, loader) is sentinel.loaded
    loader.assert_called_once()
    loaded_spec, paths = loader.call_args.args
    assert loaded_spec == approved
    assert set(paths.values()) == {tmp_path / profile_id / name for name in payloads}


def test_mfx34_loads_assets_with_matching_digests_and_unpinned_sizes(tmp_path, host, loader):
    spec = SHIPPED_PROFILES["e5-small"]
    payloads = _write_shipped_layout(spec, tmp_path)
    assets = tuple(replace(asset, sha256=_digest(payloads[asset.relative_path])) for asset in spec.assets)
    approved = replace(spec, asset_sha256=None, assets=assets, tokenizer_sha256=_digest(payloads["tokenizer.json"]))

    _assert_loaded(spec.profile_id, {spec.profile_id: approved}, tmp_path, "cpu", host, loader)
    loader.reset_mock()
    (tmp_path / spec.profile_id / "config.json").write_bytes(b'{"changed":true}')
    _assert_blocked("INTEGRITY_FAILED", spec.profile_id, {spec.profile_id: approved}, tmp_path, "cpu", host, loader)


@pytest.mark.parametrize(
    ("role", "filename", "file_sha256"),
    [
        ("weights", "model.safetensors", "1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477"),
        ("tokenizer", "tokenizer.json", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    ],
)
def test_mfx34_e5_assets_verify_with_per_file_digests(tmp_path, monkeypatch, role, filename, file_sha256):
    path = tmp_path / filename
    payload = b"synthetic local model file"
    path.write_bytes(payload)
    asset, = (asset for asset in SHIPPED_PROFILES["e5-small"].assets if asset.role == role)
    assert asset.relative_path == filename

    def fixture_file_digest(stream, algorithm):
        # Stand in for the large pinned file while exercising the real pin comparison.
        assert algorithm == "sha256"
        assert stream.read() == payload
        return SimpleNamespace(hexdigest=lambda: file_sha256)

    monkeypatch.setattr(profiles, "file_digest", fixture_file_digest)
    assert profiles._verify_asset(tmp_path, replace(asset, size_bytes=None)) == path


@pytest.mark.parametrize(
    ("profile_id", "device", "name", "missing"),
    [
        ("llm-extract", "cuda:0", "extract.txt", False),
        ("e5-small", "cpu", "model.safetensors", False),
        ("e5-small", "cpu", "model.safetensors", True),
    ],
    ids=["prompt-byte", "weights-byte", "missing-weights"],
)
def test_mfx34_shipped_profile_rejects_drift_or_missing_weights(
    profile_id, device, name, missing, tmp_path, host, loader,
):
    spec = SHIPPED_PROFILES[profile_id]
    root = tmp_path / profile_id
    payloads = _write_shipped_layout(spec, tmp_path)
    approved = _with_synthetic_model_pins(spec, payloads)
    assert _verify(profile_id, {profile_id: approved}, tmp_path, device, host, loader) is sentinel.loaded
    loader.reset_mock()

    if missing:
        (root / name).unlink()
        _assert_blocked("INTEGRITY_FAILED", profile_id, {profile_id: approved}, tmp_path, device, host, loader)
        # Even an approved inventory digest must cover the required weights file.
        del payloads[name]
        approved = _with_synthetic_model_pins(spec, payloads)
    else:
        (root / name).write_bytes(_flip_byte(payloads[name]))
    _assert_blocked("INTEGRITY_FAILED", profile_id, {profile_id: approved}, tmp_path, device, host, loader)


def test_mfx34_qw2_prompt_pin_is_a_literal():
    tree = ast.parse(Path(profiles.__file__).read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_QW2_PROMPT_SHA256" for target in node.targets)
        and isinstance(node.value, ast.Constant)
        and node.value.value == _digest(QW2_PROMPT)
        for node in tree.body
    )
    assert SHIPPED_PROFILES["llm-extract"].prompt_sha256 == _digest(QW2_PROMPT)


@pytest.mark.parametrize("case", ["prompt", "prefix", "runtime", "cuda-dll", "not-installed", "receipt"])
def test_mfx34_qw2_rejects_drift_before_load(case, tmp_path, host, loader, monkeypatch):
    profile_id, device = ("e5-small", "cpu") if case == "prefix" else ("llm-extract", "cuda:0")
    spec = SHIPPED_PROFILES[profile_id]
    root = tmp_path / profile_id
    root.mkdir()
    if spec.entry_file:
        payloads = {spec.entry_file: b"synthetic GGUF", "extract.txt": QW2_PROMPT}
    else:
        payloads = {"model.safetensors": b"synthetic safetensors", "tokenizer.json": b"{}", "config.json": b"{}"}
    for name, payload in payloads.items():
        (root / name).write_bytes(payload)
    spec = _with_synthetic_model_pins(spec, payloads)
    runtime_root = tmp_path / "runtime-data"
    if case == "not-installed":
        runtime_root.mkdir()
    elif device == "cuda:0":
        destination = _write_runtime_receipts(runtime_root)
        if case == "receipt":
            (destination / ".cognia-cuda.json").write_text('{"sha256":"wrong","files":["cudart.dll"]}', encoding="utf-8")
    if case == "prompt":
        drifted = _flip_byte(QW2_PROMPT)
        monkeypatch.setattr(profiles, "PROFILE_PROMPTS", {**profiles.PROFILE_PROMPTS, "llm-extract": drifted})
    elif case == "prefix":
        spec = replace(spec, query_prefix=_flip_byte(spec.query_prefix.encode()).decode())
    elif case in ("runtime", "cuda-dll"):
        field = "runtime_sha256" if case == "runtime" else "cuda_dll_sha256"
        spec = replace(spec, **{field: _flip_byte(bytes.fromhex(getattr(spec, field))).hex()})
    approved = {profile_id: spec}
    _assert_blocked("INTEGRITY_FAILED", profile_id, approved, tmp_path, device, host, loader)


def test_at10_llm_kv_estimate_calibrated():
    for profile_id in ("llm-extract", "llm-compile"):
        spec = profiles.DEFAULT_PROFILES[profile_id]
        assert spec.required_vram == 1843 * 1024**2
        assert spec.required_ram == (1843 + 1024) * 1024**2
        assert spec.required_vram < 8 * GIB
        assert spec.required_ram < 12 * GIB


def test_mfx34_vram_free_gate_rejects_low_free_vram(specs, tmp_path, host, loader):
    spec = specs["llm-extract"]
    gpu, = host.gpus
    low_free_host = host.model_copy(update={
        "gpus": (gpu.model_copy(update={"vram_total_bytes": 12 * GIB, "vram_free_bytes": GIB}),),
    })
    with pytest.raises(LabError) as error:
        _verify("llm-extract", specs, tmp_path, "cuda:0", low_free_host, loader)
    assert error.value.info.code == "INSUFFICIENT_VRAM"
    assert error.value.info.retryable is True
    loader.assert_not_called()

    for free_bytes in (spec.required_vram, None):
        loader.reset_mock()
        enough_host = host.model_copy(update={
            "gpus": (gpu.model_copy(update={
                "vram_total_bytes": 12 * GIB, "vram_free_bytes": free_bytes,
            }),),
        })
        _verify("llm-extract", specs, tmp_path, "cuda:0", enough_host, loader)
        loader.assert_called_once()


def test_at10_default_qw2_pins_and_caps(tmp_path, host, loader):
    _write_runtime_receipts(tmp_path / "runtime-data")
    llm = profiles.DEFAULT_PROFILES["llm-extract"]
    assert llm.revision == "d7f544eead698dbd1f15126ef60b45a1e1933222"
    assert llm.asset_sha256 == llm.tokenizer_sha256 == (
        "e89c47d190d480623dbc4b74d191051fc50026ecba57e5b67752e9946455fc2f"
    )
    assert (llm.repo_id, llm.entry_file, llm.runtime) == (
        "unsloth/Qwen3-1.7B-GGUF", "Qwen3-1.7B-Q4_K_M.gguf", "llama.cpp/b13171",
    )
    assert (llm.quantization, llm.license) == ("Q4_K_M", "apache-2.0")
    assert (1126 + 256 + 461) * 1024**2 == llm.required_vram
    assert llm.required_vram < llm.required_ram < 12 * GIB
    assert (llm.device_policy.vram_cap, llm.device_policy.ram_cap) == (8 * GIB, 12 * GIB)

    embedding = profiles.DEFAULT_PROFILES["e5-small"]
    assert (embedding.repo_id, embedding.revision, embedding.license) == (
        "intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3", "mit",
    )
    assert embedding.asset_sha256 is None
    assert embedding.tokenizer_sha256 == "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
    assert (embedding.pooling, embedding.l2_normalized, embedding.dimensions) == ("mean", True, 384)
    assert (embedding.query_prefix, embedding.passage_prefix) == ("query: ", "passage: ")
    assert embedding.prompt_sha256 == canonical_digest({"query": "query: ", "passage": "passage: "})
    assert (embedding.required_ram, embedding.device_policy.ram_cap) == (llm.required_ram, 12 * GIB)
    assert (embedding.required_vram, embedding.device_policy.vram_cap) == (0, 0)
    host = host.model_copy(update={"ram_free_bytes": llm.required_ram})

    # Exercise the materialized QW2 layout with synthetic file contents.
    for spec, device, payloads in (
        (llm, "cuda:0", {llm.entry_file: b"synthetic GGUF", "extract.txt": QW2_PROMPT}),
        (embedding, "cpu", {
            "tokenizer_config.json": b"{}", "tokenizer.json": b'{"synthetic":true}',
            "model.safetensors": b"synthetic safetensors", "config.json": b"{}",
        }),
    ):
        root = tmp_path / spec.profile_id
        root.mkdir()
        for name, payload in payloads.items():
            (root / name).write_bytes(payload)
        approved = _with_synthetic_model_pins(spec, payloads)
        assert _verify(spec.profile_id, {spec.profile_id: approved}, tmp_path, device, host, loader) is sentinel.loaded
        loader.assert_called_once()
        assert set(loader.call_args.args[1].values()) == {root / name for name in payloads}
        loader.reset_mock()
        if spec.entry_file:
            raw_digest = _digest(payloads[spec.entry_file])
            direct = replace(
                approved, asset_sha256=raw_digest, tokenizer_sha256=raw_digest,
                assets=tuple(
                    replace(asset, sha256=raw_digest) if asset.role in ("weights", "tokenizer") else asset
                    for asset in approved.assets
                ),
            )
            assert _verify(spec.profile_id, {spec.profile_id: direct}, tmp_path, device, host, loader) is sentinel.loaded
            loader.assert_called_once()
            loader.reset_mock()
        drifted = root / (spec.entry_file or "tokenizer_config.json")
        drifted.write_bytes(_flip_byte(drifted.read_bytes()))
        _assert_blocked("INTEGRITY_FAILED", spec.profile_id, {spec.profile_id: approved}, tmp_path, device, host, loader)


def test_at10_rejects_substituted_approved_profile(specs, tmp_path, host, loader):
    substituted = {**specs, "llm-extract": replace(specs["llm-extract"], revision="2" * 40)}
    _assert_blocked("INTEGRITY_FAILED", "llm-extract", substituted, tmp_path, "cuda:0", host, loader, approved=specs)


def test_at10_loads_matched_registry_spec(specs, tmp_path, host, loader):
    registered = replace(specs["e5-small"])
    _verify("e5-small", {**specs, "e5-small": registered}, tmp_path, "cpu", host, loader, approved=specs)
    assert loader.call_args.args[0] is registered


def test_mfx34_profile_checks_reparse_points_from_asset_root(specs, tmp_path, host, loader, monkeypatch):
    original_lstat = Path.lstat
    linked_paths = {tmp_path}

    def lstat(path):
        info = original_lstat(path)
        if path in linked_paths:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    monkeypatch.setattr(Path, "lstat", lstat)
    _assert_loaded("llm-extract", specs, tmp_path, "cuda:0", host, loader)
    loader.reset_mock()
    root = tmp_path / "llm-extract"
    for linked_path in (root, root / specs["llm-extract"].entry_file):
        linked_paths.add(linked_path)
        _assert_blocked("INTEGRITY_FAILED", "llm-extract", specs, tmp_path, "cuda:0", host, loader)
        linked_paths.remove(linked_path)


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
def test_mfx34_profile(profile_id, device, role, specs, tmp_path, host, loader):
    spec = specs[profile_id]
    if role == "runtime":
        drifted_digest = _flip_byte(bytes.fromhex(spec.runtime_sha256)).hex()
        specs = {**specs, profile_id: replace(spec, runtime_sha256=drifted_digest)}
    else:
        asset = next(asset for asset in spec.assets if asset.role == role)
        path = tmp_path / profile_id / asset.relative_path
        path.write_bytes(_flip_byte(path.read_bytes()))

    _assert_blocked("INTEGRITY_FAILED", profile_id, specs, tmp_path, device, host, loader)


@pytest.mark.parametrize("relative_path", ["../outside.gguf", "absolute", "wrong-size"])
def test_mfx34_profile_rejects_invalid_asset_pin(relative_path, specs, tmp_path, host, loader):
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


def test_at10_llm(specs, tmp_path, host, loader):
    spec = SHIPPED_PROFILES["llm-extract"]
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
    _assert_loaded("llm-extract", specs, tmp_path, "cuda:0", host, loader)


@pytest.mark.parametrize("device", ["cpu", "cloud", "cuda:1"])
def test_at10_llm_rejects_disallowed_device(device, specs, tmp_path, host, loader):
    _assert_blocked("UNSUPPORTED", "llm-extract", specs, tmp_path, device, host, loader)


@pytest.mark.parametrize("profile_id", ["e5-large", "unapproved"])
def test_at10_llm_rejects_unapproved_profile(profile_id, specs, tmp_path, host, loader):
    assert profile_id not in profiles.DEFAULT_PROFILES
    _assert_blocked("UNSUPPORTED", profile_id, specs, tmp_path, "cpu", host, loader)


@pytest.mark.parametrize("case", ["gpu-less", "gpu1-only", "non-cuda", "low-vram", "vram-cap", "low-ram", "ram-cap"])
def test_at10_llm_rejects_insufficient_resources(case, specs, tmp_path, host, loader):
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
        host = host.model_copy(update={"ram_free_bytes": spec.required_ram - 1})
    else:
        specs[profile_id] = replace(spec, required_ram=12 * GIB + 1)

    code = "INSUFFICIENT_MEMORY" if case in ("low-ram", "ram-cap") else "INSUFFICIENT_VRAM"
    _assert_blocked(code, profile_id, specs, tmp_path, "cuda:0", host, loader)


def test_at10_embedding(specs, tmp_path, host, loader):
    spec = SHIPPED_PROFILES["e5-small"]
    assert (spec.repo_id, spec.weights_format) == ("intfloat/multilingual-e5-small", "safetensors")
    assert spec.tokenizer_bundled is True
    assert (spec.dimensions, spec.pooling, spec.l2_normalized) == (384, "mean", True)
    assert (spec.query_prefix, spec.passage_prefix) == ("query: ", "passage: ")
    assert (spec.max_length, spec.truncation, spec.batch_size) == (512, True, 16)
    assert spec.device_policy.allowlist == ("cpu",)
    assert spec.device_policy.ram_cap == 12 * GIB
    _assert_loaded("e5-small", specs, tmp_path, "cpu", host.model_copy(update={"gpus": ()}), loader)


def test_at10_embedding_rejects_cuda(specs, tmp_path, host, loader):
    _assert_blocked("UNSUPPORTED", "e5-small", specs, tmp_path, "cuda:0", host, loader)


def test_at10_embedding_rejects_insufficient_ram(specs, tmp_path, host, loader):
    ram = specs["e5-small"].required_ram - 1
    host = host.model_copy(update={"ram_free_bytes": ram})
    _assert_blocked("INSUFFICIENT_MEMORY", "e5-small", specs, tmp_path, "cpu", host, loader)


@pytest.mark.parametrize(("profile_id", "device"), [("llm-extract", "cuda:0"), ("e5-small", "cpu")])
def test_at31_offline(profile_id, device, specs, tmp_path, host, loader, monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected outbound socket connection"))
    urlopen = Mock(side_effect=AssertionError("Unexpected outbound URL request"))
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(request, "urlopen", urlopen)

    _assert_loaded(profile_id, specs, tmp_path, device, host, loader)
    loader.reset_mock()
    _assert_blocked(
        "UNSUPPORTED", profile_id, specs, tmp_path, device, host, loader, network_policy="allow_hub",
    )
    connect.assert_not_called()
    urlopen.assert_not_called()


def test_s3_prompt_requires_flat_qualifiers():
    prompt = profiles.S3_EXTRACTION_PROMPT
    assert b"directly on each atom object" in prompt
    assert b"never inside a nested qualifiers object" in prompt
    assert profiles.S3_PROMPT_SHA256 == _digest(prompt)


def test_profile_prompts_public_map():
    prompt_map = profiles.PROFILE_PROMPTS
    assert prompt_map.keys() == {"llm-extract", "llm-compile"}
    for profile_id, prompt in prompt_map.items():
        assert _digest(prompt) == SHIPPED_PROFILES[profile_id].prompt_sha256


def test_profile_prompts_read_only():
    prompt_map = profiles.PROFILE_PROMPTS
    assert isinstance(prompt_map, MappingProxyType)
    with pytest.raises(TypeError):
        prompt_map["llm-extract"] = b"modified prompt"


def _write_compile_layout(tmp_path):
    # Resolved at call time so the module imports before S3 lands.
    spec = SHIPPED_PROFILES["llm-compile"]
    root = tmp_path / "llm-compile"
    root.mkdir()
    _write_runtime_receipts(tmp_path / "runtime-data")
    payloads = {spec.entry_file: b"synthetic GGUF", "compile.txt": profiles.S3_EXTRACTION_PROMPT}
    for name, payload in payloads.items():
        (root / name).write_bytes(payload)
    return payloads


@pytest.mark.parametrize("case", ["compile-byte", "pin-byte", "missing-runtime", "no-runtime-root"])
def test_mfx34_s3_prompt_drift(case, tmp_path, host, loader):
    spec = SHIPPED_PROFILES["llm-compile"]
    payloads = _write_compile_layout(tmp_path)
    approved = _with_synthetic_model_pins(spec, payloads)
    assert _verify("llm-compile", {"llm-compile": approved}, tmp_path, "cuda:0", host, loader) is sentinel.loaded
    loader.reset_mock()

    if case == "compile-byte":
        prompt_file = tmp_path / "llm-compile" / "compile.txt"
        prompt_file.write_bytes(_flip_byte(prompt_file.read_bytes()))
    elif case == "pin-byte":
        approved = replace(approved, prompt_sha256=_flip_byte(bytes.fromhex(approved.prompt_sha256)).hex())
    elif case == "missing-runtime":
        shutil.rmtree(tmp_path / "runtime-data")
        (tmp_path / "runtime-data").mkdir()
    elif case == "no-runtime-root":
        registry = profiles.ProfileRegistry(profiles=(approved,), approved={"llm-compile": approved})
        with pytest.raises(LabError) as error:
            registry.verify_and_load(
                "llm-compile", asset_root=tmp_path / "llm-compile", device="cuda:0",
                host=host, loader=loader, runtime_root=None,
            )
        assert error.value.info.code == "INTEGRITY_FAILED"
        loader.assert_not_called()
        return

    _assert_blocked("INTEGRITY_FAILED", "llm-compile", {"llm-compile": approved}, tmp_path, "cuda:0", host, loader)


def test_at10_llm_compile_profile(tmp_path, host, loader):
    spec = profiles.DEFAULT_PROFILES["llm-compile"]
    assert spec.sampling == SamplingParams(temperature=0, seed=7, max_tokens=512)
    assert spec.context_tokens == 4096
    assert spec.max_repairs == 1
    assert spec.device_policy.allowlist == ("cuda:0",)
    assert (spec.device_policy.vram_cap, spec.device_policy.ram_cap) == (8 * GIB, 12 * GIB)
    assert spec.prompt_sha256 == profiles.S3_PROMPT_SHA256
    assert profiles.S3_PROMPT_SHA256 == _digest(profiles.S3_EXTRACTION_PROMPT)
    assert (spec.ready_timeout, spec.request_timeout, spec.budget_timeout) == (120, 60, 300)
    assert (spec.runtime, spec.runtime_variant, spec.bind_host) == ("llama.cpp/b13171", "cuda13", "127.0.0.1")
    # Same reused QW2 weights, tokenizer and runtime pins as llm-extract.
    llm = SHIPPED_PROFILES["llm-extract"]
    assert (spec.repo_id, spec.revision, spec.entry_file) == (llm.repo_id, llm.revision, llm.entry_file)
    assert (spec.asset_sha256, spec.tokenizer_sha256) == (llm.asset_sha256, llm.tokenizer_sha256)
    assert (spec.runtime_sha256, spec.cuda_dll_sha256) == (llm.runtime_sha256, llm.cuda_dll_sha256)

    payloads = _write_compile_layout(tmp_path)
    approved = _with_synthetic_model_pins(spec, payloads)
    assert _verify("llm-compile", {"llm-compile": approved}, tmp_path, "cuda:0", host, loader) is sentinel.loaded
    loader.assert_called_once()
    loaded_spec, paths = loader.call_args.args
    assert loaded_spec == approved
    assert set(paths.values()) == {tmp_path / "llm-compile" / name for name in payloads}
    loader.reset_mock()

    gpu_less = host.model_copy(update={"gpus": ()})
    for device, blocked_host, code in (
        ("cpu", host, "UNSUPPORTED"),
        ("cloud", host, "UNSUPPORTED"),
        ("cuda:0", gpu_less, "INSUFFICIENT_VRAM"),
    ):
        _assert_blocked(code, "llm-compile", {"llm-compile": approved}, tmp_path, device, blocked_host, loader)


@pytest.mark.live
def test_at10_llm_live():
    asset_value = os.environ.get("COGNIA_LLM_ASSET_ROOT")
    runtime_value = os.environ.get("COGNIA_RUNTIME_ROOT")
    if not asset_value or not runtime_value:
        missing = [name for name, value in (
            ("COGNIA_LLM_ASSET_ROOT", asset_value), ("COGNIA_RUNTIME_ROOT", runtime_value),
        ) if not value]
        pytest.skip(f"set {', '.join(missing)} for the local llm-extract profile")
    asset_root = Path(asset_value).resolve(strict=True)
    runtime_root = Path(runtime_value).resolve(strict=True)
    host = SystemHostProbe(asset_root).probe()
    required_vram = SHIPPED_PROFILES["llm-extract"].required_vram
    if not any(
        gpu.index == 0 and gpu.backend == "cuda" and gpu.vram_free_bytes is not None
        and gpu.vram_free_bytes >= required_vram
        for gpu in host.gpus
    ):
        pytest.skip("CUDA GPU 0 lacks the free VRAM required by llm-extract")
    executable = read_bundles()["cuda13"].installed(runtime_root)
    assert executable is not None, "COGNIA_RUNTIME_ROOT lacks the verified b13171-cuda13 installation"
    engine = LlamaCppEngine(asset_root.parent, executable, "b13171", variant="cuda13", host=lambda: host)
    params = SamplingParams(temperature=0, seed=7, max_tokens=16)

    def load(spec, paths):
        artifact = _default_artifact(spec, paths, asset_root)
        profile = ModelProfile(
            profile_id=spec.profile_id, artifact_id=artifact.artifact_id, engine=engine.engine_id,
            entry_file=spec.entry_file, quantization=spec.quantization,
            context_tokens=spec.context_tokens, gpu_layers=-1, params=params,
        )
        return engine.load(profile, artifact)

    registry = profiles.ProfileRegistry()
    options = dict(asset_root=asset_root, device="cuda:0", host=host, runtime_root=runtime_root)
    blocked_loader = Mock(wraps=load)
    with pytest.raises(LabError) as caught:
        registry.verify_and_load("llm-extract", loader=blocked_loader, network_policy="allow_hub", **options)
    assert caught.value.info.code == "UNSUPPORTED"
    blocked_loader.assert_not_called()

    loaded = registry.verify_and_load("llm-extract", loader=load, network_policy="offline", **options)
    try:
        assert loaded.profile_id == "llm-extract"
        assert loaded.device in ("cuda:0", "cuda:0+cpu")
        events = list(engine.generate(
            loaded, [ChatMessage(role="user", content="Say hello.")], params, SimpleNamespace(cancelled=lambda: False),
        ))
        assert any(event.type == "delta" and event.text for event in events)
        assert any(event.type == "usage" for event in events)
        assert events[-1].type == "done"
    finally:
        engine.unload(loaded)


@pytest.mark.live
def test_at10_embedding_live():
    asset_value = os.environ.get("COGNIA_E5_ASSET_ROOT")
    if not asset_value:
        pytest.skip("set COGNIA_E5_ASSET_ROOT to a verified local multilingual-e5-small safetensors directory")
    asset_root = Path(asset_value).resolve(strict=True)
    host = SystemHostProbe(asset_root).probe()
    engine = TransformersEngine(asset_root.parent, host=lambda: host, cpu_embedding=("mean", 384))

    def load(spec, paths):
        artifact = _default_artifact(spec, paths, asset_root)
        profile = ModelProfile(
            profile_id=spec.profile_id, artifact_id=artifact.artifact_id, engine=engine.engine_id,
            task="embedding", context_tokens=512,
        )
        return engine.load(profile, artifact)

    loaded = profiles.ProfileRegistry().verify_and_load(
        "e5-small", asset_root=asset_root, device="cpu", host=host, loader=load, network_policy="offline",
    )
    try:
        assert loaded.profile_id == "e5-small"
        assert loaded.device == "cpu"
        vectors = engine.embed(loaded, ["query: hello", "passage: hello"])
        assert len(vectors) == 2
        for vector in vectors:
            assert len(vector) == 384
            assert all(math.isfinite(value) for value in vector)
            assert abs(math.hypot(*vector) - 1.0) <= 1e-4
    finally:
        engine.unload(loaded)
