import json
from hashlib import sha256

import pytest

from cognia.contracts.lab import HostCapabilities, PinnedRepo, PlannedFile
from cognia.lab.artifacts.planner import build_plan
from cognia.lab.artifacts.store import BlobStore


E5 = "intfloat/multilingual-e5-small"
E5_LARGE = "intfloat/multilingual-e5-large"
QW1 = "unsloth/Qwen3-1.7B-GGUF"
GGUF = "Qwen3-1.7B-Q4_K_M.gguf"
INDEX = "model.safetensors.index.json"
SHARDS = ("model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors")
TOKENIZER = ("tokenizer_config.json", "special_tokens_map.json", "added_tokens.json",
             "sentencepiece.bpe.model")
POOLING = "1_Pooling/config.json"


def hf_files(repo_id):
    files = {name: name.encode() for name in TOKENIZER}
    files.update({
        "config.json": b'{"model_type":"xlm-roberta"}',
        POOLING: json.dumps({
            "pooling_mode_mean_tokens": True,
            "pooling_mode_cls_token": False,
        }).encode(),
    })
    if repo_id == E5:
        files.update({"tokenizer.json": b"fast tokenizer", "model.safetensors": b"weights"})
    else:
        files.update({name: name.encode() for name in SHARDS})
        files[INDEX] = json.dumps({"weight_map": {"a": SHARDS[0], "b": SHARDS[1], "c": SHARDS[0]}}).encode()
    return files


class Catalog:
    def __init__(self, inventories):
        self.inventories = inventories
        self.revisions = {name: f"{i:040x}" for i, name in enumerate(inventories, 1)}

    def resolve(self, ref):
        commit = self.revisions[ref.repo_id]
        assert ref.revision in {"main", commit}
        return PinnedRepo(kind="model", repo_id=ref.repo_id, commit=commit)

    def content(self, repo):
        assert repo.commit == self.revisions[repo.repo_id]
        return self.inventories[repo.repo_id]

    def list_files(self, repo):
        return [
            PlannedFile(path=path, size=len(data), sha256=sha256(data).hexdigest(),
                        digest_source="upstream")
            if path != "added_tokens.json" else
            PlannedFile(path=path, size=len(data), digest_source="none")
            for path, data in self.content(repo).items()
        ]

    def card(self, repo):
        self.content(repo)
        return {"license": "mit" if repo.repo_id == E5_LARGE else "apache-2.0",
                "pipeline_tag": "text-generation" if repo.repo_id == QW1 else "feature-extraction"}


def preview(tmp_path, repo_id, files):
    catalog = Catalog({repo_id: files})
    repo = PinnedRepo(kind="model", repo_id=repo_id, commit=catalog.revisions[repo_id])
    host = HostCapabilities(os="Windows 11", python="3.12", cpu_logical=8,
                            ram_total_bytes=16 << 30, ram_free_bytes=12 << 30,
                            disk_free_bytes=16 << 30)
    indexes = {INDEX: json.loads(files[INDEX])} if INDEX in files else {}
    return build_plan(catalog, repo, BlobStore(tmp_path), host, indexes=indexes)


@pytest.mark.parametrize("repo_id", [E5, E5_LARGE])
def test_qw2_hf_variants(tmp_path, repo_id):
    expected = hf_files(repo_id)
    mixed = {**expected, "pytorch_model.bin": b"pickle", "onnx/model.onnx": b"onnx",
             "alternate.safetensors": b"alternate", "adapter_config.json": b"{}",
             "modeling_custom.py": b"custom"}
    result = preview(tmp_path, repo_id, mixed)
    supported = [variant for variant in result.variants if variant.compatibility.status == "SUPPORTED"]
    assert len(supported) == 1
    assert result.plan is not None and result.plan.engine == "transformers"
    assert len(result.plan.files) == len(expected)
    assert {item.path for item in result.plan.files} == expected.keys()
    assert {item.path for item in result.plan.files if item.role == "tokenizer"} == (
        set(TOKENIZER) | ({"tokenizer.json"} if repo_id == E5 else set())
    )


