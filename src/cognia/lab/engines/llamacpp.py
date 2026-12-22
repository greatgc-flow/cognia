"""Local llama-server adapter for GGUF chat and embeddings."""

import http.client
import json
import math
import os
import secrets
import signal
import socket
import subprocess
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic, sleep
from typing import Protocol, cast
from uuid import uuid4

import psutil

from cognia.contracts.lab import (
    CancelToken, ChatMessage, Compatibility, EngineId, GenerateEvent, HostCapabilities,
    InstalledArtifact, LoadedModel, ModelProfile, PlannedFile, ResourceRequest, SamplingParams,
)

from ._common import (
    artifact_path, error, gguf_need, installed_file, kv_shape, local_host, relative_path, require_ram,
    requires_projector, shard_groups,
)
from .llamacpp_dist import Variant

_LOOPBACK = "127.0.0.1"
_START_ATTEMPTS = 3
_GGUF_ARCHITECTURES = frozenset("""
    bert bloom chatglm command-r deepseek deepseek2 distilbert falcon gpt2 gptj gptneox
    gemma gemma2 gemma3 gemma3n granite granite-moe internlm2 llama llama4 mamba
    minicpm minicpm3 mistral3 mixtral mpt neo-bert nomic-bert olmo olmo2 olmoe
    phi2 phi3 plamo qwen qwen2 qwen2moe qwen2vl qwen3 qwen3moe qwen3vl qwen3vlmoe
    rwkv6 rwkv7 smollm3 stablelm t5 t5encoder xlm-roberta
""".split())
_TIMINGS = {"prompt_n": "prompt_tokens", "predicted_n": "completion_tokens",
            "predicted_per_second": "tok_per_s", "prompt_ms": "prompt_ms",
            "predicted_ms": "completion_ms"}


class ServerProcess(Protocol):
    pid: int

    def poll(self) -> int | None: ...


class _EarlyServerExit(OSError):
    pass


class ServerHTTP(Protocol):
    def request(self, port: int, method: str, path: str, *, api_key: str, body: dict | None = None,
                timeout: float = 60) -> dict: ...

    def stream(self, port: int, path: str, body: dict,
               register_close: Callable[[Callable[[], None]], None], *, api_key: str) -> Iterator[bytes]: ...


