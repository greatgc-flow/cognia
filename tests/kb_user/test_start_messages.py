"""What a person sees when the knowledge base is not set up, is broken, or is checked."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cognia.cli import main as cli_main
from cognia.cli.main import main
from cognia.contracts import cks

ROUTES = {
    "init": ["init"],
    "search": ["search", "watermark"],
    "reindex": ["reindex"],
}


def _unconfigured(tmp_path, monkeypatch):
    data_root = tmp_path / "service"
    data_root.mkdir()
    config = tmp_path / "missing" / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return data_root, config


def _run(data_root, argv, capsys):
    code = main(["--data-root", str(data_root), "kb", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_unconfigured_kb_says_what_to_do(tmp_path, monkeypatch, capsys):
    data_root, config = _unconfigured(tmp_path, monkeypatch)
    code, out, err = _run(data_root, ["doctor"], capsys)
    result = json.loads(out)
    assert (code, err, result["error"]["retryable"]) == (1, "", True)
    lines = result["error"]["safe_message"].splitlines()
    assert lines[0] == (f"Knowledge base not set up for data root {data_root}. "
                        "Waiting or retrying will not help until this is set up.")
    assert r'cognia kb setup "%USERPROFILE%\CogniaKB"' in lines
    assert lines[-1] == f"Config file: {config}"


@pytest.mark.parametrize("command", ["init", "search", "reindex"])
def test_unconfigured_envelope_validates(command, tmp_path, monkeypatch, capsys):
    data_root, config = _unconfigured(tmp_path, monkeypatch)
    code, out, err = _run(data_root, ROUTES[command], capsys)
    result = json.loads(out)
    assert (code, err) == (1, "")
    assert result["error"]["code"] == "UNAVAILABLE"
    lines = result["error"]["safe_message"].splitlines()
    assert lines[0].startswith(f"Knowledge base not set up for data root {data_root}.")
    assert r'cognia kb setup "%USERPROFILE%\CogniaKB"' in lines
    assert lines[-1] == f"Config file: {config}"
    cks.validate("envelope.result", result)
    if command == "search":
        cks.validate_result("search", result)
    bad = copy.deepcopy(result)
    bad["error"]["retryable"] = False
    with pytest.raises(cks.ContractViolation):
        cks.validate("envelope.result", bad)


def test_evidence_field_is_named_not_value(home, capsys):
    from cognia.cli.evidence import UNCONFIGURED

    text = home.config.read_text(encoding="utf-8")
    assert "policy_epoch = 1" in text
    home.config.write_text(text.replace("policy_epoch = 1", "policy_epoch = 0"), encoding="utf-8")
    code, out, err = _run(home.service, ["doctor"], capsys)
    result = json.loads(out)
    assert (code, err, result["error"]["code"]) == (1, "", "UNAVAILABLE")
    assert result["error"]["safe_message"] == UNCONFIGURED.format(
        root=str(home.service), config=str(home.config), problem=" Problem: OUT_OF_RANGE: evidence.policy_epoch.")


def test_service_toml_typo_is_named(tmp_path, monkeypatch, capsys):
    config = tmp_path / "service.toml"
    config.write_text("[polcy]\napproval_ttl_max_seconds = 5\n", encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    code = main(["--data-root", str(tmp_path / "data"), "jobs"])
    out = capsys.readouterr()
    assert (code, out.err) == (1, (
        f"error UNKNOWN_CONFIG_KEY: service.toml ({config}): polcy\n"
        "  -> Fix that entry; see service.example.toml next to the program.\n"))


@pytest.mark.parametrize("as_json", [False, True])
def test_doctor_exit_code(as_json, tmp_path, monkeypatch, capsys):
    check = SimpleNamespace(id="runtime", ok=False, message="missing", action="install it")
    report = SimpleNamespace(
        ready=False, checks=[check],
        model_dump=lambda mode="json": {"ready": False, "checks": [{"id": "runtime", "ok": False}]})
    monkeypatch.setattr(cli_main, "_service", lambda args: SimpleNamespace(doctor=lambda: report))
    argv = ["--data-root", str(tmp_path), "doctor", *(["--json"] if as_json else [])]
    assert main(argv) == 1
    capsys.readouterr()
    report.ready = True
    report.checks = [SimpleNamespace(id="runtime", ok=True, message="fine", action=None)]
    assert main(argv) == 0


def test_json_keeps_korean(home, capsys):
    code, out, err = home.run(
        ["kb", "ingest", "--root-id", "documents", "--relative-path", "C:/example/회의 자료/notes.txt",
         "--idempotency-key", "k"], capsys)
    assert err == ""
    assert "회의 자료" in out
    assert "\\u" not in out
    assert json.loads(out)["error"]["safe_message"].count("회의 자료") >= 1


def test_ingest_help_text(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["kb", "ingest", "--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    for expected in (
        "Import root id from service.toml [[evidence]] (for example documents).",
        "File path inside that import root; / or \\ both work.",
        "Any new text for each new add; reuse only to repeat the same add.",
    ):
        assert expected in text
