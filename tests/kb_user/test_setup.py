"""ROOTS R1–R8 through the local console and the running read services."""

import errno
import json
import os
import stat
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import anyio
import pytest
from fastapi.testclient import TestClient

from cognia.application import evidence, kb_setup, wiring
from cognia.application.facade import STORAGE_TEXT
from cognia.cli import main as cli
from cognia.contracts import cks
from cognia.mcp.stdio import READ_TOOLS
from cognia.storage import namespace, publish
from cognia.web.app import create_app
from tests.application.test_evidence_config import entry
from tests.application.test_private_folders import directory_alias
from tests.cli.test_product import KEY, ROUTES
from tests.mcp.test_stdio_agent import _call, _search_payload
from tests.mcp.test_stdio import run_guarded as run_guarded
from tests.mcp.test_stdio_grants import _from_description, _listed, _served
from tests.web.conftest import ORIGIN, PORT, TOKEN

from .conftest import TEMPLATE


ADD = ["ingest", "--root-id", "documents", "--relative-path", "notes.txt", "--idempotency-key", "first"]
SEARCH = ["search", "watermark"]
DENIAL_REASON = "does not have verifiably private permissions"
REMEDY = (
    r'In cmd run: cognia kb setup "%USERPROFILE%\CogniaKB"'
    " If that folder is already in use, choose another name under %USERPROFILE%."
)
SWITCH = "If this account already uses another knowledge base, switching to this one requires kb rebind (supplied by BACKUP)."


@pytest.fixture
def fresh(publication_root, monkeypatch):
    registry = publication_root / "registry"
    registry.mkdir()
    config = publication_root / "service.toml"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.delenv("COGNIA_HOME", raising=False)
    return config, registry


def _setup(path, capsys):
    code = cli.main(["kb", "setup", str(path)])
    output = capsys.readouterr()
    assert (output.err, len(output.out.splitlines())) == ("", 1)
    result = json.loads(output.out)
    cks.validate("envelope.result", result)
    return code, result


def _acl_snapshot(*paths):
    if os.name == "nt":
        return {path: subprocess.run(
            ["icacls", str(path)], capture_output=True, check=True, timeout=15,
        ).stdout for path in paths}
    return {path: stat.S_IMODE(path.stat().st_mode) for path in paths}


def _reject(patch, folder, fault=None):
    original = publish._private

    def private(path, *, directory, ancestor=False):
        if path == folder and directory:
            if fault is not None:
                raise fault
            return False
        return original(path, directory=directory, ancestor=ancestor)

    patch.setattr(publish, "_private", private)


def _advice(relative):
    return f'Folder "%USERPROFILE%{os.sep}{relative}" {DENIAL_REASON}. {REMEDY}'


def _notes(documents):
    (documents / ".cognia-root").write_bytes(b"cognia\n")
    (documents / "notes.txt").write_bytes(b"Check the watermark.")


def _result(code, result, status):
    assert (code, result["status"], result["error"]) == (0, status, None)
    return result["data"]


def _kb(capsys, *args):
    code = cli.main(["kb", *args])
    output = capsys.readouterr()
    assert output.err == ""
    return code, json.loads(output.out)


