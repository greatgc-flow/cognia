"""GGUFVAR: a vision GGUF repo has one projector per quant, and inspect and plan agree on the file set."""
import hashlib

import pytest

from cognia.application.models import PlanSelection
from cognia.contracts import lab as c
from cognia.contracts.lab import PinnedRepo, PlannedFile
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.testing.fakes import FakeHostProbe, build_fake_service
from tests.application.test_wiring import startup_root as startup_root  # fixture
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root

COMMIT = "b" * 40
REF = "acme/gemma-12b-it-GGUF"
VISION = {"license": "apache-2.0", "pipeline_tag": "image-text-to-text", "gated": False, "tags": []}
VQA = {"license": "apache-2.0", "pipeline_tag": "visual-question-answering", "gated": False, "tags": []}
SINGLE_NAMES = ["gemma-12b-it-Q4_K_M.gguf", "gemma-12b-it-Q8_0.gguf", "gemma-12b-it-f16.gguf",
                "mmproj-model-f16.gguf", "README.md"]
THREE_NAMES = ["gemma-12b-it-Q4_K_M.gguf", "gemma-12b-it-Q8_0.gguf", "gemma-12b-it-BF16.gguf",
               "mmproj-BF16.gguf", "mmproj-F16.gguf", "mmproj-F32.gguf", "README.md"]
LAYOUTS = {
    "single_mmproj": (VISION, SINGLE_NAMES),
    "three_mmproj": (VISION, THREE_NAMES),
    "vqa_single": (VQA, SINGLE_NAMES),
}


def _file(path):
    return PlannedFile(path=path, size=1000, sha256=hashlib.sha256(path.encode()).hexdigest(),
                       digest_source="upstream")


class Catalog:
    def __init__(self, names, card):
        self.names = names
        self._card = card

    def resolve(self, ref):
        return PinnedRepo(kind="model", repo_id=ref.repo_id, commit=COMMIT)

    def list_files(self, repo):
        return [_file(name) for name in self.names]

    def card(self, repo):
        return dict(self._card)


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_inspect_and_plan_agree(tmp_path, layout):
    card, names = LAYOUTS[layout]
    svc = build_fake_service(tmp_path, catalog=Catalog(names, card))
    info = svc.inspect(REF)
    supported = [v for v in info.variants if v.compatibility.status == "SUPPORTED"]
    assert "Q4_K_M" in [v.variant_id for v in supported], [v.compatibility.reasons for v in info.variants]
    for variant in supported:
        plan = svc.plan(REF, PlanSelection(variant=variant.variant_id))
        assert {f.path for f in plan.files} == {f.path for f in variant.files}
        assert len([f.path for f in plan.files if f.path.startswith("mmproj")]) == 1


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_wired_inspect_and_plan_agree(startup_root, monkeypatch, layout):
    from cognia.application import wiring

    card, names = LAYOUTS[layout]
    monkeypatch.setattr(wiring, "HfHubCatalog", lambda: Catalog(names, card))
    service = wiring.build_service(startup_root)
    try:
        info = service.inspect(REF)
        supported = [v for v in info.variants if v.compatibility.status == "SUPPORTED"]
        assert "Q4_K_M" in [v.variant_id for v in supported], [v.compatibility.reasons for v in info.variants]
        for variant in supported:
            plan = service.plan(REF, PlanSelection(variant=variant.variant_id))
            assert {f.path for f in plan.files} == {f.path for f in variant.files}
    finally:
        service.store.close()


def test_vqa_needs_projector(tmp_path):
    names = ["vqa-Q4_K_M.gguf", "vqa-Q8_0.gguf", "README.md"]
    # The real engine answers compatibility: FakeEngine ignores the VQA projector rule (FAKEPAR, L6-2).
    engine = LlamaCppEngine(tmp_path, tmp_path, "fake", variant="cpu", host=lambda: FakeHostProbe().probe())
    svc = build_fake_service(tmp_path, catalog=Catalog(names, VQA), engine=engine)
    info = svc.inspect(REF)
    q4 = next(v for v in info.variants if v.variant_id == "Q4_K_M")
    assert q4.compatibility.status == "UNSUPPORTED"
    assert any("mmproj" in reason for reason in q4.compatibility.reasons)
    with pytest.raises(c.LabError) as exc:
        svc.plan(REF, PlanSelection(variant="Q4_K_M"))
    assert exc.value.info.code == "UNSUPPORTED"
    # The load path asks the engine the same question about the installed files.
    installed = [_file("vqa-Q4_K_M.gguf")]
    verdict = engine.compatibility(installed, VQA)
    assert verdict.status == "UNSUPPORTED"
    assert any("mmproj" in reason for reason in verdict.reasons)
