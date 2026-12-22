"""GGUFVAR: projector choice does not depend on file order; unlabeled and lower-case ids are kept."""
import hashlib
import itertools

import pytest

from cognia.contracts.lab import PinnedRepo, PlannedFile
from cognia.lab.artifacts.planner import discover_variants
from cognia.testing.fakes import build_fake_service

COMMIT = "c" * 40


def _file(path):
    return PlannedFile(path=path, size=1000, sha256=hashlib.sha256(path.encode()).hexdigest(),
                       digest_source="upstream")


class Catalog:
    def __init__(self, names):
        self.names = names

    def resolve(self, ref):
        return PinnedRepo(kind="model", repo_id=ref.repo_id, commit=COMMIT)

    def list_files(self, repo):
        return [_file(name) for name in self.names]

    def card(self, repo):
        return {"license": "apache-2.0", "gated": False, "tags": ["gguf"]}


def test_projector_choice_is_order_independent():
    names = ["m-Q4_K_M.gguf", "mmproj-BF16.gguf", "mmproj-F16.gguf", "mmproj-F32.gguf"]
    for order in itertools.permutations(names):
        [variant] = [v for v in discover_variants([_file(n) for n in order], requires_mmproj=True)
                     if v.quantization == "Q4_K_M"]
        projectors = [f.path for f in variant.files if f.path.startswith("mmproj")]
        assert projectors == ["mmproj-F16.gguf"], order


@pytest.mark.parametrize("name,variant_id", [("tiny.gguf", "TINY"), ("model.q4_0.gguf", "Q4_0")])
def test_unlabeled_and_lowercase_ids_kept(tmp_path, name, variant_id):
    svc = build_fake_service(tmp_path, catalog=Catalog([name]))
    info = svc.inspect("acme/plain-gguf")
    assert [v.variant_id for v in info.variants] == [variant_id]
    assert info.variants[0].compatibility.status == "SUPPORTED"
