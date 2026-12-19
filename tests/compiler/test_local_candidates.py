"""Local retrieval and comparison oracles for the S3 candidate port."""

from array import array
from hashlib import sha256
from pathlib import Path
import pytest

from cognia.compiler.atoms import Atom, Condition
from cognia.compiler.compare import Candidate
from cognia.domain.anchors import make_anchor
from cognia.runtime.profiles import DevicePolicy, ProfileRegistry, ProfileSpec


_PARSER_FP = sha256(b"nl3-local-candidate-fixture").hexdigest()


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
    return memoryview(array("f", values))


def _candidate_map(*items: Candidate) -> dict[str, Candidate]:
    return {item["id"]: item for item in items}


def _test_ports():
    spec = ProfileSpec(
        profile_id="e5-small", repo_id="fixture/e5", device_policy=DevicePolicy(("cpu",), ram_cap=1),
        required_ram=1, dimensions=2, query_prefix="query: ", passage_prefix="passage: ",
    )

    class Registry(ProfileRegistry):
        def verify_and_load(self, profile_id, *, asset_root, device, host, loader, network_policy):
            if device != "cpu":
                from cognia.contracts.lab import ErrorInfo, LabError

                raise LabError(ErrorInfo(
                    code="UNSUPPORTED", stage="profile", message="Device is not allowed.", retryable=False,
                ))
            return spec, loader(spec, {})

    class Engine:
        engine_id = "fixture"

        def __init__(self):
            self.calls = []
            self.unloads = []
            self.loaded = object()

        def load_profile(self, spec, asset_root, device):
            return self.loaded

        def embed(self, loaded, texts):
            self.calls.append((loaded, texts))
            return [[1.0, 0.0]]

        def unload(self, loaded):
            self.unloads.append(loaded)

    return Registry(profiles=(spec,), approved={"e5-small": spec}), Engine()


def _compare(*args, **kwargs):
    from cognia.compiler.local_candidates import compare_local_candidate

    return compare_local_candidate(*args, **kwargs)


def test_mfx05_equivalence(tmp_path: Path) -> None:
    a = _candidate("A", "requires approval to merge main")
    b = _candidate("B", "allows merge only with approval", modality="permission")
    dense = ({"B": _vector(1.0, 0.0)},)
    result = _compare(
        a, query_text="approval merge", overlay_candidates=_candidate_map(b),
        authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lambda _: ["B"],
        dense_batches=dense, registry=_test_ports()[0], embed_engine=_test_ports()[1],
        host=object(), asset_root=tmp_path,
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
    b = _candidate("B", "approval required")
    c = _candidate("C", "approval required")
    result = _compare(
        a, query_text="approval", overlay_candidates=_candidate_map(b, c),
        authorized_ids={"A", "B", "C"}, entity_ids_by_label={},
        lexical_search=lambda _: ["B", "C"],
    )
    assert result.comparison.transitive_merges == ()


def test_mfx28_origin() -> None:
    candidate = _candidate("root", "approval required")
    first = _candidate("quote-1", "approval required", origin_id="ai-output", turn_id="turn-1")
    second = _candidate("quote-2", "approval required", origin_id="ai-output-copy", turn_id="turn-1")
    result = _compare(
        candidate, query_text="approval", overlay_candidates=_candidate_map(first, second),
        authorized_ids={"root", "quote-1", "quote-2"}, entity_ids_by_label={},
        lexical_search=lambda _: ["quote-1", "quote-2"],
    )
    assert result.comparison.corroborating_origin_ids == ("ai-output",)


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


def test_local_candidates_prefilter_and_e5_cpu(tmp_path: Path) -> None:
    a = _candidate("A", "approval required")
    rival = _candidate("B", "approval required")
    registry, engine = _test_ports()
    result = _compare(
        a, query_text="approval", overlay_candidates=_candidate_map(rival),
        authorized_ids={"A", "B"}, entity_ids_by_label={},
        lexical_search=lambda _: ["B", "secret"],
        dense_batches=({"B": _vector(1.0, 0.0), "secret": _vector(1.0, 0.0)},),
        registry=registry, embed_engine=engine, host=object(), asset_root=tmp_path,
    )
    assert result.retrieved_candidate_ids == ("B",)
    assert len(engine.calls) == len(engine.unloads) == 1
    assert engine.calls[0][1] == ["query: approval"]
    assert result.embedding_profile_id == "e5-small"

    denied_registry, denied = _test_ports()
    with pytest.raises(Exception) as error:
        _compare(
            a, query_text="approval", overlay_candidates=_candidate_map(rival),
            authorized_ids={"A", "B"}, entity_ids_by_label={}, lexical_search=lambda _: [],
            dense_batches=({"B": _vector(1.0, 0.0)},), registry=denied_registry,
            embed_engine=denied, host=object(), asset_root=tmp_path, embed_device="cuda:0",
        )
    assert getattr(error.value, "info", None).code == "UNSUPPORTED"
    assert denied.calls == []
