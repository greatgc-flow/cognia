"""Lane SEMMODEL: embedder protocol, fake embedder, open_embedder call sequence, calibration file."""

import json
import math
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import cognia

CALIBRATION = Path(__file__).with_name("semantic_calibration.json")

DESIGN_LINES = [
    "냉장고 문을 열어 두면 음식이 빨리 상한다.",
    "Store the receipts in the blue folder.",
    "회의는 매주 화요일 오전 10시에 시작한다.",
    "Leaving the oven on overnight wastes power.",
]


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def test_fake_embedder_is_deterministic_and_unit_norm():
    from cognia.testing.semantic import FakeEmbedder

    fake = FakeEmbedder({"food": 0, "음식": 0, "spoil": 1, "상한": 1})
    first = fake.embed_query("Leaving food out will spoil it")
    second = fake.embed_query("Leaving food out will spoil it")
    assert first == second
    assert abs(math.sqrt(sum(x * x for x in first)) - 1) < 1e-6
    assert fake.dimension == 384
    assert len(first) == 384
    assert fake.embed_passages(["food"]) == fake.embed_passages(["food"])


def test_fake_paraphrase_scores_high_and_unrelated_low():
    from cognia.testing.semantic import FakeEmbedder

    fake = FakeEmbedder({"food": 0, "음식": 0, "spoil": 1, "상한": 1})
    a = fake.embed_query("Leaving food out will spoil it")
    b = fake.embed_passages(["냉장고 문을 열어 두면 음식이 빨리 상한다."])[0]
    c = fake.embed_passages(["Store the receipts in the blue folder."])[0]
    assert _cos(a, b) >= 0.9
    assert _cos(a, c) < 0.2


def test_fake_fallback_is_orthogonal_to_concepts():
    from cognia.testing.semantic import LEXICON, FakeEmbedder

    f = FakeEmbedder(LEXICON)
    passages = f.embed_passages(DESIGN_LINES)
    for q in ("quantum banana protocol", "x", "zzz"):
        vec = f.embed_query(q)
        nonzero = [i for i, v in enumerate(vec) if v != 0.0]
        assert len(nonzero) == 1
        assert 8 <= nonzero[0] <= 383
        for p in passages:
            assert _cos(vec, p) == 0.0
    with pytest.raises(ValueError):
        FakeEmbedder({"a": 8})
    with pytest.raises(ValueError):
        FakeEmbedder(LEXICON, overrides={"b": -1})
    assert f.embed_query("query: food") == f.embed_query("food")


def test_fake_failure_injection():
    from cognia.application.semantic_model import SemanticUnavailable
    from cognia.testing.semantic import FakeEmbedder

    lines = [f"line {i} food" for i in range(40)]
    batches = [lines[i : i + 16] for i in range(0, 40, 16)]

    failing = FakeEmbedder(fail_on_batch=2)
    failing.embed_passages(batches[0])
    with pytest.raises(SemanticUnavailable) as caught:
        failing.embed_passages(batches[1])
    assert caught.value.code == "SEMANTIC_FAILED"

    seen: list[int] = []
    counting = FakeEmbedder(on_batch=seen.append)
    for batch in batches:
        counting.embed_passages(batch)
    assert seen == [1, 2, 3]


def test_open_embedder_unpinned_maps_to_code(tmp_path):
    from cognia.application.semantic_model import SemanticUnavailable, open_embedder
    from cognia.retrieval.semantic import SemanticSettings

    with pytest.raises(SemanticUnavailable) as caught:
        open_embedder(SemanticSettings("e5-small", 0.82), tmp_path)
    assert caught.value.code == "SEMANTIC_UNPINNED"
    assert str(caught.value) == "SEMANTIC_UNPINNED"


