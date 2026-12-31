import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from cognia.contracts.lab import (
    ChatMessage, Compatibility, GpuInfo, HostCapabilities, InstalledArtifact,
    LabError, ModelProfile, PinnedRepo, PlannedFile,
)


def host(ram=10**10, disk=10**10, gpus=()):
    return HostCapabilities(os="Windows", python="3.12", cpu_logical=4,
                            ram_total_bytes=10**10, ram_free_bytes=ram,
                            disk_free_bytes=disk, gpus=gpus)


def file(path, size=8):
    return PlannedFile(path=path, size=size, digest_source="none")


def model_fixture(root, paths=("model.gguf",), engine="llama.cpp", **profile_values):
    root.mkdir()
    for name in paths:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0" * 8)
    artifact = InstalledArtifact(
        artifact_id="artifact", plan_digest="fixture", verified="local", installed_at="now",
        repo=PinnedRepo(kind="model", repo_id="test/model", commit="0" * 40),
        files=tuple(file(name) for name in paths), local_dir=str(root),
    )
    profile_values.setdefault("entry_file", paths[0] if engine == "llama.cpp" else None)
    profile = ModelProfile(profile_id="fixture", artifact_id="artifact", engine=engine,
                           **profile_values)
    return profile, artifact


class Cancel:
    def __init__(self):
        self.event = threading.Event()

    def cancelled(self):
        return self.event.is_set()


class Process:
    pid = 123

    def poll(self):
        return None


class FakeLlamaHTTP:
    def __init__(self):
        self.closed = threading.Event()
        self.waiting = threading.Event()
        self.cancel_mode = False
        self.reasoning_content = None
        self.requests = []

    def request(self, port, method, path, **kwargs):
        self.requests.append((port, method, path, kwargs))
        if path == "/health":
            return {"status": "ok"}
        if path == "/v1/embeddings":
            return {"data": [{"index": 1, "embedding": [2]}, {"index": 0, "embedding": [1]}]}
        raise AssertionError(path)

    def stream(self, port, path, body, register_close, *, api_key):
        assert api_key == self.requests[0][3]["api_key"]
        self.requests.append((port, "POST", path, body))
        register_close(self.closed.set)
        if self.reasoning_content is not None:
            payload = {"choices": [{"delta": {"reasoning_content": self.reasoning_content}}]}
            yield f"data: {json.dumps(payload)}\n".encode()
            yield b"\n"
        yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\r\n'
        yield b"\r\n"
        if self.cancel_mode:
            self.waiting.set()
            assert self.closed.wait(3)
        yield b'data: {"usage":{"completion_tokens":900},"timings":{"predicted_n":1,"predicted_per_second":7}}\n'
        yield b"\n"
        yield b"data: [DONE]\n"
        yield b"\n"


def fake_llama(tmp_path, transport, launches, stops, **kwargs):
    from cognia.lab.engines.llamacpp import LlamaCppEngine

    binary = tmp_path / "llama-server.exe"
    binary.touch()

    def launch(argv, api_key):
        assert len(api_key) >= 32 and all(api_key not in arg for arg in argv)
        launches.append(argv)
        return Process()

    return LlamaCppEngine(tmp_path, binary, "b7000", http=transport, launcher=launch,
                          terminate=stops.append, rss=lambda pid: 1234,
                          host=kwargs.pop("host", host), port=lambda: 54321, **kwargs)


def test_ui05_llama_stream_and_observed_usage(tmp_path):
    transport, launches, stops = FakeLlamaHTTP(), [], []
    engine = fake_llama(tmp_path, transport, launches, stops)
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    argv = launches[0]
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("--model") + 1] == str(Path(artifact.local_dir) / "model.gguf")
    assert argv[argv.index("-c") + 1] == str(profile.context_tokens)
    assert argv[argv.index("-ngl") + 1] == "0" and "--jinja" in argv
    assert loaded.measured["ram_bytes"] == 1234
    events = list(engine.generate(loaded, [ChatMessage(role="user", content="hi")], profile.params, Cancel()))
    assert [(e.seq, e.type) for e in events] == [(0, "delta"), (1, "usage"), (2, "done")]
    assert events[0].text == "hello"
    assert events[1].usage == {"completion_tokens": 1, "tok_per_s": 7, "ram_bytes": 1234}
    assert transport.requests[-1][2] == "/v1/chat/completions"
    assert transport.requests[-1][3]["stream"] is True
    engine.unload(loaded)
    engine.unload(loaded)
    assert len(stops) == 1


