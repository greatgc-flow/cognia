import json
import math
import sys
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from cognia.application import wiring
from cognia.contracts.lab import DownloadPlan, LabError, ModelProfile, PinnedRepo, PlannedFile
from cognia.lab.artifacts.install import install
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore
from cognia.lab.engines import transformers_engine as tf
from tests.application.test_qw2_wiring import fake_host
from tests.lab.artifacts.test_qw2_planner import BGE, E5, POOLING, hf_files


class Rows:
    def __init__(self, values):
        self.values = values

    def detach(self):
        return self

    def cpu(self):
        return self

    def tolist(self):
        return self.values

    def __truediv__(self, counts):
        return Rows([[value / count for value in row] for row, count in zip(self.values, counts.values, strict=True)])


class Mask:
    def __init__(self, values):
        self.values = values

    def unsqueeze(self, dim):
        assert dim == -1
        return self

    def sum(self, dim):
        assert dim == 1
        return Counts([sum(row) for row in self.values])


class Counts:
    def __init__(self, values):
        self.values = values

    def clamp(self, *, min):
        return Counts([max(value, min) for value in self.values])


class Hidden:
    def __init__(self, values):
        self.values = values

    def __getitem__(self, key):
        assert key == (slice(None), 0)
        return Rows([row[0] for row in self.values])

    def __mul__(self, mask):
        return Hidden([
            [[scale * component for component in token] for token, scale in zip(row, weights, strict=True)]
            for row, weights in zip(self.values, mask.values, strict=True)
        ])

    def sum(self, dim):
        assert dim == 1
        return Rows([[sum(column) for column in zip(*row, strict=True)] for row in self.values])


class Inputs(dict):
    def __init__(self, batch_size):
        super().__init__(attention_mask=Mask([[1, 1, 0]] * batch_size))

    def to(self, device):
        assert device == "cpu"
        return self


@pytest.fixture
def embedding_backend(monkeypatch):
    state = SimpleNamespace(calls=[], texts=[], placements=[], tokens=[])

    def pretrained(component, value):
        def load(directory, **options):
            assert options["local_files_only"] is True
            assert options["trust_remote_code"] is False
            if component == "model":
                assert options["use_safetensors"] is True
                assert options["weights_only"] is True
            if component == "tokenizer":
                assert options["use_fast"] is True
            state.calls.append((component, directory))
            return value

        return SimpleNamespace(from_pretrained=load)

    def tokenize(texts, **options):
        assert options["padding"] and options["truncation"] and options["return_tensors"] == "pt"
        state.texts.extend(texts)
        return Inputs(len(texts))

    class Model:
        def __call__(self, attention_mask):
            return SimpleNamespace(last_hidden_state=Hidden([state.tokens for _ in attention_mask.values]))

        def to(self, device):
            state.placements.append(device)
            return self

        def eval(self):
            return self

    def normalize(rows, p=2, dim=1, **kwargs):
        assert p == 2 and dim in (1, -1)
        return rows / Counts([math.hypot(*row) or 1 for row in rows.values])

    class Cuda:
        @staticmethod
        def is_available():
            return True

        @staticmethod
        def device_count():
            return 1

        @staticmethod
        def mem_get_info(index):
            return 12 << 30, 16 << 30

        @staticmethod
        def get_device_name(index):
            return "fixture GPU"

        @staticmethod
        def device(device):
            return nullcontext()

        @staticmethod
        def empty_cache():
            pass

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        inference_mode=nullcontext, cuda=Cuda(), nn=SimpleNamespace(functional=SimpleNamespace(normalize=normalize)),
    ))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoConfig=pretrained("config", object()), AutoTokenizer=pretrained("tokenizer", tokenize),
        AutoModel=pretrained("model", Model()),
    ))
    monkeypatch.setitem(sys.modules, "sentencepiece", ModuleType("sentencepiece"))
    monkeypatch.setitem(sys.modules, "google.protobuf", ModuleType("google.protobuf"))
    monkeypatch.setattr(tf, "local_host", lambda root: fake_host())
    monkeypatch.setattr(wiring.SystemHostProbe, "probe", lambda self: fake_host())
    monkeypatch.setattr(tf.TransformersEngine, "version", lambda self: "fixture")
    return state