class LoopbackHTTP:
    def request(self, port: int, method: str, path: str, *, api_key: str, body: dict | None = None,
                timeout: float = 60) -> dict:
        connection = http.client.HTTPConnection(_LOOPBACK, port, timeout=timeout)
        try:
            connection.request(method, path, json.dumps(body) if body is not None else None,
                               {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise OSError("llama-server request failed")
                return json.load(response)
        finally:
            connection.close()

    def stream(self, port: int, path: str, body: dict,
               register_close: Callable[[Callable[[], None]], None], *, api_key: str) -> Iterator[bytes]:
        connection = http.client.HTTPConnection(_LOOPBACK, port, timeout=120)
        try:
            connection.connect()
            server_socket = connection.sock
            if server_socket is None:
                raise OSError("llama-server connection has no socket")

            def abort() -> None:
                # shutdown also interrupts a read blocked in HTTPResponse's socket file.
                with suppress(OSError):
                    server_socket.shutdown(socket.SHUT_RDWR)

            register_close(abort)
            connection.request("POST", path, json.dumps(body),
                               {"Content-Type": "application/json", "Accept": "text/event-stream",
                                "Authorization": f"Bearer {api_key}"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise OSError("llama-server generation failed")
                yield from response
        finally:
            connection.close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((_LOOPBACK, 0))
        return listener.getsockname()[1]


def _launch(argv: list[str], api_key: str) -> ServerProcess:
    # Retain the child handle for poll(). Suppress server logs that may expose input.
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("LLAMA_")
                   and key.upper() not in {"HF_TOKEN", "HF_HUB_TOKEN", "HUGGING_FACE_HUB_TOKEN"}}
    environment["LLAMA_API_KEY"] = api_key
    if os.name == "nt":
        from ._windows_job import launch_windows

        return launch_windows(argv, environment)
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, shell=False, env=environment, cwd=Path(argv[0]).parent,
                            start_new_session=True)


def _terminate(process: ServerProcess) -> None:
    if os.name == "nt":
        from ._windows_job import WindowsServerProcess

        cast(WindowsServerProcess, process).stop()
        return
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        cast(subprocess.Popen, process).wait(timeout=3)
    except subprocess.TimeoutExpired:
        raise OSError("llama-server process did not exit") from None


def _rss(pid: int) -> int | None:
    try:
        return psutil.Process(pid).memory_info().rss
    except (OSError, psutil.Error):
        return None


def _sse_data(lines: Iterable[bytes]) -> Iterator[str]:
    data = []
    for line in lines:
        line = line.rstrip(b"\r\n")
        if not line:
            if data:
                yield b"\n".join(data).decode("utf-8")
                data.clear()
        elif line == b"data" or line.startswith(b"data:"):
            value = line[5:]
            data.append(value[1:] if value.startswith(b" ") else value)


def _gguf_files(files: list[PlannedFile]) -> tuple[set[str], set[str]]:
    weights, projectors = set(), set()
    for item in files:
        name = Path(item.path).name.lower()
        if name.endswith(".gguf"):
            (projectors if name.startswith("mmproj") else weights).add(item.path)
    return weights, projectors


@dataclass
class _Server:
    process: ServerProcess
    port: int
    task: str
    api_key: str = field(repr=False)
    slot: Lock = field(default_factory=Lock)
    unload_lock: Lock = field(default_factory=Lock)
    revoked: Event = field(default_factory=Event)


class LlamaCppEngine:
    engine_id: EngineId = "llama.cpp"

    def __init__(self, data_root: Path, executable: Path, version: str, *, variant: Variant = "cpu",
                 http: ServerHTTP | None = None, launcher: Callable[[list[str], str], ServerProcess] = _launch,
                 terminate: Callable[[ServerProcess], None] = _terminate, rss: Callable[[int], int | None] = _rss,
                 host: Callable[[], HostCapabilities] | None = None, port: Callable[[], int] = _free_port,
                 card_for: Callable[[InstalledArtifact], dict] | None = None,
                 ready_timeout: float = 120) -> None:
        self._root = data_root.resolve()
        # The executable is operator configuration supplied by the verified installer.
        self._binary = executable.resolve()
        self._version = version
        self._variant = variant
        self._http = http if http is not None else LoopbackHTTP()
        self._launch, self._terminate, self._rss = launcher, terminate, rss
        self._host = host if host is not None else lambda: local_host(self._root)
        self._card_for = card_for
        self._port = port
        self._ready_timeout = ready_timeout
        self._servers: dict[str, _Server] = {}
        self._lock = Lock()

    def version(self) -> str | None:
        return self._version if self._binary.is_file() else None

    def compatibility(self, files: list[PlannedFile], card: dict) -> Compatibility:
        weights, projectors = _gguf_files(files)
        entries, reasons = shard_groups(weights, "gguf")
        if not entries:
            reasons.append("A complete GGUF entry file or first shard is required.")
        architecture = card.get("general.architecture")
        gguf = card.get("gguf")
        if architecture is None and isinstance(gguf, dict):
            architecture = gguf.get("architecture")
        if card.get("architecture_supported") is False or (
            architecture is not None and (not isinstance(architecture, str)
                                          or architecture.lower() not in _GGUF_ARCHITECTURES)
        ):
            reasons.append("The declared GGUF architecture is unsupported.")
        required = card.get("mmproj")
        if (isinstance(required, str) and required not in projectors
                or (required is True or requires_projector(card)) and not projectors):
            reasons.append("The required mmproj GGUF auxiliary file is missing.")
        if len(projectors) > 1:
            reasons.append("The artifact must contain a single selected mmproj GGUF auxiliary file.")
        if reasons:
            return Compatibility(engine=self.engine_id, status="UNSUPPORTED", reasons=tuple(reasons))
        notes = (f"The mmproj GGUF auxiliary file {next(iter(projectors))} is present.",) if projectors else ()
        return Compatibility(engine=self.engine_id, status="SUPPORTED", reasons=notes)

    def _gpu_requested(self, profile: ModelProfile) -> bool:
        return profile.gpu_layers != 0 and (self._variant != "cpu" or profile.gpu_layers is not None)

    def _request(self, files: list[PlannedFile], profile: ModelProfile,
                 shape: tuple[int, int] | None) -> ResourceRequest:
        weight_names, projector_names = _gguf_files(files)
        weights = sum(item.size for item in files if item.path in weight_names)
        projector = sum(item.size for item in files if item.path in projector_names)
        gpu = self._gpu_requested(profile)
        ram, vram = gguf_need(weights, projector, profile.context_tokens, profile.gpu_layers, gpu, shape)
        return ResourceRequest(ram_bytes=ram, vram_bytes=vram, gpu_exclusive=gpu)

    def estimate(self, files: list[PlannedFile], profile: ModelProfile, host: HostCapabilities) -> ResourceRequest:
        return self._request(files, profile, None)

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        if profile.engine != self.engine_id or profile.entry_file is None:
            raise error("UNSUPPORTED", "load", "The profile must select a llama.cpp GGUF entry.")
        try:
            entry = relative_path(profile.entry_file)
        except ValueError:
            raise error("UNSAFE_PATH", "load", "The GGUF entry path is unsafe.") from None
        directory = artifact_path(self._root, artifact, profile)
        files = list(artifact.files)
        card = self._card_for(artifact) if self._card_for is not None else {}
        compatibility = self.compatibility(files, card)
        if compatibility.status != "SUPPORTED":
            raise error("UNSUPPORTED", "load", " ".join(compatibility.reasons))
        weights, projectors = _gguf_files(files)
        families, _ = shard_groups(weights, "gguf")
        if entry not in families:
            raise error("UNSUPPORTED", "load", "Select a registered GGUF entry file or the first shard.")
        paths = {name: installed_file(directory, name) for name in (*families[entry], *projectors)}
        actual = [item.model_copy(update={"size": max(item.size, paths[item.path].stat().st_size)})
                  for item in files if item.path in paths]
        if self.version() is None:
            raise error("ENGINE_MISSING", "load", "The pinned llama-server executable is missing.")
        host = self._host()
        request = self._request(actual, profile, kv_shape(paths[entry]))
        require_ram(request.ram_bytes, host)
        layers = 0
        device_args = ["--device", "none"]
        device = "cpu"
        if request.gpu_exclusive:
            if self._variant == "cpu":
                raise error("UNSUPPORTED", "load", "This llama.cpp runtime variant supports CPU placement only.")
            backend = "cuda" if self._variant.startswith("cuda") else "vulkan"
            eligible = [gpu for gpu in host.gpus if gpu.backend == backend
                        and gpu.vram_free_bytes is not None and gpu.vram_free_bytes >= request.vram_bytes]
            if not eligible:
                raise error("INSUFFICIENT_VRAM", "load", "The model estimate exceeds available VRAM.", retryable=True)
            index = eligible[0].index
            layers = profile.gpu_layers if profile.gpu_layers is not None else 999
            device_args = ["--device", f"{'CUDA' if backend == 'cuda' else 'Vulkan'}{index}",
                           "--split-mode", "none"]
            device = f"{backend}:{index}+cpu"

        start = monotonic()
        api_key = secrets.token_urlsafe(32)
        process = None
        try:
            argv = ["--model", str(paths[entry]), "-c", str(profile.context_tokens),
                    "-ngl", str(layers), "--jinja", "--parallel", "1", *device_args]
            if projectors:
                argv.extend(("--mmproj", str(paths[next(iter(projectors))])))
            if profile.task == "embedding":
                argv.append("--embedding")
            for attempt in range(_START_ATTEMPTS):
                port = self._port()
                process = self._launch([str(self._binary), "--host", _LOOPBACK, "--port", str(port), *argv], api_key)
                try:
                    self._wait_ready(process, port, api_key)
                except _EarlyServerExit:
                    if attempt + 1 == _START_ATTEMPTS:
                        raise
                    previous, process = process, None
                    self._stop_failed_start(previous)
                else:
                    break
            measured = {"load_s": monotonic() - start}
            rss = self._rss(process.pid)
            if rss is not None:
                measured["ram_bytes"] = float(rss)
            loaded = LoadedModel(handle=uuid4().hex, profile_id=profile.profile_id,
                                 engine=self.engine_id, device=device, measured=measured)
        except (OSError, RuntimeError, psutil.Error):
            if process is not None:
                self._stop_failed_start(process)
            raise error("UNSUPPORTED", "load", "llama-server could not load the model or become ready.", retryable=True) from None
        with self._lock:
            self._servers[loaded.handle] = _Server(process, port, profile.task, api_key)
        return loaded

    def _stop_failed_start(self, process: ServerProcess) -> None:
        try:
            self._terminate(process)
        except (OSError, psutil.Error):
            raise error("INTERNAL", "load", "llama-server failed to start and its process tree could not be stopped.") from None

    def _wait_ready(self, process: ServerProcess, port: int, api_key: str) -> None:
        deadline = monotonic() + self._ready_timeout
        while (remaining := deadline - monotonic()) > 0 and process.poll() is None:
            try:
                result = self._http.request(port, "GET", "/health", api_key=api_key, timeout=min(1.0, remaining))
                if result.get("status") == "ok" and process.poll() is None:
                    return
            except (OSError, ValueError, AttributeError, http.client.HTTPException):
                pass
            sleep(min(0.05, max(0, deadline - monotonic())))
        if process.poll() is not None:
            raise _EarlyServerExit("llama-server exited before becoming ready")
        raise OSError("llama-server never became ready")

    def _server(self, model: LoadedModel, task: str) -> _Server:
        with self._lock:
            server = self._servers.get(model.handle)
        if model.engine != self.engine_id or server is None or server.revoked.is_set():
            raise error("MISSING_ARTIFACT", task, "The llama.cpp model is no longer loaded.")
        if server.task != task:
            raise error("UNSUPPORTED", task, "The loaded model uses a different task.")
        return server

    def generate(self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams,
                 cancel: CancelToken) -> Iterator[GenerateEvent]:
        server = self._server(model, "chat")
        if cancel.cancelled():
            return
        if not server.slot.acquire(blocking=False):
            raise error("BUSY", "generate", "The llama-server slot is in use.", retryable=True)
        seq = 0
        finished = Event()
        interrupted = Event()
        close_lock = Lock()
        reader_lock = Lock()
        close_stream = None
        lines = None
        stream_closed = False

        def cancelled() -> bool:
            return interrupted.is_set() or cancel.cancelled() or server.revoked.is_set()

        def register_close(close: Callable[[], None]) -> None:
            nonlocal close_stream
            with close_lock:
                close_stream = close
                if cancelled():
                    close()

        def finish_stream() -> None:
            nonlocal stream_closed
            with reader_lock:
                if stream_closed:
                    return
                stream_closed = True
                try:
                    if lines is not None:
                        close = getattr(lines, "close", None)
                        if close is not None:
                            close()
                finally:
                    server.slot.release()

        def watch_cancellation() -> None:
            while not finished.wait(0.025):
                if cancelled():
                    interrupted.set()
                    try:
                        with close_lock:
                            if close_stream is not None:
                                close_stream()
                    finally:
                        # An abort wakes a blocked read. Wait for it before closing the iterator.
                        finish_stream()
                    return

        watcher = Thread(target=watch_cancellation, daemon=True)
        terminal = None
        finish_reason: str | None = None
        observed: dict[str, float] = {}
        try:
            watcher.start()
            body = {
                **params.model_dump(exclude_none=True),
                "stream": True,
                "timings_per_token": True,
                "messages": [item.model_dump() for item in messages],
                "chat_template_kwargs": {"enable_thinking": False},
            }
            with reader_lock:
                if cancelled():
                    return
                lines = self._http.stream(server.port, "/v1/chat/completions", body, register_close,
                                          api_key=server.api_key)
            payloads = _sse_data(lines)
            while True:
                with reader_lock:
                    if cancelled():
                        return
                    data = next(payloads, None)
                if data is None or cancelled():
                    break
                if data == "[DONE]":
                    terminal = "done"
                    break
                payload = json.loads(data)
                if "error" in payload:
                    raise ValueError("server reported generation error")
                timings = payload.get("timings") or {}
                for key, metric in _TIMINGS.items():
                    value = timings.get(key)
                    if type(value) in (int, float) and 0 <= value and math.isfinite(value):
                        observed[metric] = float(value)
                for choice in payload.get("choices") or ():
                    reason = choice.get("finish_reason")
                    if reason is not None:
                        finish_reason = reason if reason in ("stop", "length") else None
                    text =(choice.get("delta") or {}).get("content")
                    if isinstance(text, str) and text and not cancelled():
                        yield GenerateEvent(seq=seq, type="delta", text=text)
                        seq += 1
        except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
            terminal = None
        finally:
            finished.set()
            if watcher.ident is not None:
                watcher.join()
            finish_stream()
        if cancelled():
            return
        if terminal is None:
            info = error("INTERRUPTED", "generate", "The llama-server stream ended before completion.", retryable=True).info
            yield GenerateEvent(seq=seq, type="error", error=info)
            return
        rss = self._rss(server.process.pid)
        if rss is not None:
            observed["ram_bytes"] = float(rss)
        if observed and not cancelled():
            yield GenerateEvent(seq=seq, type="usage", usage=observed)
            seq += 1
        if not cancelled():
            yield GenerateEvent(seq=seq, type="done", finish_reason=finish_reason)

    def embed(self, model: LoadedModel, texts: list[str]) -> list[list[float]]:
        server = self._server(model, "embedding")
        if not texts:
            return []
        if not server.slot.acquire(blocking=False):
            raise error("BUSY", "embed", "The llama-server slot is in use.", retryable=True)
        try:
            response = self._http.request(server.port, "POST", "/v1/embeddings", api_key=server.api_key,
                                          body={"input": texts})
            ordered = sorted(response["data"], key=lambda item: item["index"])
            if [item["index"] for item in ordered] != list(range(len(texts))):
                raise ValueError("unexpected embedding indices")
            result = [[float(value) for value in item["embedding"]] for item in ordered]
            if any(not row or not all(map(math.isfinite, row)) for row in result):
                raise ValueError("invalid embeddings")
            if server.revoked.is_set():
                raise error("CANCELLED", "embed", "The model was unloaded.")
            return result
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            raise error("INTERNAL", "embed", "llama-server could not produce embeddings.", retryable=True) from None
        finally:
            server.slot.release()

    def unload(self, model: LoadedModel) -> None:
        with self._lock:
            server = self._servers.get(model.handle)
        if server is None or model.engine != self.engine_id:
            return
        with server.unload_lock:
            with self._lock:
                if model.handle not in self._servers:
                    return
            server.revoked.set()
            try:
                self._terminate(server.process)
            except (OSError, psutil.Error):
                raise error("INTERNAL", "unload", "The llama-server process tree could not be stopped.", retryable=True) from None
            with self._lock:
                self._servers.pop(model.handle, None)
