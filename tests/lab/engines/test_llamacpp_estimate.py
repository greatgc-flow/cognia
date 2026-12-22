"""One honest llama.cpp memory estimate: constants, GGUF header at load, partial offload, projector."""

import struct
from types import SimpleNamespace

import pytest

from cognia.contracts.lab import (
    GpuInfo, HostCapabilities, InstalledArtifact, LabError, ModelProfile, PinnedRepo, PlannedFile,
)
from cognia.lab.engines._common import gguf_need, kv_shape
from cognia.lab.engines.llamacpp import LlamaCppEngine

GIB = 1 << 30
GEMMA_Q4 = PlannedFile(path="gemma-12b-it-Q4_K_M.gguf", size=7_300_000_000, digest_source="none")
QWEN8B_Q4 = PlannedFile(path="Qwen3-8B-Q4_K_M.gguf", size=5_030_000_000, digest_source="none")
PROJECTOR = PlannedFile(path="mmproj-F16.gguf", size=int(1.3 * GIB), digest_source="none")


def _host(vram_free, ram_free=8 * GIB, vram_total=12 * GIB):
    gpu = GpuInfo(index=0, name="fixture", backend="cuda", vram_total_bytes=vram_total, vram_free_bytes=vram_free)
    return HostCapabilities(os="Windows", python="3.12", cpu_logical=16, ram_total_bytes=64 * GIB,
                            ram_free_bytes=ram_free, disk_free_bytes=100 * GIB, gpus=(gpu,))


def _engine(tmp_path, host, variant="cuda13", launcher=None):
    binary = tmp_path / "llama-server.exe"
    binary.touch()
    return LlamaCppEngine(tmp_path, binary, "b13171", variant=variant,
                          launcher=launcher or (lambda argv, key: None), terminate=lambda process: None,
                          rss=lambda pid: 1, host=lambda: host,
                          http=SimpleNamespace(request=lambda *a, **k: {"status": "ok"}))


def _profile(entry, **values):
    return ModelProfile(profile_id="p", artifact_id="a", engine="llama.cpp", entry_file=entry, **values)


# ---- GGUF header builder (synthetic bytes only) ----

def _s(text):
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw


def _u32(key, value):
    return _s(key) + struct.pack("<II", 4, value)


def gguf_header(layers=40, kv_heads=8, key_length=128, value_length=128, arch="llama", heads=32):
    pairs = [_s("general.name") + struct.pack("<I", 8) + _s("synthetic"),
             _s("general.architecture") + struct.pack("<I", 8) + _s(arch),
             _u32(f"{arch}.block_count", layers),
             _u32(f"{arch}.attention.head_count", heads)]
    if isinstance(kv_heads, list):
        body = b"".join(struct.pack("<I", item) for item in kv_heads)
        pairs.append(_s(f"{arch}.attention.head_count_kv") + struct.pack("<IIQ", 9, 4, len(kv_heads)) + body)
    else:
        pairs.append(_u32(f"{arch}.attention.head_count_kv", kv_heads))
    pairs.append(_u32(f"{arch}.attention.key_length", key_length))
    pairs.append(_u32(f"{arch}.attention.value_length", value_length))
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(pairs)) + b"".join(pairs)


def _write(tmp_path, data, name="m.gguf"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_header_normal(tmp_path):
    assert kv_shape(_write(tmp_path, gguf_header())) == (163840, 40)


def test_header_per_layer_array(tmp_path):
    data = gguf_header(layers=4, kv_heads=[8, 8, 0, 4], key_length=64, value_length=64)
    assert kv_shape(_write(tmp_path, data)) == (5120, 4)


def test_header_without_lengths_or_kv_heads_after_unwanted_strings(tmp_path):
    strings = _s("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 3) + _s("a") + _s("bb") + _s("ccc")
    template = _s("tokenizer.chat_template") + struct.pack("<I", 8) + _s("x" * (100 << 10))
    pairs = [strings, template,
             _s("general.architecture") + struct.pack("<I", 8) + _s("llama"),
             _u32("llama.block_count", 4), _u32("llama.attention.head_count", 32),
             _u32("llama.embedding_length", 4096)]
    data = b"GGUF" + struct.pack("<IQQ", 3, 0, len(pairs)) + b"".join(pairs)
    assert kv_shape(_write(tmp_path, data)) == (32 * 4 * 256 * 2, 4)


def test_header_truncated(tmp_path):
    assert kv_shape(_write(tmp_path, gguf_header()[:60])) is None


def test_header_wrong_magic(tmp_path):
    assert kv_shape(_write(tmp_path, b"GGUX" + gguf_header()[4:])) is None
    assert kv_shape(_write(tmp_path, b"\0" * 8, "z.gguf")) is None


def test_kv_slope_constant(tmp_path):
    host = _host(vram_free=64 * GIB, vram_total=64 * GIB)
    engine = _engine(tmp_path, host)
    small = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, context_tokens=4096), host)
    large = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, context_tokens=16384), host)
    assert large.vram_bytes - small.vram_bytes == 12288 * (256 << 10)


