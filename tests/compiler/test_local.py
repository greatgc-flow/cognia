from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from cognia.compiler.atoms import Condition, ConditionGroup, Proposal
from cognia.compiler.local import _default_artifact, _parse_atoms, extract_local_proposal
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
from cognia.lab.engines.llamacpp import LlamaCppEngine
from cognia.lab.engines.runtime_bundle import read_bundles
from cognia.runtime import profiles
from cognia.runtime.profiles import DEFAULT_PROFILES, S3_EXTRACTION_PROMPT, PinnedAsset, ProfileRegistry, ProfileSpec
from cognia.system.host import SystemHostProbe


_MERGE = "Do not merge main without approval."
_MERGE_OUTPUT = json.dumps([{
    "span_index": 0,
    "action": "merge",
    "scope": "main",
    "polarity": "negative",
    "modality": "prohibition",
    "conditions": [{"term": "approval", "relation": "necessary"}],
}])
_NESTED_QUALIFIERS_REPLY = json.dumps([{
    "span_index": 0,
    "action": "merge",
    "scope": "main",
    "polarity": "negative",
    "modality": "prohibition",
    "qualifiers": {
        "conditions": [{"term": "approval", "relation": "necessary"}],
        "groups": [],
        "quantities": [],
        "exceptions": [],
    },
}])
_COMPILE_PROFILE = DEFAULT_PROFILES["llm-compile"]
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

    def registry(self, *, max_repairs: int = 1) -> ProfileRegistry:
        assets = []
        for role, filename in (("weights", "model.gguf"), ("tokenizer", "tokenizer.json")):
            data = (self.asset_root / filename).read_bytes()
            assets.append(PinnedAsset(role, filename, len(data), sha256(data).hexdigest()))
        prompt_pin, = (asset for asset in _COMPILE_PROFILE.assets if asset.role == "prompt")
        assets.append(prompt_pin)
        spec = replace(
            _COMPILE_PROFILE, repo_id="synthetic/model",
            revision="a" * 40,
            required_ram=4 * _GIB,
            required_vram=2 * _GIB,
            assets=tuple(assets),
            asset_sha256=None,
            tokenizer_sha256=assets[1].sha256,
            entry_file="model.gguf",
            context_tokens=4096,
            sampling=SamplingParams(temperature=0, seed=7, max_tokens=257),
            max_repairs=max_repairs,
        )
        return ProfileRegistry(profiles=(spec,), approved={spec.profile_id: spec})


@pytest.fixture
def local_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalFixture:
    # The fake engine needs no installed CUDA runtime. Asset pins are verified by the registry.
    monkeypatch.setattr(profiles, "_verify_profile_pins", lambda spec, runtime_root: None)
    (tmp_path / "model.gguf").write_bytes(b"synthetic gguf")
    (tmp_path / "tokenizer.json").write_bytes(b"{}")
    prompt_pin, = (asset for asset in _COMPILE_PROFILE.assets if asset.role == "prompt")
    (tmp_path / prompt_pin.relative_path).write_bytes(S3_EXTRACTION_PROMPT)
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


def _merge_after_unanchored_span() -> tuple[bytes, SpanBatch]:
    prefix = b"Merge policy\n"
    raw, batch = _input(_MERGE)
    anchored, = batch.primary
    assert anchored.anchor is not None
    anchor = Anchor(
        source=batch.source, start_byte=len(prefix), end_byte=len(prefix) + len(raw),
        quote_hash=anchored.anchor["quote_hash"], parser_fp=anchored.anchor["parser_fp"],
    )
    leading = PrimarySpan(0, len(prefix), sha256(prefix).hexdigest(), "text", None)
    shifted = replace(
        anchored, start_byte=anchor["start_byte"], end_byte=anchor["end_byte"], anchor=anchor,
    )
    return prefix + raw, replace(batch, primary=(leading, shifted))


def test_local_prompt_indices_cite_original_primary_spans(local_assets: LocalFixture) -> None:
    raw, batch = _merge_after_unanchored_span()
    engine = FakeEngine(_MERGE_OUTPUT.replace('"span_index": 0', '"span_index": 1'))

    result = extract_local_proposal(
        raw, batch, registry=local_assets.registry(), engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
    )

    (_, messages, _, _), = engine.generations
    assert json.loads(messages[1].content) == [{"span_index": 1, "text": _MERGE}]
    assert result.repair_attempts == 0
    atom, = result.proposal.atoms
    assert atom.evidence == batch.primary[1].anchor


def test_mfx02_invalid_span_utf8_raises_bad_request(local_assets: LocalFixture) -> None:
    raw = b"\xff\xfe"
    source = RefV1(kind="source_version", id="source-local-invalid-utf8")
    parser_fp = sha256(b"test parser").hexdigest()
    anchor = Anchor(source=source, start_byte=0, end_byte=len(raw), quote_hash=sha256(raw).hexdigest(), parser_fp=parser_fp)
    batch = SpanBatch(source, parser_fp, (PrimarySpan(0, len(raw), sha256(raw).hexdigest(), "text", anchor),), {})
    engine = FakeEngine(_MERGE_OUTPUT)

    with pytest.raises(LabError) as exc:
        extract_local_proposal(
            raw, batch, registry=local_assets.registry(), engine=engine, host=local_assets.host,
            asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
        )

    assert (exc.value.info.code, exc.value.info.stage, exc.value.info.retryable) == ("BAD_REQUEST", "extract", False)
    assert len(engine.generations) == 0
    assert len(engine.loads) == len(engine.unloads)


