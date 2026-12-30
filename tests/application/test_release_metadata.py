"""Check the release identity in source files and offline build artifacts."""

import ast
import os
import re
import subprocess
import tomllib
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZipFile

import pytest
from hatchling.build import build_sdist, build_wheel
from packaging.specifiers import SpecifierSet


ROOT = Path(__file__).resolve().parents[2]
LICENSE = ROOT / "LICENSE"
VERSION = "0.1.0"
PYTHON_RANGE = ">=3.12,<3.15"
CLASSIFIERS = (
    "Operating System :: Microsoft :: Windows",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
    "Programming Language :: Python :: 3.14",
)
RELEASE_URL = "https://github.com/greatgc-flow/cognia/releases/tag/v0.1.0"

# Match the whole comment or fenced block so delimiters inside it are ignored.
HIDDEN_MARKDOWN = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|^ {0,3}(?P<fence>(?P<marker>`|~)(?P=marker){2,}+)[^\n]*\n"
    r".*?(?:^ {0,3}(?P=fence)(?P=marker)*[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL,
)
INLINE_LINK = re.compile(
    r"(?<!!)\[[^\]\n]+\]\(\s*(?:<([^<>\n]+)>|([^\s()<>]+))"
    r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"""
)


@pytest.fixture(scope="module")
def project():
    with (ROOT / "pyproject.toml").open("rb") as config:
        return tomllib.load(config)["project"]


@pytest.fixture(scope="module")
def release_builds(tmp_path_factory):
    output = tmp_path_factory.mktemp("release_metadata")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.chdir(ROOT)
        wheel = build_wheel(str(output))
        sdist = build_sdist(str(output))
    return {"wheel": output / wheel, "sdist": output / sdist}


@pytest.fixture(scope="module", params=["wheel", "sdist"])
def release_artifact(request, release_builds):
    path = release_builds[request.param]
    parser = BytesParser()
    if request.param == "wheel":
        with ZipFile(path) as archive:
            members = [
                name for name in archive.namelist()
                if name.endswith(".dist-info/METADATA") and name.count("/") == 1
            ]
            assert len(members) == 1, "Wheel must contain one dist-info/METADATA"
            metadata = parser.parsebytes(archive.read(members[0]))
            license_member = members[0].replace("/METADATA", "/licenses/LICENSE")
            yield metadata, archive, license_member
    else:
        with open_tar(path, "r:gz") as archive:
            root = path.name.removesuffix(".tar.gz")
            member = f"{root}/PKG-INFO"
            assert member in archive.getnames(), "Sdist must contain root PKG-INFO"
            stream = archive.extractfile(member)
            assert stream is not None, "Sdist PKG-INFO must be readable as a file"
            with stream:
                metadata = parser.parse(stream)
            yield metadata, archive, f"{root}/LICENSE"


def test_source_archive_includes_product_without_ops():
    if not (ROOT / ".git").exists():
        pytest.skip("Source archive check requires a Git checkout")

    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    env.update(
        GIT_ATTR_NOSYSTEM="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )

    def git(*args: str) -> bytes:
        return subprocess.run(
            ["git", "-c", f"core.attributesFile={os.devnull}", *args],
            cwd=ROOT,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
        ).stdout

    # Git still reads repository-local attributes, including in linked worktrees.
    info_path = git("rev-parse", "--git-path", "info/attributes").rstrip(b"\r\n")
    assert not (ROOT / os.fsdecode(info_path)).exists(), (
        "Git archive cannot disable repository-local info/attributes. "
        "Run the source archive check in a checkout without that file."
    )

    tracked = git("ls-tree", "-r", "-z", "--name-only", "HEAD")
    expected = {
        path.decode("utf-8", errors="surrogateescape")
        for path in tracked.split(b"\0")
        if path and not path.startswith(b"ops/")
    }
    with ZipFile(BytesIO(git("archive", "--format=zip", "-0", "HEAD"))) as archive:
        files = {member.filename for member in archive.infolist() if not member.is_dir()}

    if files != expected:
        pytest.fail(
            "Source archive must contain exactly the tracked files outside ops/. "
            f"First missing paths: {sorted(expected - files)[:5]}. "
            f"First unexpected paths: {sorted(files - expected)[:5]}.",
            pytrace=False,
        )

    required_prefixes = ("src/", "tests/", "docs/", "contracts/")
    required_files = ("README.md", "LICENSE", "pyproject.toml", "uv.lock")
    missing = [
        prefix for prefix in required_prefixes
        if not any(path.startswith(prefix) for path in files)
    ]
    missing.extend(path for path in required_files if path not in files)
    if missing:
        pytest.fail(
            f"Source archive is missing required release parts: {', '.join(missing)}.",
            pytrace=False,
        )


def test_root_license_has_approved_attribution():
    assert LICENSE.is_file(), "Root LICENSE file is missing"
    assert "Copyright (c) 2026 greatgc-flow" in LICENSE.read_text(
        encoding="utf-8"
    ).splitlines()


def test_project_declares_mit_license(project):
    assert (project.get("license"), project.get("license-files")) == ("MIT", ["LICENSE"])


def test_built_artifact_carries_mit_license(release_artifact):
    metadata, archive, member = release_artifact
    assert metadata.get_all("License-Expression", []) == ["MIT"]
    assert metadata.get_all("License-File", []) == ["LICENSE"]
    if isinstance(archive, ZipFile):
        assert member in archive.namelist(), f"Wheel is missing {member}"
        payload = archive.read(member)
    else:
        assert member in archive.getnames(), f"Sdist is missing {member}"
        stream = archive.extractfile(member)
        assert stream is not None, f"{member} must be readable as a file"
        with stream:
            payload = stream.read()
    assert LICENSE.is_file(), "Root LICENSE file is missing"
    assert payload == LICENSE.read_bytes()


def test_project_declares_windows_and_supported_python(project):
    assert project.get("requires-python") == PYTHON_RANGE
    classifiers = project.get("classifiers")
    assert isinstance(classifiers, list), "Project classifiers must be a list"
    for classifier in CLASSIFIERS:
        assert classifiers.count(classifier) == 1, classifier


def test_built_artifact_declares_windows_and_supported_python(release_artifact):
    metadata, _, _ = release_artifact
    requires_python = metadata.get_all("Requires-Python", [])
    assert len(requires_python) == 1
    assert SpecifierSet(requires_python[0]) == SpecifierSet(PYTHON_RANGE)
    classifiers = metadata.get_all("Classifier", [])
    for classifier in CLASSIFIERS:
        assert classifiers.count(classifier) == 1, classifier


def test_source_files_agree_on_release_version(project):
    init = ROOT / "src" / "cognia" / "__init__.py"
    module = ast.parse(init.read_text(encoding="utf-8"), filename=str(init))
    assignments = [
        node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "__version__"
            for target in node.targets
        )
    ]
    assert len(assignments) == 1, "Expected one top-level __version__ assignment"
    version = assignments[0]
    assert isinstance(version, ast.Constant) and isinstance(version.value, str)

    with (ROOT / "uv.lock").open("rb") as lock:
        packages = tomllib.load(lock)["package"]
    editable_root = [
        package for package in packages
        if package.get("name") == "cognia" and package.get("source") == {"editable": "."}
    ]
    assert len(editable_root) == 1, "Expected one editable root Cognia package"
    assert (project.get("version"), version.value, editable_root[0].get("version")) == (
        VERSION, VERSION, VERSION,
    )


def test_built_artifact_reports_release_version(release_artifact):
    metadata, _, _ = release_artifact
    assert metadata.get_all("Version", []) == [VERSION]


def test_readme_links_to_release_and_root_license():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    visible = HIDDEN_MARKDOWN.sub("\n", readme)
    targets = {angle or plain for angle, plain in INLINE_LINK.findall(visible)}
    assert {"LICENSE", RELEASE_URL} <= targets
    assert (ROOT / "LICENSE").resolve() == ROOT / "LICENSE"
    assert LICENSE.is_file(), "README LICENSE link must resolve to a root file"
    assert "Not yet chosen" not in readme
