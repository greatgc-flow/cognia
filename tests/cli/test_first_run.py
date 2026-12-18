from unittest.mock import Mock

from cognia.cli import main
from cognia.contracts.ports import NotFound


def test_imp7_cli_storage_failure_has_safe_action(monkeypatch, capsys):
    monkeypatch.setattr(main, "_service", Mock(side_effect=NotFound("private-detail")))
    assert main.main(["doctor"]) == 1
    error = capsys.readouterr().err
    assert "error STORAGE_UNAVAILABLE:" in error
    assert "--data-root" in error
    assert "private-detail" not in error


def test_imp13_cli_busy_namespace_keeps_generic_error(monkeypatch, capsys):
    from cognia.storage.namespace import NamespaceBusy

    monkeypatch.setattr(main, "_service", Mock(side_effect=NamespaceBusy("private-detail")))
    assert main.main(["doctor"]) == 1
    assert capsys.readouterr().err == "error INTERNAL: Unexpected internal error.\n"
