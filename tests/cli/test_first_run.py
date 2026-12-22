from unittest.mock import Mock

from cognia.cli import main
from cognia.contracts.ports import NotFound
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


def test_imp7_cli_storage_failure_has_safe_action(monkeypatch, capsys):
    monkeypatch.setattr(main, "_service", Mock(side_effect=NotFound("private-detail")))
    assert main.main(["doctor"]) == 1
    error = capsys.readouterr().err
    assert "error STORAGE_UNAVAILABLE:" in error
    assert "--data-root" in error
    assert "private-detail" not in error


BUSY_MESSAGE = ("Cognia is already running on this data root "
                "(another cognia command or cognia web). Close it, then retry.")
BUSY_ACTION = "Close the other cognia window, or use a different --data-root."
BUSY_STDERR = f"error BUSY: {BUSY_MESSAGE}\n  -> {BUSY_ACTION}\n"


def test_cli_busy_namespace_says_already_running(monkeypatch, capsys):
    from cognia.storage.namespace import NamespaceBusy

    monkeypatch.setattr(main, "_service", Mock(side_effect=NamespaceBusy("private-detail")))
    assert main.main(["doctor"]) == 1
    assert capsys.readouterr().err == BUSY_STDERR


def test_second_start_says_already_running(publication_root, monkeypatch):
    import os
    import shutil
    import subprocess
    import sys
    from contextlib import ExitStack

    from cognia.storage import namespace

    home = publication_root / "home"
    registry = home / ".cognia" / "namespaces"
    registry.mkdir(parents=True, mode=0o700)
    base = publication_root / "service"
    base.mkdir(mode=0o700)
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    root = namespace.prepare_data_root(base.absolute())
    name = "lab:" + os.path.normcase(str(root))
    # The same claim build_service takes; the child must find the same registry through its home folder.
    env = {**os.environ, "USERPROFILE": str(home), "HOME": str(home)}
    with ExitStack() as first:
        first.enter_context(namespace.open_namespace(
            name, authorities=[(name, root / "publication.sqlite")], import_roots={}))
        done = subprocess.run(
            [sys.executable, "-c", "import sys; from cognia.cli.main import main; sys.exit(main(sys.argv[1:]))",
             "--data-root", str(base), "jobs"],
            capture_output=True, text=True, timeout=120, check=False, env=env)
        assert done.returncode == 1
        assert done.stderr == BUSY_STDERR
        assert "private-detail" not in done.stderr
    shutil.rmtree(base)
    assert not base.exists()