# ---- repro H1 1, 2, 4, 5 (kept) ----

def test_qwen3_8b_q4_default_context_fits_an_8gb_card(tmp_path):
    host = _host(vram_free=7 * GIB, vram_total=8 * GIB)
    request = _engine(tmp_path, host).estimate([QWEN8B_Q4], _profile(QWEN8B_Q4.path, context_tokens=4096), host)
    assert request.vram_bytes <= 7 * GIB
    assert request.vram_bytes / GIB == pytest.approx(6.184, abs=0.002)


def test_gemma_12b_q4_default_context_fits_12gb_card_with_3gb_in_use(tmp_path):
    host = _host(vram_free=9 * GIB)
    request = _engine(tmp_path, host).estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, context_tokens=4096), host)
    assert request.vram_bytes <= 9 * GIB
    assert request.vram_bytes / GIB == pytest.approx(8.299, abs=0.002)


def test_partial_offload_requests_less_vram_than_full_offload(tmp_path):
    host = _host(vram_free=9 * GIB)
    engine = _engine(tmp_path, host)
    full = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path), host)
    partial = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, gpu_layers=12), host)
    assert 0 < partial.vram_bytes < full.vram_bytes


def test_full_offload_does_not_charge_all_weights_to_ram(tmp_path):
    host = _host(vram_free=12 * GIB, vram_total=12 * GIB)
    request = _engine(tmp_path, host).estimate([GEMMA_Q4], _profile(GEMMA_Q4.path), host)
    assert request.ram_bytes == 512 << 20
    assert request.gpu_exclusive is True


# ---- partial offload numbers ----

def test_partial_split_numbers(tmp_path):
    host = _host(vram_free=24 * GIB)
    engine = _engine(tmp_path, host)
    half = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, gpu_layers=12), host)
    assert half.vram_bytes / GIB == pytest.approx(4.399, abs=0.002)
    assert half.ram_bytes / GIB == pytest.approx(4.399, abs=0.002)
    ram, vram = gguf_need(GEMMA_Q4.size, 0, 4096, 12, True, (393216, 48))
    assert vram / GIB == pytest.approx(2.575, abs=0.002)
    assert ram / GIB == pytest.approx(6.724, abs=0.002)
    ram, vram = gguf_need(GEMMA_Q4.size, 0, 4096, 30, True, (393216, 48))
    assert vram / GIB == pytest.approx(5.687, abs=0.002)
    assert ram / GIB == pytest.approx(3.612, abs=0.002)


def test_partial_unknown_depth_keeps_half_on_ram(tmp_path):
    host = _host(vram_free=24 * GIB)
    request = _engine(tmp_path, host).estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, gpu_layers=30), host)
    assert request.vram_bytes / GIB == pytest.approx(8.299, abs=0.002)
    assert request.ram_bytes / GIB == pytest.approx(3.899, abs=0.002)
    assert request.ram_bytes >= GEMMA_Q4.size // 2


def test_minus_one_is_full_offload(tmp_path):
    host = _host(vram_free=24 * GIB)
    engine = _engine(tmp_path, host)
    auto = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path), host)
    every = engine.estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, gpu_layers=-1), host)
    assert every == auto
    assert every.vram_bytes / GIB == pytest.approx(8.299, abs=0.002)
    assert every.ram_bytes / GIB == pytest.approx(0.5, abs=0.002)


def test_projector_is_never_split():
    overhead, buffer, projector = 512 << 20, 512 << 20, PROJECTOR.size
    body = GEMMA_Q4.size + 4096 * 393216
    ram, vram = gguf_need(GEMMA_Q4.size, projector, 4096, 12, True, (393216, 48))
    assert vram == int(body * 0.25) + overhead + projector + buffer
    assert ram == int(body * 0.75) + overhead
    ram, vram = gguf_need(GEMMA_Q4.size, projector, 4096, 48, True, (393216, 48))
    assert (ram, vram) == (overhead, body + overhead + projector + buffer)
    ram, vram = gguf_need(GEMMA_Q4.size, projector, 4096, 0, False, (393216, 48))
    assert (ram, vram) == (body + overhead + projector + buffer, 0)