def test_setup_starts_single_file_workflow(fresh, monkeypatch, capsys):
    """R1, R3: the printed commands populate a fresh layout with the shipped defaults."""
    config, registry = fresh
    base = config.parent / "자료 O'Brien"
    service, documents = base / "service", base / "documents"
    acl = _acl_snapshot(config.parent, registry)
    assert not base.exists()
    code, result = _setup(base, capsys)
    data = _result(code, result, "OK")
    assert {key: value for key, value in data.items() if key != "next"} == {
        "service_root": str(service), "documents": str(documents), "config": str(config), "config_written": True,
    }
    assert config.read_bytes().startswith(TEMPLATE.read_bytes())
    [selected] = tomllib.loads(config.read_text(encoding="utf-8"))["evidence"]
    assert selected == {
        "namespace": "local", "actor": "service-user", "scopes": ["local"], "role": "owner",
        "policy_epoch": 1, "policy": "local-evidence", "profile": "builtin-local", "root_id": "documents",
        "service_root": service.as_posix(), "import_roots": {"documents": documents.as_posix()},
    }
    next_steps = data["next"]
    home_command = f'set "COGNIA_HOME={service}"'
    assert next_steps[0] == home_command
    assert all(word in "\n".join(next_steps) for word in ("Check the watermark.", "notes.txt", "UTF-8"))
    for args in (ADD, SEARCH):
        assert "cognia kb " + " ".join(args) in next_steps
    assert (documents / ".cognia-root").read_bytes() == b"cognia\n"
    assert list(registry.iterdir()) == []
    assert not any(path.name in {".namespace.binding", "capture.sqlite", "publication.sqlite"}
                   for path in base.rglob("*"))
    assert _acl_snapshot(*acl) == acl

    monkeypatch.setenv("COGNIA_HOME", next_steps[0].removeprefix('set "COGNIA_HOME=').removesuffix('"'))
    (documents / "notes.txt").write_bytes(b"Check the watermark.")
    for args, status, operation in ((ADD, "ACCEPTED", "capture"), (SEARCH, "OK", "search")):
        command = next(step for step in next_steps if step == "cognia kb " + " ".join(args))
        code, result = _kb(capsys, *command.split()[2:])
        cks.validate_result(operation, result)
        _result(code, result, status)
    assert len(result["data"]["hits"]) == 1
    assert list(registry.glob("*.binding"))


def test_setup_repeat_and_second_root_keep_bindings(fresh, monkeypatch, capsys):
    """R5–R7: setup retains the exact first entry and the binding of an indexed base."""
    config, registry = fresh
    first, second = config.parent / "A", config.parent / "B"
    first_data = _result(*_setup(first, capsys), "OK")
    monkeypatch.setenv("COGNIA_HOME", first_data["service_root"])
    documents = Path(first_data["documents"])
    (documents / "notes.txt").write_bytes(b"Check the watermark.")
    source = _result(*_kb(capsys, *ADD), "ACCEPTED")["source_ref"]
    original = config.read_bytes()
    marker = documents / ".cognia-root"
    marker_bytes = marker.read_bytes()
    bindings = {path: path.read_bytes() for path in registry.iterdir() if path.is_file()}
    reverse = first / "service" / ".namespace.binding"
    assert any(path.suffix == ".binding" for path in bindings)
    bindings[reverse] = reverse.read_bytes()

    repeat = _result(*_setup(first, capsys), "OK")
    assert repeat == {**first_data, "config_written": False}
    assert config.read_bytes() == original and marker.read_bytes() == marker_bytes
    added = _result(*_setup(second, capsys), "OK")
    assert added["config_written"] is True and SWITCH in added["next"]
    assert config.read_bytes().startswith(original)
    assert {path for path in registry.iterdir() if path.is_file()} == bindings.keys() - {reverse}
    assert {path: path.read_bytes() for path in bindings} == bindings
    assert evidence.load_local_config(first / "service") is not None
    assert evidence.load_local_config(second / "service") is not None
    assert not (second / "service" / ".namespace.binding").exists()

    with monkeypatch.context() as patch:
        patch.setenv("COGNIA_HOME", added["service_root"])
        (second / "documents" / "notes.txt").write_bytes(b"Second watermark.")
        code, result = _kb(capsys, *ADD)
        cks.validate_result("capture", result)
        assert (code, result["status"]) == (1, "FAILED")
        assert result["error"]["code"] in {"NOT_FOUND", "CONFLICT"}
    assert {path: path.read_bytes() for path in bindings} == bindings
    [hit] = _result(*_kb(capsys, *SEARCH), "OK")["hits"]
    assert any(anchor["source"] == source for anchor in hit["anchors"])


