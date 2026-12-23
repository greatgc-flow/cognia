"""S1–S4 storage failures and recovery through the local knowledge base."""

import errno
import json
import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import anyio
import pytest

from cognia.application import evidence, evidence_config, ingest, wiring
from cognia.application.facade import Facade
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.lab import LabError
from cognia.mcp.stdio import READ_TOOLS
from cognia.runtime import dispatch
from cognia.runtime.jobs import SQLiteJobStore
from cognia.storage import namespace, publish, registered_roots, semantic_store
from cognia.storage.capture import SQLiteCaptureStore
from tests.application.test_evidence import config as legacy, import_notes, ingest_args, legacy_capture
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import SEARCH, hits, lab as lab, request
from tests.application.test_semantic_search import (
    NOTES, PARAPHRASE, UNAVAILABLE as CHANNEL_WARNING, SemanticConfiguration,
    _invoker, _provision, capture, citation, embed, search,
)
from tests.application.test_wiring import capabilities
from tests.mcp.test_stdio import run_guarded as run_guarded
from tests.mcp.test_stdio_agent import _call, _search_payload
from tests.mcp.test_stdio_grants import _from_description, _listed, _served
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


FULL = "A drive used by the knowledge base is full or over its quota. Free space, then retry the same request."
IO = "Reading or writing storage failed. Check the knowledge base and import drives, then retry the same request."
LOCKED = "A knowledge base or import file is locked. Close the program using it, then retry the same request."
DAMAGED = (
    "A knowledge base database could not be read. Ask the operator to check or restore it, then retry the same request."
)
UNFINISHED = (
    "Processing did not finish. Retry the same request. If it repeats, check free space on the drive "
    "that holds the knowledge base."
)
PRIVATE = "synthetic-private-storage-detail"
NAME = "retry.md"
RAW = b"the signal lantern is in locker seven\nthe lighthouse crew checks the lantern on Friday\n"


def _os_error(code=errno.EIO):
    return OSError(code, PRIVATE)


def _win_error(code, shape=errno.EIO):
    error = _os_error(shape)
    error.winerror = code
    return error


def _sql_error(code, message=PRIVATE):
    error = sqlite3.OperationalError(message)
    error.sqlite_errorcode = code
    return error


def _failed(operation, result, text, *paths, code="UNAVAILABLE", retryable=True):
    if operation is None:
        cks.validate("envelope.result", result)
    else:
        cks.validate_result(operation, result)
    assert (result["status"], result["data"], result["snapshot"], result["warnings"]) == ("FAILED", None, None, [])
    assert result["error"] == {"code": code, "safe_message": text, "retryable": retryable}
    serialized = json.dumps(result, ensure_ascii=False).replace("\\\\", "\\")
    assert PRIVATE not in serialized
    assert all(str(path) not in serialized and path.as_posix() not in serialized for path in paths)


def _cli(root, capsys, command, *, operation=None):
    exit_code = main(["--data-root", str(root), "kb", "--namespace", "notes", *command])
    output = capsys.readouterr()
    assert output.err == ""
    result = json.loads(output.out)
    if operation is None:
        cks.validate("envelope.result", result)
    else:
        cks.validate_result(operation, result)
    return exit_code, result


def _capture(lab, capsys, name=NAME):
    return _cli(lab.root, capsys, ingest_args(name, name, root_id="documents"), operation="capture")


def _accepted(response):
    exit_code, result = response
    assert (exit_code, result["status"], result["error"], result["warnings"]) == (0, "ACCEPTED", None, [])
    return result["data"]


def _capture_failure(lab, capsys, message):
    exit_code, result = _capture(lab, capsys)
    assert exit_code == 1
    _failed("capture", result, message, lab.root, lab.documents)


def _rows(root, database, query, args=()):
    path = root / database
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(query, args).fetchall()


def _pointer(lab):
    [(generation,)] = _rows(lab.documents, "publication.sqlite", "SELECT generation FROM evidence_pointer")
    return generation


def _durable_capture(lab, name=NAME):
    [(result, sid, revision, receipt)] = _rows(
        lab.documents, "capture.sqlite",
        "SELECT result_json, source_id, source_revision, receipt_id FROM capture_receipt WHERE idempotency_key=?",
        (name,),
    )
    assert _rows(lab.documents, "capture.sqlite",
                 "SELECT revision FROM source_version WHERE source_id=?", (sid,)) == [(revision,)]
    assert _rows(lab.documents, "capture.sqlite",
                 "SELECT receipt_id FROM capture_receipt WHERE source_id=?", (sid,)) == [(receipt,)]
    [(job_id, event)] = _rows(lab.documents, "capture.sqlite",
                             "SELECT job_id, event_type FROM outbox WHERE source_id=?", (sid,))
    data = json.loads(result)["data"]
    assert (data["source_ref"]["id"], data["source_ref"]["revision"]) == (sid, revision)
    assert (data["capture_receipt_ref"]["id"], data["job_id"], event) == (receipt, job_id, "SOURCE_CAPTURED")
    return data


def _fail_open(patch, target, error):
    original = Path.open

    def open_path(path, *args, **kwargs):
        if path == target:
            raise error
        return original(path, *args, **kwargs)

    patch.setattr(Path, "open", open_path)


