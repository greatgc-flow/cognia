"""Deterministic fake embedder for tests: no model, no torch (DESIGN §8)."""

import hashlib
import math
from collections.abc import Callable, Mapping, Sequence

from cognia.application.semantic_model import Embedder, EmbedderOpener, SemanticUnavailable
from cognia.retrieval.semantic import SemanticSettings, fingerprint

DIMENSION = 384
CONCEPT_DIMS = 8
_FALLBACK_SPAN = DIMENSION - CONCEPT_DIMS

LEXICON: dict[str, int] = {
    "food": 0,
    "음식": 0,
    "spoil": 1,
    "bad": 1,
    "상한": 1,
    "상하": 1,
    "receipt": 2,
    "영수증": 2,
    "meeting": 3,
    "회의": 3,
    "power": 4,
    "전기": 4,
    "전력": 4,
}

FAKE_RECORD = {
    "repo_id": "fake/embedder",
    "revision": "v1",
    "asset_sha256": "0" * 64,
    "tokenizer": "0" * 64,
    "pooling": "mean",
    "prefix": '{"passage":"passage: ","query":"query: "}',
    "normalize": "true",
    "dimensions": "384",
    "device": "cpu",
    "runtime": "fake/1",
}

_PREFIXES = ("passage: ", "query: ")


def _check(name: str, mapping: Mapping[str, int]) -> None:
    for value in mapping.values():
        if not 0 <= value < CONCEPT_DIMS:
            raise ValueError(f"{name} dimension must be 0-{CONCEPT_DIMS - 1}")


class FakeEmbedder:
    dimension = DIMENSION

    def __init__(
        self,
        concepts: Mapping[str, int] = LEXICON,
        overrides: Mapping[str, int] | None = None,
        *,
        fail_on_batch: int | None = None,
        on_batch: Callable[[int], None] | None = None,
    ):
        overrides = dict(overrides or {})
        _check("concept", concepts)
        _check("override", overrides)
        self._concepts = [(key.lower(), dim) for key, dim in concepts.items()]
        self._overrides = overrides
        self.fail_on_batch = fail_on_batch
        self.on_batch = on_batch
        self.fingerprint = fingerprint(FAKE_RECORD)
        self._batches = 0

    def _vector(self, text: str) -> list[float]:
        for prefix in _PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix) :]
                break
        vec = [0.0] * DIMENSION
        if text in self._overrides:
            vec[self._overrides[text]] = 1.0
            return vec
        lowered = text.lower()
        for key, dim in self._concepts:
            if key in lowered:
                vec[dim] += 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            return [x / norm for x in vec]
        bucket = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big") % _FALLBACK_SPAN
        vec[CONCEPT_DIMS + bucket] = 1.0
        return vec

    def embed_passages(self, lines: Sequence[str]) -> list[list[float]]:
        self._batches += 1
        if self.on_batch is not None:
            self.on_batch(self._batches)
        if self.fail_on_batch == self._batches:
            raise SemanticUnavailable("SEMANTIC_FAILED")
        return [self._vector(line) for line in lines]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    def close(self) -> None:
        return None


def fake_opener(embedder: Embedder) -> EmbedderOpener:
    def opener(settings: SemanticSettings) -> Embedder:
        return embedder

    return opener


def raising_opener(code: str) -> EmbedderOpener:
    def opener(settings: SemanticSettings) -> Embedder:
        raise SemanticUnavailable(code)

    return opener