@pytest.mark.parametrize("case", [
    "malformed", "contained", "incompatible", "unrelated", "alias", "acl", "marker", "replace",
])
def test_setup_refuses_bad_config_or_unsafe_destination(home, monkeypatch, capsys, case):
    """R3, R6: refusal preserves original data and failed replacement leaves a retryable layout."""
    target = home.base / "proposed"
    _notes(home.documents)
    files = [home.config, home.documents / ".cognia-root", home.documents / "notes.txt"]
    directories = [home.base, home.service, home.documents, namespace._REGISTRY]
    if case == "malformed":
        home.config.write_bytes(b"[[evidence]\n")
    elif case == "contained":
        monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(target / "documents" / "service.toml"))
    elif case in {"incompatible", "marker", "replace"}:
        service, documents = target / "service", target / "documents"
        service.mkdir(parents=True)
        documents.mkdir()
        directories.extend([target, service, documents])
        _notes(documents)
        marker = documents / ".cognia-root"
        files.extend([marker, documents / "notes.txt"])
        if case == "incompatible":
            home.config.write_text(entry(service, documents, namespace="local", role="reader"), encoding="utf-8")
        elif case == "marker":
            marker.write_bytes(b"")
        else:
            marker.write_bytes(b"Existing private marker.\n")
    elif case == "alias":
        directory_alias(target, home.documents)
    elif case in {"unrelated", "acl"}:
        target.mkdir()
        directories.append(target)
        if case == "unrelated":
            sentinel = target / "keep.txt"
            sentinel.write_bytes(b"Leave this alone.")
            files.append(sentinel)
        else:
            _reject(monkeypatch, target)

    acl = _acl_snapshot(*directories)
    originals = {path: path.read_bytes() for path in files}
    top = set(home.base.iterdir())
    contents = set(target.rglob("*")) if target in directories else None

    def no_config_replace(source, destination, *args, **kwargs):
        if Path(destination) == home.config:
            raise PermissionError(errno.EACCES, "private replacement fault")
        return replace(source, destination, *args, **kwargs)

    replace = os.replace
    with monkeypatch.context() as patch:
        if case == "replace":
            patch.setattr(os, "replace", no_config_replace)
        code, result = _setup(target, capsys)
    assert (code, result["status"], result["data"], result["warnings"]) == (1, "FAILED", None, [])
    assert result["error"]["retryable"] is False
    assert result["error"]["code"] == ("PERMANENT_FAILURE" if case == "replace" else "INVALID_REQUEST")
    message = result["error"]["safe_message"]
    expected = {
        "malformed": "service.toml was not changed: INVALID_CONFIG_SYNTAX",
        "contained": "inside a service_root or import root",
        "incompatible": "This service_root already has different settings. Choose a new folder.",
        "unrelated": "Choose a new folder.",
        "alias": "is a link or junction",
        "acl": DENIAL_REASON,
        "marker": "The documents marker is invalid. Choose a new folder.",
        "replace": "Could not write service.toml. The previous file was kept.",
    }
    assert expected[case] in message
    assert _acl_snapshot(*acl) == acl
    assert {path: path.read_bytes() for path in originals} == originals
    if contents is not None:
        assert set(target.rglob("*")) == contents
    lock = home.config.with_name(f".{home.config.name}.setup.lock")
    assert set(home.base.iterdir()) - {target, lock} == top - {target, lock}
    if case == "replace":
        assert _result(*_setup(target, capsys), "OK")["config_written"] is True
        assert home.config.read_bytes().startswith(originals[home.config])
        assert marker.read_bytes() == originals[marker]
    elif case in {"malformed", "contained"}:
        assert not target.exists()


