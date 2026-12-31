import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from shutil import rmtree
from uuid import uuid4

import pytest
from _pytest.pathlib import make_numbered_dir

# Every test may use these fixtures without importing them.
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root
from tests.hang_report import reporting


# On Windows, 0o700 can install an ACL that excludes the sandboxed process.
_TEMP_MODE = 0o777 if os.name == "nt" else 0o700


class _WorktreeTempPathFactory(pytest.TempPathFactory):
    def mktemp(self, basename: str, numbered: bool = True) -> Path:
        basename = self._ensure_relative_to_basetemp(basename)
        basetemp = self.getbasetemp()
        if numbered:
            return make_numbered_dir(basetemp, prefix=basename, mode=_TEMP_MODE)

        path = basetemp / basename
        path.mkdir(mode=_TEMP_MODE)
        return path


def pytest_collection_finish(session):
    # Test modules import the service at the top, so collecting them has loaded it.
    module = sys.modules.get("cognia.application.lab_service")
    if module is not None:
        patch = pytest.MonkeyPatch()
        patch.setattr(module.LabService, "wait", reporting(module.LabService.wait))
        session.config.add_cleanup(patch.undo)


@pytest.fixture(scope="session", name="tmp_path_factory")
def writable_tmp_path_factory(
    tmp_path_factory: pytest.TempPathFactory, pytestconfig: pytest.Config
) -> pytest.TempPathFactory:
    if pytestconfig.getoption("basetemp") is not None:
        return tmp_path_factory

    try:
        tmp_path_factory.getbasetemp()
    except PermissionError:
        scratch = pytestconfig.rootpath / ".pytest_cache"
        scratch.mkdir(exist_ok=True)
        run_dir = scratch.resolve() / f"basetemp-{uuid4().hex}"
        run_dir.mkdir(mode=_TEMP_MODE)
        # Tests can leave descendants whose ACL prevents cleanup in the sandbox.
        pytestconfig.add_cleanup(lambda: rmtree(run_dir, ignore_errors=True))
        tmp_path_factory = _WorktreeTempPathFactory.from_config(pytestconfig, _ispytest=True)
        tmp_path_factory._basetemp = run_dir

    return tmp_path_factory


@pytest.fixture
def runtime_install_scratch(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt" or not isinstance(tmp_path_factory, _WorktreeTempPathFactory):
        return

    from cognia.lab.engines import llamacpp_dist, runtime_bundle

    @contextmanager
    def staging_directory(*, prefix: str, dir: Path) -> Iterator[str]:
        parent = dir.resolve(strict=True)
        parent.relative_to(tmp_path.resolve())
        staging = parent / f"{prefix}{uuid4().hex[:8]}"
        staging.mkdir()
        try:
            yield str(staging)
        finally:
            rmtree(staging)

    monkeypatch.setattr(llamacpp_dist, "TemporaryDirectory", staging_directory)
    monkeypatch.setattr(runtime_bundle, "TemporaryDirectory", staging_directory)
