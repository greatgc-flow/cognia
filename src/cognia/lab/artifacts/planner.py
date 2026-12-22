"""Discover variants and preview the bytes needed for one immutable selection."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from cognia.contracts.lab import (
    Compatibility, DownloadPlan, EngineId, HostCapabilities, HubCatalog, PinnedRepo, PlannedFile, RepoRef,
)

from cognia.lab.engines._common import gguf_need, requires_projector
from ._safety import PICKLE_SUFFIXES, error, relative_path
from .store import BlobStore

ADAPTER_VERSION = "cognia-artifacts/1"
DEFAULT_RESERVE = 1 << 30
_SPLIT = re.compile(r"(.+)-(\d{5})-of-(\d{5})", re.IGNORECASE)
_QUANT = re.compile(r"(?:^|[._-])((?:[IT]?Q\d+(?:_[A-Z0-9]+)*|BF16|F16|F32))(?:$|[.-])", re.IGNORECASE)
_TOKENIZER_ASSETS = frozenset({
    "tokenizer.json", "tokenizer.model", "spiece.model", "sentencepiece.bpe.model",
    "sentencepiece.model", "vocab.json", "vocab.txt", "merges.txt", "tekken.json",
})
_TOKENIZER_FILES = _TOKENIZER_ASSETS | {"tokenizer_config.json", "special_tokens_map.json", "added_tokens.json", "chat_template.jinja"}
_CONFIG_FILES = frozenset({"config.json", "generation_config.json", "processor_config.json", "preprocessor_config.json"})
_INDEX = "model.safetensors.index.json"
EMBEDDING_REPOS = frozenset({"intfloat/multilingual-e5-small", "intfloat/multilingual-e5-large"})
EMBEDDING_WEIGHTS = "model.safetensors"
EMBEDDING_INDEX = _INDEX


@dataclass(frozen=True)
class Variant:
    key: str
    files: tuple[PlannedFile, ...]
    compatibility: Compatibility
    quantization: str | None = None


@dataclass(frozen=True)
class PlanPreview:
    variants: tuple[Variant, ...]
    recommended: Variant | None
    selected: Variant | None
    compatibility: Compatibility
    plan: DownloadPlan | None
    required_bytes: int | None


def _compatible(engine: EngineId, missing: bool) -> Compatibility:
    if missing:
        return Compatibility(status="UNSUPPORTED", engine=engine, reasons=("MISSING_ARTIFACT",))
    return Compatibility(status="SUPPORTED", engine=engine)


def _quantization(name: str) -> str | None:
    match = _QUANT.search(name)
    return match[1].upper() if match else None


_PROJECTOR_PREFERENCE = ("F16", "BF16", "F32")


def _projector_rank(file: PlannedFile) -> tuple[int, str]:
    quant = _quantization(PurePosixPath(file.path).stem)
    rank = _PROJECTOR_PREFERENCE.index(quant) if quant in _PROJECTOR_PREFERENCE else len(_PROJECTOR_PREFERENCE)
    return rank, file.path


def _gguf(files: dict[str, PlannedFile], requires_mmproj: bool) -> list[Variant]:
    groups: dict[tuple[PurePosixPath, str, int], dict[int, PlannedFile]] = {}
    projectors: dict[PurePosixPath, list[PlannedFile]] = {}
    for file in files.values():
        path = PurePosixPath(file.path)
        if path.suffix.lower() != ".gguf":
            continue
        if path.stem.lower().startswith("mmproj"):
            projectors.setdefault(path.parent, []).append(file.model_copy(update={"role": "auxiliary"}))
            continue
        split = _SPLIT.fullmatch(path.stem)
        stem = split[1] if split else path.stem
        number, total = (int(split[2]), int(split[3])) if split else (1, 1)
        group = groups.setdefault((path.parent, stem, total if split else -1), {})
        # Identical shard coordinates with different spellings are ambiguous.
        if number in group:
            group[0] = file
        group[number] = file.model_copy(update={"role": "shard" if split else "weights"})

    variants = []
    for (folder, stem, total), shards in groups.items():
        quant = _quantization(stem)
        same_folder = projectors.get(folder, ())
        # Exactly one projector per group: same quant, else unlabeled, else any in the folder (DESIGN 4.3).
        auxiliary = [file for file in same_folder if _quantization(PurePosixPath(file.path).stem) == quant]
        if not auxiliary:
            auxiliary = [file for file in same_folder if _quantization(PurePosixPath(file.path).stem) is None]
        if not auxiliary:
            auxiliary = list(same_folder)
        auxiliary = [min(auxiliary, key=_projector_rank)] if auxiliary else []
        count = 1 if total == -1 else total
        missing = count < 1 or len(shards) != count or min(shards) != 1 or max(shards) != count
        key = f"gguf:{folder / stem}" + (f":{total}" if total != -1 else "")
        members = tuple(shards[number] for number in sorted(shards)) + tuple(auxiliary)
        variants.append(Variant(key, members, _compatible("llama.cpp", missing or (requires_mmproj and not auxiliary)), quant))
    return variants


def _index_shards(folder: PurePosixPath, index: object) -> set[str]:
    weight_map = index.get("weight_map") if isinstance(index, Mapping) else None
    if not isinstance(weight_map, Mapping) or not weight_map:
        return set()
    paths = set()
    for value in weight_map.values():
        if not isinstance(value, str) or not value.endswith(".safetensors"):
            return set()
        try:
            relative_path(value)
        except ValueError:
            return set()
        paths.add(str(folder / value))
    return paths


def _safetensors(files: dict[str, PlannedFile], indexes: Mapping[str, object],
                 requires_tokenizer: bool) -> list[Variant]:
    directories: dict[PurePosixPath, dict[str, PlannedFile]] = {}
    indexed_paths = set()
    for path, file in files.items():
        posix = PurePosixPath(path)
        directories.setdefault(posix.parent, {})[posix.name] = file
        if posix.name == _INDEX:
            indexed_paths.update(_index_shards(posix.parent, indexes.get(path)))
    variants = []
    for folder, contents in directories.items():
        index = contents.get(_INDEX)
        weights = sorted(name for name, file in contents.items()
                         if name.endswith(".safetensors") and file.path not in indexed_paths)
        if index is None and not weights:
            continue
        dependencies = []
        for name, file in contents.items():
            if name in _CONFIG_FILES:
                dependencies.append(file.model_copy(update={"role": "config"}))
            if name in _TOKENIZER_FILES:
                dependencies.append(file.model_copy(update={"role": "tokenizer"}))

        missing = "config.json" not in contents or (requires_tokenizer and not (_TOKENIZER_ASSETS - {"merges.txt"}) & contents.keys())
        if index is not None:
            shards = _index_shards(folder, indexes.get(index.path))
            missing = missing or not shards or not shards.issubset(files)
            members = [index.model_copy(update={"role": "config"})]
            members += [files[path].model_copy(update={"role": "shard"}) for path in sorted(shards & files.keys())]
            variants.append(Variant(f"safetensors:{folder}", tuple(dependencies + members),
                                    _compatible("transformers", missing)))
        else:
            for name in weights:
                file = contents[name]
                sharded = _SPLIT.fullmatch(PurePosixPath(name).stem) is not None
                key = f"safetensors:{folder}" if len(weights) == 1 else f"safetensors:{file.path}"
                variants.append(Variant(key, (*dependencies, file.model_copy(update={"role": "weights"})),
                                        _compatible("transformers", missing or sharded)))
    return variants


def discover_variants(files: Sequence[PlannedFile], *, indexes: Mapping[str, object] | None = None,
                      requires_mmproj: bool = False, requires_tokenizer: bool = True) -> tuple[Variant, ...]:
    """Group complete loadable units, preserving distinct weights with the same quantization."""
    available = {file.path: file for file in sorted(files, key=lambda file: file.path)
                 if PurePosixPath(file.path).suffix.lower() not in PICKLE_SUFFIXES}
    variants = _gguf(available, requires_mmproj) + _safetensors(available, indexes or {}, requires_tokenizer)
    return tuple(sorted(variants, key=lambda variant: variant.key))


def embedding_variants(files: Sequence[PlannedFile], indexes: Mapping[str, object]) -> tuple[Variant, ...]:
    """Select the root XLM-R model and its offline tokenizer for the approved arms."""
    by_path = {file.path: file for file in files}
    if len(by_path) != len(files) or not {"tokenizer.json", "sentencepiece.bpe.model"} & by_path.keys():
        return ()
    paths = (_TOKENIZER_FILES - {"chat_template.jinja"}) | {"config.json"}
    if EMBEDDING_WEIGHTS in by_path:
        paths |= {EMBEDDING_WEIGHTS}
    elif _INDEX in by_path:
        paths |= {_INDEX} | _index_shards(PurePosixPath("."), indexes.get(_INDEX))
    variants = discover_variants([by_path[path] for path in paths & by_path.keys()], indexes=indexes)
    pooling = by_path.get("1_Pooling/config.json")
    if pooling is None:
        return variants
    companion = pooling.model_copy(update={"role": "config"})
    return tuple(Variant(v.key, (*v.files, companion), v.compatibility) for v in variants)


def _fits(variant: Variant, host: HostCapabilities) -> bool:
    # Model files plus headroom for context, workspace, and runtime. Treat device
    # capacities separately and avoid assuming that multiple GPUs can be pooled.
    if variant.compatibility.engine == "llama.cpp":
        projector = sum(f.size for f in variant.files if PurePosixPath(f.path).name.lower().startswith("mmproj"))
        weights = sum(f.size for f in variant.files) - projector
        cpu_ram = gguf_need(weights, projector, 4096, None, False)[0]
        gpu_ram, gpu_vram = gguf_need(weights, projector, 4096, None, True)
        return host.ram_free_bytes >= cpu_ram or (host.ram_free_bytes >= gpu_ram and any(
            gpu.vram_free_bytes is not None and gpu.vram_free_bytes >= gpu_vram for gpu in host.gpus))
    weight_bytes = sum(file.size for file in variant.files)
    working_bytes = (weight_bytes * 3 + 1) // 2 + (1 << 30)
    gpu_staging = (512 << 20) + (weight_bytes + 9) // 10
    vram_fit = host.ram_free_bytes >= gpu_staging and any(
        gpu.vram_free_bytes is not None and gpu.vram_free_bytes >= working_bytes
        and (variant.compatibility.engine != "transformers" or gpu.backend == "cuda")
        for gpu in host.gpus
    )
    cpu_fit = host.ram_free_bytes >= working_bytes
    return cpu_fit or vram_fit


def build_plan(catalog: HubCatalog, ref: RepoRef | PinnedRepo, store: BlobStore, host: HostCapabilities, *,
               selection: str | None = None, indexes: Mapping[str, object] | None = None,
               reserve_bytes: int = DEFAULT_RESERVE) -> PlanPreview:
    """Preview catalog metadata and cache usage without fetching artifact payloads.

    For indexed safetensors, resolve once, read the pinned index with
    HttpsFetcher.inspect_index, and pass the PinnedRepo plus decoded indexes.
    A missing or invalid index blocks that variant.
    """
    if reserve_bytes < 0:
        raise ValueError("disk reserve cannot be negative")
    repo = ref if isinstance(ref, PinnedRepo) else catalog.resolve(ref)
    card = catalog.card(repo)
    files = catalog.list_files(repo)
    if repo.kind == "dataset":
        variants = tuple(Variant(f"data:{file.path}", (file.model_copy(update={"role": "data"}),),
                                 _compatible("none", False))
                         for file in sorted(files, key=lambda file: file.path)
                         if PurePosixPath(file.path).suffix.lower() in {".parquet", ".json", ".jsonl", ".csv", ".tsv", ".txt", ".arrow"})
    elif repo.repo_id in EMBEDDING_REPOS:
        variants = embedding_variants(files, indexes or {})
        host = host.model_copy(update={"gpus": ()})
    else:
        task = card.get("pipeline_tag")
        variants = discover_variants(files, indexes=indexes,
                                     requires_mmproj=requires_projector(card),
                                     requires_tokenizer=task not in ("image-classification", "object-detection"))
    fitting = [variant for variant in variants if variant.compatibility.status == "SUPPORTED"
               and (repo.kind == "dataset" or _fits(variant, host))
               and host.engines.get(variant.compatibility.engine) != "missing"]
    recommended = max(fitting, key=lambda variant: sum(file.size for file in variant.files), default=None)
    if selection is None:
        selected = recommended or (variants[0] if len(variants) == 1 else None)
    else:
        selected = next((variant for variant in variants if variant.key == selection), None)
        if selected is None:
            raise error("BAD_REQUEST", "plan", "Select a variant from the current repository preview.")
    if selected is None:
        compatibility = Compatibility(status="UNKNOWN", reasons=("UNSUPPORTED" if not variants else "BAD_REQUEST",))
        return PlanPreview(variants, recommended, None, compatibility, None, None)
    compatibility = selected.compatibility
    if compatibility.status != "SUPPORTED":
        return PlanPreview(variants, recommended, selected, compatibility, None, None)
    files = selected.files
    warnings = () if repo.kind == "dataset" else ("Memory fit is an estimate and requires a runtime smoke test.",)
    if repo.kind != "dataset" and not _fits(selected, host):
        warnings += ("The selected variant exceeds the estimated available memory.",)
    plan = DownloadPlan(
        repo=repo, files=files, license=card.get("license"), gated=bool(card.get("gated")),
        cached_bytes=sum(file.size for file in files if store.cached(file)),
        engine=compatibility.engine, adapter_version=ADAPTER_VERSION, warnings=warnings,
    )
    required = (plan.new_bytes * 11 + 9) // 10 + reserve_bytes
    if host.disk_free_bytes < required:
        raise error("INSUFFICIENT_DISK", "plan", f"Artifact acquisition requires {required} free bytes.",
                    action="Free disk space or select a smaller variant.")
    return PlanPreview(variants, recommended, selected, compatibility, plan, required)