@pytest.mark.parametrize("component", ["service", "documents"])
@pytest.mark.parametrize(("operation", "command"), [
    ("capture", ADD), ("search", SEARCH), ("init", ["init"]), ("doctor", ["doctor"]),
    ("reindex", ["reindex"]), ("embed", ["embed"]),
    ("remove", ["remove", "--root-id", "documents", "--relative-path", "notes.txt"]),
    ("audit", [*ROUTES["audit"], "--idempotency-key", KEY]),
])
def test_kb_folder_refusal_has_one_local_remedy(home, monkeypatch, capsys, component, operation, command):
    """R2–R4: local evidence and product routes agree on the refused component and remedy."""
    _notes(home.documents)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home.base))
    with monkeypatch.context() as patch:
        _reject(patch, getattr(home, component))
        code, out, err = home.run(["kb", *command], capsys)
        assert (code, err, len(out.splitlines())) == (1, "", 1)
        result = json.loads(out)
        cks.validate("envelope.result", result)
        if operation in {"capture", "search", "doctor", "audit"}:
            cks.validate_result(operation, result)
        assert (result["status"], result["data"], result["warnings"]) == ("FAILED", None, [])
        assert result["error"] == {"code": "UNAVAILABLE", "retryable": True, "safe_message": _advice(component)}
    if component == "service" and operation == "capture":
        _result(*home.kb(ADD, capsys), "ACCEPTED")
        home.config.write_text(entry(home.service, home.documents, namespace="local", role="reader"), encoding="utf-8")
        code, denied = home.kb(ADD, capsys)
        assert (code, denied["error"]["code"]) == (1, "DENIED")
        missing = home.base / "unconfigured.toml"
        monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(missing))
        code, unconfigured = home.kb(["doctor"], capsys)
        error = unconfigured["error"]
        assert (code, error["code"], error["retryable"]) == (1, "UNAVAILABLE", True)
        lines = error["safe_message"].splitlines()
        assert lines[0].startswith(f"Knowledge base not set up for data root {home.service}.")
        assert r'cognia kb setup "%USERPROFILE%\CogniaKB"' in lines
        assert lines[-1] == f"Config file: {missing}"


@pytest.fixture
def startup(home, monkeypatch, request):
    _notes(home.documents)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home.base))
    stores = []

    class JobsStore:
        closed = False

        def close(self):
            if not self.closed:
                self._ownership.close()
                self.closed = True

    def build(*args, **kwargs):
        store = JobsStore()
        stores.append(store)
        request.addfinalizer(store.close)
        return SimpleNamespace(store=store, host=SimpleNamespace(probe=Mock()))

    def server(svc, **kwargs):
        svc.store.close()

    compare = Mock(return_value=SimpleNamespace(web_comparison=Mock()))
    serve = Mock(side_effect=server)
    mcp = Mock()
    monkeypatch.setattr(wiring, "_build_owned_service", build)
    monkeypatch.setattr(cli, "open_lab_compare", compare)
    monkeypatch.setattr(cli, "serve", serve)
    monkeypatch.setattr(anyio, "run", mcp)
    return stores, compare, serve, mcp


@pytest.mark.parametrize("verb", ["web", "serve"])
@pytest.mark.parametrize("component", ["service", "lab"])
def test_web_rejected_data_folder_says_where_to_set_up(home, startup, monkeypatch, capsys, verb, component):
    """R2, R4: only real web startup explains a refused data or lab folder."""
    stores, compare, serve, _ = startup
    folder = home.service
    if component == "lab":
        folder /= "lab"
        folder.mkdir()
    with monkeypatch.context() as patch:
        _reject(patch, folder)
        relative = folder.relative_to(home.base)
        assert home.run([verb, "--no-browser"], capsys) == (
            1, "", f"error STORAGE_UNAVAILABLE: {_advice(relative)}\n",
        )
        assert (stores, compare.call_count, serve.call_count) == ([], 0, 0)
        assert home.run(["jobs"], capsys) == (
            1, "", "error STORAGE_UNAVAILABLE: Private storage is unavailable.\n"
            "  -> Use the default --data-root under your user profile or fix private directory permissions.\n",
        )
    assert home.run([verb, "--no-browser"], capsys) == (0, "", "")
    serve.assert_called_once()
    assert serve.call_args.kwargs["knowledge"] is not None


@pytest.mark.parametrize("transport", ["web", "mcp"])
@pytest.mark.parametrize("fault", ["acl", "probe-io", "config-io"])
def test_web_and_mcp_refuse_bad_import_before_serving(home, startup, monkeypatch, capsys, transport, fault):
    """R2, R4: refused startup emits one local diagnostic and releases any lab claim."""
    stores, compare, serve, mcp = startup
    argv = ["web", "--no-browser"] if transport == "web" else ["kb", "mcp"]
    error_code = "STORAGE_UNAVAILABLE" if transport == "web" else "UNAVAILABLE"
    error = OSError(errno.EIO, "private native fault")
    original = Path.open

    def fail_config(path, *args, **kwargs):
        if path == home.config:
            raise error
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if fault == "config-io":
            patch.setattr(Path, "open", fail_config)
        else:
            _reject(patch, home.documents, error if fault == "probe-io" else None)
        message = _advice("documents") if fault == "acl" else STORAGE_TEXT
        action = "  -> Check the drive, then start again.\n" if fault != "acl" and transport == "web" else ""
        assert home.run(argv, capsys) == (1, "", f"error {error_code}: {message}\n{action}")
        assert (compare.call_count, serve.call_count, mcp.call_count) == (0, 0, 0)
        assert len(stores) == int(transport == "web" and fault != "config-io")
        assert all(store.closed for store in stores)

    assert home.run(argv, capsys) == (0, "", "")
    assert (serve.call_count, mcp.call_count) == ((1, 0) if transport == "web" else (0, 1))