def test_projector_is_never_split_through_estimate(tmp_path):
    host = _host(vram_free=24 * GIB)
    request = _engine(tmp_path, host).estimate([GEMMA_Q4, PROJECTOR], _profile(GEMMA_Q4.path, gpu_layers=12), host)
    body = GEMMA_Q4.size + 4096 * (256 << 10)
    assert request.vram_bytes == body // 2 + (512 << 20) + PROJECTOR.size + (512 << 20)
    assert request.ram_bytes == body // 2 + (512 << 20)


def test_projector_counted_once(tmp_path):
    host = _host(vram_free=9 * GIB)
    engine = _engine(tmp_path, host)
    request = engine.estimate([QWEN8B_Q4, PROJECTOR], _profile(QWEN8B_Q4.path), host)
    assert request.vram_bytes / GIB == pytest.approx(7.984, abs=0.002)
    assert request.vram_bytes > 7 * GIB
    assert request.vram_bytes <= 9 * GIB


def test_weights_over_free_refused(tmp_path):
    host = _host(vram_free=22 * GIB, vram_total=24 * GIB)
    engine = _engine(tmp_path, host)
    big = PlannedFile(path="big-Q4_K_M.gguf", size=24_000_000_000, digest_source="none")
    request = engine.estimate([big], _profile(big.path, context_tokens=4096), host)
    assert request.vram_bytes / GIB == pytest.approx(23.852, abs=0.002)
    assert request.vram_bytes > 22 * GIB
    mid = PlannedFile(path="mid-Q4_K_M.gguf", size=9_000_000_000, digest_source="none")
    request = engine.estimate([mid], _profile(mid.path, context_tokens=4096), host)
    assert request.vram_bytes / GIB == pytest.approx(9.882, abs=0.002)
    assert request.vram_bytes > 8 * GIB


# ---- load reads the header ----

def _installed(tmp_path, entry_bytes, declared, name="model.gguf"):
    root = tmp_path / "model"
    root.mkdir()
    (root / name).write_bytes(entry_bytes)
    artifact = InstalledArtifact(
        artifact_id="a", plan_digest="fixture", verified="local", installed_at="now",
        repo=PinnedRepo(kind="model", repo_id="test/model", commit="0" * 40),
        files=(PlannedFile(path=name, size=declared, digest_source="none"),), local_dir=str(root),
    )
    return artifact, name


def _load(tmp_path, header, declared, free, **profile):
    launches = []
    tmp_path.mkdir()
    host = _host(vram_free=free, ram_free=32 * GIB, vram_total=24 * GIB)
    engine = _engine(tmp_path, host, launcher=lambda argv, key: launches.append(argv) or SimpleNamespace(
        pid=1, poll=lambda: None))
    artifact, name = _installed(tmp_path, header, declared)
    try:
        engine.load(_profile(name, **profile), artifact)
    except LabError as exc:
        return launches, exc.info.code
    return launches, None


def test_load_reads_header(tmp_path):
    launches, code = _load(tmp_path / "a", gguf_header(), 9_000_000_000, 15 * GIB, context_tokens=32768)
    assert code not in ("INSUFFICIENT_VRAM", "INSUFFICIENT_MEMORY")
    assert launches
    launches, code = _load(tmp_path / "b", b"\0" * 8, 9_000_000_000, 15 * GIB, context_tokens=32768)
    assert code == "INSUFFICIENT_VRAM"
    assert launches == []


def test_model_larger_than_free_vram_refused_before_launch(tmp_path):
    launches, code = _load(tmp_path / "a", gguf_header(), 30_000_000_000, 15 * GIB, context_tokens=4096)
    assert code == "INSUFFICIENT_VRAM"
    assert launches == []


def test_long_context_still_refused(tmp_path):
    header = gguf_header(layers=48, kv_heads=8, key_length=256, value_length=256)
    launches, code = _load(tmp_path / "a", header, 7_300_000_000, 9 * GIB, context_tokens=4096)
    assert code not in ("INSUFFICIENT_VRAM", "INSUFFICIENT_MEMORY") and launches
    launches, code = _load(tmp_path / "b", header, 7_300_000_000, 9 * GIB, context_tokens=16384)
    assert code == "INSUFFICIENT_VRAM" and launches == []
    host = _host(vram_free=9 * GIB)
    estimate = _engine(tmp_path, host).estimate([GEMMA_Q4], _profile(GEMMA_Q4.path, context_tokens=16384), host)
    assert estimate.vram_bytes / GIB == pytest.approx(11.299, abs=0.002)