def test_ui05_llama_disables_thinking_in_chat_request(tmp_path):
    transport = FakeLlamaHTTP()
    engine = fake_llama(tmp_path, transport, [], [])
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    try:
        list(engine.generate(loaded, [ChatMessage(role="user", content="hi")], profile.params, Cancel()))
        _, method, path, body = transport.requests[-1]
        assert (method, path) == ("POST", "/v1/chat/completions")
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    finally:
        engine.unload(loaded)


def test_ui05_llama_ignores_reasoning_content_and_emits_only_content_delta(tmp_path):
    transport = FakeLlamaHTTP()
    transport.reasoning_content = "synthetic reasoning"
    engine = fake_llama(tmp_path, transport, [], [])
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    try:
        events = list(engine.generate(loaded, [ChatMessage(role="user", content="hi")], profile.params, Cancel()))
        assert [event.text for event in events if event.type == "delta"] == ["hello"]
        assert events[-1].type == "done"
    finally:
        engine.unload(loaded)


def test_ui05_llama_embeddings_preserve_input_order(tmp_path):
    transport, launches = FakeLlamaHTTP(), []
    engine = fake_llama(tmp_path, transport, launches, [])
    profile, artifact = model_fixture(tmp_path / "model", task="embedding")
    loaded = engine.load(profile, artifact)
    assert "--embedding" in launches[0]
    assert engine.embed(loaded, ["one", "two"]) == [[1.0], [2.0]]
    assert transport.requests[-1][2] == "/v1/embeddings"
    engine.unload(loaded)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object")
def test_ui06_review_1_llama_job_kills_server_when_host_dies():
    command = """
import os
import sys
from cognia.lab.engines.llamacpp import _launch

process = _launch([sys.executable, "-c", "import time; time.sleep(60)"], "fixture")
print(process.pid, flush=True)
sys.stdin.read()
"""
    import cognia
    env = dict(os.environ, PYTHONPATH=str(Path(cognia.__file__).resolve().parents[1]))
    with subprocess.Popen([sys.executable, "-c", command], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, env=env) as parent:
        child = None
        try:
            child = psutil.Process(int(parent.stdout.readline()))
            assert child.is_running()
            parent.kill()
            parent.wait(timeout=5)
            child.wait(timeout=2)
        finally:
            if parent.poll() is None:
                parent.kill()
            if child is not None:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass


@pytest.mark.parametrize("failures,expected_ports", [(1, [54001, 54002]), (3, [54001, 54002, 54003])])
def test_ui05_review_4_llama_retries_early_exit_with_fresh_ports(tmp_path, failures, expected_ports):
    from cognia.lab.engines.llamacpp import LlamaCppEngine

    ports = iter(expected_ports)
    launches, stops = [], []
    transport = FakeLlamaHTTP()
    binary = tmp_path / "llama-server.exe"
    binary.touch()

    def launch(argv, api_key):
        port = int(argv[argv.index("--port") + 1])
        process = SimpleNamespace(pid=123, poll=lambda: 1) if len(launches) < failures else Process()
        launches.append((port, process))
        return process

    engine = LlamaCppEngine(tmp_path, binary, "fixture", http=transport, launcher=launch,
                            terminate=stops.append, rss=lambda pid: None, host=host, port=lambda: next(ports))
    profile, artifact = model_fixture(tmp_path / "model")
    if failures == 1:
        loaded = engine.load(profile, artifact)
        assert transport.requests[0][0] == expected_ports[-1]
        engine.unload(loaded)
    else:
        with pytest.raises(LabError, match="UNSUPPORTED"):
            engine.load(profile, artifact)
        assert transport.requests == []
    assert [port for port, _ in launches] == expected_ports
    assert stops == [process for _, process in launches]


