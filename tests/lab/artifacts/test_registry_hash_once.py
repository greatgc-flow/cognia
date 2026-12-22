"""T-B3: validating an installed hardlinked file hashes it once (wave-1228 RQ-B3)."""
import hashlib
import os

from cognia.contracts.lab import InstalledArtifact, PinnedRepo, PlannedFile
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
from cognia.lab.artifacts.store import BlobStore

DATA = b"weights"
SHA = hashlib.sha256(DATA).hexdigest()


def test_tb3_existing_artifact_validation_hashes_each_file_once(tmp_path):
    store = BlobStore(tmp_path / "data")
    registry = SQLiteArtifactRegistry(store)
    file = PlannedFile(path="m.gguf", size=len(DATA), sha256=SHA, digest_source="local")
    view = store.root / "artifacts" / "v1"

    def materialize():
        blob = store.blob_path(SHA)
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(DATA)
        view.mkdir(parents=True)
        os.link(blob, view / "m.gguf")
        return InstalledArtifact(
            artifact_id="art", plan_digest="art", repo=PinnedRepo(kind="model", repo_id="o/m", commit="a" * 40),
            files=(file,), local_dir=str(view), verified="local", installed_at="2026-12-23T00:00:00+00:00")

    registry.publish("art", materialize)

    calls = []
    real = store.digest

    def counting(path, cancel=None):
        calls.append(path)
        return real(path, cancel)

    store.digest = counting
    again = registry.publish("art", lambda: (_ for _ in ()).throw(AssertionError("must not rematerialize")))

    assert again.artifact_id == "art"
    assert len(calls) == 1
