"""CLI coverage and immutable replay for the real offline smoke composition."""

import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.application import qw2_compare
from tests.application.test_qw2_compare import (
    ARMS, C1_PATH, canonical_bytes, completed_comparison, make_qw2, ordered_cases,
    qw2_lab, source_sample,
)


@pytest.mark.parametrize("with_models", [True, False], ids=["one-missing-pin", "empty-registry"])
def test_qw2_missing_pin(make_qw2, capsys, with_models):
    lab = make_qw2(models=with_models)
    lab.pins.pop("e5-small", None)
    missing = ("e5-small",) if with_models else ARMS[1:]
    eligible = [arm for arm in ARMS if arm not in missing]

    code, result, error = lab.compare(capsys)

    assert result is not None, error
    assert code != 0 and result["partial"] is True
    assert result["coverage"]["completed_arms"] == len(eligible)
    assert [arm["arm_id"] for arm in result["arms"]] == list(ARMS)
    for arm in result["arms"]:
        if arm["arm_id"] in missing:
            assert arm["job_id"] is None and arm["error"]["code"] == "UNPINNED"
        else:
            assert arm["job_id"]
    assert [profile.profile_id for profile, _, _ in lab.resolutions] == eligible[1:]
    assert [arm for action, arm in lab.lifecycle if action == "load"] == eligible[1:]
    rows = lab.report(capsys, result["job_id"])
    sample, _ = source_sample()
    assert len(rows) == 80 and ordered_cases(rows) == dict.fromkeys(ARMS, list(sample.row_ids))
    assert sum(bool(row["output_ref"]) for row in rows) == 20 * len(eligible)
    unavailable = [row for row in rows if row["status"] == "NOT_RUN"]
    assert len(unavailable) == 20 * len(missing)
    assert {row["profile_id"] for row in unavailable} == set(missing)
    assert all("UNPINNED" in row["reason"] and not row["output_ref"] for row in unavailable)


def test_qw2_export_replay(qw2_lab, make_qw2, capsys, monkeypatch):
    first_path = qw2_lab.root / "first.json"
    second_path = qw2_lab.root / "second.json"
    first = completed_comparison(qw2_lab, capsys, "--export-manifest", str(first_path))
    second = completed_comparison(
        qw2_lab, capsys, "--manifest", str(first_path), "--export-manifest", str(second_path),
    )

    frozen = first_path.read_bytes()
    assert frozen == second_path.read_bytes() == canonical_bytes(json.loads(frozen))
    assert first["manifest_digest"] == second["manifest_digest"] == sha256(frozen).hexdigest()
    assert first["job_id"] != second["job_id"]
    with qw2_lab.jobs() as jobs:
        assert {first["job_id"], second["job_id"]} <= {job.job_id for job in jobs.list()}
    sample, _ = source_sample()
    assert ordered_cases(qw2_lab.report(capsys, first["job_id"])) == ordered_cases(
        qw2_lab.report(capsys, second["job_id"]),
    ) == dict.fromkeys(ARMS, list(sample.row_ids))
    for *_, manifest in qw2_lab.q4_calls[:4]:
        assert canonical_bytes(manifest) in frozen
    assert canonical_bytes(str(qw2_lab.root))[1:-1] not in frozen
    assert qw2_lab.root.as_posix().encode() not in frozen
    assert first["job_id"].encode() not in frozen and second["job_id"].encode() not in frozen

    def reject(lab, path, expected, *options):
        before = lab.lifecycle.copy()
        with lab.jobs() as jobs:
            prior_ids = {job.job_id for job in jobs.list()}
        code, _, error = lab.compare(capsys, "--manifest", str(path), *options)
        assert code != 0 and expected in error
        assert lab.lifecycle == before
        with lab.jobs() as jobs:
            assert {job.job_id for job in jobs.list()} == prior_ids

    reject(qw2_lab, first_path, "CONFLICT", "--export-manifest", str(second_path))
    reject(qw2_lab, first_path, "BAD_REQUEST", "--export-manifest", str(qw2_lab.root.parent / "outside.json"))
    assert not (qw2_lab.root.parent / "outside.json").exists()
    assert second_path.read_bytes() == frozen

    noncanonical = qw2_lab.root / "noncanonical.json"
    noncanonical.write_bytes(frozen + b"\n")
    reject(qw2_lab, noncanonical, "BAD_REQUEST")
    unknown_field = qw2_lab.root / "unknown-field.json"
    unknown_field.write_bytes(canonical_bytes({**json.loads(frozen), "unexpected": 1}))
    reject(qw2_lab, unknown_field, "BAD_REQUEST")

    with monkeypatch.context() as changed:
        changed.setattr(qw2_compare, "EXTRACTION_TEMPLATE", qw2_compare.EXTRACTION_TEMPLATE + "\n")
        reject(qw2_lab, first_path, "INTEGRITY_FAILED")
    with monkeypatch.context() as changed:
        changed.setitem(qw2_lab.pins["llm-extract"], "device", "cpu")
        reject(qw2_lab, first_path, "INTEGRITY_FAILED")
    staged = qw2_lab.root / C1_PATH
    original = staged.read_bytes()
    staged.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    reject(qw2_lab, first_path, "INTEGRITY_FAILED")

    changed_inventory = make_qw2(changed_arm="e5-small")
    imported = changed_inventory.root / "first.json"
    imported.write_bytes(frozen)
    reject(changed_inventory, imported, "INTEGRITY_FAILED")


