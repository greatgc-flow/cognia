"""Local retrieval and comparison oracles for the S3 candidate port."""

from array import array
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.compiler.atoms import Atom, Condition
from cognia.compiler.compare import Candidate
from cognia.contracts.lab import ErrorInfo, HostCapabilities, LabError, LoadedModel
from cognia.domain.anchors import make_anchor
from cognia.runtime.profiles import DEFAULT_PROFILES, PinnedAsset, ProfileRegistry


_PARSER_FP = sha256(b"nl3-local-candidate-fixture").hexdigest()
_E5_SMALL = DEFAULT_PROFILES["e5-small"]


def _candidate(
    candidate_id: str,
    text: str,
    *,
    modality: str = "requirement",
    condition: str = "approval",
    origin_id: str | None = None,
    mandatory: bool = False,
    entity_label: str | None = None,
    turn_id: str | None = None,
) -> Candidate:
    raw = text.encode("utf-8")
    result: Candidate = {
        "id": candidate_id,
        "atom": Atom(
            action="merge", scope="main", polarity="positive", modality=modality,
            evidence=make_anchor(
                {"namespace": "fixture", "kind": "source_version", "id": candidate_id, "revision": 1},
                raw, 0, len(raw), _PARSER_FP,
            ),
            conditions=(Condition(condition, "necessary"),) if condition else (),
        ),
        "effective_interval": ("2026-01-01", "2027-01-01"),
        "origin_id": origin_id or candidate_id,
        "mandatory": mandatory,
    }
    if entity_label is not None:
        result["entity_label"] = entity_label
    if turn_id is not None:
        result["turn_id"] = turn_id
    return result


def _vector(*values: float) -> memoryview:
    padding = [0.0] * ((_E5_SMALL.dimensions or 0) - len(values))
    return memoryview(array("f", [*values, *padding]))


def _candidate_map(*items: Candidate) -> dict[str, Candidate]:
    return {item["id"]: item for item in items}


@pytest.fixture
def e5_ports(tmp_path):
    files = {
        "weights": ("model.safetensors", b"synthetic safetensors"),
        "tokenizer": ("tokenizer.json", b'{"synthetic":true}'),
    }
    paths = {role: tmp_path / name for role, (name, _) in files.items()}
    assets = []
    for role, (name, payload) in files.items():
        paths[role].write_bytes(payload)
        assets.append(PinnedAsset(
            role=role, relative_path=name, size_bytes=len(payload), sha256=sha256(payload).hexdigest(),
        ))
    spec = replace(
        _E5_SMALL, assets=tuple(assets), asset_sha256=None, tokenizer_sha256=assets[1].sha256,
    )
    registry = ProfileRegistry(profiles=(spec,), approved={spec.profile_id: spec})
    host = HostCapabilities(
        os="Windows", python="3.12", cpu_logical=8, ram_total_bytes=32 * 1024**3,
        ram_free_bytes=spec.required_ram, disk_free_bytes=64 * 1024**3,
    )
    loaded = LoadedModel(handle="fixture", profile_id=spec.profile_id, engine="transformers", device="cpu")
    engine = Mock(spec_set=["embed", "unload"])
    engine.embed.return_value = [_vector(1.0, 0.0).tolist()]
    loader = Mock(return_value=loaded)
    return {
        "registry": registry, "embed_engine": engine, "embed_loader": loader,
        "host": host, "asset_root": tmp_path,
    }, spec, paths, loaded


def _compare(*args, **kwargs):
    from cognia.compiler.local_candidates import compare_local_candidate

    return compare_local_candidate(*args, **kwargs)


def test_mfx05_equivalence() -> None:
    a = _candidate("A", "requires approval to merge main")
    b = _candidate("B", "allows merge only with approval", modality="permission")
    result = _compare(
        a, query_text="approval merge", overlay_candidates=_candidate_map(b),
        authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lambda _: ["B"],
    )
    assert result.comparison.relations == {
        ("A", "B"): "equivalent", ("B", "A"): "equivalent",
    }
    assert result.retrieved_candidate_ids == ("B",)