@pytest.mark.parametrize("site", ["toml", "import-resolve"])
def test_capture_config_io_is_retryable(lab, monkeypatch, capsys, site):
    """T1/S1/S3: use the configured capture route and preserve default composition behavior."""
    (lab.documents / NAME).write_bytes(RAW)
    with monkeypatch.context() as patch:
        if site == "toml":
            _fail_open(patch, lab.root.parent / "service.toml", _os_error())
        else:
            resolve = Path.resolve

            def resolve_import(path, strict=False):
                if path == lab.documents and strict:
                    raise _win_error(21)
                return resolve(path, strict=strict)

            patch.setattr(Path, "resolve", resolve_import)
        assert evidence.open_evidence(lab.root) is None
        _capture_failure(lab, capsys, IO)
    _accepted(_capture(lab, capsys))


def test_cli_mcp_config_io_has_safe_startup_message(lab, monkeypatch, capsys):
    """T1/S1: config I/O is reported before the stdio server starts."""
    runner = Mock()
    monkeypatch.setattr(anyio, "run", runner)
    argv = ["--data-root", str(lab.root), "kb", "mcp"]
    with monkeypatch.context() as patch:
        _fail_open(patch, lab.root.parent / "service.toml", _os_error())
        code = main(argv)
        runner.assert_not_called()
    output = capsys.readouterr()
    assert (code, output.out, output.err) == (1, "", f"error UNAVAILABLE: {IO}\n")
    assert main(argv) == 0
    runner.assert_called_once()
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(("error", "kind"), [
    *[(_os_error(code), "full") for code in dict.fromkeys((errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)))],
    (_os_error(), "io"),
    *[(_win_error(code, errno.EACCES), "full") for code in (39, 112)],
    *[(_win_error(code, errno.ENOSPC), "io") for code in (21, 23, 29, 30, 1117)],
    *[(_win_error(code, errno.EACCES), "locked") for code in (32, 33)],
    (_os_error(errno.EACCES), None),
    *[(_sql_error(code | extension), kind)
      for code, kind in [(sqlite3.SQLITE_FULL, "full"), (sqlite3.SQLITE_IOERR, "io"),
                         (sqlite3.SQLITE_BUSY, "locked"), (sqlite3.SQLITE_LOCKED, "locked"),
                         (sqlite3.SQLITE_CORRUPT, "damaged"), (sqlite3.SQLITE_NOTADB, "damaged")]
      for extension in (0, 3 << 8)],
    *[(error, kind) for message, kind in [("database or disk is full", "full"), ("disk I/O error", "io")]
      for error in (sqlite3.OperationalError(message), _sql_error(None, message))],
    (_sql_error(sqlite3.SQLITE_BUSY, "disk I/O error"), "locked"),
    (_sql_error(sqlite3.SQLITE_CANTOPEN, "database or disk is full"), None),
    (_sql_error(sqlite3.SQLITE_ERROR, "disk I/O error"), None),
    (_sql_error("10", "disk I/O error"), None),
    (sqlite3.OperationalError("prefix: disk I/O error"), None),
    (sqlite3.DatabaseError("database or disk is full"), None),
    (sqlite3.OperationalError("no such table: x"), None),
])
def test_storage_fault_codes(error, kind):
    """T1/S1/S3: machine codes take precedence over errno and exact SQLite fallback text."""
    from cognia.storage import faults

    assert faults.storage_fault(error) == kind


@pytest.fixture
def fresh_lab(publication_root, monkeypatch):
    root, documents, registry = (publication_root / name for name in ("service", "documents", "registry"))
    for directory in (root, documents, registry):
        directory.mkdir()
    config = publication_root / "service.toml"
    config.write_text(entry(root, documents), encoding="utf-8")
    (documents / ".cognia-root").write_bytes(b"synthetic read test root\n")
    (documents / NAME).write_bytes(RAW)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    assert evidence.open_evidence(root) is not None
    return SimpleNamespace(root=root, documents=documents)


@pytest.mark.parametrize("site", ["source-read", "source-denied", "source-stat", "marker-read", "marker-native-open",
                                  "handle-size", "handle-fill", "acl"])