def test_qw2_replay_rejects_oversized_manifest_before_parsing(qw2_lab, capsys, monkeypatch):
    selected = qw2_lab.root / "accidental.gguf"
    size = 2 * 1024 * 1024
    selected.write_bytes(b"GGUF" + bytes(size - 4))
    original_open = Path.open
    reads = []

    @contextmanager
    def track_stream(stream):
        with stream:
            stream = Mock(wraps=stream)
            reads.append(stream.read)
            yield stream

    def track_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        return track_stream(stream) if path == selected else stream

    parser = Mock(wraps=json)
    monkeypatch.setattr(Path, "open", track_open)
    monkeypatch.setattr(qw2_compare, "json", parser)

    code, result, error = qw2_lab.compare(capsys, "--manifest", str(selected))

    [read] = reads
    read.assert_called_once()
    assert read.call_args.args and 0 < read.call_args.args[0] < size
    parser.loads.assert_not_called()
    assert code != 0 and result is None and "BAD_REQUEST" in error and "size limit" in error
    with qw2_lab.jobs() as jobs:
        assert jobs.list() == []
    assert not qw2_lab.lifecycle


def test_qw2_replay_rejects_context_drift_before_dispatch(qw2_lab, capsys, monkeypatch):
    path = qw2_lab.root / "context.json"
    completed_comparison(qw2_lab, capsys, "--export-manifest", str(path))
    with qw2_lab.jobs() as jobs:
        prior = jobs.list()
    loaded = qw2_lab.lifecycle.copy()
    resolutions = qw2_lab.resolutions.copy()

    # Simulate a new effective context setting in the comparison.
    monkeypatch.setattr(qw2_compare, "_EXTRACTION_CONTEXT_TOKENS", 8192, raising=False)
    code, result, error = qw2_lab.compare(capsys, "--manifest", str(path))
    assert code != 0 and result is None and "INTEGRITY_FAILED" in error
    assert qw2_lab.lifecycle == loaded and qw2_lab.resolutions == resolutions
    with qw2_lab.jobs() as jobs:
        assert jobs.list() == prior

    pins = json.loads(path.read_bytes())["children"][-1]["pins"]
    assert pins["context_tokens"] == "4096"
    assert resolutions[-1][0].context_tokens == 4096