def test_mfx05_contradiction() -> None:
    a = _candidate("A", "requires approval to merge main")
    b = _candidate("B", "allows merge only with approval", modality="permission")
    c = _candidate("C", "allows merge without approval", modality="permission", condition="no approval")
    result = _compare(
        a, query_text="approval", overlay_candidates=_candidate_map(b, c),
        authorized_ids={"A", "B", "C"}, entity_ids_by_label={},
        lexical_search=lambda _: ["B", "C"],
    )
    assert result.comparison.relations[("A", "C")] == "contradicts"
    from_b = _compare(
        b, query_text="approval", overlay_candidates=_candidate_map(c),
        authorized_ids={"B", "C"}, entity_ids_by_label={}, lexical_search=lambda _: ["C"],
    )
    assert from_b.comparison.relations[("B", "C")] == "contradicts"


def test_mfx05_transitive() -> None:
    a = _candidate("A", "approval required")
    b = _candidate("B", "merge allowed without approval", modality="permission", condition="no approval")
    c = _candidate("C", "approval required")
    a["effective_interval"] = ("2026-01-01", "2026-07-01")
    c["effective_interval"] = ("2026-07-01", "2027-01-01")
    from_a = _compare(
        a, query_text="approval", overlay_candidates=_candidate_map(b, c),
        authorized_ids={"A", "B", "C"}, entity_ids_by_label={},
        lexical_search=lambda _: ["B", "C"],
    )
    from_b = _compare(
        b, query_text="approval", overlay_candidates=_candidate_map(a, c),
        authorized_ids={"A", "B", "C"}, entity_ids_by_label={},
        lexical_search=lambda _: ["A", "C"],
    )
    assert from_a.comparison.relations[("A", "B")] == "contradicts"
    assert from_b.comparison.relations[("B", "C")] == "contradicts"
    assert from_a.comparison.relations[("A", "C")] == "unrelated"
    assert from_a.comparison.transitive_merges == from_b.comparison.transitive_merges == ()


def test_mfx28_origin() -> None:
    candidate = _candidate("root", "approval required", origin_id="ai-output", turn_id="turn-1")
    first = _candidate("quote-1", "approval required", origin_id="ai-output", turn_id="turn-1")
    second = _candidate("quote-2", "approval required", origin_id="ai-output-copy", turn_id="turn-1")
    result = _compare(
        candidate, query_text="approval", overlay_candidates=_candidate_map(first, second),
        authorized_ids={"root", "quote-1", "quote-2"}, entity_ids_by_label={},
        lexical_search=lambda _: ["quote-1", "quote-2"],
    )
    assert result.comparison.relations[("root", "quote-1")] == "equivalent"
    assert result.comparison.relations[("root", "quote-2")] == "equivalent"
    assert result.comparison.corroborating_origin_ids == ()


def test_mfx29_entity() -> None:
    candidate = _candidate("kim", "Kim approval required", entity_label="Kim")
    rival = _candidate("rival", "Kim approval required", entity_label="Kim")
    result = _compare(
        candidate, query_text="Kim", overlay_candidates=_candidate_map(rival),
        authorized_ids={"kim", "rival"}, entity_ids_by_label={"Kim": ("id-2", "id-1")},
        lexical_search=lambda _: ["rival"],
    )
    assert (result.comparison.status, result.comparison.pending_reason,
            result.comparison.pending_entity_ids, result.comparison.irreversible_merges) == (
        "pending", "ambiguous_entity", {"Kim": ("id-1", "id-2")}, (),
    )


def test_local_candidates_prefilter_and_e5_cpu(e5_ports) -> None:
    a = _candidate("A", "approval required")
    rival = _candidate("B", "approval required")
    ports, spec, paths, loaded = e5_ports
    engine = ports["embed_engine"]
    result = _compare(
        a, query_text="approval", overlay_candidates=_candidate_map(rival),
        authorized_ids={"A", "B"}, entity_ids_by_label={},
        lexical_search=lambda _: ["secret"],
        dense_batches=iter(({}, {"B": _vector(1.0, 0.0), "dense-secret": _vector(1.0, 0.0)})),
        **ports,
    )
    assert result.retrieved_candidate_ids == ("B",)
    ports["embed_loader"].assert_called_once_with(spec, paths)
    engine.embed.assert_called_once_with(loaded, ["query: approval"])
    engine.unload.assert_called_once_with(loaded)
    assert result.embedding_profile_id == "e5-small"