def test_ui06_llama_cancel_closes_stream_and_fences_late_completion(tmp_path):
    transport = FakeLlamaHTTP()
    transport.cancel_mode = True
    engine = fake_llama(tmp_path, transport, [], [])
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    cancel, received = Cancel(), []
    worker = threading.Thread(target=lambda: received.extend(engine.generate(loaded, [], profile.params, cancel)))
    worker.start()
    try:
        assert transport.waiting.wait(3)
        cancel.event.set()
        worker.join(3)
        assert not worker.is_alive()
        assert transport.closed.is_set()
        assert [event.type for event in received] == ["delta"]
        transport.cancel_mode = False
        assert list(engine.generate(loaded, [], profile.params, Cancel()))[-1].type == "done"
    finally:
        cancel.event.set()
        worker.join(4)
        engine.unload(loaded)


def test_ui06_review_2_llama_cancel_releases_slot_after_paused_stream_teardown(tmp_path):
    transport = FakeLlamaHTTP()
    tearing_down, finish_teardown, torn_down = (threading.Event() for _ in range(3))
    stream = transport.stream

    def track_teardown(*args, **kwargs):
        try:
            yield from stream(*args, **kwargs)
        finally:
            tearing_down.set()
            if finish_teardown.wait(3):
                torn_down.set()

    transport.stream = track_teardown
    engine = fake_llama(tmp_path, transport, [], [])
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    cancel = Cancel()
    old_stream = engine.generate(loaded, [], profile.params, cancel)
    try:
        assert next(old_stream).type == "delta"
        cancel.event.set()
        assert tearing_down.wait(2)
        with pytest.raises(LabError, match="BUSY"):
            next(engine.generate(loaded, [], profile.params, Cancel()))
        finish_teardown.set()
        assert list(old_stream) == []
        assert torn_down.is_set() and transport.closed.is_set()
        assert list(engine.generate(loaded, [], profile.params, Cancel()))[-1].type == "done"
    finally:
        finish_teardown.set()
        old_stream.close()
        engine.unload(loaded)


def test_ui05_llama_reports_interrupted_stream_without_done(tmp_path):
    transport = FakeLlamaHTTP()
    transport.stream = lambda *args, **kwargs: iter([b'data: {"choices":[]}\n', b"\n"])
    engine = fake_llama(tmp_path, transport, [], [])
    profile, artifact = model_fixture(tmp_path / "model")
    loaded = engine.load(profile, artifact)
    assert [event.type for event in engine.generate(loaded, [], profile.params, Cancel())] == ["error"]
    engine.unload(loaded)


def test_ui18_registry_exposes_all_reasons_and_selects_first_supported():
    from cognia.lab.engines.registry import EngineRegistry

    def engine(name, status, reason):
        return SimpleNamespace(engine_id=name, compatibility=lambda files, card:
                               Compatibility(engine=name, status=status, reasons=(reason,)))

    first = engine("llama.cpp", "UNKNOWN", "missing shard")
    second = engine("transformers", "UNSUPPORTED", "unsupported architecture")
    registry = EngineRegistry([first, second])
    result = registry.compatibility_for([], {})
    assert result.status == "UNSUPPORTED" and result.engine == "none"
    assert any("missing shard" in reason for reason in result.reasons)
    assert any("unsupported architecture" in reason for reason in result.reasons)
    supported = engine("llama.cpp", "SUPPORTED", "GGUF")
    another = engine("transformers", "SUPPORTED", "safetensors")
    registry = EngineRegistry([supported, another])
    assert registry["llama.cpp"] is supported
    assert registry.compatibility_for([], {}).engine == "llama.cpp"