def test_capture_qualification_reports_device_fault(fresh_lab, monkeypatch, capsys, site):
    """T2/S1/S3: surface device failures from actual source and publication qualification."""
    if os.name != "nt" and site not in {"source-read", "marker-read"}:
        pytest.skip("Windows registered-reader or ACL probe")
    source = fresh_lab.documents / NAME
    marker = fresh_lab.documents / ".cognia-root"
    reached = Mock()

    def fail(error):
        reached()
        raise error

    with monkeypatch.context() as patch:
        if site == "source-read" and os.name != "nt":
            read_posix = registered_roots._read_posix

            def read(root, parts, limit):
                if root == fresh_lab.documents and parts == [NAME]:
                    fail(_os_error())
                return read_posix(root, parts, limit)

            patch.setattr(registered_roots, "_read_posix", read)
        elif site in {"source-read", "source-denied", "marker-native-open"}:
            import _winapi

            create_file = _winapi.CreateFile

            def open_file(path, access, share, security, disposition, flags, template):
                if site == "marker-native-open":
                    # Publication opens the marker with FILE_FLAG_OPEN_REPARSE_POINT.
                    if Path(path) == marker and access and flags & 0x00200000:
                        fail(_win_error(1117))
                elif Path(path) == source:
                    fail(_win_error(5, errno.EACCES) if site == "source-denied" else _win_error(23))
                return create_file(path, access, share, security, disposition, flags, template)

            patch.setattr(_winapi, "CreateFile", open_file)
        elif site == "source-stat":
            reader = registered_roots.RegisteredRoots.read
            path_stat, is_file = Path.stat, Path.is_file
            armed = False

            def read(self, ctx, root_id, relative_path, limit):
                nonlocal armed
                armed = relative_path == NAME
                try:
                    return reader(self, ctx, root_id, relative_path, limit)
                finally:
                    armed = False

            def stat_source(path, *args, **kwargs):
                if armed and path == source:
                    fail(_win_error(23))
                return path_stat(path, *args, **kwargs)

            def file_probe(path, *args, **kwargs):
                if armed and path == source:
                    reached()
                    return False
                return is_file(path, *args, **kwargs)

            patch.setattr(registered_roots.RegisteredRoots, "read", read)
            patch.setattr(Path, "stat", stat_source)
            patch.setattr(Path, "is_file", file_probe)
        elif site == "marker-read":
            qualified_file = publish._file

            @contextmanager
            def open_marker(path, **kwargs):
                with qualified_file(path, **kwargs) as stream:
                    if path == marker:
                        yield SimpleNamespace(read=lambda size: fail(_os_error()))
                    else:
                        yield stream

            patch.setattr(publish, "_file", open_marker)
        elif site == "acl":
            from cognia.storage import _win32

            api = _win32.advapi32()
            get_security = api.GetNamedSecurityInfoW
            qualify = publish.Publisher._root
            armed = False

            def publication_root(self, *args, **kwargs):
                nonlocal armed
                armed = True
                try:
                    return qualify(self, *args, **kwargs)
                finally:
                    armed = False

            def security(path, *args):
                if armed and Path(path) == fresh_lab.documents:
                    reached()
                    return 1117
                return get_security(path, *args)

            patch.setattr(publish.Publisher, "_root", publication_root)
            patch.setattr(api, "GetNamedSecurityInfoW", security)
        else:
            import ctypes

            reader = registered_roots.RegisteredRoots.read
            dll = ctypes.WinDLL

            def read(self, ctx, root_id, relative_path, limit):
                if relative_path != NAME:
                    return reader(self, ctx, root_id, relative_path, limit)

                def library(name, *args, **kwargs):
                    real = dll(name, *args, **kwargs)
                    if name.lower() != "kernel32":
                        return real
                    native_path = real.GetFinalPathNameByHandleW

                    def final(handle, buffer, size, flags):
                        if (buffer is None) == (site == "handle-size"):
                            reached()
                            ctypes.set_last_error(1117)
                            return 0
                        native_path.argtypes = final.argtypes
                        native_path.restype = final.restype
                        return native_path(handle, buffer, size, flags)

                    return SimpleNamespace(GetFinalPathNameByHandleW=final)

                with monkeypatch.context() as native:
                    native.setattr(ctypes, "WinDLL", library)
                    return reader(self, ctx, root_id, relative_path, limit)

            patch.setattr(registered_roots.RegisteredRoots, "read", read)
        exit_code, result = _capture(fresh_lab, capsys)
        assert reached.called
        assert exit_code == 1
        if site == "source-denied":
            _failed("capture", result, "Not found.", source, marker, code="NOT_FOUND", retryable=False)
        else:
            _failed("capture", result, IO, source, marker)
    assert _accepted(_capture(fresh_lab, capsys)) == _durable_capture(fresh_lab)


@contextmanager
def _exclusive_source(path):
    from _winapi import CloseHandle, CreateFile, GENERIC_READ, OPEN_EXISTING

    handle = CreateFile(str(path), GENERIC_READ, 0, 0, OPEN_EXISTING, 0, 0)
    try:
        yield
    finally:
        CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode handle")
def test_registered_reader_preserves_real_sharing_violation(tmp_path):
    from cognia.contracts.ports import CaptureContext

    source = tmp_path / NAME
    source.write_bytes(RAW)
    root = ("notes", "documents")
    reader = registered_roots.RegisteredRoots({root: tmp_path})
    ctx = CaptureContext("actor-1", root[0], ("fixture",), "M1")
    with _exclusive_source(source), pytest.raises(PermissionError) as caught:
        reader.read(ctx, root[1], NAME, len(RAW))
    assert caught.value.winerror == 32
    assert reader.read(ctx, root[1], NAME, len(RAW)) == RAW


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode handle")
def test_capture_reports_real_sharing_violation_and_retries_same_key(lab, capsys):
    source = lab.documents / NAME
    source.write_bytes(RAW)
    before = _pointer(lab)
    with _exclusive_source(source):
        _capture_failure(lab, capsys, LOCKED)
        assert _pointer(lab) == before
    assert _accepted(_capture(lab, capsys)) == _durable_capture(lab)
    assert _pointer(lab) != before


