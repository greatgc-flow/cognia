"""B01–B07 through the local backup, restore and rebind commands."""

import builtins
import io
import json
import os
import shutil
import tomllib
from argparse import Namespace
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.application import evidence, kb_setup, wiring
from cognia.application.facade import BUSY_TEXT
from cognia.cli import evidence as cli_evidence, main as cli
from cognia.contracts import cks
from cognia.storage import capture, catalogue, namespace, publish
from cognia.testing.semantic import LEXICON, FakeEmbedder
from tests.application.test_evidence import ingest_args, trace_args
from tests.application.test_facade import NEWER_UNCHANGED
from tests.application.test_private_folders import directory_alias
from tests.application.test_semantic_search import NOTES, PARAPHRASE, answer
from tests.storage.test_migrations import add_newer_step, committed


MANIFEST = "cognia-backup.json"
MARKER = ".cognia-root"
REVERSE = ".namespace.binding"
SIDECAR = "kb-entry.json"
CONTAINS = (
    "Your documents and every captured version, also removed ones still in history. "
    "Not encrypted: anyone who can read this folder can read them."
)
DAMAGED_MANIFEST = "Backup manifest is invalid or contains an unsafe path."
OCCUPIED = "Choose an absent or empty destination folder."
ALIAS = "Backup refused: a source entry is not a plain file or folder."
COPY_FAILURE = "Could not complete the knowledge base operation. Check the folders and run the command again."
WRONG_OLD = "Use --from with the old service folder of this moved knowledge base."
INCOMPATIBLE = "This service_root already has different settings. Choose a new folder."
CONFLICT = (
    "This folder is not the current knowledge base of this account. To use this folder, run: cognia kb rebind"
)
DENIED = "Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server."
DEFAULT_ENTRY = {
    "namespace": "local", "actor": "service-user", "scopes": ["local"], "role": "owner",
    "policy_epoch": 1, "policy": "local-evidence", "profile": "builtin-local", "root_id": "documents",
}


@pytest.fixture
def fresh(publication_root, monkeypatch):
    registry = publication_root / "registry"
    config_directory = publication_root / "operator"
    outputs = publication_root / "outputs"
    for folder in (registry, config_directory, outputs):
        folder.mkdir()
    config = config_directory / "service.toml"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.delenv("COGNIA_HOME", raising=False)
    return config, registry, publication_root / "original", outputs


@pytest.fixture
def kb(capsys):
    def invoke(*command, service=None, namespace_id="local", scopes=()):
        selector = [] if service is None else ["--data-root", str(service)]
        args = [*selector, "kb", "--namespace", namespace_id]
        for scope in scopes:
            args.extend(("--scope-id", scope))
        code = cli.main([*args, *(str(arg) for arg in command)])
        output = capsys.readouterr()
        if not output.out:
            return code, {"stderr": output.err}
        assert output.err == "" and len(output.out.splitlines()) == 1
        result = json.loads(output.out)
        cks.validate("envelope.result", result)
        return code, result

    return invoke


def _ok(response, status="OK"):
    code, result = response
    assert (code, result.get("status"), result.get("error")) == (0, status, None), result
    return result


def _failed(response, code, message, *, retryable=False):
    exit_code, result = response
    assert (exit_code, result.get("status"), result.get("error")) == (
        1, "FAILED", {"code": code, "safe_message": message, "retryable": retryable},
    ), result
    assert result["data"] is None


def _setup(kb, layout):
    data = _ok(kb("setup", layout))["data"]
    assert Path(data["service_root"]) == layout / "service"
    assert Path(data["documents"]) == layout / "documents"
    return layout / "service", layout / "documents"


def _entries(config):
    return tomllib.loads(config.read_text(encoding="utf-8"))["evidence"]


def _write_entries(config, entries):
    # Edit only the synthetic per-entry settings and keep setup's operator template.
    prefix = config.read_bytes().split(b"\n[[evidence]]", 1)[0]
    blocks = []
    for entry in entries:
        roots = entry["import_roots"]
        fields = [f"{key} = {json.dumps(value)}" for key, value in entry.items() if key != "import_roots"]
        imports = ", ".join(f"{json.dumps(key)} = {json.dumps(path)}" for key, path in roots.items())
        blocks.append("\n".join(["[[evidence]]", *fields, "import_roots = { " + imports + " }"]))
    config.write_bytes(prefix + ("\n" + "\n\n".join(blocks) + "\n").encode("utf-8"))


def _bindings(registry):
    return {p.name: p.read_bytes() for p in registry.glob("*.binding")}


