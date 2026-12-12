"""Regression oracles for the CKS W0-A independent review."""
from __future__ import annotations

import copy
import json
import os
import pathlib
import shutil
import stat
from types import SimpleNamespace

import pytest

from .test_cks_schemas import V1, _load, _sha256, cks


def _instance(operation, suffix):
    cases = _load(V1 / "vectors" / f"{operation}.json")["cases"]
    return next(c["instance"] for c in cases if c["id"] == f"{operation}.{suffix}")


@pytest.fixture
def contract_root(tmp_path):
    return shutil.copytree(V1, tmp_path / "v1")


def test_c_integrity_rejects_coordinated_manifest_edits(cks, contract_root):
    relative = "search.request.schema.json"
    target = contract_root / relative
    target.write_bytes(target.read_bytes() + b" ")
    manifest_path = contract_root / "MANIFEST.json"
    manifest = _load(manifest_path)
    manifest["files"][relative] = _sha256(target)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(cks.ContractIntegrityError):
        cks.Contracts(contract_root)


def test_c_integrity_rejects_contract_file_symlinks(cks, contract_root, tmp_path):
    target = contract_root / "search.request.schema.json"
    outside = target.replace(tmp_path / target.name)
    try:
        target.symlink_to(outside)
    except OSError as exc:
        if os.name != "nt" or exc.winerror not in (5, 1314):
            raise
        pytest.skip("Windows denied symlink creation")
    with pytest.raises(cks.ContractIntegrityError):
        cks.Contracts(contract_root)


