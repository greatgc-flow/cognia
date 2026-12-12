from cognia.contracts.lab import PinnedRepo, PlannedFile, RepoRef
from cognia.lab.datasets.inspect import inspect_dataset

COMMIT = "a" * 40
REPO = PinnedRepo(kind="dataset", repo_id="org/data", commit=COMMIT)


def pf(path: str) -> PlannedFile:
    return PlannedFile(path=path, size=10, digest_source="none", role="data")


class FakeCatalog:
    def __init__(self, files, card):
        self._files, self._card, self.calls = files, card, []

    def resolve(self, ref: RepoRef) -> PinnedRepo:
        return REPO

    def list_files(self, repo):
        self.calls.append("list_files")
        return [pf(p) for p in self._files]

    def card(self, repo):
        self.calls.append("card")
        return self._card


def test_ui09_config_split_from_layouts():
    cat = FakeCatalog(
        [
            "README.md",
            ".gitattributes",
            "ko/train-00000-of-00002.parquet",
            "ko/train-00001-of-00002.parquet",
            "ko/dev-00000-of-00001.parquet",
            "en/test.jsonl",
        ],
        {"license": "cc-by-4.0"},
    )
    r = inspect_dataset(cat, REPO)
    assert r.status == "SUPPORTED"
    assert r.configs == {"en": ("test",), "ko": ("dev", "train")}
    assert r.files[("ko", "train")] == (
        "ko/train-00000-of-00002.parquet",
        "ko/train-00001-of-00002.parquet",
    )
    assert r.license == "cc-by-4.0"
    assert r.gated is False


def test_ui09_data_dir_and_root_layouts():
    cat = FakeCatalog(["data/train-00000-of-00001.csv", "data/test-00000-of-00001.csv"], {})
    r = inspect_dataset(cat, REPO)
    assert r.configs == {"default": ("test", "train")}
    r2 = inspect_dataset(FakeCatalog(["train.tsv", "validation.txt"], {}), REPO)
    assert r2.configs == {"default": ("train", "validation")}
    r3 = inspect_dataset(FakeCatalog(["data/cfg/train-0000.jsonl", "cfg2/valid/part.jsonl"], {}), REPO)
    assert r3.configs == {"cfg": ("train",), "cfg2": ("valid",)}


def test_ui09_loading_script_only_is_unsupported():
    r = inspect_dataset(
        FakeCatalog(["miracl.py", "README.md", "LICENSE.txt", "docs/format.txt"], {"license": "apache-2.0"}),
        REPO,
    )
    assert r.status == "UNSUPPORTED"
    assert r.configs == {}
    assert any("script" in x for x in r.reasons)


def test_ui09_script_with_data_files_ignores_script():
    r = inspect_dataset(FakeCatalog(["ds.py", "train.jsonl"], {}), REPO)
    assert r.status == "SUPPORTED"
    assert any("script" in x for x in r.warnings)


def test_ui09_no_data_files_unsupported():
    r = inspect_dataset(FakeCatalog(["README.md", "model.bin"], {}), REPO)
    assert r.status == "UNSUPPORTED"


def test_ui23_gated_blocked_without_credential_and_no_listing():
    cat = FakeCatalog(["train.jsonl"], {"gated": "manual", "license": "other"})
    r = inspect_dataset(cat, REPO)
    assert r.status == "BLOCKED"
    assert r.gated is True
    assert r.configs == {}
    assert "list_files" not in cat.calls
    assert r.remediation


def test_ui23_gated_true_bool_and_approved_credential():
    assert inspect_dataset(FakeCatalog(["a.csv"], {"gated": True}), REPO).status == "BLOCKED"
    r = inspect_dataset(FakeCatalog(["a.csv"], {"gated": "auto"}), REPO, credential_approved=True)
    assert r.status == "SUPPORTED" and r.gated is True


def test_ui09_untrusted_license_is_bounded_plain_string():
    r = inspect_dataset(FakeCatalog(["a.csv"], {"license": ["x" * 500]}), REPO)
    assert isinstance(r.license, str) and len(r.license) <= 100