def test_ui18_llama_requires_entry_shards_and_declared_mmproj(tmp_path):
    engine = fake_llama(tmp_path, FakeLlamaHTTP(), [], [])
    first, last = file("m-00001-of-00002.gguf"), file("m-00002-of-00002.gguf")
    assert engine.compatibility([last], {}).status == "UNSUPPORTED"
    assert engine.compatibility([first], {}).status == "UNSUPPORTED"
    assert engine.compatibility([first, last], {"mmproj": "mmproj.gguf"}).status == "UNSUPPORTED"
    result = engine.compatibility([first, last, file("mmproj.gguf")], {"mmproj": "mmproj.gguf"})
    assert result.status == "SUPPORTED" and any("mmproj" in reason for reason in result.reasons)
    assert engine.compatibility([first, last], {"general.architecture": "unknown-fixture"}).status == "UNSUPPORTED"
    profile, artifact = model_fixture(tmp_path / "model", (first.path, last.path), entry_file=last.path)
    with pytest.raises(LabError, match="UNSUPPORTED"):
        engine.load(profile, artifact)


def test_ui18_llama_rejects_unregistered_model_path(tmp_path):
    engine = fake_llama(tmp_path, FakeLlamaHTTP(), [], [])
    profile, artifact = model_fixture(tmp_path / "model", entry_file="../model.gguf")
    with pytest.raises(LabError, match="UNSAFE_PATH"):
        engine.load(profile, artifact)


def test_ui19_llama_blocks_before_launch_and_counts_all_moe_shards(tmp_path):
    launches = []
    engine = fake_llama(tmp_path, FakeLlamaHTTP(), launches, [], host=lambda: host(ram=1))
    profile, artifact = model_fixture(tmp_path / "model", ("moe-00001-of-00002.gguf", "moe-00002-of-00002.gguf"))
    estimate = engine.estimate(list(artifact.files), profile, host())
    assert estimate.ram_bytes > sum(part.size for part in artifact.files)
    with pytest.raises(LabError, match="INSUFFICIENT_MEMORY"):
        engine.load(profile, artifact)
    assert launches == []


def test_ui19_llama_blocks_insufficient_vram_before_launch(tmp_path):
    launches = []
    gpu = GpuInfo(index=0, name="fixture", backend="cuda", vram_total_bytes=2, vram_free_bytes=1)
    engine = fake_llama(tmp_path, FakeLlamaHTTP(), launches, [], variant="cuda12", host=lambda: host(gpus=(gpu,)))
    profile, artifact = model_fixture(tmp_path / "model")
    with pytest.raises(LabError, match="INSUFFICIENT_VRAM"):
        engine.load(profile, artifact)
    assert launches == []


def runtime_package(entries):
    from cognia.lab.engines.llamacpp_dist import RuntimeRelease

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    payload = output.getvalue()
    asset = "llama-b7000-bin-win-cpu-x64.zip"
    release = RuntimeRelease("b7000", asset,
                             f"https://github.com/ggml-org/llama.cpp/releases/download/b7000/{asset}",
                             len(payload), hashlib.sha256(payload).hexdigest(), "cpu")
    return payload, release


@pytest.mark.usefixtures("runtime_install_scratch")
def test_ui04_runtime_install_is_verified_atomic_and_idempotent(tmp_path):
    from cognia.lab.engines.llamacpp_dist import install_runtime

    payload, release = runtime_package([("nested/llama-server.exe", b"binary"), ("nested/ggml.dll", b"dll")])
    calls = []

    def download(url):
        calls.append(url)
        return io.BytesIO(payload)

    installed = install_runtime(tmp_path, release, download, host())
    assert installed.read_bytes() == b"binary"
    assert installed.parent == tmp_path / "runtimes" / "llama.cpp" / "b7000-cpu" / "nested"
    assert install_runtime(tmp_path, release, download, host()) == installed
    assert calls == [release.url]


def test_ui04_review_5_runtime_extraction_enforces_actual_cumulative_disk_budget(tmp_path):
    from cognia.lab.engines.llamacpp_dist import _extract

    entries = [zipfile.ZipInfo("llama-server.exe"), zipfile.ZipInfo("ggml.dll")]
    for entry in entries:
        entry.file_size = 1
    archive = SimpleNamespace(infolist=lambda: entries, open=lambda item: io.BytesIO(b"1234"))
    with pytest.raises(LabError, match="INSUFFICIENT_DISK|INTEGRITY_FAILED"):
        _extract(archive, tmp_path, free_bytes=6)
    assert sum(path.stat().st_size for path in tmp_path.iterdir()) <= 6


