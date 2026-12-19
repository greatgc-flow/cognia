from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import json
from pathlib import Path

import pytest

from cognia.compiler.atoms import Condition, ConditionGroup, Proposal
from cognia.compiler.local import S3_EXTRACTION_PROMPT, extract_local_proposal
from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.contracts.lab import (
    CancelToken,
    ChatMessage,
    Engine,
    ErrorInfo,
    GenerateEvent,
    GpuInfo,
    HostCapabilities,
    InstalledArtifact,
    LabError,
    LoadedModel,
    ModelProfile,
    PinnedRepo,
    SamplingParams,
)
from cognia.contracts.ports import RefV1
from cognia.domain.anchors import Anchor
from cognia.runtime.profiles import DevicePolicy, PinnedAsset, ProfileRegistry, ProfileSpec


_MERGE = "Do not merge main without approval."
_MERGE_OUTPUT = json.dumps([{
    "span_index": 0,
    "action": "merge",
    "scope": "main",
    "polarity": "negative",
    "modality": "prohibition",
    "conditions": [{"term": "approval", "relation": "necessary"}],
}])
_PROMPT = b"/no_think\nExtract anchored policy clauses as JSON from the supplied spans.\n"
_GIB = 1024**3


@dataclass
class FakeCancel:
    requested: bool = False

    def cancelled(self) -> bool:
        return self.requested


class FakeEngine(Engine):
    engine_id = "llama.cpp"

    def __init__(self, *responses: str | LabError):
        self.responses = responses
        self.loaded = LoadedModel(handle="synthetic", profile_id="llm-compile", engine="llama.cpp", device="cuda:0")
        self.loads: list[tuple[ModelProfile, InstalledArtifact]] = []
        self.generations: list[tuple[LoadedModel, list[ChatMessage], SamplingParams, CancelToken]] = []
        self.unloads: list[LoadedModel] = []

    def load(self, profile: ModelProfile, artifact: InstalledArtifact) -> LoadedModel:
        self.loads.append((profile, artifact))
        return self.loaded

    def generate(
        self, model: LoadedModel, messages: list[ChatMessage], params: SamplingParams, cancel: CancelToken
    ) -> Iterator[GenerateEvent]:
        index = len(self.generations)
        self.generations.append((model, messages, params, cancel))
        assert index < len(self.responses), "Unexpected additional generation"
        response = self.responses[index]
        if isinstance(response, LabError):
            assert isinstance(cancel, FakeCancel)
            cancel.requested = True
            raise response
        middle = len(response) // 2
        yield GenerateEvent(seq=0, type="delta", text=response[:middle])
        yield GenerateEvent(seq=1, type="usage", usage={"completion_tokens": 1})
        yield GenerateEvent(seq=2, type="delta", text=response[middle:])
        yield GenerateEvent(seq=3, type="done")

    def unload(self, model: LoadedModel) -> None:
        self.unloads.append(model)


@dataclass(frozen=True)
class LocalFixture:
    asset_root: Path
    host: HostCapabilities

    def registry(self, *, max_repairs: int = 1, pinned_prompt: bool = False) -> ProfileRegistry:
        assets = []
        for role, filename in (("weights", "model.gguf"), ("tokenizer", "tokenizer.json")):
            data = (self.asset_root / filename).read_bytes()
            assets.append(PinnedAsset(role, filename, len(data), sha256(data).hexdigest()))
        prompt_hash = sha256(_PROMPT).hexdigest() if pinned_prompt else None
        if prompt_hash is not None:
            assets.append(PinnedAsset("prompt", "prompt.txt", len(_PROMPT), prompt_hash))
        spec = ProfileSpec(
            profile_id="llm-compile",
            repo_id="synthetic/model",
            revision="a" * 40,
            device_policy=DevicePolicy(("cuda:0",), ram_cap=12 * _GIB, vram_cap=8 * _GIB),
            required_ram=4 * _GIB,
            required_vram=2 * _GIB,
            assets=tuple(assets),
            tokenizer_sha256=assets[1].sha256,
            prompt_sha256=prompt_hash,
            entry_file="model.gguf",
            context_tokens=4096,
            sampling=SamplingParams(temperature=0, seed=7, max_tokens=257),
            max_repairs=max_repairs,
        )
        return ProfileRegistry(profiles=(spec,), approved={spec.profile_id: spec})


@pytest.fixture
def local_assets(tmp_path: Path) -> LocalFixture:
    (tmp_path / "model.gguf").write_bytes(b"synthetic gguf")
    (tmp_path / "tokenizer.json").write_bytes(b"{}")
    (tmp_path / "prompt.txt").write_bytes(_PROMPT)
    host = HostCapabilities(
        os="windows", python="3.12", cpu_logical=4, ram_total_bytes=16 * _GIB,
        ram_free_bytes=12 * _GIB, disk_free_bytes=16 * _GIB, online=False,
        gpus=(GpuInfo(index=0, name="synthetic CUDA", vram_total_bytes=8 * _GIB,
                      vram_free_bytes=8 * _GIB, backend="cuda"),),
    )
    return LocalFixture(tmp_path, host)


