"""NEXTCMD: copyable cmd instructions for local knowledge base refusals."""

import io
import json
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from cognia.application import evidence, refusal
from cognia.application.private_folders import FolderNotPrivate
from cognia.cli import evidence as cli_evidence
from cognia.cli import product
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.ports import NotFound

from .test_backup import OCCUPIED, _add, _entries, _find, _ok, _setup, _write_entries
from .test_backup import fresh as fresh, kb as kb
from .test_setup import _reject


SETUP = r'cognia kb setup "%USERPROFILE%\CogniaKB"'
SETUP_SEPARATE = r'cognia kb setup "%USERPROFILE%\<new-folder>"'
MOVE = 'cognia kb rebind --from "<previous-service>"'
RESTORE = r'cognia kb restore "<backup-folder>" "%USERPROFILE%\<new-folder>"'
SET_HOME_FALLBACK = (
    "In the config file below, find the service_root for your knowledge base and set COGNIA_HOME to that "
    "full path in this cmd window. If you moved or restored it, choose the matching case below."
)
KEEP_SELECTORS = (
    "If your command used --data-root, put it and its value after cognia. "
    "Keep --namespace and each --scope-id you used, with their values, immediately after kb."
)
REPLACE_ROOT_ID = "Replace <root-id> with the name of the import folder in the config file."


def _not_set_up(root):
    return f"Knowledge base not set up for data root {root}."


def _inventory(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*")}


def _file_hashes(root):
    return {path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def _refusal(response, code, retryable):
    exit_code, result = response
    cks.validate("envelope.result", result)
    assert (exit_code, result["status"], result["data"]) == (1, "FAILED", None)
    error = result["error"]
    assert (error["code"], error["retryable"]) == (code, retryable)
    return result, error["safe_message"]


def _refused_without_writes(root, invoke, code, retryable):
    before = _inventory(root)
    response = invoke()
    assert _inventory(root) == before
    return _refusal(response, code, retryable)


def _check_setup_cases(message):
    lines = message.splitlines()
    assert SETUP in lines
    assert MOVE in lines
    assert "cognia kb rebind" in lines
    assert "First time on this account (makes a NEW, empty knowledge base):" in lines
    assert "Already set up, new cmd window (then run your command again, without --data-root):" in lines
    assert "If you use --data-root, add it after cognia. If you use a namespace, add --namespace and its name after kb." in lines
    assert "->" not in message


def test_renderer_words_and_set_home():
    from cognia.application import next_command

    assert next_command.labelled("In cmd:", SETUP, MOVE) == f"In cmd:\n{SETUP}\n{MOVE}"
    for value in ("a-Z_0.1", "0docs", "_docs", "a" * 128):
        assert next_command.word(value, "<root-id>") == value
    for value in ("", "한글", "O'Brien", "A&B", "100%", 'a"b', "a\n", "a b", ".docs", "-docs", "a" * 129):
        assert next_command.word(value, "<root-id>") == '"<root-id>"'
    for value in (r"C:\Cognia\service", r"C:\example\한글 자료\O'Brien & Co\service"):
        assert next_command.set_home(value) == f'set "COGNIA_HOME={value}"'
    for value in (r"C:\example\100%\service", r"C:\example\a!b\service", 'C:\\example\\a"b\\service',
                  "C:\\example\\a\x00b", "C:\\example\\a\nb", "C:\\example\\a\x7fb",
                  "C:\\example\\hf_" + "1234567890abcdefghij\\service", r"C:\example\password=invented-value\service"):
        assert next_command.set_home(value) is None


@pytest.mark.parametrize("route", ["search", "folder", "backup"])
def test_not_set_up_fresh_account(fresh, kb, route):
    config, _, layout, outputs = fresh
    root = layout / "service"
    commands = {"search": ("search", "watermark"), "folder": ("ingest", "--root-id", "documents"),
                "backup": ("backup", outputs / "archive")}
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb(*commands[route], service=root), "UNAVAILABLE", True)
    assert message.splitlines()[0] == (
        _not_set_up(root) + " Waiting or retrying will not help until this is set up.")
    _check_setup_cases(message)
    assert SET_HOME_FALLBACK in message.splitlines()
    assert f"Config file: {config}" in message.splitlines()
    assert not any(line.startswith("set ") for line in message.splitlines())


def test_not_set_up_new_window_names_service_folder(fresh, kb):
    config, _, layout, outputs = fresh
    service, _ = _setup(kb, layout)
    other = outputs / "other-service"
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb("search", "watermark", service=other), "UNAVAILABLE", True)
    assert message.startswith(_not_set_up(other))
    assert [line for line in message.splitlines() if line.startswith("set ")] == [f'set "COGNIA_HOME={service}"']
    _check_setup_cases(message)


