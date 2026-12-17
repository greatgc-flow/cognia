"""Offline transformers adapter for registered safetensors artifacts."""

import json
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from queue import Empty
from threading import Event, Lock, Thread
from time import monotonic
from traceback import clear_frames
from typing import Any
from uuid import uuid4

from cognia.contracts.lab import (
    CancelToken, ChatMessage, Compatibility, EngineId, GenerateEvent, GpuInfo, HostCapabilities,
    InstalledArtifact, LabError, LoadedModel, ModelProfile, PlannedFile, ResourceRequest, SamplingParams,
)

from ._common import artifact_path, error, installed_file, local_host, relative_path, require_ram, shard_groups, under_root

_LOCAL = {"local_files_only": True, "trust_remote_code": False}
_WEIGHTS = "model.safetensors"
_INDEX = "model.safetensors.index.json"
_RNG_LOCK = Lock()


def _oom_types(torch: Any) -> tuple[type[Exception], ...]:
    cuda_oom = getattr(getattr(torch, "cuda", None), "OutOfMemoryError", None)
    return (MemoryError, cuda_oom) if cuda_oom is not None else (MemoryError,)


def _oom_error(torch: Any, device: str, stage: str, *, cuda_oom: bool) -> LabError:
    if device.startswith("cuda:"):
        with suppress(OSError, RuntimeError, MemoryError):
            with torch.cuda.device(device):
                torch.cuda.empty_cache()
    if cuda_oom:
        return error("INSUFFICIENT_VRAM", stage, "The transformers runtime exhausted CUDA memory.", retryable=True)
    return error("INSUFFICIENT_MEMORY", stage, "The transformers runtime exhausted system memory.", retryable=True)


@contextmanager
def _map_oom(torch: Any, device: str, stage: str) -> Iterator[None]:
    try:
        yield
    except _oom_types(torch) as exc:
        cuda_oom = not isinstance(exc, MemoryError)
        if exc.__traceback__ is not None:
            clear_frames(exc.__traceback__)
    else:
        return
    raise _oom_error(torch, device, stage, cuda_oom=cuda_oom)