def _input(text: str) -> tuple[bytes, SpanBatch]:
    raw = text.encode("utf-8")
    source = RefV1(kind="source_version", id="source-local-test")
    parser_fp = sha256(b"test parser").hexdigest()
    quote_hash = sha256(raw).hexdigest()
    anchor = Anchor(source=source, start_byte=0, end_byte=len(raw), quote_hash=quote_hash, parser_fp=parser_fp)
    primary = PrimarySpan(0, len(raw), quote_hash, "text", anchor)
    return raw, SpanBatch(source, parser_fp, (primary,), {})


def _proposal(text: str, output: str, local_assets: LocalFixture) -> Proposal:
    engine = FakeEngine(output)
    result = extract_local_proposal(
        *_input(text), registry=local_assets.registry(), engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
    )
    assert len(engine.loads) == len(engine.generations) == 1
    assert engine.unloads == [engine.loaded]
    assert result.repair_attempts == 0
    return result.proposal


def test_mfx03_necessary(local_assets: LocalFixture) -> None:
    proposal = _proposal(_MERGE, _MERGE_OUTPUT, local_assets)

    assert proposal.eligible is True
    atom, = proposal.atoms
    assert (atom.action, atom.scope, atom.polarity, atom.modality) == ("merge", "main", "negative", "prohibition")
    assert atom.conditions == (Condition("approval", "necessary"),)


def test_mfx04_groups(local_assets: LocalFixture) -> None:
    source = "Emergency rollback requires owner AND ticket; read-only review requires A OR B."
    output = json.dumps([
        {"span_index": 0, "action": "rollback", "scope": "emergency", "polarity": "positive",
         "modality": "requirement", "groups": [{"operator": "AND", "terms": ["owner", "ticket"]}]},
        {"span_index": 0, "action": "review", "scope": "read-only", "polarity": "positive",
         "modality": "requirement", "groups": [{"operator": "OR", "terms": ["A", "B"]}]},
    ])
    proposal = _proposal(source, output, local_assets)

    assert proposal.eligible is True
    assert len(proposal.atoms) == 2
    groups = [(atom.action, group) for atom in proposal.atoms for group in atom.groups]
    assert len(groups) == 2
    assert all(isinstance(group, ConditionGroup) for _, group in groups)
    assert {(action, group.operator, frozenset(group.terms), group.relation) for action, group in groups} == {
        ("rollback", "AND", frozenset({"owner", "ticket"}), "necessary"),
        ("review", "OR", frozenset({"A", "B"}), "necessary"),
    }


def test_mfx09_omission(local_assets: LocalFixture) -> None:
    output = json.dumps([{
        "span_index": 0, "action": "notify", "scope": "owner", "polarity": "positive", "modality": "requirement",
    }])
    proposal = _proposal("Notify owner unless emergency.", output, local_assets)

    assert proposal.eligible is False
    assert [(gap.kind, gap.detail) for gap in proposal.coverage_gaps] == [("omitted_exception", "emergency")]


def test_mfx09_addition(local_assets: LocalFixture) -> None:
    output = json.dumps([{
        "span_index": 0, "action": "notify", "scope": "owner", "polarity": "positive",
        "modality": "requirement", "quantities": [{"value": 8, "unit": "h"}, {"value": 24, "unit": "h"}],
        "exceptions": ["emergency"],
    }])
    proposal = _proposal("Notify owner within 8h unless emergency.", output, local_assets)

    assert proposal.eligible is False
    assert [(gap.kind, gap.detail) for gap in proposal.coverage_gaps] == [("unsupported_claim", "24h")]


