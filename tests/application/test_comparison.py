from collections.abc import Mapping
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.lab import LabError, PinnedRepo, PlannedFile, RepoRef
from cognia.lab.datasets.readers import Preview
from cognia.lab.datasets.sample import build_sample


REPO = PinnedRepo(kind="dataset", repo_id="org/comparison", commit="a" * 40)
TRAIN = "en/train.txt"
FIELD_MAP = {"query": "text"}


class DatasetGateway:
    def __init__(self, paths: list[str], *, gated: bool = False) -> None:
        self.paths = paths
        self.gated = gated
        self.list_calls = 0

    def resolve(self, ref: RepoRef) -> PinnedRepo:
        return REPO

    def list_files(self, repo: PinnedRepo) -> list[PlannedFile]:
        self.list_calls += 1
        return [PlannedFile(path=path, size=10, digest_source="none", role="data") for path in self.paths]

    def card(self, repo: PinnedRepo) -> dict:
        return {"gated": self.gated, "license": "other" if self.gated else "cc-by-4.0"}


def register_text(root: Path, files: Mapping[str, list[str]]) -> Mock:
    registered = {}
    for name, lines in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        registered[name] = path
    return Mock(side_effect=registered.__getitem__)


def test_ui09_seed(tmp_path):
    from cognia.application.comparison import pin_sample, preview

    lines = [f"Original row {i}" for i in range(22)]
    sources = [(TRAIN, [{"text": line} for line in lines])]
    catalog = DatasetGateway([TRAIN])
    resolve = register_text(tmp_path, {TRAIN: lines})
    expected = build_sample(REPO, "en", "train", 23, sources, FIELD_MAP, n=21)

    digests = set()
    for _ in range(2):
        preview(catalog, REPO, "en", "train", approved=False, resolve=resolve)
        manifest = pin_sample(REPO, "en", "train", 23, sources, FIELD_MAP, n=21)
        digests.add(manifest.sample_digest)

    assert digests == {expected.sample_digest}


def test_ui09_map():
    from cognia.application.comparison import pin_sample

    with pytest.raises(LabError) as exc:
        pin_sample(REPO, "en", "train", 23, [(TRAIN, [{"text": "a row"}])], {"query": "unknown"}, n=1)

    assert exc.value.info.code == "INVALID_MAPPING"


def test_ui23_terms(tmp_path):
    from cognia.application.comparison import preview

    catalog = DatasetGateway([TRAIN], gated=True)
    resolve = register_text(tmp_path, {TRAIN: ["gated data"]})

    with pytest.raises(LabError) as exc:
        preview(catalog, REPO, "en", "train", approved=False, resolve=resolve)

    assert (exc.value.info.code, catalog.list_calls, resolve.call_count) == ("GATED", 0, 0)


def test_ui23_script(tmp_path):
    from cognia.application.comparison import preview

    # A repository script can only reach the application through the registered resolver.
    resolve = register_text(tmp_path, {"dataset.py": ["pass"]})

    with pytest.raises(LabError) as exc:
        preview(DatasetGateway(["dataset.py"]), REPO, None, "train", approved=False, resolve=resolve)

    assert (exc.value.info.code, resolve.call_count) == ("UNSUPPORTED_FORMAT", 0)


def test_ui23_ple(tmp_path):
    from cognia.application.comparison import preview

    repo = PinnedRepo(kind="dataset", repo_id="google/physical-engineerings-last-exam", commit="b" * 40)
    line = '{"tool": "evaluate", "official_score": 100}'
    resolve = register_text(tmp_path, {TRAIN: [line]})

    result = preview(DatasetGateway([TRAIN], gated=True), repo, "en", "train", approved=True, resolve=resolve)

    assert vars(result) == vars(Preview("OK", columns=("text",), rows=({"text": line},)))


def test_ui09_split(tmp_path):
    from cognia.application.comparison import pin_sample, preview

    files = {TRAIN: ["selected"], "en/test.txt": ["other split"], "ko/train.txt": ["other config"]}
    resolve = register_text(tmp_path, files)
    sources = [(name, [{"text": line} for line in lines]) for name, lines in files.items()]

    result = preview(DatasetGateway(list(files)), REPO, "en", "train", approved=False, resolve=resolve)
    manifest = pin_sample(REPO, "en", "train", 23, sources, FIELD_MAP, n=3)

    assert (result.rows, manifest.row_ids) == (({"text": "selected"},), (f"{TRAIN}#0",))


def test_ui09_missing(tmp_path):
    from cognia.application.comparison import preview

    resolve = register_text(tmp_path, {TRAIN: ["a row"]})

    with pytest.raises(LabError) as exc:
        preview(DatasetGateway([TRAIN]), REPO, "en", "missing", approved=False, resolve=resolve)

    assert exc.value.info.code == "SPLIT_MISSING"


def test_ui09_empty_split():
    from cognia.application.comparison import pin_sample

    with pytest.raises(LabError) as exc:
        pin_sample(REPO, "en", "train", 23, [(TRAIN, [])], FIELD_MAP, n=1)

    assert exc.value.info.code == "SPLIT_MISSING"