def _document(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(document, dict):
            return document
    except (OSError, ValueError):
        pass
    raise error("UNSUPPORTED", "load", "The registered model metadata is invalid.")


def _cuda_gpus(torch: Any) -> tuple[GpuInfo, ...]:
    if not torch.cuda.is_available():
        return ()
    gpus = []
    for index in range(torch.cuda.device_count()):
        try:
            free, total = torch.cuda.mem_get_info(index)
        except _oom_types(torch):
            raise
        except RuntimeError:
            continue
        gpus.append(GpuInfo(index=index, name=torch.cuda.get_device_name(index), backend="cuda",
                            vram_total_bytes=total, vram_free_bytes=free))
    return tuple(gpus)


def _memory(files: list[PlannedFile], profile: ModelProfile) -> int:
    weights = sum(item.size for item in files if item.path.endswith(".safetensors"))
    # Include all expert weights, dtype conversion and staging, workspace and context buffers.
    return weights * 2 + (256 << 20) + profile.context_tokens * (512 << 10)


def _cuda_device(host: HostCapabilities, needed: int) -> GpuInfo | None:
    fitting = [gpu for gpu in host.gpus if gpu.backend == "cuda" and gpu.vram_free_bytes is not None
               and gpu.vram_free_bytes >= needed]
    return max(fitting, key=lambda gpu: gpu.vram_free_bytes or 0, default=None)


def _raise_walk_error(exc: OSError) -> None:
    raise exc


def _validate_artifact(directory: Path, files: list[PlannedFile]) -> dict[str, Path]:
    paths = {item.path: installed_file(directory, item.path) for item in files}
    try:
        for parent, directories, names in directory.walk(on_error=_raise_walk_error):
            for name in (*directories, *names):
                path = under_root(directory, parent / name)
                if path.is_dir():
                    continue
                if path.suffix.lower() == ".bin" or name == "adapter_config.json":
                    raise error("UNSUPPORTED", "load", "Pickle weights and separate adapters are unsupported.")
                if not path.is_file() or path.relative_to(directory).as_posix() not in paths:
                    raise error("MISSING_ARTIFACT", "load", "The model directory contains an unregistered file.")
    except (OSError, RuntimeError, ValueError):
        raise error("UNSAFE_PATH", "load", "The model directory contains an unsafe file path.") from None

    if _INDEX in paths:
        weight_map = _document(paths[_INDEX]).get("weight_map")
        if not isinstance(weight_map, dict) or not weight_map:
            raise error("UNSUPPORTED", "load", "The safetensors index must specify its weight shards.")
        try:
            shards = {relative_path(name) for name in weight_map.values() if isinstance(name, str)}
        except ValueError:
            raise error("UNSAFE_PATH", "load", "The safetensors index contains an unsafe shard path.") from None
        if (any(not isinstance(name, str) for name in weight_map.values())
                or any(name not in paths or not name.endswith(".safetensors") for name in shards)):
            raise error("MISSING_ARTIFACT", "load", "The safetensors index refers to an unregistered weight shard.")
    return paths


def _pooling(card: dict, paths: dict[str, Path], expected: str | None = None) -> str:
    mode = card.get("pooling")
    if (mode is None or expected is not None) and "1_Pooling/config.json" in paths:
        config = _document(paths["1_Pooling/config.json"])
        modes = {key: value for key, value in config.items() if key.startswith("pooling_mode_")}
        active = [key for key, value in modes.items() if value is True]
        if expected is not None and (
            ("pooling_mode" in config and config["pooling_mode"] != expected) or (modes and not active)
        ):
            raise error("UNSUPPORTED", "load", "Pooling metadata conflicts with the embedding profile.")
        if active == ["pooling_mode_cls_token"]:
            mode = "cls"
        elif active == ["pooling_mode_mean_tokens"]:
            mode = "mean"
        elif active:
            raise error("UNSUPPORTED", "load", "The embedding artifact requires an unsupported pooling mode.")
    if expected is not None:
        if any(value is not None and value != expected for value in (mode, card.get("pooling"))):
            raise error("UNSUPPORTED", "load", "Pooling metadata conflicts with the embedding profile.")
        return expected
    if mode is None:
        return "mean"
    if mode not in ("mean", "cls"):
        raise error("UNSUPPORTED", "load", "The model card requires an unsupported pooling mode.")
    return mode


@dataclass
class _Backend:
    model: Any
    tokenizer: Any
    torch: Any
    transformers: Any


@dataclass
class _Loaded:
    backend: _Backend | None
    profile: ModelProfile
    device: str
    pooling: str
    slot: Lock = field(default_factory=Lock)
    revoked: Event = field(default_factory=Event)


class TransformersEngine:
    engine_id: EngineId = "transformers"

    def __init__(self, data_root: Path, *, host: Callable[[], HostCapabilities] | None = None,
                 card_for: Callable[[InstalledArtifact], dict] | None = None,
                 cpu_embedding: tuple[str, int] | None = None) -> None:
        self._root = data_root.resolve()
        self._host = host
        self._card_for = card_for
        self._cpu_embedding = cpu_embedding
        self._models: dict[str, _Loaded] = {}
        self._lock = Lock()

    def version(self) -> str | None:
        try:
            version("torch")
            version("safetensors")
            return version("transformers")
        except PackageNotFoundError:
            return None

    @staticmethod
    def embedding_tokenizer_issue(paths: set[str]) -> str | None:
        if "tokenizer.json" in paths:
            return None
        if "sentencepiece.bpe.model" not in paths:
            return "A registered tokenizer.json or SentencePiece model is required."
        try:
            import_module("sentencepiece")
            import_module("google.protobuf")
        except (ImportError, OSError, RuntimeError):
            return "Offline fast tokenizer conversion requires importable SentencePiece and protobuf."
        return None

    def compatibility(self, files: list[PlannedFile], card: dict) -> Compatibility:
        paths = {item.path for item in files}
        safetensors = {path for path in paths if path.endswith(".safetensors")}
        _, reasons = shard_groups(safetensors, "safetensors")
        if "config.json" not in paths:
            reasons.append("A registered transformers config.json is required.")
        if not safetensors or not paths.intersection({_WEIGHTS, _INDEX}):
            reasons.append("A canonical safetensors model or registered shard index is required.")
        if any(path.lower().endswith(".bin") for path in paths) or "adapter_config.json" in paths:
            reasons.append("Pickle weights and separate adapters are unsupported.")
        config = card.get("config")
        model_type = card.get("model_type")
        if model_type is None and isinstance(config, dict):
            model_type = config.get("model_type")
        if card.get("architecture_supported") is False or (
            model_type is not None and not self._known_architecture(model_type)
        ):
            reasons.append("The declared transformers architecture is unsupported.")
        return Compatibility(engine=self.engine_id, status="UNSUPPORTED" if reasons else "SUPPORTED",
                             reasons=tuple(reasons))

    @staticmethod
    def _known_architecture(model_type: object) -> bool:
        if not isinstance(model_type, str):
            return False
        try:
            from transformers.models.auto.configuration_auto import CONFIG_MAPPING_NAMES
        except (ImportError, OSError, RuntimeError):
            return False
        return model_type in CONFIG_MAPPING_NAMES

    def estimate(self, files: list[PlannedFile], profile: ModelProfile, host: HostCapabilities) -> ResourceRequest:
        needed = _memory(files, profile)
        gpu = _cuda_device(host, needed) if self._cpu_embedding is None else None
        return ResourceRequest(ram_bytes=needed, vram_bytes=needed if gpu else 0, gpu_exclusive=gpu is not None)

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        if profile.engine != self.engine_id or profile.entry_file is not None:
            raise error("UNSUPPORTED", "load", "The profile must select a transformers model directory.")
        directory = artifact_path(self._root, artifact, profile)
        files = list(artifact.files)
        card = self._card_for(artifact) if self._card_for is not None else {}
        compatibility = self.compatibility(files, card)
        if compatibility.status != "SUPPORTED":
            raise error("UNSUPPORTED", "load", " ".join(compatibility.reasons))
        paths = _validate_artifact(directory, files)
        actual = [item.model_copy(update={"size": max(item.size, paths[item.path].stat().st_size)})
                  for item in files if item.path.endswith(".safetensors")]
        host = self._host() if self._host is not None else local_host(self._root)
        needed = _memory(actual, profile)
        require_ram(needed, host)
        config = _document(paths["config.json"])
        if not isinstance(config.get("model_type"), str) or config.get("quantization_config") is not None:
            raise error("UNSUPPORTED", "load", "A built-in architecture and standard safetensors weights are required.")
        expected_pooling = self._cpu_embedding[0] if self._cpu_embedding else None
        pooling = _pooling(card, paths, expected_pooling) if profile.task == "embedding" else "mean"
        if self._cpu_embedding is not None:
            issue = self.embedding_tokenizer_issue(set(paths))
            if issue is not None:
                raise error("UNSUPPORTED", "load", issue)

        try:
            import torch
            import transformers
        except MemoryError:
            raise error("INSUFFICIENT_MEMORY", "load", "The transformers runtime exhausted system memory.",
                        retryable=True) from None
        except (ImportError, OSError):
            raise error("ENGINE_MISSING", "load", "The local transformers and torch runtime is unavailable.") from None

        start = monotonic()
        device = "cpu"
        try:
            if self._cpu_embedding is None:
                if self._host is None:
                    host = host.model_copy(update={"gpus": _cuda_gpus(torch)})
                gpu = _cuda_device(host, needed)
                device = f"cuda:{gpu.index}" if gpu is not None else "cpu"
            config_obj = transformers.AutoConfig.from_pretrained(str(directory), **_LOCAL)
            tokenizer_options = {"use_fast": True} if self._cpu_embedding is not None else {}
            tokenizer = transformers.AutoTokenizer.from_pretrained(str(directory), **_LOCAL, **tokenizer_options)
            loader = transformers.AutoModel if profile.task == "embedding" else transformers.AutoModelForCausalLM
            model = loader.from_pretrained(str(directory), config=config_obj, use_safetensors=True,
                                           weights_only=True, torch_dtype="auto", **_LOCAL).to(device).eval()
        except _oom_types(torch) as exc:
            cuda_oom = not isinstance(exc, MemoryError)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise error("UNSUPPORTED", "load", "The local transformers runtime could not load this configuration.") from None
        else:
            model_view = LoadedModel(handle=uuid4().hex, profile_id=profile.profile_id, engine=self.engine_id,
                                     device=device, measured={"load_s": monotonic() - start})
            with self._lock:
                self._models[model_view.handle] = _Loaded(_Backend(model, tokenizer, torch, transformers),
                                                          profile, device, pooling)
            return model_view
        raise _oom_error(torch, device, "load", cuda_oom=cuda_oom)

    def _acquire(self, model: LoadedModel, task: str) -> _Loaded:
        with self._lock:
            state = self._models.get(model.handle)
            if model.engine != self.engine_id or state is None or state.revoked.is_set():
                raise error("MISSING_ARTIFACT", task, "The transformers model is no longer loaded.")
            if state.profile.task != task:
                raise error("UNSUPPORTED", task, "The loaded model uses a different task.")
            if not state.slot.acquire(blocking=False):
                raise error("BUSY", task, "The transformers model is in use.", retryable=True)
            return state

    def _run_generation(self, state: _Loaded, messages: list[ChatMessage],
                        params: SamplingParams, stopped: Callable[[], bool], streamer: Any) -> None:
        backend = state.backend
        assert backend is not None

        class Stop(backend.transformers.StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):
                return stopped()

        tokenizer, torch = backend.tokenizer, backend.torch
        if getattr(tokenizer, "chat_template", True):
            prompt = tokenizer.apply_chat_template([item.model_dump() for item in messages],
                                                   tokenize=False, add_generation_prompt=True)
            add_special_tokens = False
        else:
            prompt = "\n".join(f"{item.role}: {item.content}" for item in messages) + "\nassistant:"
            add_special_tokens = True
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=add_special_tokens).to(state.device)
        remaining = state.profile.context_tokens - inputs["input_ids"].shape[-1]
        if remaining <= 0:
            raise error("BAD_REQUEST", "generate", "The prompt exceeds the loaded context.")
        options = {"max_new_tokens": min(params.max_tokens, remaining), "do_sample": params.temperature > 0}
        if options["do_sample"]:
            options.update(temperature=params.temperature, top_p=params.top_p)
        criteria = backend.transformers.StoppingCriteriaList([Stop()])
        cuda = state.device.startswith("cuda:")
        cuda_devices = [int(state.device[5:])] if cuda else []
        with _RNG_LOCK, torch.inference_mode():
            if stopped():
                return
            rng = torch.random.fork_rng(devices=cuda_devices) if params.seed is not None else nullcontext()
            with rng:
                if params.seed is not None:
                    torch.random.default_generator.manual_seed(params.seed)
                    if cuda:
                        with torch.cuda.device(state.device):
                            torch.cuda.manual_seed(params.seed)
                backend.model.generate(**inputs, **options, streamer=streamer, stopping_criteria=criteria)

    @staticmethod
    def _streamer(state: _Loaded) -> Any:
        backend = state.backend
        assert backend is not None
        return backend.transformers.TextIteratorStreamer(backend.tokenizer, skip_prompt=True,
                                                          skip_special_tokens=True, timeout=0.05)

    def generate(self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams,
                 cancel: CancelToken) -> Iterator[GenerateEvent]:
        if cancel.cancelled():
            return
        state = self._acquire(model, "chat")
        assert state.backend is not None
        torch = state.backend.torch
        stop, completed = Event(), Event()
        failures = []
        worker = None
        seq = 0

        def stopped() -> bool:
            return stop.is_set() or state.revoked.is_set() or cancel.cancelled()

        def run() -> None:
            try:
                if not stopped():
                    with _map_oom(torch, state.device, "generate"):
                        self._run_generation(state, messages, params, stopped, streamer)
            except LabError as exc:
                failures.append(exc.info)
            except Exception:
                failures.append(error("INTERNAL", "generate", "The transformers worker could not generate output.").info)
            finally:
                completed.set()
                state.slot.release()

        try:
            streamer = self._streamer(state)
            worker = Thread(target=run, daemon=True)
            worker.start()
            while not stopped():
                try:
                    text = next(streamer)
                except Empty:
                    if completed.is_set():
                        break
                    continue
                except StopIteration:
                    break
                if text and not stopped():
                    yield GenerateEvent(seq=seq, type="delta", text=text)
                    seq += 1
            worker.join()
            if not stopped():
                if failures:
                    yield GenerateEvent(seq=seq, type="error", error=failures[0])
                else:
                    yield GenerateEvent(seq=seq, type="done")
        except _oom_types(torch) as exc:
            cuda_oom = not isinstance(exc, MemoryError)
        else:
            return
        finally:
            stop.set()
            if worker is not None and worker.ident is not None:
                worker.join()
            else:
                state.slot.release()
        if not (cancel.cancelled() or state.revoked.is_set()):
            yield GenerateEvent(seq=seq, type="error", error=_oom_error(
                torch, state.device, "generate", cuda_oom=cuda_oom).info)

    def embed(self, model: LoadedModel, texts: list[str]) -> list[list[float]]:
        state = self._acquire(model, "embedding")
        backend = state.backend
        assert backend is not None
        try:
            if not texts:
                return []
            with _map_oom(backend.torch, state.device, "embed"):
                values = self._embedding_vectors(backend, state, texts)
                if self._cpu_embedding is not None:
                    dimensions = self._cpu_embedding[1]
                    normalized = []
                    for vector in values:
                        norm = math.hypot(*vector)
                        if len(vector) != dimensions or not math.isfinite(norm) or norm == 0:
                            raise error("INTEGRITY_FAILED", "embed", "The embedding vector is invalid.")
                        normalized.append([value / norm for value in vector])
                    values = normalized
            if state.revoked.is_set():
                raise error("CANCELLED", "embed", "The model was unloaded.")
            return values
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise error("INTERNAL", "embed", "The transformers runtime could not produce embeddings.") from None
        finally:
            state.slot.release()

    @staticmethod
    def _embedding_vectors(backend: _Backend, state: _Loaded, texts: list[str]) -> list[list[float]]:
        with backend.torch.inference_mode():
            inputs = backend.tokenizer(texts, padding=True, truncation=True, return_tensors="pt",
                                       max_length=state.profile.context_tokens).to(state.device)
            hidden = backend.model(**inputs).last_hidden_state
            if state.pooling == "cls":
                pooled = hidden[:, 0]
            else:
                mask = inputs["attention_mask"].unsqueeze(-1)
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            return pooled.detach().cpu().tolist()

    def unload(self, model: LoadedModel) -> None:
        if model.engine != self.engine_id:
            return
        with self._lock:
            state = self._models.get(model.handle)
            if state is None:
                return
            state.revoked.set()
        with state.slot:
            backend = state.backend
            state.backend = None
            if backend is not None and state.device.startswith("cuda:"):
                torch = backend.torch
                del backend
                with torch.cuda.device(state.device):
                    torch.cuda.empty_cache()
        with self._lock:
            self._models.pop(model.handle, None)