@pytest.mark.parametrize(
    ("responses", "max_repairs", "succeeds"),
    [
        pytest.param(("[{", _MERGE_OUTPUT), 1, True, id="malformed-then-valid"),
        pytest.param(("[{", "["), 1, False, id="malformed-twice"),
        pytest.param(("[{", "["), 2, False, id="hard-cap"),
        pytest.param(("[{",), 0, False, id="repair-disabled"),
        pytest.param(('[{"span_index": 0}]', _MERGE_OUTPUT), 1, True, id="missing-required-fields"),
        pytest.param(
            (_MERGE_OUTPUT.replace('"term": "approval"', '"term": "<think>"'), _MERGE_OUTPUT),
            1, True, id="opening-think-in-json",
        ),
        pytest.param(
            (_MERGE_OUTPUT.replace('"term": "approval"', '"term": "</think>"'), _MERGE_OUTPUT),
            1, True, id="closing-think-in-json",
        ),
        pytest.param(
            (_MERGE_OUTPUT.replace('"term": "approval"', '"term": "<|im_end|>"'), _MERGE_OUTPUT),
            1, True, id="control-marker-in-json",
        ),
    ],
)
def test_extract_repair(
    local_assets: LocalFixture, responses: tuple[str, ...], max_repairs: int, succeeds: bool
) -> None:
    engine = FakeEngine(*responses)
    extract = partial(
        extract_local_proposal, *_input(_MERGE),
        registry=local_assets.registry(max_repairs=max_repairs), engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
    )

    if succeeds:
        result = extract()
        assert result.proposal.eligible is True
        assert result.repair_attempts == 1
    else:
        with pytest.raises(LabError) as exc:
            extract()
        assert (exc.value.info.code, exc.value.info.stage, exc.value.info.retryable) == (
            "BAD_REQUEST", "extract", False,
        )

    assert len(engine.generations) == len(responses)
    assert len(engine.loads) == 1
    assert engine.unloads == [engine.loaded]


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("cpu", "UNSUPPORTED"),
        ("no-gpu", "INSUFFICIENT_VRAM"),
        ("low-ram", "INSUFFICIENT_MEMORY"),
        ("asset-drift", "INTEGRITY_FAILED"),
        ("online", "UNSUPPORTED"),
    ],
)
def test_local_profile_fail_closed(local_assets: LocalFixture, case: str, code: str) -> None:
    registry = local_assets.registry()
    engine = FakeEngine()
    host = local_assets.host
    if case == "no-gpu":
        host = host.model_copy(update={"gpus": ()})
    elif case == "low-ram":
        host = host.model_copy(update={"ram_free_bytes": 0})
    elif case == "asset-drift":
        weights = local_assets.asset_root / "model.gguf"
        weights.write_bytes(weights.read_bytes()[:-1] + b"!")

    with pytest.raises(LabError) as exc:
        extract_local_proposal(
            *_input(_MERGE), registry=registry, engine=engine, host=host, asset_root=local_assets.asset_root,
            runtime_root=None, cancel=FakeCancel(), device="cpu" if case == "cpu" else "cuda:0",
            network_policy="allow_hub" if case == "online" else "offline",
        )

    assert (exc.value.info.code, exc.value.info.stage) == (code, "profile")
    assert engine.loads == engine.generations == engine.unloads == []


@pytest.mark.parametrize("pinned_prompt", [False, True], ids=["frozen-template", "verified-file"])
def test_local_uses_selected_prompt_and_profile_sampling(local_assets: LocalFixture, pinned_prompt: bool) -> None:
    registry = local_assets.registry(pinned_prompt=pinned_prompt)
    spec, = registry.profiles
    engine = FakeEngine(_MERGE_OUTPUT)
    cancel = FakeCancel()
    artifact = InstalledArtifact(
        artifact_id="test-artifact", plan_digest="b" * 64,
        repo=PinnedRepo(kind="model", repo_id="synthetic/model", commit="a" * 40),
        files=(), local_dir=str(local_assets.asset_root), verified="local", installed_at="2026-12-20T00:00:00Z",
    )

    def factory(verified: ProfileSpec, paths: Mapping[str, Path]) -> InstalledArtifact:
        assert verified is spec
        assert paths["weights"] == local_assets.asset_root / "model.gguf"
        if pinned_prompt:
            assert paths["prompt"] == local_assets.asset_root / "prompt.txt"
        return artifact

    result = extract_local_proposal(
        *_input(_MERGE), registry=registry, engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=cancel, artifact_factory=factory,
    )

    template = _PROMPT if pinned_prompt else S3_EXTRACTION_PROMPT
    template_bytes = template.encode("utf-8") if isinstance(template, str) else template
    assert template_bytes.startswith(b"/no_think\n")
    assert result.prompt_sha256 == sha256(template_bytes).hexdigest()
    assert result.profile_id == spec.profile_id
    assert result.loaded_device == engine.loaded.device
    (_, used_artifact), = engine.loads
    assert used_artifact is artifact
    (loaded, messages, params, used_cancel), = engine.generations
    assert loaded is engine.loaded
    assert used_cancel is cancel
    assert (params.temperature, params.seed, params.max_tokens) == (0, 7, 257)
    assert any(message.content.startswith("/no_think\n") for message in messages)
    assert any(_MERGE in message.content for message in messages)
    if pinned_prompt:
        assert any(_PROMPT.decode("utf-8") in message.content for message in messages)
    assert engine.unloads == [engine.loaded]


def test_local_unloads_on_cancellation(local_assets: LocalFixture) -> None:
    error = LabError(ErrorInfo(code="CANCELLED", stage="generate", message="Cancelled", retryable=False))
    engine = FakeEngine(error)
    cancel = FakeCancel()

    with pytest.raises(LabError) as exc:
        extract_local_proposal(
            *_input(_MERGE), registry=local_assets.registry(), engine=engine, host=local_assets.host,
            asset_root=local_assets.asset_root, runtime_root=None, cancel=cancel,
        )

    assert exc.value.info.code == "CANCELLED"
    assert cancel.cancelled()
    assert len(engine.generations) == 1
    assert engine.unloads == [engine.loaded]