@pytest.mark.parametrize("route", ["search", "rebind"])
def test_not_set_up_after_move(fresh, kb, route):
    config, _, layout, outputs = fresh
    old_service, documents = _setup(kb, layout)
    added = _add(kb, old_service, documents, "note.txt", b"Invented amber watermark.\n")
    moved = layout.rename(outputs / "CogniaMoved") / "service"
    command = ("search", "amber") if route == "search" else ("rebind",)
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb(*command, service=moved), "UNAVAILABLE", True)
    assert message.startswith(_not_set_up(moved))
    assert not any(line.startswith("set ") for line in message.splitlines())
    _check_setup_cases(message)
    [line] = [line for line in message.splitlines() if line == MOVE]
    _, _, verb, option, _ = line.split(" ", 4)
    _ok(kb(verb, option, old_service, service=moved))
    _find(kb, moved, "amber", added["source_ref"])


def test_not_set_up_long_paths_fit_contract(fresh, kb):
    config, _, layout, outputs = fresh
    service, _ = _setup(kb, layout)
    [entry] = _entries(config)
    services = [service]
    entries = [entry]
    for index in range(16):
        base = outputs / (f"candidate-{index}-" + "x" * 55)
        candidate, documents = base / "service", base / "documents"
        for directory in (candidate, documents):
            directory.mkdir(parents=True, mode=0o700)
        services.append(candidate)
        entries.append(entry | {"service_root": candidate.as_posix(), "import_roots": {"documents": documents.as_posix()}})
    _write_entries(config, entries)
    other = outputs / "unknown"
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb("search", "watermark", service=other), "UNAVAILABLE", True)
    assert message.startswith(_not_set_up(other))
    _check_setup_cases(message)
    expected = {f'set "COGNIA_HOME={candidate}"' for candidate in services}
    lines = {line for line in message.splitlines() if line.startswith("set ")}
    assert lines and lines < expected
    assert "More folders are in the config file." in message.splitlines()
    assert len(message) <= 2048


def test_broken_config_gets_no_commands(fresh, kb):
    config, _, layout, _ = fresh
    service, _ = _setup(kb, layout)
    before = config.read_text(encoding="utf-8")
    config.write_text(before.replace("policy_epoch = 1", "policy_epoch = 0"), encoding="utf-8")
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb("doctor", service=service), "UNAVAILABLE", True)
    assert message == (
        f"Knowledge base not set up for data root {service}. Create {config} (copy service.example.toml; "
        "keep the name service.toml), uncomment [[evidence]], make service_root equal this data root "
        "or pass --data-root, or set COGNIA_SERVICE_CONFIG to use another file. "
        "Problem: OUT_OF_RANGE: evidence.policy_epoch. Waiting or retrying will not help until this is set up.")


def test_setup_on_used_folder_offers_separate_base(fresh, kb):
    config, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    _add(kb, service, documents, "note.txt", b"Existing watermark.\n")
    occupied = outputs / "occupied"
    occupied.mkdir(mode=0o700)
    (occupied / "keep.txt").write_bytes(b"Existing file.\n")
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb("setup", occupied, service=service), "INVALID_REQUEST", False)
    assert message.splitlines()[0] == "Choose a new folder."
    assert SETUP_SEPARATE in message.splitlines()
    assert "To keep your current knowledge base, do not run this; nothing was changed." in message
    assert "a separate, NEW knowledge base" in message