@pytest.mark.parametrize("fault", ["size", "hash", "traversal", "absolute", "symlink", "windows", "disk", "url", "todo"])
def test_ui04_runtime_install_rejects_invalid_input_without_publication(tmp_path, fault):
    from dataclasses import replace
    from cognia.lab.engines.llamacpp_dist import install_runtime

    link = zipfile.ZipInfo("linked")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    invalid = {"traversal": "../escape", "absolute": "/escape", "symlink": link, "windows": "C:\\example\\escape"}
    entries = [("llama-server.exe", b"binary")]
    if fault in invalid:
        entries.append((invalid[fault], b"bad"))
    payload, release = runtime_package(entries)
    if fault == "size":
        payload += b"excess"
    if fault == "hash":
        payload = bytes(len(payload))
    if fault == "url":
        release = replace(release, url="https://example.org/llama.zip")
    if fault == "todo":
        release = replace(release, sha256="TODO")
    calls = []

    def download(url):
        calls.append(url)
        return io.BytesIO(payload)

    with pytest.raises(LabError):
        install_runtime(tmp_path, release, download, host(disk=0 if fault == "disk" else 10**10))
    assert not (tmp_path / "runtimes" / "llama.cpp" / "b7000-cpu").exists()
    if fault in {"disk", "url", "todo"}:
        assert not calls


def test_runtime_manifest_variant_selection():
    from cognia.lab.engines.runtime_bundle import read_bundles, select_bundle

    def gpu(backend):
        return GpuInfo(index=0, name="fixture", backend=backend, vram_total_bytes=2048, vram_free_bytes=1024)

    bundles = read_bundles()
    assert set(bundles) == {"cpu", "cuda13", "vulkan"}
    assert {bundle.release.tag for bundle in bundles.values()} == {"b13171"}
    assert select_bundle(host(), bundles).release.variant == "cpu"
    assert select_bundle(host(gpus=(gpu("vulkan"),)), bundles).release.variant == "vulkan"

    cuda_host = host(gpus=(gpu("cuda"),))
    assert select_bundle(cuda_host, bundles).release.variant == "cpu"
    cuda12 = cuda_host.model_copy(update={"engines": {"cuda": "12.8"}})
    assert select_bundle(cuda12, bundles).release.variant == "cpu"
    cuda13 = cuda_host.model_copy(update={"engines": {"cuda": "13.5"}})
    assert select_bundle(cuda13, bundles).release.variant == "cuda13"


def test_ui18_transformers_refuses_bin_only_and_unregistered_shards(tmp_path):
    from cognia.lab.engines.transformers_engine import TransformersEngine

    engine = TransformersEngine(tmp_path, host=host)
    assert engine.compatibility([file("config.json"), file("pytorch_model.bin")], {}).status == "UNSUPPORTED"
    assert engine.compatibility([file("config.json"), file("model-00002-of-00002.safetensors")], {}).status == "UNSUPPORTED"
    profile, artifact = model_fixture(tmp_path / "model", ("config.json", "model.safetensors"), engine="transformers")
    (Path(artifact.local_dir) / "pytorch_model.bin").touch()
    with pytest.raises(LabError, match="UNSUPPORTED"):
        engine.load(profile, artifact)


def test_ui19_transformers_blocks_before_backend_load_and_chooses_device(tmp_path):
    from cognia.lab.engines.transformers_engine import TransformersEngine

    profile, artifact = model_fixture(tmp_path / "model", ("config.json", "model.safetensors"), engine="transformers")
    engine = TransformersEngine(tmp_path, host=lambda: host(ram=1))
    with pytest.raises(LabError, match="INSUFFICIENT_MEMORY"):
        engine.load(profile, artifact)
    gpu = GpuInfo(index=1, name="fixture", backend="cuda", vram_total_bytes=10**10, vram_free_bytes=10**10)
    request = engine.estimate(list(artifact.files), profile, host(gpus=(gpu,)))
    assert request.vram_bytes > 0 and request.gpu_exclusive
    request = engine.estimate(list(artifact.files), profile, host(gpus=(gpu.model_copy(update={"vram_free_bytes": 1}),)))
    assert request.vram_bytes == 0