def registered_embedding(root, repo_id, *, pooling_metadata=None):
    files = hf_files(repo_id)
    if pooling_metadata is not None:
        files[POOLING] = json.dumps(pooling_metadata).encode()
    elif repo_id == BGE:
        # Explicit CLS is required even without a pooling metadata file.
        files.pop(POOLING)
    repo = PinnedRepo(kind="model", repo_id=repo_id, commit="1" * 40)
    plan = DownloadPlan(repo=repo, engine="transformers", license="apache-2.0" if repo_id == E5 else "mit",
                        gated=False, adapter_version="fixture", files=tuple(
                            PlannedFile(path=name, size=len(data), sha256=sha256(data).hexdigest(),
                                        digest_source="upstream",
                                        role="tokenizer" if "token" in name or name.endswith(".model") else "config")
                            for name, data in files.items()
                        ))

    class Fetcher:
        def fetch(self, pinned, path, dest, expected, cancel):
            assert pinned == repo and not cancel.cancelled()
            Path(dest).write_bytes(files[path])

    class NeverCancelled:
        def cancelled(self):
            return False

    store = BlobStore(root)
    registry = SQLiteArtifactRegistry(store)
    installed = install(plan, plan.plan_digest, store, registry, Fetcher(), NeverCancelled(), job_id="fixture")
    return registry.set_pinned(installed.artifact_id, True)


@pytest.mark.parametrize("profile_id,repo_id,dimensions", [("e5-small", E5, 384), ("bge-m3", BGE, 1024)])
def test_qw2_embedding_semantics(tmp_path, embedding_backend, profile_id, repo_id, dimensions):
    state = embedding_backend
    artifact = registered_embedding(tmp_path, repo_id)
    profile = ModelProfile(profile_id=profile_id, artifact_id=artifact.artifact_id,
                           engine="transformers", task="embedding")
    engine = wiring.resolve_arm_engine(profile, artifact, data_root=tmp_path, device="cpu")
    assert not state.calls
    loaded = engine.load(profile, artifact)
    try:
        assert loaded.device == "cpu" and state.placements == ["cpu"]
        assert state.calls == [(component, artifact.local_dir) for component in ("config", "tokenizer", "model")]
        state.tokens = [[3.0, 0.0], [0.0, 4.0], [100.0, 100.0]]
        state.tokens = [token + [0.0] * (dimensions - len(token)) for token in state.tokens]
        texts = ["query: 질문", "passage: 문서"] if repo_id == E5 else ["질문", "문서"]
        vectors = engine.embed(loaded, texts)
        assert state.texts == texts
        assert len(vectors) == 2
        for vector in vectors:
            assert len(vector) == dimensions and all(math.isfinite(value) for value in vector)
            assert math.hypot(*vector) == pytest.approx(1.0, abs=1e-6)
            assert vector[:2] == pytest.approx([0.6, 0.8] if repo_id == E5 else [1.0, 0.0], abs=1e-6)
            assert vector[2:] == [0.0] * (dimensions - 2)

        for bad in ([0.0] * dimensions, [float("nan")] * dimensions,
                    [float("inf")] * dimensions, [1.0] * (dimensions - 1)):
            state.tokens = [bad] * 3
            with pytest.raises(LabError):
                engine.embed(loaded, texts[:1])
    finally:
        engine.unload(loaded)


@pytest.mark.parametrize("profile_id,repo_id,metadata", [
    ("bge-m3", BGE, {"pooling_mode_mean_tokens": True, "pooling_mode_cls_token": False}),
    ("bge-m3", BGE, {"pooling_mode_cls_token": False}),
    ("e5-small", E5, {"pooling_mode_mean_tokens": False, "pooling_mode_cls_token": False}),
    ("bge-m3", BGE, {"pooling_mode": "mean"}),
], ids=["wrong-mode", "cls-disabled", "all-disabled", "wrong-selector"])
def test_qw2_embedding_semantics_rejects_conflicting_pooling(tmp_path, embedding_backend, profile_id, repo_id, metadata):
    artifact = registered_embedding(tmp_path, repo_id, pooling_metadata=metadata)
    profile = ModelProfile(profile_id=profile_id, artifact_id=artifact.artifact_id,
                           engine="transformers", task="embedding")
    with pytest.raises(LabError, match="Pooling metadata conflicts") as exc:
        engine = wiring.resolve_arm_engine(profile, artifact, data_root=tmp_path, device="cpu")
        engine.load(profile, artifact)
    assert exc.value.info.code == "UNSUPPORTED"
    assert not embedding_backend.calls


def test_qw2_embedding_load_rejects_slow_only_tokenizer_without_protobuf(tmp_path, embedding_backend, monkeypatch):
    artifact = registered_embedding(tmp_path, BGE)
    profile = ModelProfile(profile_id="bge-m3", artifact_id=artifact.artifact_id,
                           engine="transformers", task="embedding")
    monkeypatch.setitem(sys.modules, "google.protobuf", None)
    engine = wiring.resolve_arm_engine(profile, artifact, data_root=tmp_path, device="cpu")
    with pytest.raises(LabError, match="protobuf") as exc:
        engine.load(profile, artifact)
    assert exc.value.info.code == "UNSUPPORTED"
    assert not embedding_backend.calls