def test_running_clients_keep_folder_failures_generic(home, monkeypatch, capsys, run_guarded):
    """R2–R4: an established web client and MCP session receive only public refusal text."""
    _notes(home.documents)
    with home.config.open("a", encoding="utf-8") as stream:
        stream.write("\nquery_hard_deadline_ms = 5000\nquery_fanout_cap = 8\n")
    _result(*home.kb(ADD, capsys), "ACCEPTED")
    knowledge = evidence.open_evidence(home.service)
    assert knowledge is not None
    app = create_app(Mock(), session_token=TOKEN, port=PORT, knowledge=knowledge, identity=knowledge.identity)
    expected = {"code": "NOT_FOUND", "retryable": False, "safe_message": "Not found."}
    url = "/api/knowledge/search?q=watermark"

    with TestClient(app, base_url=ORIGIN) as web:
        assert web.get(url).status_code in (401, 403)
        web.get("/")
        assert len(web.get(url).json()["data"]["hits"]) == 1

        async def check():
            async with _served(knowledge, knowledge.identity, READ_TOOLS) as session:
                tools = await _listed(session)
                assert set(tools) == set(READ_TOOLS)
                tool = tools["kb_search"]
                body = _from_description(tool, _search_payload(tool, "watermark"))
                found = await _call(session, "kb_search", body, "search")
                assert found["status"] == "OK" and len(found["data"]["hits"]) == 1
                denied = await _call(session, "kb_search", body | {"namespace": "foreign"}, "search")
                assert denied["error"]["code"] == "DENIED"
                with monkeypatch.context() as patch:
                    _reject(patch, home.documents)
                    answer = await _call(session, "kb_search", body, "search")
                    response = web.get(url)
                    assert response.status_code == 404
                    public = response.json()
                    cks.validate_result("search", public)
                    for result in (answer, public):
                        assert (result["status"], result["data"], result["warnings"], result["error"]) == (
                            "FAILED", None, [], expected,
                        )

        run_guarded(check)


def test_setup_appends_with_disconnected_import(home, monkeypatch, capsys):
    """R6, R8: setup appends without rewriting a valid disconnected entry."""
    other_service, other_documents = home.base / "other-service", home.base / "other-documents"
    other_service.mkdir()
    other_documents.mkdir()
    original = home.config.read_bytes() + b"\n# Keep the disconnected entry.\n" + entry(
        other_service, other_documents, namespace="other",
    ).encode("utf-8")
    home.config.write_bytes(original)
    offline = other_documents.rename(home.base / "offline")
    target = home.base / "third"
    data = _result(*_setup(target, capsys), "OK")
    assert data["config_written"] is True and home.config.read_bytes().startswith(original)
    assert evidence.load_local_config(target / "service") is not None
    offline.rename(other_documents)
    assert evidence.load_local_config(other_service) is not None