@pytest.mark.parametrize("error", [OSError(PRIVATE), BlockingIOError(PRIVATE)])
def test_qualified_store_reports_os_failure(lab, monkeypatch, capsys, error):
    """T2/S3: a generic OS failure after qualification gives retry guidance."""
    (lab.documents / NAME).write_bytes(RAW)
    with monkeypatch.context() as patch:
        constructor = Mock(side_effect=error)
        patch.setattr(publish, "SQLiteCaptureStore", constructor)
        exit_code, result = _capture(lab, capsys)
        constructor.assert_called_once_with(lab.documents / "capture.sqlite")
        assert exit_code == 1
        _failed("capture", result, IO, lab.documents)
    _accepted(_capture(lab, capsys))


def test_generic_capture_preflight_error_still_refuses(lab, monkeypatch, capsys):
    """T2/S3: generic probe failures before qualification retain NOT_FOUND."""
    (lab.documents / NAME).write_bytes(RAW)
    with monkeypatch.context() as patch:
        patch.setattr(ingest, "_check_source", Mock(side_effect=OSError("probe")))
        exit_code, result = _capture(lab, capsys)
        assert exit_code == 1
        _failed("capture", result, "Not found.", lab.documents, code="NOT_FOUND", retryable=False)
    _accepted(_capture(lab, capsys))