@pytest.mark.parametrize("stage", ["load", "generate", "embed"])
@pytest.mark.parametrize("cuda", [False, True], ids=["memory", "cuda_oom"])
def test_ui19_review_3_6_transformers_device_and_retryable_oom(tmp_path, monkeypatch, stage, cuda):
    from contextlib import contextmanager, nullcontext
    from queue import Empty
    from cognia.lab.engines.transformers_engine import TransformersEngine

    class CudaOOM(RuntimeError):
        pass

    class Streamer:
        def __init__(self, *args, **kwargs):
            pass

        def __next__(self):
            raise Empty

    device = "cuda:1" if cuda else "cpu"
    placements, cleaned = [], []
    fail = stage

    def exhaust_memory(operation):
        if fail == operation:
            raise CudaOOM("fixture") if cuda else MemoryError("fixture")

    class Model:
        def to(self, selected):
            placements.append(selected)
            exhaust_memory("load")
            return self

        def eval(self):
            return self

        def generate(self, **kwargs):
            exhaust_memory("generate")

        def __call__(self, **kwargs):
            exhaust_memory("embed")

    class Tokenizer:
        chat_template = None

        def __call__(self, *args, **kwargs):
            return SimpleNamespace(to=lambda selected: {"input_ids": SimpleNamespace(shape=(1, 3))})

    def loader(factory):
        return SimpleNamespace(from_pretrained=lambda *args, **kwargs: factory())

    @contextmanager
    def selected_device(selected):
        assert selected == device
        yield

    transformers = SimpleNamespace(
        AutoConfig=loader(object), AutoTokenizer=loader(Tokenizer), AutoModel=loader(Model),
        AutoModelForCausalLM=loader(Model), TextIteratorStreamer=Streamer,
        StoppingCriteria=object, StoppingCriteriaList=list,
    )
    torch = SimpleNamespace(inference_mode=nullcontext, cuda=SimpleNamespace(
        OutOfMemoryError=CudaOOM, device=selected_device,
        empty_cache=lambda: cleaned.append(device),
    ))
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "torch", torch)
    profile, artifact = model_fixture(tmp_path / "model", ("config.json", "model.safetensors"),
                                      engine="transformers", task="embedding" if stage == "embed" else "chat")
    (Path(artifact.local_dir) / "config.json").write_text('{"model_type":"llama"}')
    gpu = GpuInfo(index=1, name="fixture", backend="cuda", vram_total_bytes=10**10,
                  vram_free_bytes=10**10 if cuda else 1)
    engine = TransformersEngine(tmp_path, host=lambda: host(gpus=(gpu,)))
    loaded = None
    try:
        if stage == "load":
            with pytest.raises(LabError) as failure:
                engine.load(profile, artifact)
            info = failure.value.info
            fail = None
            loaded = engine.load(profile, artifact)
        else:
            loaded = engine.load(profile, artifact)
            if stage == "generate":
                events = list(engine.generate(loaded, [], profile.params, Cancel()))
                assert [event.type for event in events] == ["error"]
                info = events[0].error
            else:
                with pytest.raises(LabError) as failure:
                    engine.embed(loaded, ["fixture"])
                info = failure.value.info
        assert info is not None
        assert (info.code, info.retryable) == ("INSUFFICIENT_VRAM" if cuda else "INSUFFICIENT_MEMORY", True)
        assert cleaned == ([device] if cuda else [])
        assert loaded.device == device
        assert placements == [device] * (2 if stage == "load" else 1)
    finally:
        if loaded is not None:
            engine.unload(loaded)


def test_ui18_transformers_refuses_index_paths_outside_the_artifact(tmp_path):
    from cognia.lab.engines.transformers_engine import TransformersEngine

    names = ("config.json", "model.safetensors.index.json", "model-00001-of-00001.safetensors")
    profile, artifact = model_fixture(tmp_path / "model", names, engine="transformers")
    root = Path(artifact.local_dir)
    (root / names[0]).write_text('{"model_type":"llama"}')
    (root / names[1]).write_text('{"weight_map":{"weight":"../other.safetensors"}}')
    with pytest.raises(LabError, match="UNSAFE_PATH"):
        TransformersEngine(tmp_path, host=host).load(profile, artifact)