@pytest.mark.parametrize("is_link", [True, False], ids=["symlink", "reparse-point"])
def test_c_integrity_rejects_link_metadata(cks, contract_root, monkeypatch, is_link):
    original = pathlib.Path.lstat
    target = contract_root / ("search.request.schema.json" if is_link else "vectors")

    def lstat(path):
        info = original(path)
        if path == target:
            return SimpleNamespace(
                st_mode=stat.S_IFLNK if is_link else info.st_mode,
                st_file_attributes=0 if is_link else stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
        return info

    monkeypatch.setattr(pathlib.Path, "lstat", lstat)
    with pytest.raises(cks.ContractIntegrityError):
        cks.Contracts(contract_root)


def test_c_integrity_rejects_resolution_outside_root(cks, contract_root, tmp_path, monkeypatch):
    original = pathlib.Path.resolve
    target = contract_root / "search.request.schema.json"
    outside = shutil.copyfile(target, tmp_path / target.name)

    def resolve(path, **kwargs):
        return outside if path == target else original(path, **kwargs)

    monkeypatch.setattr(pathlib.Path, "resolve", resolve)
    with pytest.raises(cks.ContractIntegrityError):
        cks.Contracts(contract_root)


def test_c_verified_schema_and_index_are_defensive(cks):
    contracts = cks.Contracts()
    request = _instance("search", "request.valid")
    contracts.validate_request("search", request)
    contracts.schema("common")["$defs"]["RequestVersion"]["enum"].append("9.0")
    contracts.schema("search.request")["required"].clear()
    contracts.index["operations"]["search"]["request_schema"] = "envelope.request"
    request["version"] = "9.0"

    assert contracts.index["operations"]["search"]["request_schema"] == "search.request"
    assert not contracts.is_valid("search.request", request)
    assert not contracts.is_valid("search.request", {})
    request["version"] = "1.0"
    request["payload"] = {"arbitrary": True}
    with pytest.raises(cks.ContractViolation):
        contracts.validate_request("search", request)


@pytest.mark.parametrize("kind", ["request", "result"])
def test_c_operation_lookup_rejects_envelope(cks, kind):
    suffix = "result.rev5_s7_4_1_example_as_1_1" if kind == "result" else "request.rev5_s7_4_1_example"
    envelope = _instance("envelope", suffix)
    cks.validate(f"envelope.{kind}", envelope)
    with pytest.raises(KeyError):
        getattr(cks, f"validate_{kind}")("envelope", envelope)


def test_mfx10_approval_mismatch_is_a_typed_failure(cks):
    result = _instance("approve", "result.mfx10_approval_mismatch")
    assert result["error"]["code"] == "APPROVAL_MISMATCH"
    cks.validate_result("approve", result)
    error = cks.default().index["error_codes"]["APPROVAL_MISMATCH"]
    assert error["retryable"] is False
    assert error["http"] == 409


def test_c_validation_errors_reject_secrets_in_values_and_keys(cks):
    sentinel = "SENTINEL-SECRET-/"
    request = _instance("search", "request.valid")
    request["namespace"] = sentinel
    request["payload"][sentinel] = sentinel
    with pytest.raises(cks.ContractViolation) as exc:
        cks.validate_request("search", request)
    assert sentinel not in str(exc.value)
    assert sentinel not in str(exc.value.errors)
    assert any("namespace" in error for error in exc.value.errors)


@pytest.mark.parametrize("operation, status", [("search", "ok"), ("search", "partial"), ("trace", "ok")])
@pytest.mark.parametrize("cursor", [None, "Y3Vyc29y"])
@pytest.mark.parametrize("snapshot", [None, "latest"])
def test_dto01_retrieval_rejects_unpinned_success(cks, operation, status, cursor, snapshot):
    result = _instance(operation, f"result.valid_{status}")
    result["data"]["next_cursor"] = cursor
    cks.validate_result(operation, result)
    result["snapshot"] = snapshot
    with pytest.raises(cks.ContractViolation):
        cks.validate_result(operation, result)


def test_dto02_typed_search_preserves_rev5_routing_and_rejects_string_warnings(cks):
    result = _instance("envelope", "result.rev5_s7_4_1_example_as_1_1")
    cks.validate_result("search", result)
    assert result["version"] == "1.1"
    result["warnings"] = ["PARTITION_TIMEOUT"]
    with pytest.raises(cks.ContractViolation) as exc:
        cks.validate_result("search", result)
    assert any("warnings" in error for error in exc.value.errors)


@pytest.mark.parametrize("operation", ["correct", "kb_propose"])
@pytest.mark.parametrize(("field", "value"), [("kind", "atom"), ("id", "../source")])
def test_c_correction_anchor_rejects_untyped_sources(cks, operation, field, value):
    request = _instance("correct", "request.valid")
    request["payload"]["refuting_anchors"] = copy.deepcopy(request["payload"]["supporting_anchors"])
    if operation == "kb_propose":
        request["payload"] = {"operation": "correct", "arguments": request["payload"]}
    cks.validate_request(operation, request)
    arguments = request["payload"] if operation == "correct" else request["payload"]["arguments"]
    for name in ("supporting_anchors", "refuting_anchors"):
        source = arguments[name][0]["source"]
        original = source[field]
        source[field] = value
        with pytest.raises(cks.ContractViolation):
            cks.validate_request(operation, request)
        source[field] = original


@pytest.mark.parametrize(
    "source_id",
    ["C:source", "/abs/path", "dir/file", r"a\b", "..", "source..version"],
    ids=["drive-prefix", "posix-absolute", "relative-slash", "backslash", "parent", "embedded-parent"],
)
@pytest.mark.parametrize("anchor_list", ["supporting_anchors", "refuting_anchors"])
@pytest.mark.parametrize("operation, suffix", [("correct", "request.valid"), ("kb_propose", "request.correct")])
def test_c_anchor_v1_1_rejects_path_like_ids(cks, operation, suffix, anchor_list, source_id):
    request = _instance(operation, suffix)
    arguments = request["payload"] if operation == "correct" else request["payload"]["arguments"]
    arguments[anchor_list] = copy.deepcopy(arguments["supporting_anchors"])
    cks.validate_request(operation, request)
    arguments[anchor_list][0]["source"]["id"] = source_id
    with pytest.raises(cks.ContractViolation):
        cks.validate_request(operation, request)


@pytest.mark.parametrize("operation", ["restore", "relocate"])
def test_c_ok_receipt_rejects_unverified_results(cks, operation):
    result = _instance(operation, "result.valid_ok")
    cks.validate_result(operation, result)
    result["data"]["verified"] = False
    with pytest.raises(cks.ContractViolation):
        cks.validate_result(operation, result)


def test_c_job_status_accepts_operational_stats(cks):
    result = _instance("status", "result.valid_ok")
    result["data"].update(
        source_counts={"total": 3, "succeeded": 1, "failed": 0, "pending": 2, "cancelled": 0},
        coverage_pending=["partition-2"],
        view_lag={"evidence": 0, "knowledge": 2, "wiki": 1},
        resource_stats={"wall_ms": 12, "cpu_ms": 8, "peak_memory_bytes": 1024},
    )
    cks.validate_result("status", result)


def test_c_job_status_rejects_pending_review_without_typed_proposal(cks):
    result = _instance("status", "result.valid_ok")
    result["data"]["state"] = "PENDING_REVIEW"
    assert not cks.is_valid("status.result", result)
    proposal = {"namespace": "fixture", "kind": "proposal", "id": "P1", "revision": 1}
    result["data"]["proposal_ref"] = proposal
    cks.validate_result("status", result)
    proposal["kind"] = "atom"
    assert not cks.is_valid("status.result", result)