@pytest.mark.parametrize("case", ["missing", "full-path", "wrong-root"])
def test_ingest_mistake_shows_file_and_folder(fresh, kb, monkeypatch, case):
    config, _, layout, _ = fresh
    service, documents = _setup(kb, layout)
    _add(kb, service, documents, "prior.txt", b"Already indexed watermark.\n")
    waiting = documents / "waiting.txt"
    waiting.write_bytes(b"New invented watermark.\n")
    root_id = "other" if case == "wrong-root" else "documents"
    first_line = "Not found."
    code = "NOT_FOUND"
    path = waiting.name
    if case == "missing":
        path = "missing.txt"
        code, first_line = refusal.explain(refusal.Refused("FILE_MISSING", root_id=root_id))
    elif case == "full-path":
        path = str(waiting)
        code, first_line = refusal.explain(refusal.Refused("PATH_ABSOLUTE"))

    def no_facade(*args, **kwargs):
        pytest.fail("An absolute input path opened the facade")

    with monkeypatch.context() as patch:
        if case == "full-path":
            patch.setattr(cli_evidence, "open_evidence", no_facade)
        result, message = _refused_without_writes(
            config.parent.parent,
            lambda: kb("ingest", "--root-id", root_id, "--relative-path", path, "--idempotency-key", "refused-add",
                       service=service, scopes=("local",)),
            code, False)
    cks.validate_result("capture", result)
    lines = message.splitlines()
    assert lines[0] == first_line
    single = ('cognia kb ingest --root-id documents --relative-path "<path-under-the-import-root>" '
              f'--idempotency-key add-{result["request_id"]}')
    folder = "cognia kb ingest --root-id documents"
    assert single in lines and folder in lines
    assert lines.index(single) < lines.index(folder)
    assert "All new or changed files in the folder (changed files are added again, so their search results change):" in lines
    assert KEEP_SELECTORS in lines
    data = _ok(kb(*lines[lines.index(folder)].split()[2:], service=service, scopes=("local",)))["data"]
    assert data["counts"]["added"] == 1


@pytest.mark.parametrize(("root_id", "rendered_root"), [
    pytest.param("bad id", '"<root-id>"', id="space"),
    pytest.param("-docs", '"<root-id>"', id="leading-hyphen"),
    pytest.param("a" * 2048, '"<root-id>"', id="long"),
    pytest.param("documents", "documents", id="safe"),
])
def test_c11_absolute_path_quotes_only_the_root_placeholder(kb, monkeypatch, root_id, rendered_root):
    def no_facade(*args, **kwargs):
        pytest.fail("An absolute input path opened the facade")

    monkeypatch.setattr(cli_evidence, "open_evidence", no_facade)
    service = Path(__file__).resolve().parent
    result, message = _refusal(
        kb("ingest", f"--root-id={root_id}", "--relative-path", service / "note.txt",
           "--idempotency-key", "refused-add", service=service),
        "INVALID_REQUEST", False,
    )
    cks.validate_result("capture", result)
    lines = message.splitlines()
    assert lines[0] == refusal.explain(refusal.Refused("PATH_ABSOLUTE"))[1]
    assert [line for line in lines if line.startswith("cognia kb ingest ")] == [
        f'cognia kb ingest --root-id {rendered_root} --relative-path "<path-under-the-import-root>" '
        f'--idempotency-key add-{result["request_id"]}',
        f"cognia kb ingest --root-id {rendered_root}",
    ]
    assert (REPLACE_ROOT_ID in lines) == (rendered_root != root_id)


def test_other_not_found_gets_no_command(fresh, kb, monkeypatch):
    config, _, layout, _ = fresh
    service, documents = _setup(kb, layout)
    _add(kb, service, documents, "note.txt", b"Existing watermark.\n")

    def absent(self, context, payload):
        raise NotFound

    monkeypatch.setattr(evidence.LocalEvidence, "_capture", absent)
    _, message = _refused_without_writes(
        config.parent.parent,
        lambda: kb("ingest", "--root-id", "documents", "--relative-path", "note.txt", "--idempotency-key", "other",
                   service=service),
        "NOT_FOUND", False)
    assert message == "Not found."