@pytest.mark.parametrize("pooling,expected", [("mean", [[3.0]]), ("cls", [[2.0]])])
def test_ui05_transformers_pooling_uses_mask_or_card_cls(tmp_path, monkeypatch, pooling, expected):
    from contextlib import nullcontext
    from cognia.lab.engines.transformers_engine import TransformersEngine

    class Vector:
        def __init__(self, value):
            self.value = value

        def __truediv__(self, other):
            return Vector(self.value / other.value)

        def clamp(self, *, min):
            return Vector(max(self.value, min))

        def detach(self):
            return self

        def cpu(self):
            return self

        def tolist(self):
            return [[self.value]]

    class Sequence:
        def __init__(self, values):
            self.values = values

        def unsqueeze(self, dim):
            assert dim == -1
            return self

        def __getitem__(self, index):
            assert index == (slice(None), 0)
            return Vector(self.values[0])

        def __mul__(self, mask):
            return Sequence([x * y for x, y in zip(self.values, mask.values)])

        def sum(self, dim):
            assert dim == 1
            return Vector(sum(self.values))

    class Model:
        def to(self, device):
            return self

        def eval(self):
            return self

        def __call__(self, **kwargs):
            return SimpleNamespace(last_hidden_state=Sequence([2.0, 4.0, 99.0]))

    tokenizer = lambda *args, **kwargs: SimpleNamespace(to=lambda device: {"attention_mask": Sequence([1, 1, 0])})
    transformers = SimpleNamespace(
        AutoConfig=SimpleNamespace(from_pretrained=lambda *args, **kwargs: object()),
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *args, **kwargs: tokenizer),
        AutoModel=SimpleNamespace(from_pretrained=lambda *args, **kwargs: Model()),
    )
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext))
    profile, artifact = model_fixture(tmp_path / "model", ("config.json", "model.safetensors"),
                                      engine="transformers", task="embedding")
    (Path(artifact.local_dir) / "config.json").write_text('{"model_type":"bert"}')
    engine = TransformersEngine(tmp_path, host=host, card_for=lambda artifact: {"pooling": pooling})
    loaded = engine.load(profile, artifact)
    try:
        assert engine.embed(loaded, ["fixture"]) == expected
    finally:
        engine.unload(loaded)


def test_ui06_transformers_worker_stops_and_fences_late_output(tmp_path, monkeypatch):
    import queue
    import weakref
    from contextlib import nullcontext
    from cognia.lab.engines.transformers_engine import TransformersEngine

    class Streamer:
        def __init__(self, tokenizer, *, timeout, **kwargs):
            self.queue = queue.Queue()
            self.timeout = timeout

        def __iter__(self):
            return self

        def __next__(self):
            value = self.queue.get(timeout=self.timeout)
            if value is None:
                raise StopIteration
            return value

    class Tokenizer:
        def apply_chat_template(self, *args, **kwargs):
            return "prompt"

        def __call__(self, *args, **kwargs):
            return SimpleNamespace(to=lambda device: {"input_ids": SimpleNamespace(shape=(1, 3))})

    waiting, stopped, cancel = threading.Event(), threading.Event(), Cancel()
    model_refs = []

    class Model:
        def to(self, device):
            return self

        def eval(self):
            return self

        def generate(self, streamer, stopping_criteria, **kwargs):
            streamer.queue.put("first")
            waiting.set()
            assert cancel.event.wait(3)
            if stopping_criteria[0](None, None):
                stopped.set()
            streamer.queue.put("late")
            streamer.queue.put(None)

    def model_loader(path, **kwargs):
        assert kwargs["trust_remote_code"] is False and kwargs["use_safetensors"] is True
        assert kwargs["local_files_only"] is True
        model = Model()
        model_refs.append(weakref.ref(model))
        return model

    transformers = SimpleNamespace(
        AutoConfig=SimpleNamespace(from_pretrained=lambda *args, **kwargs: object()),
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *args, **kwargs: Tokenizer()),
        AutoModelForCausalLM=SimpleNamespace(from_pretrained=model_loader),
        TextIteratorStreamer=Streamer, StoppingCriteria=object, StoppingCriteriaList=list,
    )
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext))
    profile, artifact = model_fixture(tmp_path / "model", ("config.json", "model.safetensors"), engine="transformers")
    (Path(artifact.local_dir) / "config.json").write_text(json.dumps({"model_type": "llama"}))
    engine = TransformersEngine(tmp_path, host=host)
    loaded = engine.load(profile, artifact)
    stream = engine.generate(loaded, [ChatMessage(role="user", content="hi")], profile.params, cancel)
    assert next(stream).text == "first"
    assert waiting.wait(3)
    cancel.event.set()
    engine.unload(loaded)
    try:
        assert model_refs[0]() is None
        assert list(stream) == [] and stopped.is_set()
    finally:
        stream.close()