def _inventory(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _add(kb, service, documents, name, content, **selectors):
    (documents / name).write_bytes(content)
    return _ok(kb(*ingest_args(name, name), service=service, **selectors), "ACCEPTED")["data"]


def _find(kb, service, word, source, **selectors):
    hits = _ok(kb("search", word, service=service, **selectors))["data"]["hits"]
    assert any(anchor["source"] == source for hit in hits for anchor in hit["anchors"])
    return hits


def _web(monkeypatch, capsys, service, actor):
    served = []

    def serve(lab, **options):
        try:
            served.append(options["knowledge"])
            assert options["identity"].actor_ref == actor
            assert options["open_browser"] is False
        finally:
            lab.store.close()

    with monkeypatch.context() as patch:
        patch.setattr(cli, "serve", serve)
        code = cli.main(["--data-root", str(service), "web", "--no-browser"])
    assert (code, capsys.readouterr().err, len(served)) == (0, "", 1)


def _manifest_record(path, content):
    return {"path": path, "size": len(content), "sha256": sha256(content).hexdigest()}


def test_backup_restore_after_loss_preserves_entry_and_history(fresh, kb, monkeypatch, capsys):
    """B01 covers entry settings, current search and removed history after loss."""
    config, registry, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    extra = layout / "research"
    extra.mkdir()
    extra_bytes = b"Research shelf: spare reference.\n"
    (extra / "draft.txt").write_bytes(extra_bytes)
    [entry] = _entries(config)
    entry.update(actor="archive-owner", scopes=["local", "research"], policy_epoch=7,
                 semantic_profile="e5-small", semantic_floor=0.5)
    entry["import_roots"]["reference-files"] = extra.as_posix()
    _write_entries(config, [entry])
    backup, recovery = outputs / "archive", outputs / "Recovered O'Brien and O\u2019Brien"
    restored_service, restored_documents = recovery / "service", recovery / "documents"
    selectors = {"scopes": ("local", "research")}
    opened = []

    def open_embedder(facade):
        root = facade._config.service_root
        assert root in {service, restored_service}
        opened.append(root)
        return FakeEmbedder(LEXICON)

    monkeypatch.setattr(evidence.LocalEvidence, "_open_embedder", open_embedder)
    current = _add(kb, service, documents, "notes.txt", ("\n".join(NOTES) + "\n").encode(), **selectors)
    removed_bytes = b"Retired heliotrope instruction.\n"
    retired = _add(kb, service, documents, "retired.txt", removed_bytes, **selectors)
    (documents / "retired.txt").unlink()
    removed = _ok(kb("remove", "--root-id", "documents", "--relative-path", "retired.txt",
                     service=service, **selectors))
    assert removed["data"]["source_ref"] == retired["source_ref"]
    unread = b"Still waiting to be indexed.\n"
    (documents / "waiting-lock-wal.txt").write_bytes(unread)

    web_lab = wiring.build_service(service)
    web_lab.store.close()
    for name in ("models", "runtimes"):
        (service / name).mkdir(exist_ok=True)
        (service / name / "host-only.txt").write_bytes(b"Host-only placeholder.\n")
    (service / "credentials.toml").write_bytes(b'credential = "synthetic-placeholder"\n')
    lexical = ("search", "receipts", "--mode", "fts")
    [hit] = _ok(kb(*lexical, service=service, **selectors))["data"]["hits"]
    queries = (
        lexical,
        ("search", PARAPHRASE, "--mode", "meaning"),
        trace_args(hit["target"]),
        ("job", "status", current["job_id"]),
        ("job", "status", retired["job_id"]),
    )

    def results(root):
        return [_ok(kb(*query, service=root, **selectors)) for query in queries]

    before = results(service)
    assert any(hit["channel"] == "dense" for hit in before[1]["data"]["hits"])
    assert current["source_ref"] in before[2]["data"]["nodes"]
    assert [job["data"]["state"] for job in before[3:]] == ["SUCCEEDED", "SUCCEEDED"]
    original_config, original_registry = config.read_bytes(), _inventory(registry)
    copied = _ok(kb("backup", backup, service=service))["data"]
    manifest = json.loads((backup / MANIFEST).read_bytes())
    assert copied == {
        "backup": str(backup), "files": len(manifest["files"]),
        "bytes": sum(record["size"] for record in manifest["files"]), "contains": CONTAINS,
    }
    assert manifest["format"] == 1
    expected_fields = {key: value for key, value in entry.items() if key not in {"service_root", "import_roots"}}
    assert {key: value for key, value in manifest["entry"].items() if key != "root_names"} == expected_fields
    assert sorted(manifest["entry"]["root_names"]) == ["documents", "reference-files"]
    paths = [row["path"] for row in manifest["files"]]
    assert paths == sorted(paths)
    assert paths == sorted(set(_inventory(backup)) - {MANIFEST})
    assert all(row == _manifest_record(row["path"], (backup / row["path"]).read_bytes())
               for row in manifest["files"])
    assert removed_bytes in (backup / "roots" / "documents" / "capture.sqlite").read_bytes()

    shutil.rmtree(layout)
    assert not service.exists() and not documents.exists() and not extra.exists()
    restored = _ok(kb("restore", backup, recovery))["data"]
    roots = {"documents": restored_documents.as_posix(), "reference-files": (recovery / "reference-files").as_posix()}
    assert restored == {
        "service_root": str(restored_service), "import_roots": {key: str(Path(path)) for key, path in roots.items()},
        "next": [f'set "COGNIA_HOME={restored_service}"', "cognia kb rebind"],
    }
    assert config.read_bytes() == original_config and _inventory(registry) == original_registry
    assert (restored_documents / "waiting-lock-wal.txt").read_bytes() == unread
    assert (recovery / "reference-files" / "draft.txt").read_bytes() == extra_bytes
    assert not (restored_documents / "retired.txt").exists()
    with publish._connect(restored_documents / "capture.sqlite", create=False) as db:
        assert db.execute(
            "SELECT content FROM raw_object JOIN source_version "
            "ON raw_object.sha256 = source_version.raw_hash AND raw_object.namespace = source_version.namespace "
            "AND raw_object.scope_ids = source_version.scope_ids WHERE source_id = ? AND revision = ?",
            (retired["source_ref"]["id"], retired["source_ref"]["revision"]),
        ).fetchone() == (removed_bytes,)
    assert {p.name for p in restored_service.iterdir()} == {
        "publication.sqlite", "lease.sqlite3", "evidence-receipts", SIDECAR,
    }

    assert _ok(kb("rebind", service=restored_service, **selectors))["data"] == {
        "service_root": str(restored_service), "rebound": True, "config_written": True,
    }
    assert config.read_bytes().startswith(original_config)
    assert _entries(config) == [
        entry, entry | {"service_root": restored_service.as_posix(), "import_roots": roots},
    ]
    assert [answer(result) for result in results(restored_service)] == [answer(result) for result in before]
    assert set(opened) == {service, restored_service}
    new = _add(kb, restored_service, restored_documents, "new.txt", b"Fresh periwinkle.\n", **selectors)
    _find(kb, restored_service, "periwinkle", new["source_ref"], **selectors)
    _web(monkeypatch, capsys, restored_service, entry["actor"])


def test_backup_preserves_uningested_import_folder_named_like_a_stage(fresh, kb):
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    folder = documents / (".kb-output-" + "1" * 32)
    folder.mkdir()
    content = b"An un-ingested reference.\n"
    (folder / "draft.txt").write_bytes(content)
    archive, recovery = outputs / "archive", outputs / "recovery"

    _ok(kb("backup", archive, service=service))
    manifest = json.loads((archive / MANIFEST).read_bytes())
    assert _manifest_record(f"roots/documents/{folder.name}/draft.txt", content) in manifest["files"]
    _ok(kb("restore", archive, recovery))
    assert (recovery / "documents" / folder.name / "draft.txt").read_bytes() == content


def test_renamed_layout_rebinds_with_stale_config_and_lab(fresh, kb, monkeypatch, capsys):
    """B02 translates stale roots and the real lab claim after a direct move."""
    config, registry, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    [entry] = _entries(config)
    entry["actor"] = "moving-owner"
    reference = layout / "support" / "reference"
    reference.mkdir(parents=True)
    (reference / "manual.txt").write_bytes(b"Move this reference too.\n")
    entry["import_roots"]["reference"] = reference.as_posix()
    _write_entries(config, [entry])
    first = _add(kb, service, documents, "first.txt", b"Original kaleidoscope.\n")
    _web(monkeypatch, capsys, service, entry["actor"])

    moved = outputs / "moved"
    layout.rename(moved)
    new_service, new_documents = moved / "service", moved / "documents"
    assert not layout.exists() and (new_service / "lab" / REVERSE).is_file()
    before, bindings = config.read_bytes(), _bindings(registry)
    _failed(kb("rebind", "--from", outputs / "wrong" / "service", service=new_service),
            "INVALID_REQUEST", WRONG_OLD)
    assert config.read_bytes() == before and _bindings(registry) == bindings

    reverse = new_service / REVERSE
    genuine = reverse.read_bytes()
    conflicting = sha256(b"other-namespace").digest()
    reverse.write_bytes(conflicting)
    code, result = kb("rebind", "--from", service, service=new_service)
    assert (code, result.get("status")) == (1, "FAILED"), result
    assert config.read_bytes() == before and _bindings(registry) == bindings and reverse.read_bytes() == conflicting
    reverse.write_bytes(genuine)

    rebound = _ok(kb("rebind", "--from", service, service=new_service))["data"]
    assert rebound == {"service_root": str(new_service), "rebound": True, "config_written": True}
    assert config.read_bytes().startswith(before)
    moved_reference = moved / "support" / "reference"
    assert _entries(config) == [
        entry, entry | {"service_root": new_service.as_posix(), "import_roots": {
            "documents": new_documents.as_posix(), "reference": moved_reference.as_posix(),
        }},
    ]
    assert (moved_reference / "manual.txt").read_bytes() == b"Move this reference too.\n"
    old_lab_name = "lab2:" + os.path.normcase(str(service))
    old_lab_forward = sha256(old_lab_name.encode()).hexdigest() + ".binding"
    assert _bindings(registry)[old_lab_forward] == bindings[old_lab_forward]
    _find(kb, new_service, "kaleidoscope", first["source_ref"])
    latest = _add(kb, new_service, new_documents, "new.txt", b"New waterwheel.\n")
    _find(kb, new_service, "waterwheel", latest["source_ref"])
    _web(monkeypatch, capsys, new_service, entry["actor"])
    stable = config.read_bytes(), _bindings(registry)
    assert _ok(kb("rebind", "--from", service, service=new_service))["data"] == (
        rebound | {"rebound": False, "config_written": False}
    )
    assert (config.read_bytes(), _bindings(registry)) == stable

    unused = outputs / "unused"
    unused_service, _ = _setup(kb, unused)
    entries = _entries(config)
    entries[-1]["namespace"] = "unused"
    _write_entries(config, entries)
    new_unused = outputs / "moved-unused"
    unused.rename(new_unused)
    unused_target = new_unused / "service"
    assert not unused_service.exists() and not (unused_target / REVERSE).exists()
    assert _ok(kb("rebind", "--from", unused_service, service=unused_target, namespace_id="unused"))["data"] == {
        "service_root": str(unused_target), "rebound": True, "config_written": True,
    }
    assert not (unused_target / "publication.sqlite").exists()
    newest = _add(kb, unused_target, new_unused / "documents", "first.txt", b"First terrarium.\n", namespace_id="unused")
    _find(kb, unused_target, "terrarium", newest["source_ref"], namespace_id="unused")


@pytest.mark.parametrize("used", [True, False], ids=["indexed", "unused"])
def test_backup_on_writable_external_folder_uses_private_snapshots(fresh, kb, monkeypatch, used):
    """B03 uses private SQLite snapshots and publishes to a writable external folder."""
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    if used:
        first = _add(kb, service, documents, "first.txt", b"External cranberry.\n")
    optional = [service / "lease.sqlite3", documents / "capture.sqlite", documents / "publication.sqlite"]
    assert [path.exists() for path in optional] == [used] * len(optional)
    external = outputs / "external"
    external.mkdir()
    backup, recovery = external / "empty-backup", outputs / "empty-recovery"
    backup.mkdir()
    recovery.mkdir()
    private, connect = publish._private, publish._connect
    opened = []

    def external_is_writable_only(path, *, directory, ancestor=False):
        if path.is_relative_to(external):
            return False
        return private(path, directory=directory, ancestor=ancestor)

    @contextmanager
    def record_open(path, **kwargs):
        opened.append(path)
        with connect(path, **kwargs) as db:
            yield db

    service_dirs = {path.name for path in service.iterdir() if path.is_dir()}
    with monkeypatch.context() as patch:
        patch.setattr(publish, "_private", external_is_writable_only)
        patch.setattr(publish, "_connect", record_open)
        _ok(kb("backup", backup, service=service))
        backup_opens = opened.copy()
        _ok(kb("restore", backup, recovery))
        assert opened == backup_opens
    assert opened and all(not path.is_relative_to(external) for path in opened)
    assert any(path.is_relative_to(service) and path.parent != service for path in opened)
    assert {path.name for path in service.iterdir() if path.is_dir()} == service_dirs
    assert set(external.iterdir()) == {backup}
    assert set(outputs.iterdir()) == {external, recovery}
    restored_service, restored_documents = recovery / "service", recovery / "documents"
    assert [path.exists() for path in optional] == [used] * len(optional)
    assert [path.exists() for path in (
        restored_service / "lease.sqlite3", restored_documents / "capture.sqlite",
        restored_documents / "publication.sqlite",
    )] == [used] * len(optional)
    _ok(kb("rebind", service=restored_service))
    if used:
        _find(kb, restored_service, "cranberry", first["source_ref"])
    else:
        first = _add(kb, restored_service, restored_documents, "first.txt", b"First cranberry.\n")
        _find(kb, restored_service, "cranberry", first["source_ref"])


@pytest.mark.parametrize("db_name", [
    catalogue.NAME.upper(), publish._LEXICAL, "SEMANTIC-0123456789ABCDEF.SQLITE",
], ids=["catalogue", "lexical", "semantic"])
def test_backup_snapshots_projection_rows_committed_only_in_wal(fresh, kb, monkeypatch, db_name):
    """B03 backs up committed WAL rows without opening SQLite on the external drive."""
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    external = outputs / "external"
    external.mkdir()
    archive, recovery = external / "archive", outputs / "recovery"
    relative = Path("projections") / db_name
    live = documents / relative
    live.parent.mkdir()
    with publish._connect(live) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("CREATE TABLE notes (content TEXT)")
        assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
        with publish._connect(live, create=False) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT content FROM notes").fetchall() == []
            writer.execute("INSERT INTO notes VALUES (?)", ("WAL-only row",))
            assert reader.execute("SELECT content FROM notes").fetchall() == []
            assert live.with_name(live.name + "-wal").stat().st_size > 0
            connect = Mock(wraps=publish._connect)
            with monkeypatch.context() as patch:
                patch.setattr(publish, "_connect", connect)
                _ok(kb("backup", archive, service=service))
                _ok(kb("restore", archive, recovery))
                _ok(kb("rebind", service=recovery / "service"))
            assert connect.call_args_list
            assert all(not call.args[0].is_relative_to(external) for call in connect.call_args_list)
    assert {path.name for path in (archive / "roots" / "documents" / relative.parent).iterdir()} == {db_name}
    with publish._connect(recovery / "documents" / relative, create=False) as restored:
        assert restored.execute("SELECT content FROM notes").fetchall() == [("WAL-only row",)]


@pytest.mark.parametrize("case", [
    "changed", "missing", "extra", "file-to-folder", "folder-to-file",
    "hardlink", "alias", "duplicate", "case-collision", "directory-collision",
    "file-parent", "traversal", "absolute", "drive", "reserved", "ads", "service-escape", "sidecar",
    "good", "long-path",
])
def test_restore_refuses_damaged_or_unsafe_inventory_before_writes(fresh, kb, monkeypatch, case):
    """B04 validates every record and physical payload before creating a stage."""
    config, registry, _, outputs = fresh
    backup, destination = outputs / "archive", outputs / "restore"
    if case == "long-path":
        parent = outputs.joinpath(*(["recovery-" + "a" * 90] * 8))
        parent.mkdir(parents=True)
        destination = parent / "restore"
        assert len(str(destination / "service")) > 700
    document_payload = backup / "roots" / "documents"
    document_payload.mkdir(parents=True)
    (backup / "service").mkdir()
    marker_bytes, note_bytes = b"cognia\n", b"Archive saffron.\n"
    (document_payload / MARKER).write_bytes(marker_bytes)
    note = document_payload / "note.txt"
    note.write_bytes(note_bytes)
    note_record = _manifest_record("roots/documents/note.txt", note_bytes)
    manifest = {
        "format": 1, "entry": DEFAULT_ENTRY | {"root_names": ["documents"]},
        "files": [_manifest_record("roots/documents/" + MARKER, marker_bytes), note_record],
    }
    unsafe = {
        "case-collision": "roots/documents/NOTE.txt",
        "directory-collision": "roots/documents/NESTED/other.txt",
        "file-parent": "roots/documents/note.txt/nested.txt",
        "traversal": "roots/documents/../../escape.txt",
        "absolute": "/roots/documents/absolute.txt",
        "drive": "C:/example/roots/documents/drive.txt",
        "reserved": "roots/documents/NUL.txt",
        "ads": "roots/documents/note.txt:hidden",
        "service-escape": "service/jobs.sqlite3",
        "sidecar": "roots/documents/capture.sqlite-wal",
    }
    damaged = None
    if case == "changed":
        note.write_bytes(b"Altered saffron.\n")
        assert note.stat().st_size == len(note_bytes)
        damaged = "roots/documents/note.txt"
    elif case == "missing":
        note.unlink()
        damaged = "roots/documents/note.txt"
    elif case == "extra":
        (document_payload / "extra.txt").write_bytes(b"Unlisted payload.\n")
        damaged = "roots/documents/extra.txt"
    elif case == "file-to-folder":
        note.unlink()
        note.mkdir()
        damaged = "roots/documents/note.txt"
    elif case == "folder-to-file":
        (backup / "service").rmdir()
        (backup / "service").write_bytes(b"Replaced folder.\n")
        damaged = "service"
    elif case in {"alias", "hardlink"}:
        outside = outputs / "outside"
        outside.mkdir()
        if case == "hardlink":
            content = outside / "content.txt"
            content.write_bytes(note_bytes)
            note.unlink()
            os.link(content, note)
            damaged = "roots/documents/note.txt"
        else:
            alias = document_payload / "alias"
            if os.name == "nt":
                directory_alias(alias, outside)
            else:
                alias.symlink_to(outside, target_is_directory=True)
            damaged = "roots/documents/alias"
    elif case == "duplicate":
        manifest["files"].append(dict(note_record))
    elif case in unsafe:
        if case == "directory-collision":
            manifest["files"].append(_manifest_record("roots/documents/nested/first.txt", note_bytes))
        manifest["files"].append(_manifest_record(unsafe[case], note_bytes))
    manifest["files"].sort(key=lambda record: record["path"])
    (backup / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    before = _inventory(backup), set(outputs.iterdir())
    mkdir = Mock(wraps=os.mkdir)
    with monkeypatch.context() as patch:
        patch.setattr(os, "mkdir", mkdir)
        response = kb("restore", backup, destination)
    if case in {"good", "long-path"}:
        restored = _ok(response)["data"]
        assert mkdir.called
        assert (destination / "documents" / "note.txt").read_bytes() == note_bytes
        assert json.loads((destination / "service" / SIDECAR).read_bytes()) == manifest["entry"]
        assert restored["next"] == [f'set "COGNIA_HOME={destination / "service"}"', "cognia kb rebind"]
    else:
        if damaged is None:
            _failed(response, "INVALID_REQUEST", DAMAGED_MANIFEST)
        else:
            _failed(response, "PERMANENT_FAILURE", "Backup is damaged: " + damaged + ".")
        mkdir.assert_not_called()
        assert not destination.exists()
        assert set(outputs.iterdir()) == before[1]
    if case == "file-to-folder":
        assert note.is_dir() and not any(note.iterdir())
    assert _inventory(backup) == before[0]
    assert not config.exists() and list(registry.iterdir()) == []


def test_backup_snapshot_cleanup_failure_leaves_destination_absent_for_retry(fresh, kb, monkeypatch):
    """B05 finishes private snapshot cleanup before publishing the archive."""
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    content = b"Keep the source for the retry.\n"
    (documents / "note.txt").write_bytes(content)
    archive = outputs / "archive"
    remove_tree = shutil.rmtree
    failures = []

    def fail_first_snapshot_cleanup(path, *args, **kwargs):
        if not failures and path.parent == service and path.name.startswith(".kb-snapshot-"):
            failures.append(path)
            raise OSError("injected snapshot cleanup failure")
        return remove_tree(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", fail_first_snapshot_cleanup)
        _failed(kb("backup", archive, service=service), "PERMANENT_FAILURE", COPY_FAILURE)
        assert len(failures) == 1
        assert not archive.exists() and list(outputs.iterdir()) == []
        assert (documents / "note.txt").read_bytes() == content
        _ok(kb("backup", archive, service=service))
    assert (archive / "roots" / "documents" / "note.txt").read_bytes() == content


def _fail_stream_write(patch, parent, basename):
    failures = []

    def inject(real):
        def open_file(file, mode="r", *args, **kwargs):
            stream = real(file, mode, *args, **kwargs)
            if (isinstance(file, (str, os.PathLike)) and "b" in mode and any(flag in mode for flag in "wx")
                    and (path := Path(file)).is_relative_to(parent) and path.name == basename):
                @contextmanager
                def failing_stream():
                    with stream:
                        def write(data):
                            failures.append(path)
                            stream.write(data[:1])
                            raise OSError("injected ordinary stream write failure")

                        yield Mock(wraps=stream, write=write)

                return failing_stream()
            return stream

        return open_file

    patch.setattr(io, "open", inject(io.open))
    patch.setattr(builtins, "open", inject(builtins.open))
    return failures


@pytest.mark.parametrize("case", ["occupied-backup", "occupied-restore", "copy-backup", "copy-restore", "alias", "legacy"])
def test_backup_and_restore_leave_no_partial_destination(fresh, kb, monkeypatch, case):
    """B05 preserves occupied outputs, discards partial copies and retains completed legacy imports."""
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    backup, recovery = outputs / "archive", outputs / "recovery"
    payload = b"Verified zircon.\n"
    (documents / "payload.txt").write_bytes(payload)
    canary = outputs / "canary.txt"
    canary.write_bytes(b"Keep this file.\n")
    if case == "legacy":
        legacy_source = documents / "capture.sqlite"
        with publish._connect(legacy_source) as db:
            capture.initialize_capture(db)
        with namespace.open_namespace(
            "local", authorities=[("local", service / "publication.sqlite")],
            import_roots={("local", "documents"): documents}, legacy_capture=legacy_source,
        ) as owner:
            with owner.connect("authority") as db:
                assert db.execute("SELECT * FROM namespace_import").fetchall() == [(1, str(legacy_source))]
        marker_bytes = (service / ".capture-import").read_bytes()
        _ok(kb("backup", backup, service=service))
        _ok(kb("restore", backup, recovery))
        restored_service = recovery / "service"
        restored_documents = recovery / "documents"
        assert (restored_service / ".capture-import").read_bytes() == marker_bytes
        with publish._connect(restored_service / "publication.sqlite", create=False) as db:
            assert db.execute("SELECT * FROM namespace_import").fetchall() == [(1, str(legacy_source))]
        _ok(kb("rebind", service=restored_service))
        first = _add(kb, restored_service, restored_documents, "new.txt", b"Legacy carnelian.\n")
        _find(kb, restored_service, "carnelian", first["source_ref"])
        return

    restoring = case.endswith("-restore")
    if restoring:
        _ok(kb("backup", backup, service=service))
    target = recovery if restoring else backup
    if case.startswith("occupied-"):
        target.mkdir()
        (target / "existing.txt").write_bytes(b"Existing output.\n")
    if case == "alias":
        os.link(documents / "payload.txt", documents / "hardlink.txt")
    entries = set(outputs.iterdir())
    service_dirs = {p for p in service.iterdir() if p.is_dir()}
    backup_bytes = _inventory(backup) if restoring else None

    def invoke():
        return kb("restore", backup, recovery) if restoring else kb("backup", backup, service=service)

    if case.startswith("copy-"):
        with monkeypatch.context() as patch:
            faults = _fail_stream_write(patch, outputs, "payload.txt")
            _failed(invoke(), "PERMANENT_FAILURE", COPY_FAILURE)
        assert len(faults) == 1
    elif case == "alias":
        _failed(invoke(), "INVALID_REQUEST", ALIAS)
    else:
        if restoring:
            response = invoke()
            message = response[1]["error"]["safe_message"]
            assert message.splitlines()[0] == OCCUPIED
            assert r'cognia kb restore "<backup-folder>" "%USERPROFILE%\<new-folder>"' in message.splitlines()
            _failed(response, "INVALID_REQUEST", message)
        else:
            _failed(invoke(), "INVALID_REQUEST", OCCUPIED)
        assert _inventory(target) == {"existing.txt": b"Existing output.\n"}
    assert set(outputs.iterdir()) == entries
    assert {p for p in service.iterdir() if p.is_dir()} == service_dirs
    assert canary.read_bytes() == b"Keep this file.\n"
    assert (documents / "payload.txt").read_bytes() == payload
    if restoring:
        assert _inventory(backup) == backup_bytes
    if case.startswith("copy-"):
        _ok(invoke())
        copied = target / ("documents" if restoring else "roots/documents") / "payload.txt"
        assert copied.read_bytes() == payload


def test_backup_respects_writer_claim(fresh, kb, monkeypatch):
    """B06 refuses a real busy writer and checks authorization before staging."""
    config, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    backup = outputs / "busy-backup"
    with namespace.open_namespace(
        "local", authorities=[("local", service / "publication.sqlite")],
        import_roots={("local", "documents"): documents},
    ):
        _failed(kb("backup", backup, service=service), "UNAVAILABLE", BUSY_TEXT, retryable=True)
        assert list(outputs.iterdir()) == []
    _ok(kb("backup", backup, service=service))
    assert set(outputs.iterdir()) == {backup}

    [entry] = _entries(config)
    granted = entry | {"scopes": ["local", "research"]}
    refused = outputs / "refused"
    for configured, scopes, namespace_id in (
        (granted | {"role": "reader"}, (), "local"),
        (granted, ("local", "outside"), "local"),
        (granted, ("local",), "local"),
        (granted, (), "elsewhere"),
    ):
        _write_entries(config, [configured])
        with monkeypatch.context() as patch:
            mkdir = Mock(wraps=os.mkdir)
            connect = Mock(wraps=publish._connect)
            patch.setattr(os, "mkdir", mkdir)
            patch.setattr(publish, "_connect", connect)
            _failed(kb("backup", refused, service=service, scopes=scopes, namespace_id=namespace_id),
                    "DENIED", DENIED)
            mkdir.assert_not_called()
            connect.assert_not_called()
        assert set(outputs.iterdir()) == {backup}


def test_rebind_writer_refusal_and_old_location_conflict(fresh, kb, monkeypatch):
    """B07 switches bindings only after the config writer succeeds and keeps canonical facade misses."""
    config, registry, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    first = _add(kb, service, documents, "first.txt", b"Original daffodil.\n")
    assert _ok(kb("rebind", service=service))["data"] == {
        "service_root": str(service), "rebound": False, "config_written": False,
    }
    backup, recovery = outputs / "archive", outputs / "recovery"
    _ok(kb("backup", backup, service=service))
    _ok(kb("restore", backup, recovery))
    target = recovery / "service"
    sidecar = target / SIDECAR
    before = config.read_bytes(), _bindings(registry), (service / REVERSE).read_bytes(), sidecar.read_bytes()
    writer = Mock(wraps=kb_setup.write_entry)
    refuse = Mock(side_effect=kb_setup.SetupRefused(
        "Could not write service.toml. The previous file was kept.", code="PERMANENT_FAILURE",
    ))
    with monkeypatch.context() as patch:
        patch.setattr(kb_setup, "write_entry", writer)
        patch.setattr(kb_setup, "_exclusive", refuse)
        _failed(kb("rebind", service=target), "PERMANENT_FAILURE",
                "Could not write service.toml. The previous file was kept.")
    writer.assert_called_once()
    assert writer.call_args.args[0] == target
    refuse.assert_called_once()
    assert (config.read_bytes(), _bindings(registry), (service / REVERSE).read_bytes(), sidecar.read_bytes()) == before
    assert not (target / REVERSE).exists()

    with monkeypatch.context() as patch:
        writer.reset_mock()
        patch.setattr(kb_setup, "write_entry", writer)
        rebound = _ok(kb("rebind", service=target))["data"]
    writer.assert_called_once()
    assert rebound == {"service_root": str(target), "rebound": True, "config_written": True}
    assert config.read_bytes().startswith(before[0])
    original, current = _entries(config)
    assert current == original | {
        "service_root": target.as_posix(), "import_roots": {"documents": (recovery / "documents").as_posix()},
    }
    assert not sidecar.exists() and (service / REVERSE).read_bytes() == before[2]
    _find(kb, target, "daffodil", first["source_ref"])
    (documents / "old.txt").write_bytes(b"Old folder remains.\n")
    _failed(kb(*ingest_args("old.txt", "old"), service=service), "CONFLICT", CONFLICT)
    refused_backup = outputs / "old-folder-backup"
    _failed(kb("backup", refused_backup, service=service), "CONFLICT", CONFLICT)
    assert not refused_backup.exists()
    with pytest.raises(namespace.NamespaceMoved):
        with namespace.open_namespace(
            "local", authorities=[("local", service / "publication.sqlite")],
            import_roots={("local", "documents"): documents},
        ):
            pytest.fail("old location acquired the claim")
    local = evidence.open_evidence(service)
    assert local is not None
    request = cli_evidence._request(
        Namespace(operation="capture", namespace="local", scope_ids=["local"], idempotency_key="old-web"),
        "old-web-capture", {"root_id": "documents", "relative_path": "old.txt"},
    )
    status, result = local.execute("capture", request, client="web")
    cks.validate_result("capture", result)
    assert (status, result["status"], result["error"]) == (404, "FAILED", {
        "code": "NOT_FOUND", "safe_message": "Not found.", "retryable": False,
    })

    incompatible = outputs / "incompatible"
    _ok(kb("restore", backup, incompatible))
    incompatible_service = incompatible / "service"
    _write_entries(config, [original, current, current | {
        "service_root": incompatible_service.as_posix(),
        "import_roots": {"documents": (incompatible / "documents").as_posix()}, "actor": "another-owner",
    }])
    incompatible_sidecar = incompatible_service / SIDECAR
    preserved = config.read_bytes(), _bindings(registry), incompatible_sidecar.read_bytes()
    _failed(kb("rebind", service=incompatible_service), "INVALID_REQUEST", INCOMPATIBLE)
    assert (config.read_bytes(), _bindings(registry), incompatible_sidecar.read_bytes()) == preserved
    assert not (incompatible_service / REVERSE).exists()

    # A malformed record must never be interpreted as an explicit move.
    forward = registry / (sha256(b"local").hexdigest() + ".binding")
    for record in (forward, target / REVERSE):
        genuine = record.read_bytes()
        try:
            record.write_bytes(b"malformed")
            _failed(kb(*ingest_args("first.txt", "malformed"), service=target), "NOT_FOUND", "Not found.")
            assert record.read_bytes() == b"malformed"
        finally:
            record.write_bytes(genuine)


def _refused_newer(capsys, service, *command):
    """The command names the newer ledger once in JSON and once on redirected stderr."""
    code = cli.main(["--data-root", str(service), "kb", *(str(arg) for arg in command)])
    output = capsys.readouterr()
    result = json.loads(output.out)
    cks.validate("envelope.result", result)
    _failed((code, result), "PERMANENT_FAILURE", NEWER_UNCHANGED)
    assert output.err == NEWER_UNCHANGED + "\n"


def test_backup_newer_authority_refuses_without_destination(fresh, kb, capsys):
    _, registry, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    _add(kb, service, documents, "notes.txt", b"Shelf note about the lantern.\n")
    path = service / "publication.sqlite"
    add_newer_step(path)
    before = committed(path), _bindings(registry)

    _refused_newer(capsys, service, "backup", outputs / "archive")

    assert list(outputs.iterdir()) == []
    assert (committed(path), _bindings(registry)) == before


def test_restore_compatible_backup_after_newer_refusal(fresh, kb, monkeypatch, capsys):
    """The documented recovery works with this version while the newer original is still present."""
    _, _, layout, outputs = fresh
    service, documents = _setup(kb, layout)
    source = _add(kb, service, documents, "notes.txt", b"Shelf note about the lantern.\n")["source_ref"]
    backup, recovery = outputs / "archive", outputs / "Recovered"
    _ok(kb("backup", backup, service=service))
    path = service / "publication.sqlite"
    add_newer_step(path)
    newer = committed(path)

    _refused_newer(capsys, service, "backup", outputs / "second")
    assert not (outputs / "second").exists()

    restored = _ok(kb("restore", backup, recovery))["data"]
    monkeypatch.setenv("COGNIA_HOME", restored["service_root"])
    assert _ok(kb("rebind"))["data"]["rebound"] is True
    _find(kb, None, "lantern", source)
    added = _add(kb, None, recovery / "documents", "orchid.txt", b"Shelf note about the orchid.\n")
    _find(kb, None, "orchid", added["source_ref"])
    assert committed(path) == newer