def test_open_embedder_integrity_maps_to_code(tmp_path, monkeypatch):
    from cognia.application import wiring
    from cognia.application.semantic_model import SemanticUnavailable, open_embedder
    from cognia.contracts.lab import ErrorInfo, LabError
    from cognia.retrieval.semantic import SemanticSettings

    def broken(root, profile_id):
        raise LabError(ErrorInfo(code="INTEGRITY_FAILED", stage="pins", retryable=False, message="x"))

    monkeypatch.setattr(wiring, "read_arm_pins", broken)
    with pytest.raises(SemanticUnavailable) as caught:
        open_embedder(SemanticSettings("e5-small", 0.82), tmp_path)
    assert caught.value.code == "SEMANTIC_INTEGRITY"
    assert str(caught.value) == "SEMANTIC_INTEGRITY"


def test_open_embedder_call_sequence(tmp_path, monkeypatch):
    from cognia.application import wiring
    from cognia.application.semantic_model import open_embedder
    from cognia.lab.artifacts import registry as registry_module
    from cognia.retrieval.semantic import SemanticSettings

    calls: list[tuple] = []
    seen: dict = {}
    record = {
        "artifact_id": "a1",
        "repo_id": "intfloat/multilingual-e5-small",
        "revision": "r" * 40,
        "asset_sha256": "a" * 64,
        "tokenizer": "t" * 64,
        "pooling": "mean",
        "prefix": '{"passage":"passage: ","query":"query: "}',
        "normalize": "true",
        "dimensions": "384",
        "device": "cpu",
        "runtime": "transformers/1+torch/1",
    }

    def read_pins(root, profile_id):
        calls.append(("read_arm_pins", root, profile_id))
        return dict(record)

    class FakeRegistry:
        def __init__(self, store):
            calls.append(("registry",))

        def get(self, artifact_id):
            calls.append(("get", artifact_id))
            return SimpleNamespace(artifact_id="a1", pinned=True)

    class FakeEngine:
        def load(self, profile, artifact):
            calls.append(("load",))
            return "model"

        def embed(self, model, texts):
            calls.append(("embed", tuple(texts)))
            return [[1.0] + [0.0] * 383 for _ in texts]

        def unload(self, model):
            calls.append(("unload",))

    def resolve(profile, artifact, *, data_root, device):
        calls.append(("resolve_arm_engine",))
        seen.update(profile=profile, device=device)
        return FakeEngine()

    def forbidden(*args, **kwargs):
        raise AssertionError("private _arm_profile must not be called")

    monkeypatch.setattr(wiring, "read_arm_pins", read_pins)
    monkeypatch.setattr(wiring, "resolve_arm_engine", resolve)
    monkeypatch.setattr(wiring, "_arm_profile", forbidden)
    monkeypatch.setattr(registry_module, "SQLiteArtifactRegistry", FakeRegistry)

    embedder = open_embedder(SemanticSettings("e5-small", 0.82), tmp_path)
    embedder.embed_query("x")

    names = [c[0] for c in calls if c[0] != "registry"]
    assert names == ["read_arm_pins", "get", "resolve_arm_engine", "load", "embed", "unload"]
    assert calls[0][2] == "e5-small"
    assert calls[0][1] == tmp_path.absolute()
    assert ("embed", ("query: x",)) in calls
    profile = seen["profile"]
    assert profile.engine == "transformers"
    assert profile.task == "embedding"
    assert profile.context_tokens == 512
    assert profile.entry_file is None
    assert profile.quantization is None
    assert seen["device"] == "cpu"


class _StatefulEngine:
    """Fails, as the real engine does, when a model is used or unloaded while it is not loaded."""

    def __init__(self):
        self.loaded: set[int] = set()
        self.log: list[str] = []
        self.texts: list[str] = []
        self.fail: dict[str, Exception] = {}

    def _step(self, name):
        self.log.append(name)
        if name in self.fail:
            raise self.fail.pop(name)

    def load(self, profile, artifact):
        self._step("load")
        model = self.log.count("load")
        self.loaded.add(model)
        return model

    def embed(self, model, texts):
        if model not in self.loaded:
            raise RuntimeError("model is not loaded")
        self._step("embed")
        self.texts += texts
        return [[1.0] + [0.0] * 383 for _ in texts]

    def unload(self, model):
        self.loaded.remove(model)
        self._step("unload")


