import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from cognia.cli.main import main


@pytest.fixture
def lab_tmp_path(request):
    try:
        return request.getfixturevalue("tmp_path")
    except PermissionError:
        root = Path(os.environ["COGNIA_D4_TEST_SCRATCH"]) / f"d4-{uuid4().hex}"
        root.mkdir()
        return root


@pytest.fixture
def smoke_manifest():
    return {
        "manifest_version": 1,
        "spec_digest": "a" * 64,
        "pins_digest": "b" * 64,
        "dataset": {
            "id": "synthetic/smoke", "config": "default", "split": "test",
            "sample_digest": "c" * 64,
        },
        "cases": ["smoke-1"],
        "profiles": [{
            "profile_id": "extractor", "asset_sha256": "d" * 64, "revision": "e" * 40,
        }],
        "evaluator": "smoke-v1",
        "device": "cpu",
        "limits": {"max_output_tokens": 32},
    }


def _same_shape(actual, example):
    if type(actual) is not type(example):
        return False
    if isinstance(example, dict):
        return actual.keys() == example.keys() and all(
            _same_shape(actual[key], value) for key, value in example.items()
        )
    if isinstance(example, list):
        return bool(actual) and all(_same_shape(item, example[0]) for item in actual)
    return True


def test_ui22_rerun(lab_tmp_path, capsys, smoke_manifest):
    root = lab_tmp_path / "lab"
    first_manifest = root / "first.json"
    replay_manifest = root / "replay.json"
    command = [
        "--data-root", str(root), "lab", "compare", "--suite", "smoke",
        "--offline", "--fake", "--json",
    ]

    first_status = main([*command, "--export-manifest", str(first_manifest)])
    first_receipt = json.loads(capsys.readouterr().out)
    frozen = first_manifest.read_bytes()
    replay_status = main([
        *command, "--manifest", str(first_manifest), "--export-manifest", str(replay_manifest),
    ])
    replay_receipt = json.loads(capsys.readouterr().out)

    manifest = json.loads(frozen)
    canonical = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    assert (
        first_status, replay_status,
        first_receipt["job_id"] != replay_receipt["job_id"],
        _same_shape(manifest, smoke_manifest) and manifest["manifest_version"] == 1,
        len({frozen, canonical, first_manifest.read_bytes(), replay_manifest.read_bytes()}),
    ) == (0, 0, True, True, 1)
