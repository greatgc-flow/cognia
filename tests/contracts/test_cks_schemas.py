"""CKS W0-A contract freeze-candidate tests (Rev.5 §§7.4.1, 21-24; G0_REVIEW DTO-01..08).

Shape checks only: a schema pass never proves business semantics (Rev.5 §24.2, DTO-07).
Tests that need `jsonschema` skip when it is not importable; such runs are NOT_RUN, not PASS.
"""
from __future__ import annotations

import copy
import hashlib
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
V1 = ROOT / "contracts" / "cks" / "v1"
PKG = ROOT / "docs" / "design" / "package"
REV5_SHA256 = "8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d"
DIALECT = "https://json-schema.org/draft/2020-12/schema"
REVISED_SCHEMA_IDS = {
    "common", "search.result", "trace.result", "correct.request", "kb_propose.request",
    "restore.result", "relocate.result", "status.result",
}

# Rev.5 §22.1 application methods (revoke/purge, status/cancel, backup/restore/relocate,
# capabilities/doctor split exactly as in the operation candidate).
S22_OPERATIONS = {
    "capture", "compile", "proposal_read", "approve", "search", "read", "trace", "context",
    "patch", "correct", "revoke", "purge", "status", "cancel", "audit", "backup", "restore",
    "relocate", "capabilities", "doctor",
}
# Rev.5 §22.1 MCP initial surface; approval, purge, shell, traversal, external transfer excluded.
MCP_SURFACE = {
    "kb_capabilities", "kb_search", "kb_read", "kb_evidence", "kb_context", "kb_job_status",
    "kb_ingest", "kb_propose", "kb_job_cancel",
}
MCP_FORBIDDEN = {"approve", "revoke", "purge", "backup", "restore", "relocate"}
STATUSES = {"OK", "ACCEPTED", "PARTIAL", "PENDING_REVIEW", "FAILED", "CANCELLED"}
EXPECTS = {"VALID", "SCHEMA_REJECT", "SCHEMA_ACCEPT_APP_REJECT"}
DTO_IDS = [f"DTO-0{i}" for i in range(1, 9)]


