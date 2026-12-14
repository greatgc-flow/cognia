"""IMP-7 composition with real SQLite files in the M2 private fixture."""

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.domain.capture import Capture
from cognia.storage import publish
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.namespace import open_namespace
from cognia.storage.registered_roots import RegisteredRoots

from .test_capture import _counts, _request, _service


@pytest.fixture
def layout(publication_root):
    private = publication_root / "service"
    imports = publication_root / "imports"
    for path in (private, imports):
        path.mkdir(mode=0o700)
    (imports / ".cognia-root").write_bytes(b"fixture")
    return private, imports


def _open(layout, *, legacy=None, extra=()):
    private, imports = layout
    return open_namespace(
        "fixture", authorities=(("fixture", private / "publication.sqlite"), *extra),
        import_roots={("fixture", "fixture"): imports}, legacy_capture=legacy,
    )


def _forbid_sqlite(monkeypatch):
    monkeypatch.setattr(sqlite3, "connect", Mock(side_effect=AssertionError("SQLite opened")))


def test_imp7_fresh_namespace_opens_one_private_authority(layout):
    private, imports = layout
    with _open(layout) as owner:
        with owner.connect("authority") as db:
            assert Path(db.execute("PRAGMA database_list").fetchone()[2]).samefile(
                private / "publication.sqlite"
            )
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert db.execute("PRAGMA synchronous").fetchone() == (2,)
            assert db.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall() == [
                (version, digest) for version, digest, _ in MIGRATIONS
            ]
            for table in ("publication_pointer", "capture_receipt", "outbox"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert list(private.rglob("*.sqlite")) == [private / "publication.sqlite"]
    assert list(imports.iterdir()) == [imports / ".cognia-root"]


def test_imp7_populated_upgrade_preserves_authority_state(layout):
    private, imports = layout
    legacy = imports / "capture.sqlite"
    (imports / "a.md").write_bytes(b"before")
    capture, _, ctx = _service(legacy, imports)
    source = capture.execute(_request(), ctx)["data"]["source_ref"]
    original = legacy.read_bytes()
    with closing(sqlite3.connect(private / "publication.sqlite")) as db:
        migrate(db, MIGRATIONS[:5])
        db.execute("INSERT INTO publication_quarantine VALUES ('fixture', 'kept', 9)")
        db.commit()

    for upgrade in (legacy, None):
        with _open(layout, legacy=upgrade) as owner:
            version = owner.capture.resolve_source(ctx, source)
            assert owner.capture.get(ctx, version.raw_ref, None) == b"before"
            with owner.connect("authority") as db:
                assert db.execute("SELECT * FROM publication_quarantine").fetchall() == [
                    ("fixture", "kept", 9)
                ]
                assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert legacy.read_bytes() == original
    assert _counts(private / "publication.sqlite") == (1, 1, 1, 1, 1)


def test_imp7_rejects_second_authority_before_open(layout, monkeypatch):
    private, _ = layout
    second = private.parent / "second"
    second.mkdir(mode=0o700)
    _forbid_sqlite(monkeypatch)
    with pytest.raises(NotFound):
        with _open(layout, extra=(("fixture", second / "publication.sqlite"),)):
            pytest.fail("duplicate registration accepted")
    assert not any(private.iterdir()) and not any(second.iterdir())


@pytest.mark.parametrize("case", ["same", "inside", "contains", "unqualified"])
def test_imp7_rejects_incompatible_storage_before_open(layout, monkeypatch, case):
    private, imports = layout
    if case == "unqualified":
        monkeypatch.setattr(publish, "_private", lambda path, **kw: path != private)
    target = {"same": imports, "inside": imports / "nested", "contains": imports.parent}.get(
        case, private
    )
    _forbid_sqlite(monkeypatch)
    with pytest.raises(NotFound):
        with _open((target, imports)):
            pytest.fail("incompatible root accepted")
    assert list(imports.iterdir()) == [imports / ".cognia-root"]


def test_imp7_classifies_release_db_purposes_and_rejects_unknown(layout, monkeypatch):
    with _open(layout) as owner:
        assert owner.purposes[publish._STATE] == "authority"
        assert owner.purposes[publish._LEXICAL] == "projection"
        assert owner.purposes["capture.sqlite"] == "legacy_capture"
        assert all(owner.purposes.values())
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with owner.connect("unclassified"):
                pytest.fail("unknown purpose accepted")


def test_imp7_owner_lock_fences_competing_startup_and_expired_capture(layout, monkeypatch):
    from cognia.contracts.ports import CaptureContext

    ctx = CaptureContext("actor-1", "fixture", ("engineering",), "M1")
    with _open(layout) as owner:
        store = owner.capture
        with store.unit_of_work(ctx) as unit:
            assert unit.lookup_idempotency(("actor-1", "fixture", "capture"), "missing") is None
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with _open(layout):
                pytest.fail("concurrent owner accepted")
    with pytest.raises(NotFound):
        with store.unit_of_work(ctx):
            pytest.fail("expired capture factory opened")


def test_imp7_replays_100_historical_capture_receipts(layout):
    private, imports = layout
    legacy = imports / "capture.sqlite"
    capture, _, ctx = _service(legacy, imports)
    receipts = []
    for index in range(100):
        (imports / "a.md").write_bytes(str(index).encode())
        request = _request(key=f"idem-{index}")
        receipts.append((request, capture.execute(request, ctx)["data"]))
    assert _counts(legacy) == (100, 1, 100, 100, 100)
    with _open(layout, legacy=legacy):
        pass
    with _open(layout) as owner:
        reader = RegisteredRoots({("fixture", "fixture"): imports})
        replay = Capture(owner.capture, owner.capture, reader.read)
        for index, (request, expected) in enumerate(receipts):
            assert replay.execute(request, ctx)["data"] == expected
            version = owner.capture.resolve_source(ctx, expected["source_ref"])
            assert owner.capture.get(ctx, version.raw_ref, None) == str(index).encode()
    assert _counts(private / "publication.sqlite") == (100, 1, 100, 100, 100)


def _interrupt_manifest_write(owner):
    with pytest.raises(InterruptedError):
        with owner.connect("authority") as db:
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            db.execute("BEGIN IMMEDIATE")
            assert db.execute("UPDATE publication_generation SET manifest = '{}'").rowcount == 1
            raise InterruptedError("before commit")


def test_imp7_100_controlled_restarts_preserve_complete_active_manifests(layout):
    private, _ = layout
    views = {"wiki.md": b"body", "dense.bin": b"vector"}
    with _open(layout) as owner:
        staged = publish.Publisher._staged(private, "a" * 32, create=True)
        lexical = staged.lexical_path
        with closing(sqlite3.connect(lexical)) as index:
            index.execute("CREATE TABLE terms (term TEXT)")
        for name, body in views.items():
            lexical.with_name(name).write_bytes(body)
        manifest = {
            "source": {"namespace": "fixture", "kind": "source_version", "id": "s", "revision": 1},
            "lexical_hash": sha256(lexical.read_bytes()).hexdigest(),
            "files": {name: [sha256(body).hexdigest(), len(body)] for name, body in views.items()},
        }
        with owner.connect("authority") as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO publication_generation VALUES ('fixture', ?, 1, 1, 1, 1, ?)",
                       (lexical.parent.name, json.dumps(manifest)))
            db.execute("INSERT INTO publication_pointer VALUES ('fixture', ?)", (lexical.parent.name,))
            db.commit()
        _interrupt_manifest_write(owner)

    for restart in range(1, 101):
        with _open(layout) as owner:
            with owner.connect("authority") as db:
                rows = db.execute(
                    "SELECT generation, manifest FROM publication_pointer "
                    "JOIN publication_generation USING (namespace, generation) WHERE namespace='fixture'"
                ).fetchall()
                assert rows == [(lexical.parent.name, json.dumps(manifest))]
                assert sha256(lexical.read_bytes()).hexdigest() == manifest["lexical_hash"]
                for name, body in views.items():
                    assert lexical.with_name(name).read_bytes() == body
            if restart < 100:
                _interrupt_manifest_write(owner)


@pytest.mark.skipif(os.name != "nt", reason="Windows NTFS ownership qualification")
def test_imp7_windows_qualifies_service_owner_and_rejects_foreign_writer(layout, monkeypatch):
    private, imports = layout
    with _open(layout) as owner:
        with owner.connect("authority") as db:
            assert db.execute("SELECT 1").fetchone() == (1,)
    # Grant BUILTIN\Users only add-file on an empty disposable sibling.
    foreign = private.parent / "foreign"
    foreign.mkdir()
    assert publish._private(foreign, directory=True)
    sid = "*S-1-5-32-545"
    acl = [str(Path(os.environ["SystemRoot"]) / "System32/icacls.exe"), str(foreign)]
    subprocess.run([*acl, "/grant", f"{sid}:(WD)"], check=True)
    try:
        assert not publish._private(foreign, directory=True)
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with _open((foreign, imports)):
                pytest.fail("foreign writer accepted")
        assert not any(foreign.iterdir())
    finally:
        subprocess.run([*acl, "/remove:g", sid], check=True)
