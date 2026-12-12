"""CLI surface: UI01 (doctor), UI15-style parity with the shared LabService."""
import json

import pytest

from cognia.application import wiring
from cognia.cli import main as cli
from cognia.testing.fakes import build_fake_service


def test_ui01_doctor_json_matches_service(capsys, tmp_path):
    assert cli.main(["--data-root", str(tmp_path), "doctor", "--json", "--fake"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["ready"] is True and "host" in d and d["checks"]


def test_doctor_text_lists_checks(capsys, tmp_path):
    assert cli.main(["--data-root", str(tmp_path), "doctor", "--fake"]) == 0
    out = capsys.readouterr().out
    assert "ready" in out.lower() and "engine" in out


def test_inspect_prints_variants(capsys, tmp_path):
    assert cli.main(["--data-root", str(tmp_path), "inspect", "acme/tiny-gguf", "--fake"]) == 0
    out = capsys.readouterr().out
    assert "Q4_K_M" in out and "recommended" in out


def test_inspect_error_has_code_action_and_exit_code(capsys, tmp_path):
    assert cli.main(["--data-root", str(tmp_path), "inspect", "https://evil.example/a/b", "--fake"]) == 1
    err = capsys.readouterr().err
    assert "INVALID_REF" in err


def test_jobs_empty(capsys, tmp_path):
    assert cli.main(["--data-root", str(tmp_path), "jobs", "--fake"]) == 0
    assert "no jobs" in capsys.readouterr().out.lower()


def test_web_fake_wires_service_and_defaults(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli, "serve", lambda svc, **kw: seen.update(svc=svc, **kw))
    assert cli.main(["--data-root", str(tmp_path), "web", "--fake", "--port", "9123", "--no-browser"]) == 0
    assert seen["port"] == 9123 and seen["open_browser"] is False and seen["svc"].doctor().ready


def test_ui01_doctor_uses_wired_build_service(capsys, monkeypatch, tmp_path):
    assert cli.build_service is wiring.build_service
    calls = []

    def build(root):
        calls.append(root)
        return build_fake_service(root)

    monkeypatch.setattr(cli, "build_service", build)
    assert cli.main(["--data-root", str(tmp_path), "doctor", "--json"]) == 0
    assert calls == [tmp_path]
    assert json.loads(capsys.readouterr().out)["ready"] is True


@pytest.mark.parametrize("json_mode", [False, True])
def test_ui07_finding_07_cli_redacts_success(capsys, tmp_path, monkeypatch, json_mode):
    from cognia.testing.fakes import build_fake_service

    secret = "hf_" + "A1b2C3d4E5" * 3
    svc = build_fake_service(tmp_path)
    svc.host.engines = {secret: "installed"}
    monkeypatch.setattr(cli, "_service", lambda args: svc)
    flags = ["--json"] if json_mode else []
    assert cli.main(["doctor", *flags]) == 0
    out = capsys.readouterr().out
    assert secret not in out and "[REDACTED]" in out
    if json_mode:
        assert json.loads(out)["ready"]


def test_ui07_finding_07_cli_unexpected_error_is_generic(capsys, monkeypatch):
    secret = "hf_" + "A1b2C3d4E5" * 3

    def fail(args):
        raise RuntimeError(f"private detail token={secret}")

    monkeypatch.setattr(cli, "_service", fail)
    assert cli.main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "INTERNAL" in err and secret not in err and "private detail" not in err