def test_mfx02_pending_invalid_utf8_ignored(local_assets: LocalFixture) -> None:
    raw, valid_batch = _input(_MERGE)
    valid, = valid_batch.primary
    assert valid.anchor is not None
    invalid = b"\xff\xfe"
    raw = invalid + raw
    anchor = Anchor(
        source=valid_batch.source, start_byte=len(invalid), end_byte=len(raw),
        quote_hash=valid.anchor["quote_hash"], parser_fp=valid.anchor["parser_fp"],
    )
    pending = PrimarySpan(0, len(invalid), sha256(invalid).hexdigest(), "text", None)
    anchored = replace(valid, start_byte=len(invalid), end_byte=len(raw), anchor=anchor)
    batch = replace(valid_batch, primary=(pending, anchored))
    engine = FakeEngine(_MERGE_OUTPUT.replace('"span_index": 0', '"span_index": 1'))

    result = extract_local_proposal(
        raw, batch, registry=local_assets.registry(), engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
    )

    assert result.proposal.coverage_gaps == ()
    assert len(result.proposal.atoms) == 1


def test_s3_rejects_nested_qualifiers_object() -> None:
    _, batch = _input(_MERGE)

    with pytest.raises(ValueError, match=r"^Invalid atom fields\.$"):
        _parse_atoms(_NESTED_QUALIFIERS_REPLY, batch)


def test_s3_repair_includes_prior_reply_and_reason(local_assets: LocalFixture) -> None:
    raw, batch = _input(_MERGE)
    engine = FakeEngine(_NESTED_QUALIFIERS_REPLY, _MERGE_OUTPUT)

    result = extract_local_proposal(
        raw, batch, registry=local_assets.registry(), engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
    )

    assert result.repair_attempts == 1
    atom, = result.proposal.atoms
    assert atom.evidence == batch.primary[0].anchor
    first, retry = (messages for _, messages, _, _ in engine.generations)
    assert retry[:-2] == first
    invalid_reply, repair = retry[-2:]
    assert invalid_reply.role == "assistant"
    assert invalid_reply.content == _NESTED_QUALIFIERS_REPLY
    assert repair.role == "user"
    assert "Invalid atom fields." in repair.content


@pytest.mark.parametrize(
    "invalid_fields",
    [
        pytest.param({"span_index": 0}, id="unanchored"),
        pytest.param({"span_index": 2}, id="out-of-range"),
        pytest.param({"polarity": "neutral"}, id="polarity"),
        pytest.param({"quantities": [{"value": True, "unit": "h"}]}, id="bool-quantity"),
        pytest.param({"quantities": [{"value": float("inf"), "unit": "h"}]}, id="non-finite-quantity"),
        pytest.param({"groups": [{"operator": "XOR", "terms": ["owner", "ticket"]}]}, id="group-operator"),
    ],
)
def test_local_invalid_atom_repairs_once_then_raises(
    local_assets: LocalFixture, invalid_fields: dict[str, object],
) -> None:
    raw, batch = _merge_after_unanchored_span()
    atom, = json.loads(_MERGE_OUTPUT)
    atom.update({"span_index": 1} | invalid_fields)
    output = json.dumps([atom])
    engine = FakeEngine(output, output)

    with pytest.raises(LabError) as exc:
        extract_local_proposal(
            raw, batch, registry=local_assets.registry(), engine=engine, host=local_assets.host,
            asset_root=local_assets.asset_root, runtime_root=None, cancel=FakeCancel(),
        )

    assert (exc.value.info.code, exc.value.info.stage) == ("BAD_REQUEST", "extract")
    first, retry = (messages for _, messages, _, _ in engine.generations)
    assert retry[:-2] == first
    assert retry[-2] == ChatMessage(role="assistant", content=output)
    assert "previous response was invalid" in retry[-1].content
    assert engine.unloads == [engine.loaded]


