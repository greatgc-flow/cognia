"""Provisioned local evidence uses the D6 CLI and D8 policy."""

import errno
import json
import os
import subprocess
from pathlib import Path

import pytest

from cognia.application.evidence import load_local_config
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, RefV1
from cognia.storage import namespace
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


PYTHON = "D:/Engram2/workspace/cognia/.venv/Scripts/python.exe"
WORKTREE = Path(__file__).resolve().parents[2]
SOURCE = RefV1(namespace="notes", kind="source_version", id="source", revision=1)


def entry(data_root, import_root, **changes):
    fields = {
        "service_root": data_root.as_posix(), "namespace": "notes", "actor": "service-user",
        "scopes": ["local", "research"], "role": "owner", "policy_epoch": 7,
        "policy": "local-evidence", "root_id": "documents", "profile": "builtin-local",
    } | changes
    lines = ["[[evidence]]", *(f"{key} = {json.dumps(value)}" for key, value in fields.items())]
    lines.append(f"import_roots = {{ documents = {json.dumps(import_root.as_posix())} }}")
    return "\n".join(lines) + "\n"


@pytest.fixture
def provision(tmp_path, monkeypatch):
    service, documents = tmp_path / "service", tmp_path / "documents"
    service.mkdir()
    documents.mkdir()
    config = tmp_path / "service.toml"
    config.write_text(entry(service, documents), encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return config, service, documents


@pytest.fixture
def private_provision(publication_root, monkeypatch):
    service, documents = publication_root / "service", publication_root / "documents"
    service.mkdir()
    documents.mkdir()
    config = publication_root / "service.toml"
    config.write_text(entry(service, documents), encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return config, service, documents


def test_e2_loads_only_the_canonical_configured_service_root(provision, monkeypatch):
    _, service, documents = provision
    monkeypatch.chdir(service.parent)
    config = load_local_config(Path(service.name))
    assert config is not None
    assert config.service_root == service
    assert config.identity == AuthorityContext("service-user", "notes", ("local", "research"), None, "owner", 7)
    assert config.root_id == "documents"
    assert config.registered_roots == {("notes", "documents"): documents}
    assert config.current_epoch("notes") == 7
    assert config.model_profiles == ()
    line = "검토\r\n".encode()
    assert config.parse(line + b"watermark") == [(0, len(line)), (len(line), len(line) + 9)]
    assert load_local_config(service.parent / "unknown") is None


def test_e2_loads_default_service_file_when_override_is_unset(provision, monkeypatch):
    supplied, service, _ = provision
    default = supplied.parent / "cognia" / "service.toml"
    default.parent.mkdir()
    default.write_bytes(supplied.read_bytes())
    monkeypatch.delenv("COGNIA_SERVICE_CONFIG")
    monkeypatch.setenv("LOCALAPPDATA", str(supplied.parent))
    assert load_local_config(service) is not None
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(supplied.parent / "missing.toml"))
    assert load_local_config(service) is None


@pytest.mark.parametrize("problem", ["no-entry", "duplicate", "invalid-field", "unknown-policy",
                                    "inside-import-root", "inside-data-root", "malformed"])
def test_e2_unusable_service_configuration_is_unavailable(provision, problem, monkeypatch, capsys):
    config, service, documents = provision
    assert load_local_config(service) is not None
    body = entry(service, documents)
    match problem:
        case "no-entry":
            body = entry(service.parent / "other", documents)
        case "duplicate":
            body += body
        case "invalid-field":
            body = entry(service, documents, policy_epoch=0)
        case "unknown-policy":
            body = entry(service, documents, policy="unregistered-policy")
        case "inside-import-root":
            config = documents / config.name
        case "inside-data-root":
            config = service / config.name
        case "malformed":
            body = "[[evidence]\n"
    config.write_text(body, encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    assert main(["--data-root", str(service), "kb", "--namespace", "notes", "doctor"]) == 1
    output = capsys.readouterr()
    assert output.err == ""
    result = json.loads(output.out)
    cks.validate_result("doctor", result)
    assert (result["status"], result["data"], result["error"]["code"]) == ("FAILED", None, "UNAVAILABLE")


@pytest.mark.parametrize("role", ["owner", "reader"])
def test_e2_local_policy_checks_role_and_route_refs(provision, role):
    config_file, service, documents = provision
    config_file.write_text(entry(service, documents, role=role), encoding="utf-8")
    config = load_local_config(service)
    assert config is not None
    authorize = config.policy.authorize
    receipt = RefV1(namespace="notes", kind="receipt", id="receipt", revision=1)
    span = RefV1(namespace="notes", kind="span", id="span", revision=1)
    for ref in (None, SOURCE, receipt):
        assert authorize("service-user", "capture", ref, 7) is (role == "owner")
    for action, refs in {"doctor": (None,), "status": (None, SOURCE),
                         "search": (None, SOURCE, span), "trace": (span, SOURCE)}.items():
        for ref in refs:
            assert authorize("service-user", action, ref, 7) is True
        assert authorize("service-user", action, receipt, 7) is False
    assert authorize("service-user", "capture", span, 7) is False


@pytest.mark.parametrize(("actor", "action", "ref", "epoch"), [
    ("other", "capture", None, 7),
    ("service-user", "capture", None, 8),
    ("service-user", "capture", {**SOURCE, "namespace": "other"}, 7),
    ("service-user", "capture", {**SOURCE, "kind": "raw"}, 7),
    ("service-user", "compile", SOURCE, 7),
], ids=["wrong-actor", "wrong-epoch", "wrong-namespace", "wrong-kind", "unknown-action"])
def test_e2_local_policy_denies_outside_its_binding(provision, actor, action, ref, epoch):
    _, service, _ = provision
    config = load_local_config(service)
    assert config is not None
    assert config.policy.authorize(actor, action, ref, epoch) is False


def test_e2_reader_cli_denies_ingest_before_opening_capture(private_provision, capsys):
    config_file, service, documents = private_provision
    config_file.write_text(entry(service, documents, role="reader"), encoding="utf-8")
    argv = ["--data-root", str(service), "kb", "--namespace", "notes", "ingest",
            "--root-id", "documents", "--relative-path", "notes.txt", "--idempotency-key", "reader"]
    assert main(argv) == 1
    output = capsys.readouterr()
    assert output.err == ""
    result = json.loads(output.out)
    cks.validate_result("capture", result)
    assert (result["status"], result["data"], result["error"]["code"]) == ("FAILED", None, "DENIED")
    assert list(documents.iterdir()) == []


def _fresh_kb(registry, config, data_root, operation, *command):
    # Isolate the namespace registry. The subprocess uses the shipped service loader.
    script = """
import sys
from pathlib import Path
from cognia.cli.main import main
from cognia.storage import namespace

namespace._REGISTRY = Path(sys.argv[1])
sys.exit(main(sys.argv[2:]))
"""
    launch = ["-m", "cognia.cli.main"] if registry is None else ["-c", script, str(registry)]
    child = subprocess.run(
        [PYTHON, *launch, "--data-root", str(data_root),
         "kb", "--namespace", "notes", *command],
        cwd=WORKTREE, env={**os.environ, "PYTHONPATH": str(WORKTREE / "src"),
                           "COGNIA_SERVICE_CONFIG": str(config)},
        capture_output=True, encoding="utf-8", timeout=120,
    )
    assert child.stderr == ""
    result = json.loads(child.stdout)
    if operation is None:
        cks.validate("envelope.result", result)
    else:
        cks.validate_result(operation, result)
    return child.returncode, result


def test_e2_fresh_cli_uses_service_file_for_init(private_provision):
    config, service, _ = private_provision
    code, result = _fresh_kb(None, config, service, None, "init")
    assert (code, result["status"], result["data"]) == (0, "OK", {"initialized": True})
    code, result = _fresh_kb(None, config, service.parent / "unknown", None, "init")
    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")


def test_e2_fresh_cli_reopens_provisioned_capture(publication_root, monkeypatch):
    search_commands = []
    real_run = subprocess.run

    def record_search(argv, **kwargs):
        command = argv[argv.index("kb") + 3:]
        if command[:1] == ["search"]:
            search_commands.append(command)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", record_search)
    service, documents, registry = (publication_root / name for name in ("service", "documents", "registry"))
    for directory in (service, documents, registry):
        directory.mkdir()
    config = publication_root / "service.toml"
    config.write_text(entry(service, documents), encoding="utf-8")
    (documents / ".cognia-root").write_bytes(b"synthetic E2 import root\n")
    notes = "검토 watermark\n".encode("utf-8")  # bytes: write_text would emit CRLF on Windows
    (documents / "notes.txt").write_bytes(notes)
    command = ("ingest", "--root-id", "documents", "--relative-path", "notes.txt", "--idempotency-key", "restart")
    code, first = _fresh_kb(registry, config, service, "capture", *command)
    assert (code, first["status"], first["error"]) == (0, "ACCEPTED", None)
    code, again = _fresh_kb(registry, config, service, "capture", *command)
    assert (code, again["status"], again["data"]) == (0, "ACCEPTED", first["data"])
    code, search = _fresh_kb(registry, config, service, "search", "search", "watermark", "--mode", "fts")
    assert (code, search["status"]) == (0, "OK")
    [hit] = search["data"]["hits"]
    assert hit["channel"] == "lexical"
    generated_id = hit["unit_id"]
    code, exact = _fresh_kb(registry, config, service, "search", "search", generated_id, "--mode", "exact")
    assert code == 0 and exact["status"] == "OK"
    [exact_hit] = exact["data"]["hits"]
    assert exact_hit["unit_id"] == generated_id
    assert exact_hit["channel"] == "exact"
    assert exact_hit["anchors"] == hit["anchors"]
    spans = [{key: anchor[key] for key in ("source", "start_byte", "end_byte")} for anchor in exact_hit["anchors"]]
    assert spans == [{
        "source": first["data"]["source_ref"],
        "start_byte": 0,
        "end_byte": len(notes),
    }]
    code, missing = _fresh_kb(registry, config, publication_root / "other", "doctor", "doctor")
    assert (code, missing["status"], missing["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
    assert search_commands == [
        ["search", "watermark", "--mode", "fts"],
        ["search", generated_id, "--mode", "exact"],
    ]


@pytest.mark.parametrize("case", ["offline", "epoch", "duplicate", "bad-import", "access", "io"])
def test_other_disconnected_import_does_not_disable_service(private_provision, monkeypatch, capsys, case):
    """R8: only true absence lets neighbors of a disconnected entry work."""
    from cognia.application.facade import STORAGE_TEXT

    config, service, documents = private_provision
    base = config.parent
    registry, other_service, other_import = (base / name for name in ("registry", "other-service", "other-import"))
    for directory in (registry, other_service, other_import):
        directory.mkdir()
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    (documents / ".cognia-root").write_bytes(b"cognia\n")
    (documents / "notes.txt").write_bytes(b"Check the watermark.")

    def kb(root, *command, selected_namespace="notes"):
        code = main(["--data-root", str(root), "kb", "--namespace", selected_namespace, *command])
        out = capsys.readouterr()
        assert out.err == ""
        result = json.loads(out.out)
        cks.validate("envelope.result", result)
        return code, result

    code, captured = kb(service, "ingest", "--root-id", "documents",
                        "--relative-path", "notes.txt", "--idempotency-key", "first")
    assert (code, captured["status"]) == (0, "ACCEPTED"), captured["error"]
    other = entry(other_service, other_import, namespace="other", policy_epoch=0 if case == "epoch" else 7)
    if case == "duplicate":
        other += entry(other_service, documents, namespace="duplicate")
    if case == "bad-import":
        bad = base / "not-a-folder"
        bad.write_bytes(b"sentinel")
        other = other.replace(" }\n", f", second = {json.dumps(bad.as_posix())} }}\n")
    original = config.read_bytes() + b"\n# Keep the other entry as written.\n" + other.encode("utf-8")
    config.write_bytes(original)
    if case == "offline":
        assert load_local_config(other_service) is not None
    offline = other_import.rename(base / "disconnected")

    if case in {"access", "io"}:
        lstat = Path.lstat
        fault = (PermissionError(errno.EACCES, "private access diagnostic") if case == "access"
                 else OSError(errno.EIO, "private device diagnostic"))

        def probe(path, *args, **kwargs):
            if path == other_import:
                raise fault
            return lstat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "lstat", probe)

    code, result = kb(service, "init")
    if case != "offline":
        assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
        message = result["error"]["safe_message"]
        if case == "io":
            assert message == STORAGE_TEXT
        else:
            assert {
                "epoch": "OUT_OF_RANGE: evidence.policy_epoch",
                "duplicate": "two [[evidence]] entries share one service_root",
                "bad-import": "INVALID_CONFIG_TYPE: evidence.import_roots",
                "access": "INVALID_CONFIG_TYPE: evidence.import_roots",
            }[case] in message
        assert config.read_bytes() == original
        return

    assert (code, result["status"], result["data"]) == (0, "OK", {"initialized": True})
    code, search = kb(service, "search", "watermark")
    cks.validate_result("search", search)
    assert (code, search["status"], len(search["data"]["hits"])) == (0, "OK", 1)
    code, stale = kb(other_service, "init", selected_namespace="other")
    assert (code, stale["status"], stale["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
    assert "INVALID_CONFIG_TYPE: evidence.import_roots" in stale["error"]["safe_message"]
    offline.rename(other_import)
    assert load_local_config(other_service) is not None
    assert config.read_bytes() == original