@pytest.mark.parametrize("case", ["no-backup", "occupied", "not-private"])
def test_restore_refusal_shows_restore(fresh, kb, monkeypatch, case):
    config, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    _add(kb, service, documents, "note.txt", b"Backed up watermark.\n")
    source = outputs / "archive"
    destination = outputs / "restored"
    code, retryable = "INVALID_REQUEST", False
    first_line = "Choose plain, separate folders for the knowledge base and backup."
    if case != "no-backup":
        _ok(kb("backup", source, service=service))
    if case == "occupied":
        destination.mkdir()
        (destination / "keep.txt").write_bytes(b"Keep this.\n")
        first_line = OCCUPIED
    if case == "not-private":
        parent = outputs / "nonprivate"
        parent.mkdir(mode=0o700)
        destination = parent / "restored"
        _reject(monkeypatch, parent)
        code, retryable = "UNAVAILABLE", True
        denied = FolderNotPrivate(parent, "does not have verifiably private permissions")
        assert " In cmd run: " in denied.advice
        first_line = denied.advice.partition(" In cmd run: ")[0]
    source_hashes = _file_hashes(source)
    destination_hashes = _file_hashes(destination)
    _, message = _refused_without_writes(
        config.parent.parent, lambda: kb("restore", source, destination), code, retryable)
    assert _file_hashes(source) == source_hashes
    assert _file_hashes(destination) == destination_hashes
    assert source.exists() == (case != "no-backup")
    assert destination.exists() == (case == "occupied")
    lines = message.splitlines()
    assert RESTORE in lines
    assert "cognia kb setup" not in message
    if case == "not-private":
        assert message.startswith(first_line)
        assert ("Use a new folder under a parent you own with private permissions. "
                "Replace the entire second quoted path below with that folder's full path.") in message
    else:
        assert lines[0] == first_line
        assert ("To restore: <backup-folder> is the folder you gave to kb backup (it holds cognia-backup.json). "
                "<new-folder> is a new name, outside the backup and the knowledge base. "
                "If both are right, check service.toml.") in lines


@pytest.mark.parametrize("console", ["stderr-console", "stdout-console", "redirected"])
def test_console_copy(fresh, kb, monkeypatch, console):
    config, _, layout, outputs = fresh
    service, _ = _setup(kb, layout)

    def fixed_id():
        return SimpleNamespace(hex="1" * 32)

    monkeypatch.setattr(cli_evidence, "uuid4", fixed_id)
    monkeypatch.setattr(product, "uuid4", fixed_id)

    class Stream(io.StringIO):
        def __init__(self, terminal):
            super().__init__()
            self.terminal = terminal

        def isatty(self):
            return self.terminal

    def run(argv, mode):
        stdout, stderr = Stream(mode == "stdout-console"), Stream(mode == "stderr-console")
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", stdout)
            patch.setattr(sys, "stderr", stderr)
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    for command, exit_code, error_code, retryable, printed_command in (
        (["--data-root", str(outputs / "unknown"), "kb", "doctor"], 1, "UNAVAILABLE", True, SETUP),
        (["kb", "restore", str(outputs / "missing"), str(outputs / "restored")], 1, "INVALID_REQUEST", False, RESTORE),
        (["kb", "setup", str(layout)], 0, None, None, f'set "COGNIA_HOME={service}"'),
    ):
        before = _inventory(config.parent.parent)
        code, stdout, stderr = run(command, console)
        assert _inventory(config.parent.parent) == before
        assert code == exit_code
        result = json.loads(stdout)
        cks.validate("envelope.result", result)
        if error_code is not None:
            _, copy = _refusal((code, result), error_code, retryable)
            assert copy.startswith(_not_set_up(outputs / "unknown") if error_code == "UNAVAILABLE"
                                   else "Choose plain, separate folders for the knowledge base and backup.")
        else:
            copy = "\n".join(_ok((code, result))["data"]["next"])
        assert run(command, "redirected") == (code, stdout, "")
        assert stderr == (copy + "\n" if console == "stderr-console" else "")
        assert printed_command in copy.splitlines()