@pytest.mark.parametrize(
    ("policy", "message"),
    [
        ({"embed_device": "cuda:0"}, "Device is not allowed for this profile."),
        ({"network_policy": "allow_hub"}, "Profiles require offline loading."),
    ],
    ids=["cuda-device", "non-offline"],
)
def test_local_candidates_policy_denies_before_loading(e5_ports, policy, message) -> None:
    ports, _, _, _ = e5_ports
    engine = ports["embed_engine"]
    with pytest.raises(LabError) as error:
        _compare(
            _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
            authorized_ids={"B"}, entity_ids_by_label={}, lexical_search=lambda _: [],
            dense_batches=({"B": _vector(1.0, 0.0)},), **ports, **policy,
        )
    assert error.value.info.code == "UNSUPPORTED"
    assert error.value.info.message == message
    ports["embed_loader"].assert_not_called()
    engine.embed.assert_not_called()


@pytest.mark.parametrize("batches", [(), ({}, {})], ids=["no-batches", "all-empty"])
def test_local_candidates_empty_dense_batches_skip_loading(e5_ports, batches) -> None:
    ports, _, _, _ = e5_ports
    engine = ports["embed_engine"]
    result = _compare(
        _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
        authorized_ids={"B"}, entity_ids_by_label={}, lexical_search=lambda _: ["B"],
        dense_batches=iter(batches), **ports,
    )
    ports["embed_loader"].assert_not_called()
    engine.embed.assert_not_called()
    assert result.retrieved_candidate_ids == ("B",)
    assert result.embedding_profile_id is None


def test_dense_batches_stream_lazily(e5_ports, monkeypatch) -> None:
    from cognia.compiler import local_candidates

    ports, _, _, loaded = e5_ports
    yielded = 0

    def batches():
        nonlocal yielded
        for index in range(3):
            yielded += 1
            yield {f"candidate-{index}": _vector(1.0, 0.0)}

    scan_calls = []

    def scan(_query, *, read_batches, **_kwargs):
        assert yielded == 1
        scanned = tuple(read_batches(None, None, None, None))
        scan_calls.append(scanned)
        return []

    monkeypatch.setattr(local_candidates, "scan_exact_dense", scan)
    def load(*_args, **_kwargs):
        assert yielded == 1
        return loaded

    def embed(*_args):
        assert yielded == 1
        return [_vector(1.0, 0.0).tolist()]

    ports["embed_loader"].side_effect = load
    ports["embed_engine"].embed.side_effect = embed
    _compare(
        _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
        authorized_ids={"A"}, entity_ids_by_label={}, lexical_search=lambda _: [],
        dense_batches=batches(), **ports,
    )
    assert yielded == 3
    assert len(scan_calls) == 1 and len(scan_calls[0]) == 3

    yielded = 0
    ports["embed_loader"].side_effect = None
    ports["embed_loader"].return_value = loaded
    ports["embed_engine"].unload.reset_mock()
    ports["embed_engine"].embed.side_effect = RuntimeError("embed failed")
    with pytest.raises(RuntimeError, match="embed failed"):
        _compare(
            _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
            authorized_ids={"A"}, entity_ids_by_label={}, lexical_search=lambda _: [],
            dense_batches=batches(), **ports,
        )
    assert yielded == 1
    ports["embed_engine"].unload.assert_called_once_with(loaded)


def test_d8_local_candidates_real_scan_multi_batch_top_k(e5_ports) -> None:
    ports, _, _, _ = e5_ports
    v = _vector(1.0, 1.0)
    w = _vector(1.0, 0.0)
    yielded = 0

    def batches():
        nonlocal yielded
        for batch in ({"a": v, "b": v}, {"z": v}, {"c": w}):
            yielded += 1
            yield batch

    def embed(*_args):
        assert yielded == 1
        return [_vector(1.0, 1.0).tolist()]

    ports["embed_engine"].embed.side_effect = embed
    result = _compare(
        _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
        authorized_ids={"a", "b", "c", "z"}, entity_ids_by_label={}, lexical_search=lambda _: [],
        dense_batches=batches(), dense_top_k=2, **ports,
    )

    assert (result.retrieved_candidate_ids, yielded) == (("a", "b"), 3)