@pytest.mark.live
def test_ui05_llama_live_binary_and_model():
    from cognia.lab.engines.llamacpp import LlamaCppEngine

    binary, model = os.environ.get("COGNIA_LLAMA_SERVER"), os.environ.get("COGNIA_LLAMA_MODEL")
    if not binary:
        pytest.skip("set COGNIA_LLAMA_SERVER to an installed local binary")
    executable = Path(binary).resolve(strict=True)
    if not model:
        subprocess.run([str(executable), "--version"], cwd=executable.parent, shell=False,
                       capture_output=True, check=True, timeout=15)
        return
    path = Path(model).resolve(strict=True)
    weights = [path] if "-of-" not in path.name else sorted(path.parent.glob(path.name.split("-of-")[0][:-5] + "*-of-*.gguf"))
    artifact = InstalledArtifact(artifact_id="artifact", plan_digest="live", installed_at="now", verified="local",
                                 local_dir=str(path.parent), files=tuple(file(p.name, p.stat().st_size) for p in weights),
                                 repo=PinnedRepo(kind="model", repo_id="test/local", commit="0" * 40))
    profile = ModelProfile(profile_id="live", artifact_id="artifact", engine="llama.cpp", entry_file=path.name,
                           context_tokens=512)
    engine = LlamaCppEngine(path.parent.parent, executable, "live")
    loaded = engine.load(profile, artifact)
    try:
        params = profile.params.model_copy(update={"max_tokens": 8})
        events = list(engine.generate(loaded, [ChatMessage(role="user", content="Say hello.")], params, Cancel()))
        assert any(e.type == "delta" for e in events) and events[-1].type == "done"
        assert any(e.type == "usage" and e.usage for e in events)
    finally:
        engine.unload(loaded)

@pytest.mark.live
def test_ui05_transformers_live_local_model():
    from cognia.lab.engines.transformers_engine import TransformersEngine

    model = os.environ.get("COGNIA_TRANSFORMERS_MODEL")
    if not model:
        pytest.skip("set COGNIA_TRANSFORMERS_MODEL to a registered local safetensors model")
    root = Path(model).resolve(strict=True)
    artifact = InstalledArtifact(artifact_id="artifact", plan_digest="live", installed_at="now", verified="local",
                                 local_dir=str(root), files=tuple(file(p.relative_to(root).as_posix(), p.stat().st_size)
                                                                  for p in root.rglob("*") if p.is_file()),
                                 repo=PinnedRepo(kind="model", repo_id="test/local", commit="0" * 40))
    profile = ModelProfile(profile_id="live", artifact_id="artifact", engine="transformers", context_tokens=512)
    engine = TransformersEngine(root.parent)
    loaded = engine.load(profile, artifact)
    try:
        params = profile.params.model_copy(update={"max_tokens": 8})
        events = list(engine.generate(loaded, [ChatMessage(role="user", content="Say hello.")], params, Cancel()))
        assert any(e.type == "delta" for e in events) and events[-1].type == "done"
    finally:
        engine.unload(loaded)