def _load(path: pathlib.Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _index():
    return _load(V1 / "operations.json")


def _schema_files():
    return sorted(V1.glob("*.schema.json"))


def _vector_cases():
    cases = []
    for path in sorted((V1 / "vectors").glob("*.json")):
        if path.name == "rev5_original.json":
            continue
        for case in _load(path)["cases"]:
            cases.append(case)
    return cases


def _case_ids():
    try:
        return [c["id"] for c in _vector_cases()]
    except FileNotFoundError:
        return []


# --- manifest, provenance, identity (no jsonschema needed) ---------------------------------

def test_manifest_lists_sha256_of_every_schema_and_vector_file():
    manifest = _load(V1 / "MANIFEST.json")
    assert manifest["algorithm"] == "sha256"
    assert manifest["status"] == "FROZEN_CANDIDATE"
    on_disk = {
        p.relative_to(V1).as_posix() for p in V1.rglob("*") if p.is_file() and p.name != "MANIFEST.json"
    }
    assert set(manifest["files"]) == on_disk
    for rel, digest in manifest["files"].items():
        assert _sha256(V1 / rel) == digest, rel
    assert any(rel.startswith("vectors/") for rel in manifest["files"])


def test_rev5_base_schema_is_identical_to_extracted_package_schema():
    """The 13 original definitions stay byte-identical in meaning (whole document equal)."""
    base = _load(V1 / "rev5_base.schema.json")
    extracted = _load(PKG / "rev5_contracts.extracted.json")
    assert base == extracted
    assert len(base["$defs"]) == 13


def test_original_shape_vectors_reproduced_exactly_with_source_hashes():
    original = _load(V1 / "vectors" / "rev5_original.json")
    source = PKG / "rev5_vectors.extracted.json"
    extracted = _load(source)
    assert original["rev5_sha256"] == REV5_SHA256 == extracted["source_sha256"]
    assert original["source_file"] == "docs/design/package/rev5_vectors.extracted.json"
    assert original["source_file_sha256"] == _sha256(source)
    assert original["positive"] == extracted["positive"]
    assert original["negative"] == extracted["negative"]
    assert len(original["positive"]) == 13 and len(original["negative"]) == 13
    assert original["schema"] == "rev5_base"


def test_schema_files_declare_2020_12_dialect_and_stable_ids():
    files = _schema_files()
    assert files, "no schema files"
    for path in files:
        schema = _load(path)
        stem = path.name[: -len(".schema.json")]
        assert schema["$schema"] == DIALECT, path.name
        expected = "urn:cks:mvp:contracts:1.0" if stem == "rev5_base" else f"urn:cks:contracts:v1:{stem}"
        if stem in REVISED_SCHEMA_IDS:
            expected += ":1.1"
        assert schema["$id"] == expected, path.name


def test_operation_index_covers_rev5_s22_1_facade_with_request_result_and_vectors():
    index = _index()
    assert index["status"] == "FROZEN_CANDIDATE"
    ops = index["operations"]
    assert set(ops) == S22_OPERATIONS
    for name, op in ops.items():
        assert op["request_schema"] == f"{name}.request"
        assert op["result_schema"] == f"{name}.result"
        assert (V1 / f"{name}.request.schema.json").is_file()
        assert (V1 / f"{name}.result.schema.json").is_file()
        assert set(op["statuses"]) <= STATUSES and {"FAILED", "CANCELLED"} <= set(op["statuses"])
        cases = _load(V1 / "vectors" / f"{name}.json")["cases"]
        for kind in ("request", "result"):
            labels = {c["expect"] for c in cases if c["schema"] == f"{name}.{kind}"}
            assert {"VALID", "SCHEMA_REJECT"} <= labels, (name, kind)


def test_dto05_mutations_require_envelope_idempotency_key_and_reads_forbid_it():
    review = _load(PKG / "operation_review.candidate.json")["operations"]
    ops = _index()["operations"]
    for name, op in ops.items():
        assert op["mutation"] == review[name]["mutation"], name
        schema = _load(V1 / f"{name}.request.schema.json")
        payload_props = _payload_properties(schema)
        for forbidden in ("actor_ref", "actor_id", "reviewer_id", "author_id", "idempotency_key", "policy_epoch"):
            assert forbidden not in payload_props, (name, forbidden)
        if op["mutation"]:
            assert "idempotency_key" in schema["required"], name
        else:
            assert "idempotency_key" not in schema["properties"], name
        assert schema["additionalProperties"] is False


def _payload_properties(schema):
    ref = schema["properties"]["payload"]["$ref"]
    assert ref.startswith("#/$defs/")
    return schema["$defs"][ref.split("/")[-1]]["properties"]


def test_dto08_mcp_surface_is_exact_and_kb_propose_maps_only_to_staging():
    index = _index()
    tools = index["mcp_tools"]
    assert set(tools) == MCP_SURFACE
    assert tools["kb_propose"]["operations"] == ["patch", "correct"]
    mapped = {op for t in tools.values() for op in t["operations"]}
    assert not mapped & MCP_FORBIDDEN
    assert mapped <= S22_OPERATIONS
    for name, op in index["operations"].items():
        exposed = {t for t, v in tools.items() if name in v["operations"]}
        assert set(op["mcp_tools"]) == exposed, name
    assert (V1 / "kb_propose.request.schema.json").is_file()
    assert (V1 / "kb_propose.result.schema.json").is_file()


def test_dto03_error_code_table_matches_error_schema():
    index = _index()
    common = _load(V1 / "common.schema.json")
    codes = index["error_codes"]
    assert set(common["$defs"]["ErrorCode"]["enum"]) == set(codes)
    for code, row in codes.items():
        assert isinstance(row["retryable"], bool) and isinstance(row["http"], int), code
    assert codes["CONFLICT"]["http"] == 409 and codes["SNAPSHOT_EXPIRED"]["http"] == 410
    assert codes["QUOTA"]["retryable"] is True and codes["INVALID_REQUEST"]["retryable"] is False


def _walk(node, pointer=""):
    if isinstance(node, dict):
        yield pointer, node
        for k, v in node.items():
            yield from _walk(v, f"{pointer}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{pointer}/{i}")


# Generic envelopes accept any operation payload/data object before dispatch; the operation
# schemas close them. These are the only open objects in the v1 contract.
OPEN_OBJECTS = {
    ("envelope.request", "/properties/payload"),
    ("envelope.result", "/properties/data/anyOf/1"),
}


def test_every_object_schema_rejects_unknown_fields():
    files = _schema_files()
    assert len(files) >= 2 * len(S22_OPERATIONS) + 4
    for path in files:
        stem = path.name[: -len(".schema.json")]
        for pointer, node in _walk(_load(path)):
            if node.get("type") == "object" and (stem, pointer) not in OPEN_OBJECTS:
                closed = node.get("additionalProperties") is False or node.get("unevaluatedProperties") is False
                assert closed, f"{stem}{pointer}"


def test_vector_files_are_labeled_and_ids_unique():
    cases = _vector_cases()
    assert cases
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for c in cases:
        assert set(c) <= {"id", "schema", "expect", "oracle", "dto", "note", "instance"}, c["id"]
        assert c["expect"] in EXPECTS, c["id"]
        assert (V1 / f"{c['schema'].partition('#')[0]}.schema.json").is_file(), c["id"]
        assert set(c.get("dto", [])) <= set(DTO_IDS), c["id"]


# --- schema validation (needs jsonschema) ------------------------------------------------------

@pytest.fixture(scope="module")
def cks():
    pytest.importorskip("jsonschema", reason="jsonschema not installed: validation NOT_RUN")
    from cognia.contracts import cks as module
    return module


def test_schema_files_are_valid_2020_12_schemas(cks):
    from jsonschema import Draft202012Validator

    for path in _schema_files():
        Draft202012Validator.check_schema(_load(path))


@pytest.mark.parametrize("definition", [
    "Ref", "Anchor", "Budget", "SearchRequest", "AtomIR", "Lease", "Approval", "ChangeSet",
    "ViewReceipt", "Manifest", "Coverage", "SearchHit", "SearchResponse",
])
def test_rev5_original_positive_vector_validates(cks, definition):
    original = _load(V1 / "vectors" / "rev5_original.json")
    assert cks.is_valid(f"rev5_base#{definition}", original["positive"][definition])


@pytest.mark.parametrize("index", range(13))
def test_rev5_original_negative_vector_rejects(cks, index):
    original = _load(V1 / "vectors" / "rev5_original.json")
    neg = original["negative"][index]
    assert neg["expect"] == "SCHEMA_REJECT"
    instance = copy.deepcopy(original["positive"][neg["definition"]])
    instance[neg["replace"]] = neg["value"]
    assert not cks.is_valid(f"rev5_base#{neg['definition']}", instance)


@pytest.mark.parametrize("case_id", _case_ids())
def test_vectors_validate_as_labeled(cks, case_id):
    case = next(c for c in _vector_cases() if c["id"] == case_id)
    valid = cks.is_valid(case["schema"], case["instance"])
    if case["expect"] == "SCHEMA_REJECT":
        assert not valid, cks.errors(case["schema"], case["instance"])
    else:  # VALID, or SCHEMA_ACCEPT_APP_REJECT (schema pass is not business validity: DTO-07)
        assert valid, cks.errors(case["schema"], case["instance"])


def _valid_cases(kind):
    """VALID operation vectors; the generic pre-dispatch envelopes are open by design (OPEN_OBJECTS)."""
    return [
        c for c in _vector_cases()
        if c["expect"] == "VALID" and c["schema"].endswith(f".{kind}") and not c["schema"].startswith("envelope.")
    ]


def test_unknown_fields_rejected_at_envelope_payload_and_data_level(cks):
    checked = 0
    for kind, inner in (("request", "payload"), ("result", "data")):
        for case in _valid_cases(kind):
            root = copy.deepcopy(case["instance"])
            root["x_unknown"] = 1
            assert not cks.is_valid(case["schema"], root), case["id"]
            if isinstance(case["instance"].get(inner), dict):
                nested = copy.deepcopy(case["instance"])
                nested[inner]["x_unknown"] = 1
                assert not cks.is_valid(case["schema"], nested), case["id"]
            checked += 1
    assert checked >= 2 * len(S22_OPERATIONS)


@pytest.mark.parametrize("dto", DTO_IDS)
def test_dto_negative_oracles(cks, dto):
    tagged = [c for c in _vector_cases() if dto in c.get("dto", [])]
    if dto == "DTO-07":
        # application invariants: the schema must ACCEPT these; the application oracle rejects (NOT_RUN here)
        app = [c for c in tagged if c["expect"] == "SCHEMA_ACCEPT_APP_REJECT"]
        assert len(app) >= 5
        assert all(cks.is_valid(c["schema"], c["instance"]) for c in app)
    else:
        negatives = [c for c in tagged if c["expect"] == "SCHEMA_REJECT"]
        assert negatives, dto
        assert not any(cks.is_valid(c["schema"], c["instance"]) for c in negatives)


def test_dto01_dto04_original_shapes_remain_compatible_and_dto02_is_versioned(cks):
    positive = _load(V1 / "vectors" / "rev5_original.json")["positive"]
    assert cks.is_valid("common#RefV1", positive["Ref"])  # DTO-04 superset of base Ref kinds
    cks.validate_request("search", positive["SearchRequest"])  # DTO-01 cursor is additive/optional
    assert not cks.is_valid("search.result", positive["SearchResponse"])
    result = next(c["instance"] for c in _valid_cases("result") if c["schema"] == "search.result")
    assert result["version"] == "1.1"
    assert cks.is_valid("search.result", result)
    assert not cks.is_valid("search.result", {**result, "warnings": ["PARTITION_TIMEOUT"]})


# --- loader --------------------------------------------------------------------------------

def test_loader_validates_by_operation_name(cks):
    assert set(cks.operations()) == S22_OPERATIONS
    case = next(c for c in _valid_cases("request") if c["schema"] == "search.request")
    cks.validate_request("search", case["instance"])
    bad = copy.deepcopy(case["instance"])
    bad["payload"]["top_k"] = 0
    with pytest.raises(cks.ContractViolation) as exc:
        cks.validate_request("search", bad)
    assert exc.value.errors
    result = next(c for c in _valid_cases("result") if c["schema"] == "search.result")
    cks.validate_result("search", result["instance"])
    propose = next(c for c in _valid_cases("request") if c["schema"] == "kb_propose.request")
    cks.validate_request("kb_propose", propose["instance"])
    with pytest.raises(KeyError):
        cks.validate_request("shell", {})


def test_loader_rejects_tampered_contract_files(cks, tmp_path):
    import shutil

    root = tmp_path / "v1"
    shutil.copytree(V1, root)
    target = root / "search.request.schema.json"
    target.write_bytes(target.read_bytes() + b" ")  # still valid JSON, different bytes
    with pytest.raises(cks.ContractIntegrityError):
        cks.Contracts(root)