@pytest.mark.parametrize("missing", ["registry", "embed_engine", "embed_loader", "host", "asset_root"])
def test_missing_dense_dependencies_raise_lab_error(e5_ports, missing) -> None:
    ports, _, _, _ = e5_ports
    loader = ports["embed_loader"]
    ports[missing] = None
    with pytest.raises(LabError) as error:
        _compare(
            _candidate("A", "approval required"), query_text="approval", overlay_candidates={},
            authorized_ids={"A"}, entity_ids_by_label={}, lexical_search=lambda _: [],
            dense_batches=({"A": _vector(1.0, 0.0)},), **ports,
        )
    assert error.value.info == ErrorInfo(
        code="INVALID_ARGUMENT", stage="retrieve", retryable=False,
        message="Dense retrieval requires a profile registry, engine, loader, host, and asset root.",
    )
    loader.assert_not_called()


def test_overlay_rejects_mismatched_candidate_id(e5_ports, monkeypatch) -> None:
    from cognia.compiler.local_candidates import Comparator

    candidate = _candidate("A", "approval required")
    mismatched = _candidate("outside", "approval required")
    ports, _, _, _ = e5_ports
    lexical_search = Mock(return_value=["authorized"])
    compare_overlay = Mock()
    monkeypatch.setattr(Comparator, "compare_overlay", compare_overlay)

    with pytest.raises(ValueError, match="overlay.*(key|mapping|candidate)"):
        _compare(
            candidate, query_text="approval",
            overlay_candidates={"authorized": mismatched},
            authorized_ids={"A", "authorized"}, entity_ids_by_label={},
            lexical_search=lexical_search,
            dense_batches=({"authorized": _vector(1.0, 0.0)},), **ports,
        )

    lexical_search.assert_not_called()
    ports["embed_loader"].assert_not_called()
    compare_overlay.assert_not_called()


def test_overlay_accepts_matching_candidate_id(e5_ports) -> None:
    candidate = _candidate("A", "approval required")
    rival = _candidate("B", "approval required")
    ports, _, _, _ = e5_ports
    lexical_search = Mock(return_value=["B"])

    result = _compare(
        candidate, query_text="approval", overlay_candidates={"B": rival},
        authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lexical_search, **ports,
    )

    lexical_search.assert_called_once_with("approval")
    ports["embed_loader"].assert_not_called()
    assert result.retrieved_candidate_ids == ("B",)
    assert result.comparison.relations == {
        ("A", "B"): "equivalent", ("B", "A"): "equivalent",
    }


def test_overlay_ignores_unauthorized_mismatched_candidate_id() -> None:
    candidate = _candidate("A", "approval required")
    rival = _candidate("B", "approval required")
    mismatched = _candidate("outside", "approval required", mandatory=True)
    result = _compare(
        candidate, query_text="approval", overlay_candidates={"B": rival, "unrelated": mismatched},
        authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lambda _: ["B"],
    )

    assert result.retrieved_candidate_ids == ("B",)
    assert result.comparison.relations == {
        ("A", "B"): "equivalent", ("B", "A"): "equivalent",
    }


def test_overlay_accepts_matching_candidate_id_from_dense_retrieval(e5_ports) -> None:
    candidate = _candidate("A", "approval required")
    rival = _candidate("B", "approval required")
    ports, spec, paths, loaded = e5_ports
    result = _compare(
        candidate, query_text="approval", overlay_candidates={"B": rival},
        authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lambda _: [],
        dense_batches=({"B": _vector(1.0, 0.0)},), **ports,
    )

    ports["embed_loader"].assert_called_once_with(spec, paths)
    ports["embed_engine"].embed.assert_called_once_with(loaded, ["query: approval"])
    ports["embed_engine"].unload.assert_called_once_with(loaded)
    assert result.retrieved_candidate_ids == ("B",)
    assert result.comparison.relations == {
        ("A", "B"): "equivalent", ("B", "A"): "equivalent",
    }
