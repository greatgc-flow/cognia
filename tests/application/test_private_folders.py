"""R2–R4: qualification and local advice at the private-folder boundary."""

import errno
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cognia.storage import publish
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


def directory_alias(path, target):
    import _winapi

    _winapi.CreateJunction(str(target), str(path))


@pytest.mark.parametrize("case", [
    "existing", "planned", "missing", "file", "alias", "private-false", "acl-access", "lstat-access",
    "classified", "long-display",
])
def test_folder_probe_reports_the_boundary(publication_root, monkeypatch, capsys, case):
    from cognia.application.private_folders import problem

    boundary = publication_root / "boundary"
    boundary.mkdir()
    folder = boundary / "folder"
    if case == "long-display":
        from cognia.application import evidence
        from cognia.cli.main import main

        folder = boundary / ("x" * 130)
        lstat = Path.lstat
        real_private = publish._private

        def synthetic_lstat(path, *args, **kwargs):
            return lstat(boundary if path == folder else path, *args, **kwargs)

        def private(path, *, directory, ancestor=False):
            return path != folder and real_private(path, directory=directory, ancestor=ancestor)

        config = SimpleNamespace(service_root=folder, registered_roots={})
        monkeypatch.setattr(evidence, "load_local_config", lambda root: config)
        monkeypatch.setattr(Path, "lstat", synthetic_lstat)
        monkeypatch.setattr(publish, "_private", private)
        assert main(["--data-root", str(folder), "kb", "init"]) == 1
        out = capsys.readouterr()
        assert out.err == ""
        error = json.loads(out.out)["error"]
        assert error["code"] == "UNAVAILABLE" and error["retryable"] is True
        assert error["safe_message"] == (
            f'Folder "...{"x" * 117}" does not have verifiably private permissions. '
            r'In cmd run: cognia kb setup "%USERPROFILE%\CogniaKB"'
            " If that folder is already in use, choose another name under %USERPROFILE%."
        )
        return

    if case == "file":
        folder.write_bytes(b"sentinel")
    elif case == "alias":
        directory_alias(folder, publication_root)
    elif case not in {"planned", "missing"}:
        folder.mkdir()

    checked = []
    fault = OSError(errno.EIO, "private diagnostic")

    def private(path, *, directory, ancestor=False):
        checked.append((path, directory, ancestor))
        if path == boundary:
            if case == "acl-access":
                raise PermissionError(errno.EACCES, "private diagnostic")
            if case == "classified":
                raise fault
            if case == "private-false":
                return False
        return True

    lstat = Path.lstat

    def no_descent(path, *args, **kwargs):
        assert folder not in path.parents, "probe descended through an alias or non-directory"
        return lstat(path, *args, **kwargs)

    def unreadable_component(path, *args, **kwargs):
        if path == boundary:
            raise PermissionError(errno.EACCES, "private diagnostic")
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(publish, "_private", private)
    if case == "lstat-access":
        monkeypatch.setattr(Path, "lstat", unreadable_component)
    if case in {"file", "alias"}:
        monkeypatch.setattr(Path, "lstat", no_descent)
        reason = "is a link or junction" if case == "alias" else "is not a folder"
        assert problem(folder / "child") == (folder, reason)
        assert not any(path == folder for path, _, _ in checked)
    elif case == "classified":
        with pytest.raises(OSError) as caught:
            problem(folder)
        assert caught.value is fault
    elif case in {"existing", "planned"}:
        planned = case == "planned"
        assert problem(folder / "child" if planned else folder, allow_missing=planned) is None
        strict = {boundary} if planned else {folder, boundary}
        assert set(checked) == {
            (path, True, path not in strict)
            for path in (folder, *folder.parents) if not planned or path != folder
        }
    else:
        assert problem(folder) == {
            "missing": (folder, "no longer exists"),
            "acl-access": (boundary, "has permissions Cognia cannot read"),
            "lstat-access": (boundary, "has permissions Cognia cannot read"),
            "private-false": (boundary, "does not have verifiably private permissions"),
        }[case]