@pytest.mark.parametrize("transport", ["cli", "web", "mcp"])
@pytest.mark.parametrize(("fault", "reason"), [
    ("file", "is not a folder"), ("access", "has permissions Cognia cannot read"),
    ("resolve", "has permissions Cognia cannot read"),
])
def test_selected_invalid_import_gets_local_folder_advice(home, startup, monkeypatch, capsys,
                                                       transport, fault, reason):
    stores, compare, serve, mcp = startup
    if fault == "file":
        home.documents.rename(home.base / "offline")
        home.documents.write_bytes(b"replacement file")
    else:
        resolve, lstat = Path.resolve, Path.lstat

        def unreadable(path, operation, *args, **kwargs):
            if path == home.documents:
                raise PermissionError(errno.EACCES, "private native fault")
            return operation(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", lambda path, *a, **kw: unreadable(path, resolve, *a, **kw))
        if fault == "access":
            monkeypatch.setattr(Path, "lstat", lambda path, *a, **kw: unreadable(path, lstat, *a, **kw))

    assert evidence.load_local_config(home.service) is None
    message = f'Folder "%USERPROFILE%{os.sep}documents" {reason}. {REMEDY}'
    if transport == "cli":
        code, result = home.kb(["init"], capsys)
        assert (code, result["error"]) == (1, {
            "code": "UNAVAILABLE", "retryable": True, "safe_message": message,
        })
    else:
        argv = ["web", "--no-browser"] if transport == "web" else ["kb", "mcp"]
        error = "STORAGE_UNAVAILABLE" if transport == "web" else "UNAVAILABLE"
        assert home.run(argv, capsys) == (1, "", f"error {error}: {message}\n")
    assert len(stores) == int(transport == "web")
    assert all(store.closed for store in stores)
    for server in (compare, serve, mcp):
        server.assert_not_called()


def test_web_evidence_config_io_closes_claim_before_serving(home, startup, monkeypatch, capsys):
    stores, compare, serve, mcp = startup
    original = Path.open
    failed = []

    def fail_config(path, *args, **kwargs):
        if path == home.config and stores:
            assert stores[0]._ownership is not None and not stores[0].closed
            failed.append(path)
            raise OSError(errno.EIO, "private native fault")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_config)
    assert home.run(["web", "--no-browser"], capsys) == (
        1, "", f"error STORAGE_UNAVAILABLE: {STORAGE_TEXT}\n  -> Check the drive, then start again.\n",
    )
    assert failed == [home.config]
    assert len(stores) == 1 and stores[0].closed
    for server in (compare, serve, mcp):
        server.assert_not_called()


def test_local_selector_refuses_junction_without_descending(home, startup, monkeypatch, capsys):
    _, _, _, mcp = startup
    alias = home.base / "selector"
    directory_alias(alias, home.service)
    lstat = Path.lstat

    def no_descent(path, *args, **kwargs):
        assert alias not in path.parents
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", no_descent)
    selector = ["--data-root", str(alias), "kb"]
    message = f'Folder "%USERPROFILE%{os.sep}selector" is a link or junction. {REMEDY}'
    assert cli.main([*selector, "init"]) == 1
    out = capsys.readouterr()
    assert out.err == "" and json.loads(out.out)["error"] == {
        "code": "UNAVAILABLE", "retryable": True, "safe_message": message,
    }
    assert cli.main([*selector, "mcp"]) == 1
    assert capsys.readouterr() == ("", f"error UNAVAILABLE: {message}\n")
    mcp.assert_not_called()
    _result(*home.kb(["init"], capsys), "OK")
    assert home.run(["kb", "mcp"], capsys) == (0, "", "")
    mcp.assert_called_once()


