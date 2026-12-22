"""Embedder protocol and the real offline CPU adapter for search by meaning.

`wiring`, the registry and the engine are imported inside `open_embedder`, so that
importing this module never pulls in `torch`, `transformers` or `huggingface_hub`.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from cognia.retrieval.semantic import SemanticSettings, fingerprint, query_text


class SemanticUnavailable(Exception):
    """The model cannot be used. Carries only a code; no path or cause text."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Embedder(Protocol):
    fingerprint: str
    dimension: int

    def embed_passages(self, lines: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...

    def close(self) -> None: ...


EmbedderOpener = Callable[[SemanticSettings], Embedder]

_PASSAGE_PREFIX = "passage: "
_CAUGHT = (OSError, ImportError, RuntimeError, ValueError)


class _TransformersEmbedder:
    def __init__(self, engine, profile, artifact, fp: str, dimension: int):
        self._engine = engine
        self._profile = profile
        self._artifact = artifact
        self._model = None
        self.fingerprint = fp
        self.dimension = dimension

    def _run(self, texts: list[str], keep: bool) -> list[list[float]]:
        try:
            model = self._model if self._model is not None else self._engine.load(self._profile, self._artifact)
            if keep:
                self._model = model
            try:
                return [[float(x) for x in vec] for vec in self._engine.embed(model, texts)]
            finally:
                if not keep:
                    self._engine.unload(model)
        except SemanticUnavailable:
            raise
        except Exception:
            self._drop()
            raise SemanticUnavailable("SEMANTIC_FAILED") from None

    def _drop(self) -> None:
        model, self._model = self._model, None
        if model is not None:
            try:
                self._engine.unload(model)
            except Exception:
                pass

    def embed_passages(self, lines: Sequence[str]) -> list[list[float]]:
        return self._run([_PASSAGE_PREFIX + line for line in lines], keep=True)

    def embed_query(self, text: str) -> list[float]:
        return self._run([query_text(text)], keep=False)[0]

    def close(self) -> None:
        self._drop()


def open_embedder(settings: SemanticSettings, data_root: Path) -> Embedder:
    """Open the pinned model through the lab pin path (offline, CPU, no remote code)."""
    from cognia.contracts.lab import LabError, ModelProfile

    try:
        from cognia.application import wiring
        from cognia.lab.artifacts import registry as registry_module
        from cognia.lab.artifacts.store import BlobStore

        root = Path(data_root).absolute()
        record = wiring.read_arm_pins(root, settings.profile_id)
        artifact = registry_module.SQLiteArtifactRegistry(BlobStore(root)).get(record["artifact_id"])
        profile = ModelProfile(
            profile_id=settings.profile_id,
            artifact_id=artifact.artifact_id,
            engine="transformers",
            task="embedding",
            context_tokens=512,
        )
        engine = wiring.resolve_arm_engine(profile, artifact, data_root=root, device="cpu")
        return _TransformersEmbedder(
            engine, profile, artifact, fingerprint(record), int(record["dimensions"])
        )
    except SemanticUnavailable:
        raise
    except LabError as exc:
        code = "SEMANTIC_UNPINNED" if exc.info.code == "UNPINNED" else "SEMANTIC_INTEGRITY"
        raise SemanticUnavailable(code) from None
    except (*_CAUGHT, KeyError):
        raise SemanticUnavailable("SEMANTIC_INTEGRITY") from None