@pytest.mark.parametrize("case", [
    "missing-config", "missing-tokenizer", "missing-shard", "empty-map",
    "invalid-map", "unsafe-shard", "pickle-only", "onnx-only", "incomplete-tokenizer",
])
def test_qw2_hf_rejects_incomplete(tmp_path, case):
    repo_id = E5_LARGE if case in {"missing-shard", "empty-map", "invalid-map", "unsafe-shard"} else E5
    files = hf_files(repo_id)
    if case == "missing-config":
        files.pop("config.json")
    elif case in {"missing-tokenizer", "incomplete-tokenizer"}:
        files.pop("tokenizer.json")
        files.pop("sentencepiece.bpe.model")
        if case == "incomplete-tokenizer":
            files["vocab.json"] = b"{}"
    elif case == "missing-shard":
        files.pop(SHARDS[1])
    elif case == "empty-map":
        files[INDEX] = b'{"weight_map":{}}'
    elif case == "invalid-map":
        files[INDEX] = b'{"weight_map":{"a":null}}'
    elif case == "unsafe-shard":
        files[INDEX] = b'{"weight_map":{"a":"../model.safetensors"}}'
    else:
        files.pop("model.safetensors")
        files["pytorch_model.bin" if case == "pickle-only" else "model.onnx"] = b"unsupported"
    result = preview(tmp_path, repo_id, files)
    assert result.plan is None
    assert not any(variant.compatibility.status == "SUPPORTED" for variant in result.variants)


# Shared HF sibling paths, with ONNX external data present only for e5-large.
_HF_E5_SIBLINGS = (
    ".gitattributes", POOLING, "README.md", "config.json",
    "config_sentence_transformers.json", "model.safetensors", "modules.json",
    "onnx/model.onnx", "openvino/openvino_model.bin", "openvino/openvino_model.xml",
    "pytorch_model.bin", "sentence_bert_config.json", "sentencepiece.bpe.model",
    "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json",
)
_HF_E5_LOAD_FILES = {
    "config.json", "model.safetensors", "sentencepiece.bpe.model", "special_tokens_map.json",
    "tokenizer.json", "tokenizer_config.json", POOLING,
}


def hf_siblings(repo_id):
    names = _HF_E5_SIBLINGS
    if repo_id == E5_LARGE:
        names += ("onnx/model.onnx_data",)
    return {name: name.encode() for name in names}


@pytest.mark.parametrize("repo_id", [E5, E5_LARGE])
def test_qw2_hf_siblings_select_only_the_root_embedding(tmp_path, repo_id):
    result = preview(tmp_path, repo_id, hf_siblings(repo_id))
    assert result.plan is not None and result.plan.engine == "transformers"
    assert result.selected is not None and result.selected.key == "safetensors:."
    assert result.recommended == result.selected
    assert {item.path for item in result.plan.files} == _HF_E5_LOAD_FILES


def test_qw2_rejects_bge_m3_pickle_and_onnx_inventory(tmp_path):
    result = preview(tmp_path, "BAAI/bge-m3", {
        "config.json": b"{}", "tokenizer.json": b"{}", "pytorch_model.bin": b"pickle",
        "onnx/model.onnx": b"onnx", "onnx/model.onnx_data": b"external data",
    })
    assert result.plan is None and result.recommended is None


def test_qw2_gguf_regression(tmp_path):
    complete = preview(tmp_path, QW1, {GGUF: b"GGUF fixture"})
    assert complete.plan is not None and complete.plan.engine == "llama.cpp"
    assert [item.path for item in complete.plan.files] == [GGUF]
    assert complete.selected is not None and complete.selected.quantization == "Q4_K_M"
    incomplete = preview(tmp_path, QW1, {"Qwen3-1.7B-Q4_K_M-00001-of-00002.gguf": b"first shard"})
    assert incomplete.plan is None and incomplete.recommended is None