@pytest.mark.parametrize("case", ["alias", "extra-acl", "file", "access"])
def test_setup_refuses_selected_entry_with_unsafe_import_without_changes(fresh, monkeypatch, capsys, case):
    config, _ = fresh
    root = config.parent
    base = root / "kb"
    service, documents = base / "service", base / "documents"
    service.mkdir(parents=True)
    documents.mkdir()
    _notes(documents)
    marker = documents / ".cognia-root"
    extra = root / "extra"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: root))
    if case == "alias":
        directory_alias(extra, documents)
        config.write_text(entry(service, extra, namespace="local"), encoding="utf-8")
        message = f'Folder "%USERPROFILE%{os.sep}extra" is a link or junction. {REMEDY}'
    else:
        extra.write_bytes(b"replacement file") if case == "file" else extra.mkdir()
        config.write_text(entry(service, documents, namespace="local").replace(
            " }", f", extra = {json.dumps(extra.as_posix())} }}",
        ), encoding="utf-8")
        if case == "extra-acl":
            _reject(monkeypatch, extra)
            message = _advice("extra")
        else:
            reason = "is not a folder" if case == "file" else "has permissions Cognia cannot read"
            message = f'Folder "%USERPROFILE%{os.sep}extra" {reason}. {REMEDY}'
    if case == "access":
        resolve = Path.resolve

        def unreadable(path, *args, **kwargs):
            if path == extra:
                raise PermissionError(errno.EACCES, "private native fault")
            return resolve(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", unreadable)
    make_layout = Mock(wraps=kb_setup._make_layout)
    monkeypatch.setattr(kb_setup, "_make_layout", make_layout)
    before = config.read_bytes(), marker.read_bytes()
    acl = _acl_snapshot(root, base, service, documents, extra, config, marker)
    code, result = _setup(base, capsys)
    assert (code, result["error"]) == (1, {
        "code": "INVALID_REQUEST", "retryable": False, "safe_message": message,
    })
    make_layout.assert_not_called()
    assert (config.read_bytes(), marker.read_bytes()) == before
    assert _acl_snapshot(*acl) == acl


def test_setup_marker_write_failure_leaves_no_stage_and_retries(home, monkeypatch, capsys):
    base = home.base / "new"
    documents = base / "documents"
    marker = documents / ".cognia-root"
    original = home.config.read_bytes()
    exclusive = kb_setup._exclusive

    class PartialWrite:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *exc):
            return self.stream.__exit__(*exc)

        def write(self, data):
            self.stream.write(data[:1])
            raise PermissionError(errno.EACCES, "private marker fault")

    def fail_marker(path):
        stream = exclusive(path)
        return PartialWrite(stream) if path.parent == documents else stream

    with monkeypatch.context() as patch:
        patch.setattr(kb_setup, "_exclusive", fail_marker)
        code, result = _setup(base, capsys)
    assert (code, result["error"]["code"]) == (1, "PERMANENT_FAILURE")
    assert home.config.read_bytes() == original
    assert list(documents.iterdir()) == []
    assert _result(*_setup(base, capsys), "OK")["config_written"] is True
    assert marker.read_bytes() == b"cognia\n"
    assert list(documents.iterdir()) == [marker]


def test_setup_and_write_entry_serialize_appends_without_losing_either(home, monkeypatch):
    first = home.base / "first"
    second, documents = home.base / "second-service", home.base / "second-documents"
    second.mkdir()
    documents.mkdir()
    second_entry = entry(second, documents)
    original = home.config.read_bytes()
    replace = os.replace
    attempts = []

    def interleave(source, destination, *args, **kwargs):
        if destination == home.config and not attempts:
            attempts.append(None)
            try:
                attempts[0] = kb_setup.write_entry(second, second_entry)
            except kb_setup.SetupRefused as exc:
                attempts[0] = exc
        return replace(source, destination, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interleave)
        assert kb_setup.setup(first)["config_written"] is True
    [attempt] = attempts
    if isinstance(attempt, kb_setup.SetupRefused):
        assert (attempt.code, attempt.retryable, str(attempt)) == (
            "UNAVAILABLE", True, "Another Cognia command is updating this config. Retry when it has finished.",
        )
        assert kb_setup.write_entry(second, second_entry) is True
    else:
        assert attempt is True
    assert home.config.read_bytes().startswith(original)
    assert evidence.load_local_config(first / "service") is not None
    assert evidence.load_local_config(second) is not None


def test_write_entry_appends_once_and_preserves_config_on_refusal(home):
    original = home.config.read_bytes()
    service = home.base / "second-service"
    service.mkdir()
    candidate = entry(service, home.documents)
    assert kb_setup.write_entry(service, candidate) is True
    appended = home.config.read_bytes()
    assert appended == original + b"\n" + candidate.encode("utf-8")
    assert kb_setup.write_entry(service, candidate) is False
    assert home.config.read_bytes() == appended
    rejected = home.base / "rejected-service"
    with pytest.raises(kb_setup.SetupRefused, match="service.toml was not changed") as caught:
        kb_setup.write_entry(rejected, entry(rejected, home.documents, policy_epoch=0))
    assert caught.value.code == "INVALID_REQUEST"
    assert home.config.read_bytes() == appended