def _embedder(engine):
    from cognia.application.semantic_model import _TransformersEmbedder

    return _TransformersEmbedder(engine, "profile", "artifact", "fp", 384)


def test_query_between_passages_keeps_the_loaded_model():
    engine = _StatefulEngine()
    embedder = _embedder(engine)
    embedder.embed_passages(["one"])
    embedder.embed_query("two")
    embedder.embed_passages(["three"])
    embedder.close()
    embedder.close()
    assert engine.log == ["load", "embed", "embed", "embed", "unload"]
    assert engine.texts == ["passage: one", "query: two", "passage: three"]
    assert engine.loaded == set()


@pytest.mark.parametrize("call", ["passages", "query"])
@pytest.mark.parametrize("step", ["load", "embed"])
def test_engine_failure_gives_only_a_code_and_next_call_reloads(step, call):
    from cognia.application.semantic_model import SemanticUnavailable

    engine = _StatefulEngine()
    engine.fail[step] = RuntimeError("C:\\example\\models\\x")
    embedder = _embedder(engine)

    def run():
        return embedder.embed_passages(["a"])[0] if call == "passages" else embedder.embed_query("a")

    with pytest.raises(SemanticUnavailable) as caught:
        run()
    assert (caught.value.code, str(caught.value)) == ("SEMANTIC_FAILED", "SEMANTIC_FAILED")
    assert engine.loaded == set()
    assert len(run()) == 384
    embedder.close()
    assert engine.log.count("load") == 2
    assert engine.loaded == set()


@pytest.mark.parametrize("broken", ["registry_error", "no_artifact", "no_dimensions"])
def test_open_embedder_broken_store_maps_to_integrity(broken, tmp_path, monkeypatch):
    from cognia.application import wiring
    from cognia.application.semantic_model import SemanticUnavailable, open_embedder
    from cognia.lab.artifacts import registry as registry_module
    from cognia.retrieval.semantic import SemanticSettings

    record = {"artifact_id": "a1"}

    class FakeRegistry:
        def __init__(self, store):
            pass

        def get(self, artifact_id):
            if broken == "registry_error":
                raise sqlite3.OperationalError("unable to open C:\\example\\data\\registry.db")
            return None if broken == "no_artifact" else SimpleNamespace(artifact_id="a1", pinned=True)

    monkeypatch.setattr(wiring, "read_arm_pins", lambda root, profile_id: dict(record))
    monkeypatch.setattr(wiring, "resolve_arm_engine", lambda *args, **kwargs: _StatefulEngine())
    monkeypatch.setattr(registry_module, "SQLiteArtifactRegistry", FakeRegistry)
    with pytest.raises(SemanticUnavailable) as caught:
        open_embedder(SemanticSettings("e5-small", 0.82), tmp_path)
    assert (caught.value.code, str(caught.value)) == ("SEMANTIC_INTEGRITY", "SEMANTIC_INTEGRITY")


def test_normal_suite_does_not_import_torch():
    src = str(Path(cognia.__file__).resolve().parents[1])
    code = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import cognia.application.semantic_model\n"
        "from cognia.testing.semantic import FakeEmbedder\n"
        "FakeEmbedder().embed_query('food')\n"
        "assert 'torch' not in sys.modules\n"
        "assert 'transformers' not in sys.modules\n"
        "assert 'huggingface_hub' not in sys.modules\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code, src], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_calibration_file_shape():
    data = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    hangul = re.compile("[가-힣]")
    seen = set()
    for key in ("paraphrase", "unrelated"):
        pairs = data[key]
        assert len(pairs) >= 30
        for pair in pairs:
            assert len(pair) == 2
            assert all(isinstance(s, str) and s.strip() for s in pair)
            assert tuple(pair) not in seen
            seen.add(tuple(pair))
        mixed = [p for p in pairs if bool(hangul.search(p[0])) != bool(hangul.search(p[1]))]
        assert len(mixed) >= 5