@pytest.mark.parametrize(("site", "message"), [
    ("os-sync", FULL), ("sqlite-sync", FULL), ("native-full", FULL), ("native-busy", LOCKED),
    ("redundant-file-probe", None),
])
def test_capture_publication_full_retries_same_key(lab, monkeypatch, capsys, site, message):
    """T3/S1–S3: a failed capture or publication leaves the current generation in place."""
    source = lab.documents / NAME
    database = lab.documents / "capture.sqlite"
    source.write_bytes(RAW)
    before = _pointer(lab)
    observed = []
    lookup = Path.is_file
    stage = publish._sync_stage
    publish_generation = publish.Publisher._publish
    standalone = SQLiteCaptureStore._standalone

    def sync(root, staged):
        if root == lab.documents:
            observed.append("sync")
            raise _os_error(errno.ENOSPC) if site == "os-sync" else _sql_error(sqlite3.SQLITE_FULL)
        return stage(root, staged)

    def false_for_lexical(path, *args, **kwargs):
        if (path.name == "lexical.sqlite" and path.is_relative_to(lab.documents)
                and sys._getframe(1).f_code is publish_generation.__code__):
            return False
        return lookup(path, *args, **kwargs)

    @contextmanager
    def restricted_connection(self):
        with standalone(self) as db:
            if self.path != database:
                yield db
                return
            if site == "native-full":
                [(pages,)] = db.execute("PRAGMA page_count").fetchall()
                assert db.execute(f"PRAGMA max_page_count={pages}").fetchone() == (pages,)
            else:
                db.execute("PRAGMA busy_timeout=0")
            try:
                yield db
            except sqlite3.Error as error:
                observed.append(error.sqlite_errorcode & 255)
                raise

    with monkeypatch.context() as patch, closing(sqlite3.connect(database, isolation_level=None)) as writer:
        if site in {"os-sync", "sqlite-sync"}:
            patch.setattr(publish, "_sync_stage", sync)
        elif site == "redundant-file-probe":
            patch.setattr(Path, "is_file", false_for_lexical)
        else:
            if site == "native-full":
                page_size = writer.execute("PRAGMA page_size").fetchone()[0]
                free_pages = writer.execute("PRAGMA freelist_count").fetchone()[0]
                line = b"synthetic page capacity probe " * 15 + b"\n"
                payload = line * (((free_pages + 4) * page_size // len(line)) + 1)
                assert len(payload) < 1 << 20
                source.write_bytes(RAW + payload)
            else:
                writer.execute("BEGIN IMMEDIATE")
            patch.setattr(SQLiteCaptureStore, "_standalone", restricted_connection)
        if message is None:
            accepted = _accepted(_capture(lab, capsys))
        else:
            _capture_failure(lab, capsys, message)
            assert observed == [{
                "native-full": sqlite3.SQLITE_FULL, "native-busy": sqlite3.SQLITE_BUSY,
            }.get(site, "sync")]
            assert _pointer(lab) == before
            if site in {"os-sync", "sqlite-sync"}:
                committed = _durable_capture(lab)
    if message is not None:
        accepted = _accepted(_capture(lab, capsys))
        if site in {"os-sync", "sqlite-sync"}:
            assert accepted == committed
    assert accepted == _durable_capture(lab)
    assert _pointer(lab) != before


def test_unrelated_sqlite_publication_error_remains_permanent(lab, monkeypatch, capsys):
    """T3/S3: unknown SQLite errors keep the command's generic failure."""
    (lab.documents / NAME).write_bytes(RAW)
    before = _pointer(lab)
    with monkeypatch.context() as patch:
        sync = Mock(side_effect=sqlite3.OperationalError("no such table: x"))
        patch.setattr(publish, "_sync_stage", sync)
        exit_code = main(["--data-root", str(lab.root), "kb", "--namespace", "notes",
                          *ingest_args(NAME, NAME, root_id="documents")])
        output = capsys.readouterr()
        sync.assert_called()
    assert (exit_code, output.err) == (1, "error PERMANENT_FAILURE: Evidence dispatch failed.\n")
    _failed("capture", json.loads(output.out), "Evidence dispatch failed.", lab.documents,
            code="PERMANENT_FAILURE", retryable=False)
    assert _pointer(lab) == before
    assert _accepted(_capture(lab, capsys)) == _durable_capture(lab)


def _receipt_groups(lab):
    return set((lab.root / "evidence-receipts").iterdir())


@pytest.mark.parametrize(("site", "message"), [
    ("batch", FULL), ("complete", IO), ("incomplete-worker", UNFINISHED), ("marker-stat", IO),
    ("heartbeat-lock", LOCKED), ("retry-lock", LOCKED),
])
def test_capture_receipt_fault_keeps_key_retryable(lab, monkeypatch, capsys, site, message):
    """T4/S1–S3: retain the capture identity across receipt failures and recover with the same key."""
    (lab.documents / NAME).write_bytes(RAW)
    before = _pointer(lab)
    persist = dispatch._persist
    attempts = []
    if site == "marker-stat":
        groups = _receipt_groups(lab)
        committed = _accepted(_capture(lab, capsys))
        [group] = _receipt_groups(lab) - groups
        marker = group / "complete"
        before = _pointer(lab)
        stat_path, is_file = Path.stat, Path.is_file

        def stat_marker(path, *args, **kwargs):
            if path == marker:
                attempts.append(path)
                raise _os_error()
            return stat_path(path, *args, **kwargs)

        def hides_marker(path, *args, **kwargs):
            if path == marker:
                attempts.append(path)
                return False
            return is_file(path, *args, **kwargs)

    def fail_persist(path, data):
        if (site == "batch" and path.suffix == ".batch") or (site == "complete" and path.name == "complete"):
            attempts.append(path)
            raise _os_error(errno.ENOSPC if site == "batch" else errno.EIO)
        return persist(path, data)

    with monkeypatch.context() as patch:
        if site == "marker-stat":
            patch.setattr(Path, "stat", stat_marker)
            patch.setattr(Path, "is_file", hides_marker)
        elif site == "incomplete-worker":
            worker = Mock(return_value=None)
            patch.setattr(evidence_config._LocalEvidenceConfig, "run_batch", staticmethod(worker))
        elif site in {"heartbeat-lock", "retry-lock"}:
            retry_write = site == "retry-lock"
            if retry_write:
                patch.setattr(evidence_config._LocalEvidenceConfig, "run_batch", staticmethod(Mock(return_value=None)))
            lock = Mock(side_effect=_sql_error(sqlite3.SQLITE_LOCKED if retry_write else sqlite3.SQLITE_BUSY))
            patch.setattr(dispatch.LeaseStore, "retry" if retry_write else "heartbeat", lock)
        else:
            patch.setattr(dispatch, "_persist", fail_persist)
        requests = 4 if site in {"batch", "complete"} else 1
        for attempt in range(requests):
            _capture_failure(lab, capsys, message)
            current = _durable_capture(lab)
            if attempt == 0 and site != "marker-stat":
                committed = current
            assert current == committed
            assert _pointer(lab) == before
        if site == "incomplete-worker":
            worker.assert_called()
        elif site in {"heartbeat-lock", "retry-lock"}:
            lock.assert_called()
        else:
            assert len(attempts) >= requests
    assert _accepted(_capture(lab, capsys)) == committed == _durable_capture(lab)
    if site != "marker-stat":
        assert _pointer(lab) != before


def test_capture_repairs_only_missing_receipt_batch(lab, monkeypatch, capsys):
    """T4/S2/S3: repair a missing batch without replacing its valid sibling or accepting a wrong marker."""
    (lab.documents / NAME).write_bytes(RAW)
    before = _receipt_groups(lab)
    committed = _accepted(_capture(lab, capsys))
    [group] = _receipt_groups(lab) - before
    marker = group / "complete"
    fingerprint = marker.read_bytes()
    missing, retained = sorted(group.glob("*.batch"))
    expected, kept = missing.read_bytes(), retained.read_bytes()
    retained_stat = retained.stat()
    missing.unlink()
    worker = Mock(wraps=evidence_config._LocalEvidenceConfig.run_batch)
    monkeypatch.setattr(evidence_config._LocalEvidenceConfig, "run_batch", staticmethod(worker))

    assert _accepted(_capture(lab, capsys)) == committed == _durable_capture(lab)
    worker.assert_called_once_with("evidence", expected)
    assert (missing.read_bytes(), retained.read_bytes(), marker.read_bytes()) == (expected, kept, fingerprint)
    assert retained.stat().st_mtime_ns == retained_stat.st_mtime_ns
    assert os.path.samestat(retained.stat(), retained_stat)
    marker.write_bytes(b"0" * len(fingerprint))
    refused = Mock(wraps=dispatch._stale)
    monkeypatch.setattr(dispatch, "_stale", refused)
    exit_code = main(["--data-root", str(lab.root), "kb", "--namespace", "notes",
                      *ingest_args(NAME, NAME, root_id="documents")])
    output = capsys.readouterr()
    result = json.loads(output.out)
    cks.validate_result("capture", result)
    assert (exit_code, result["status"], result["snapshot"], result["data"], result["warnings"]) == (
        1, "FAILED", None, None, [],
    )
    refused.assert_called_once()
    assert PRIVATE not in output.out + output.err
    assert str(lab.documents) not in (output.out + output.err).replace("\\\\", "\\")
    worker.assert_called_once()
    assert marker.read_bytes() == b"0" * len(fingerprint)


def _query_payload(lab, operation):
    if operation == "search":
        return SEARCH
    if operation == "context":
        return {"query": "lantern", "max_tokens": 1000, "views": ["evidence"], "strict": False}
    if operation == "status":
        [(job,)] = _rows(lab.documents, "capture.sqlite", "SELECT job_id FROM outbox ORDER BY event_id LIMIT 1")
        return {"job_id": job}
    ref = hits(lab.service)[0]["target"]
    if operation == "read":
        return {"ref": ref}
    return {"ref": ref, "direction": "ancestors", "edge_types": ["parsed_from"], "max_depth": 3, "max_nodes": 10}


@pytest.mark.parametrize(("operation", "site"), [
    ("search", "lstat"), ("search", "cli-lstat"), ("search", "sql"), ("search", "initial-false"),
    ("search", "final-false"), ("trace", "final-false"),
    ("search", "final-lstat"), ("trace", "final-lstat"),
    ("read", "sql"), ("context", "sql"), ("status", "sql"),
])
def test_evidence_pointer_io_is_retryable(lab, monkeypatch, capsys, operation, site):
    """T5/S1/S3: evidence requires real pointer reads at admission and final pagination."""
    payload = _query_payload(lab, operation)
    http, control = lab.service.execute(operation, request(payload), client="cli")
    assert (http, control["status"]) == (200, "OK") and control["data"]
    target = lab.documents / "publication.sqlite"
    armed = not site.startswith("final-")
    reached = Mock()
    lstat, is_file = Path.lstat, Path.is_file
    authorize = Facade._authorize_result

    def after_authorize(self, *args, **kwargs):
        nonlocal armed
        authorize(self, *args, **kwargs)
        armed = True

    def read_lstat(path, *args, **kwargs):
        if armed and path == target:
            reached()
            raise _os_error()
        return lstat(path, *args, **kwargs)

    def false_file_probe(path, *args, **kwargs):
        if armed and path == target:
            return False
        return is_file(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if not armed:
            patch.setattr(Facade, "_authorize_result", after_authorize)
        if site == "sql":
            reached.side_effect = _sql_error(sqlite3.SQLITE_IOERR)
            patch.setattr(publish, "_active", reached)
        elif site.endswith("lstat"):
            patch.setattr(Path, "lstat", read_lstat)
        else:
            patch.setattr(Path, "is_file", false_file_probe)
        if site == "cli-lstat":
            code, result = _cli(lab.root, capsys, ("search", "lantern", "--mode", "fts"), operation=operation)
            assert reached.called
            assert code == 1
            _failed(operation, result, IO, target)
        else:
            http, result = lab.service.execute(operation, request(payload), client="cli")
        cks.validate_result(operation, result)
        if site.endswith("false"):
            assert (http, result["status"], result["snapshot"], result["data"]) == (
                200, "OK", control["snapshot"], control["data"],
            )
        elif site != "cli-lstat":
            assert reached.called
            assert http == 503
            _failed(operation, result, IO, target)
    recovered_http, recovered = lab.service.execute(operation, request(payload), client="cli")
    assert (recovered_http, recovered["data"]) == (200, control["data"])


@pytest.mark.parametrize("transport", ["http", "mcp"])
def test_read_damaged_authority_is_retryable(lab, run_guarded, transport):
    """T5/S1: SQLite reports damage from the actual publication database on both transports."""
    payload = _query_payload(lab, "read")
    target = lab.documents / "publication.sqlite"
    service = _mcp_service(lab) if transport == "mcp" else lab.service
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    original = target.read_bytes()
    try:
        target.write_bytes(b"synthetic invalid SQLite database" * 200)
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db, pytest.raises(
            sqlite3.DatabaseError
        ) as native:
            db.execute("SELECT name FROM sqlite_schema").fetchall()
        assert native.value.sqlite_errorcode == sqlite3.SQLITE_NOTADB
        if transport == "http":
            http, result = service.execute("read", request(payload), client="cli")
            assert http == 503
            _failed("read", result, DAMAGED, target)
        else:
            async def check():
                async with _served(service, service.identity, READ_TOOLS) as session:
                    tool = (await _listed(session))["kb_read"]
                    result = await _call(session, "kb_read", _from_description(tool, payload), "read")
                    _failed("read", result, DAMAGED, target)

            run_guarded(check)
    finally:
        target.write_bytes(original)
    http, result = lab.service.execute("read", request(payload), client="cli")
    assert (http, result["status"]) == (200, "OK")


def _mcp_service(lab):
    config = lab.root.parent / "service.toml"
    config.write_text(
        "[slo]\nquery_hard_deadline_ms = 5000\nquery_fanout_cap = 8\n" + entry(lab.root, lab.documents),
        encoding="utf-8",
    )
    service = evidence.open_evidence(lab.root)
    assert service is not None
    return service


def test_mcp_pointer_io_returns_structured_storage_guidance(lab, monkeypatch, run_guarded):
    """T5/S1: the in-memory MCP search returns the same guidance for required pointer SQL."""
    service = _mcp_service(lab)

    async def check():
        async with _served(service, service.identity, READ_TOOLS) as session:
            tool = (await _listed(session))["kb_search"]
            body = _from_description(tool, _search_payload(tool))
            control = await _call(session, "kb_search", body, "search")
            assert control["status"] == "OK" and control["data"]["hits"]
            with monkeypatch.context() as patch:
                fault = Mock(side_effect=_sql_error(sqlite3.SQLITE_IOERR))
                patch.setattr(publish, "_active", fault)
                result = await _call(session, "kb_search", body, "search")
                fault.assert_called_once()
                _failed("search", result, IO, lab.documents / "publication.sqlite")
            recovered = await _call(session, "kb_search", body, "search")
            assert recovered["data"] == control["data"]

    run_guarded(check)


@pytest.mark.parametrize("site", ["required-anchor", "optional-vector"])
def test_hybrid_required_anchor_io_is_retryable(publication_root, monkeypatch, capsys, site):
    """T6/S1/S3: distinguish required anchor SQL from the optional vector stream."""
    config = _provision(SemanticConfiguration(publication_root), monkeypatch)
    config.semantic_capture_hook = False
    required = site == "required-anchor"
    query = PARAPHRASE if required else "receipts"
    source = capture(_invoker(config, capsys), config, "notes.txt", NOTES[:1] if required else NOTES)
    assert embed(config)["embedded"] == [source["id"]]
    baseline = search(config, query)
    literal = search(config, query, "lexical")["data"]["hits"]
    if required:
        assert not literal
        [hit] = baseline["data"]["hits"]
        assert (hit["unit_id"], hit["channel"]) == ("u0", "dense")
    else:
        assert literal and CHANNEL_WARNING not in baseline["warnings"]
    fail = Mock(side_effect=_sql_error(sqlite3.SQLITE_IOERR))
    connect = publish._connect
    vector_batches = semantic_store.read_batches

    class AnchorConnection:
        def __init__(self, db):
            self.db = db

        def execute(self, sql, *args, **kwargs):
            if sql.startswith("SELECT anchor FROM lexical_units"):
                fail()
            return self.db.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.db, name)

    @contextmanager
    def anchor_connection(path, **kwargs):
        with connect(path, **kwargs) as db:
            yield AnchorConnection(db) if path.name == "lexical.sqlite" else db

    def read_batches(*args, **kwargs):
        for batch in vector_batches(*args, **kwargs):
            fail()
            yield batch

    with monkeypatch.context() as patch:
        if required:
            semantic_search = publish.Publisher.search_semantic

            def read_anchors(self, *args, **kwargs):
                with monkeypatch.context() as sql:
                    sql.setattr(publish, "_connect", anchor_connection)
                    return semantic_search(self, *args, **kwargs)

            patch.setattr(publish.Publisher, "search_semantic", read_anchors)
        else:
            patch.setattr(semantic_store, "read_batches", read_batches)
        result = search(config, query)
        fail.assert_called_once()
        if required:
            _failed("search", result, IO, config.service_root, config.import_root)
        else:
            assert (result["status"], result["error"]) == ("OK", None)
            assert [citation(hit) for hit in result["data"]["hits"]] == [citation(hit) for hit in literal]
            assert CHANNEL_WARNING in result["warnings"]
            assert PRIVATE not in json.dumps(result)
    assert search(config, query)["data"] == baseline["data"]


@pytest.mark.parametrize("site", ["initial-reindex", "final-reindex", "embed"])
def test_command_wide_storage_errors_are_retryable(legacy, publication_root, monkeypatch, capsys, site):
    """T7/S1/S3: command-wide mandatory reads return the shared CLI response."""
    calls = 0
    if site == "embed":
        # The legacy fixture's paths already exist, so give the semantic config its own fixture child.
        home = publication_root / "semantic-case"
        home.mkdir()
        config = _provision(SemanticConfiguration(home), monkeypatch)
        config.semantic_capture_hook = False
        capture(_invoker(config, capsys), config, "notes.txt", NOTES[:1])
        command = "embed"
    else:
        config = legacy
        with legacy_capture(monkeypatch):
            import_notes(_invoker(config, capsys))
        command = "reindex"

    def fail(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise _sql_error(sqlite3.SQLITE_IOERR)

    legacy_paths = evidence.LocalEvidence.legacy_paths

    def read_paths(self, *args, **kwargs):
        nonlocal calls
        if site == "final-reindex" and calls == 0:
            calls += 1
            return legacy_paths(self, *args, **kwargs)
        return fail()

    with monkeypatch.context() as patch:
        if site == "embed":
            patch.setattr(publish.Publisher, "current", fail)
        else:
            patch.setattr(evidence.LocalEvidence, "legacy_paths", read_paths)
        code = main(config.argv((command,)))
        output = capsys.readouterr()
        assert calls == (2 if site == "final-reindex" else 1)
        assert (code, output.err) == (1, "")
        _failed(None, json.loads(output.out), IO, config.service_root, config.import_root)
    code, recovered = _invoker(config, capsys)((command,))
    assert (code, recovered["status"], recovered["error"], recovered["data"]["failed"]) == (0, "OK", None, [])


def test_reindex_native_full_is_reported_per_source(legacy, monkeypatch, capsys):
    """T7/S3: a failed source stays in the per-source report while another source is reindexed."""
    kb = _invoker(legacy, capsys)
    first, second = "review-notes.txt", "repair-notes.txt"
    with legacy_capture(monkeypatch):
        a = import_notes(kb, first, "first-legacy")["source_ref"]["id"]
        b = import_notes(kb, second, "second-legacy")["source_ref"]["id"]
    read_source = registered_roots.RegisteredRoots.read
    sync = publish._sync_stage
    armed = False
    hits_fault = Mock(side_effect=_sql_error(sqlite3.SQLITE_FULL))

    def read(self, ctx, root_id, relative_path, limit):
        nonlocal armed
        data = read_source(self, ctx, root_id, relative_path, limit)
        if relative_path in {first, second}:
            armed = relative_path == first
        return data

    def sync_selected(*args, **kwargs):
        if armed:
            hits_fault()
        return sync(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(registered_roots.RegisteredRoots, "read", read)
        patch.setattr(publish, "_sync_stage", sync_selected)
        exit_code, result = kb(("reindex",))
        hits_fault.assert_called_once()
        assert (exit_code, result["status"], result["error"], result["warnings"]) == (1, "OK", None, [])
        assert result["data"] == {
            "reindexed": [b], "failed": [{"id": a, "code": "UNAVAILABLE"}], "skipped": [], "remaining": 1,
        }
        assert PRIVATE not in json.dumps(result)
    code, recovered = kb(("reindex",))
    assert (code, recovered["status"], recovered["data"]["reindexed"]) == (0, "OK", [a])


@pytest.mark.parametrize(("site", "message", "action"), [
    ("lab-mkdir", FULL, "Free space on the drive, then start again."),
    ("service-toml", IO, "Check the drive, then start again."),
    ("jobs-schema", FULL, "Free space on the drive, then start again."),
    ("unrelated-sqlite", None, None),
])
def test_lab_startup_reports_classified_storage(publication_root, monkeypatch, capsys, request, site, message, action):
    """T9/S3/S4: classify startup errors, close a failed jobs connection, and reopen the same root."""
    root = publication_root / "service"
    registry = publication_root / "registry"
    root.mkdir()
    registry.mkdir()
    config = publication_root / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(wiring.SystemHostProbe, "probe", lambda self: capabilities())
    monkeypatch.setattr(wiring, "HfHubCatalog", object)
    monkeypatch.setattr(wiring, "HttpsFetcher", object)
    mkdir = Path.mkdir
    failure = sqlite3.OperationalError("no such table: x")
    opened = []
    native_codes = []
    create = SQLiteJobStore._create
    if site == "service-toml":
        imports = publication_root / "documents"
        imports.mkdir()
        config.write_text(entry(root, imports), encoding="utf-8")

    def mkdir_lab(path, *args, **kwargs):
        if path == root / "lab":
            raise _os_error(errno.ENOSPC)
        return mkdir(path, *args, **kwargs)

    def create_jobs(db):
        [(database,)] = db.execute("SELECT file FROM pragma_database_list WHERE name='main'").fetchall()
        assert Path(database) == root / "jobs.sqlite3"
        opened.append(db)
        request.addfinalizer(db.close)  # a leaked connection must fail the check below, not the folder cleanup
        [(pages,)] = db.execute("PRAGMA page_count").fetchall()
        cap = max(1, pages)
        [(capped,)] = db.execute(f"PRAGMA max_page_count={cap}").fetchall()
        assert capped == cap
        try:
            create(db)
        except sqlite3.Error as error:
            native_codes.append(error.sqlite_errorcode)
            raise

    with monkeypatch.context() as patch:
        if site == "unrelated-sqlite":
            patch.setattr(namespace, "_claim", Mock(side_effect=failure))
            with pytest.raises(sqlite3.OperationalError) as caught:
                wiring.build_service(root)
            assert caught.value is failure
        else:
            if site == "lab-mkdir":
                patch.setattr(Path, "mkdir", mkdir_lab)
                code = main(["--data-root", str(root), "jobs"])
                output = capsys.readouterr()
                assert (code, output.out, output.err) == (
                    1, "", f"error STORAGE_UNAVAILABLE: {message}\n  -> {action}\n",
                )
            elif site == "service-toml":
                _fail_open(patch, config, _os_error())
            else:
                patch.setattr(SQLiteJobStore, "_create", staticmethod(create_jobs))
            with pytest.raises(LabError) as caught:
                wiring.build_service(root)
            if site == "jobs-schema":
                assert native_codes == [sqlite3.SQLITE_FULL]
                [failed_connection] = opened
                with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                    failed_connection.execute("SELECT 1")
            info = caught.value.info
            assert (info.code, info.stage, info.retryable, info.message, info.action) == (
                "STORAGE_UNAVAILABLE", "startup", True, message, action,
            )
            assert str(root) not in str(caught.value) and PRIVATE not in str(caught.value)
    service = wiring.build_service(root)
    with closing(service.store):
        assert not service.jobs()