def test_local_artifact_resolves_relative_paths(local_assets: LocalFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(local_assets.asset_root.parent)
    root = Path(local_assets.asset_root.name)
    path = root / "model.gguf"

    artifact = _default_artifact(_COMPILE_PROFILE, {"weights": path}, root.resolve())

    assert artifact.local_dir == str(root.resolve())
    file, = artifact.files
    assert file.path == "model.gguf"


def test_local_artifact_rejects_path_outside_root(
    local_assets: LocalFixture, tmp_path_factory: pytest.TempPathFactory,
) -> None:
    outside = tmp_path_factory.getbasetemp() / "outside.gguf"
    outside.write_bytes(b"synthetic gguf")

    with pytest.raises(LabError) as exc:
        _default_artifact(_COMPILE_PROFILE, {"weights": outside}, local_assets.asset_root)

    assert (exc.value.info.code, exc.value.info.stage) == ("INTEGRITY_FAILED", "extract")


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


@pytest.mark.parametrize(
    ("loaded_device", "allowed"),
    [("cuda:0+cpu", True), ("cpu", False), ("cuda:1", False), ("cuda:1+cpu", False)],
)
def test_local_accepts_cuda_host_hybrid_device_tag(
    local_assets: LocalFixture, loaded_device: str, allowed: bool,
) -> None:
    engine = FakeEngine(_MERGE_OUTPUT)
    engine.loaded = engine.loaded.model_copy(update={"device": loaded_device})
    extract = partial(
        extract_local_proposal, *_input(_MERGE), registry=local_assets.registry(),
        engine=engine, host=local_assets.host, asset_root=local_assets.asset_root,
        runtime_root=None, cancel=FakeCancel(), device="cuda:0",
    )

    if allowed:
        assert extract().loaded_device == "cuda:0+cpu"
        assert len(engine.generations) == 1
    else:
        with pytest.raises(LabError) as caught:
            extract()
        assert caught.value.info.code == "UNSUPPORTED"
        assert engine.generations == []
    assert engine.unloads == [engine.loaded]


@pytest.mark.live
def test_s3_local_extract_live_cuda() -> None:
    asset_value = os.environ.get("COGNIA_LLM_ASSET_ROOT")
    runtime_value = os.environ.get("COGNIA_RUNTIME_ROOT")
    if not asset_value or not runtime_value:
        missing = [name for name, value in (
            ("COGNIA_LLM_ASSET_ROOT", asset_value), ("COGNIA_RUNTIME_ROOT", runtime_value),
        ) if not value]
        pytest.skip(f"set {', '.join(missing)} for local CUDA extraction")
    asset_root = Path(asset_value).resolve(strict=True)
    runtime_root = Path(runtime_value).resolve(strict=True)
    host = SystemHostProbe(asset_root).probe()
    if not any(
        gpu.index == 0 and gpu.backend == "cuda" and gpu.vram_free_bytes is not None
        and gpu.vram_free_bytes >= _COMPILE_PROFILE.required_vram
        for gpu in host.gpus
    ):
        pytest.skip("CUDA GPU 0 lacks the free VRAM required by llm-compile")
    executable = read_bundles()["cuda13"].installed(runtime_root)
    assert executable is not None, "COGNIA_RUNTIME_ROOT lacks the verified b13171-cuda13 installation"
    engine = LlamaCppEngine(asset_root.parent, executable, "b13171", variant="cuda13", host=lambda: host)
    raw, batch = _input(_MERGE)

    result = extract_local_proposal(
        raw, batch, registry=ProfileRegistry(), engine=engine, host=host, asset_root=asset_root,
        runtime_root=runtime_root, cancel=FakeCancel(), profile_id="llm-compile",
        device="cuda:0", network_policy="offline",
    )

    assert result.profile_id == "llm-compile"
    assert result.prompt_sha256 == DEFAULT_PROFILES["llm-compile"].prompt_sha256
    assert result.loaded_device in ("cuda:0", "cuda:0+cpu")
    assert result.repair_attempts <= 1
    assert result.proposal.atoms
    for atom in result.proposal.atoms:
        assert atom.evidence == batch.primary[0].anchor
        assert Condition("approval", "sufficient") not in atom.conditions
        assert not any(
            group.relation == "sufficient" and "approval" in group.terms for group in atom.groups
        )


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
def test_local_uses_selected_prompt_and_profile_sampling(
    local_assets: LocalFixture, pinned_prompt: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = local_assets.registry()
    spec, = registry.profiles
    if not pinned_prompt:
        verify_paths = profiles._verified_paths

        def model_paths(spec: ProfileSpec, root: Path) -> dict[str, Path]:
            paths = verify_paths(spec, root)
            del paths["prompt"]
            return paths

        monkeypatch.setattr(profiles, "_verified_paths", model_paths)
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
            assert paths["prompt"] == local_assets.asset_root / "compile.txt"
        return artifact

    result = extract_local_proposal(
        *_input(_MERGE), registry=registry, engine=engine, host=local_assets.host,
        asset_root=local_assets.asset_root, runtime_root=None, cancel=cancel, artifact_factory=factory,
    )

    assert result.prompt_sha256 == _COMPILE_PROFILE.prompt_sha256
    assert result.profile_id == spec.profile_id
    assert result.loaded_device == engine.loaded.device
    (_, used_artifact), = engine.loads
    assert used_artifact is artifact
    (loaded, messages, params, used_cancel), = engine.generations
    assert loaded is engine.loaded
    assert used_cancel is cancel
    assert (params.temperature, params.seed, params.max_tokens) == (0, 7, 257)
    system_message, user_message = messages
    assert system_message.role == "system"
    assert system_message.content == S3_EXTRACTION_PROMPT.decode("utf-8").removesuffix("{source_text}")
    assert user_message.role == "user"
    assert json.loads(user_message.content) == [{"span_index": 0, "text": _MERGE}]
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
