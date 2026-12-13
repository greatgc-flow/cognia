"""M2 publication namespace and SQLite concurrency controls."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.storage import publish


@pytest.mark.parametrize("override", [False, True])
def test_m2_publication_fixture_uses_authorized_root(tmp_path, monkeypatch, request, override):
    expected = Path(__file__).resolve().parents[2] / ".tmp-private"
    if override:
        expected = tmp_path / "override"
        monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(expected))
    else:
        monkeypatch.delenv("COGNIA_TEST_PRIVATE_ROOT", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "profile")
    checked = []

    def stop_before_write(path, *, ancestor=False, **kwargs):
        if path in expected.parents and path != expected.parent:
            return True
        checked.append(path)
        return False

    monkeypatch.setattr(publish, "_private", stop_before_write)
    with pytest.raises(pytest.skip.Exception, match="private fixture root"):
        request.getfixturevalue("publication_root")
    assert checked == [expected.parent]
    assert not (tmp_path / "profile").exists()


def test_m2_fixture_preserves_override_and_siblings(tmp_path, monkeypatch, request):
    base = tmp_path / "override"
    sibling = base / "existing"
    sibling.mkdir(parents=True)
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(base))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "profile")

    def private(path, *, ancestor=False, **kwargs):
        return ancestor or path.is_relative_to(base)

    monkeypatch.setattr(publish, "_private", private)

    def verify_cleanup():
        assert list(base.iterdir()) == [sibling]

    request.addfinalizer(verify_cleanup)
    try:
        root = request.getfixturevalue("publication_root")
    except pytest.skip.Exception:
        pytest.fail("Qualified override rejected")
    assert root.is_dir() and root.parent.parent == base


@pytest.mark.parametrize("entry", [
    "ancestor", "root", "publication.sqlite", "publication.sqlite-journal",
    "publication.sqlite-wal", "publication.sqlite-shm", "unknown",
    "higher-replaceable", "higher-unavailable", "higher-indeterminate",
])
def test_m2_unqualified_namespace_never_opens_sqlite(tmp_path, monkeypatch, entry):
    root = tmp_path / "private" / "registered"
    root.mkdir(parents=True)
    target = {"ancestor": root.parent, "root": root, "unknown": root}.get(entry, root / entry)
    if entry.startswith("higher-"):
        target = tmp_path
    if target.parent == root:
        target.touch()

    def private(path, *, directory, **kwargs):
        if path == target and entry in ("unknown", "higher-unavailable"):
            raise PermissionError("ACL unavailable")
        if path == target and entry == "higher-indeterminate":
            return None
        return path != target

    monkeypatch.setattr(publish, "_private", private, raising=False)
    connect = Mock(side_effect=NotFound("unexpected SQLite open"))
    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(NotFound):
        publish.Publisher._initialize(root)
    connect.assert_not_called()


def test_m2_foreign_writable_marker_rejected_before_read(tmp_path, monkeypatch):
    from cognia.contracts.ports import AuthorityContext

    ctx = AuthorityContext("owner", "fixture", ("lab",), None, "owner", 7)
    marker = tmp_path / ".cognia-root"
    marker.write_bytes(b"registered")
    publisher = publish.Publisher(
        registered_roots={(ctx.namespace, "lab"): tmp_path}, root_id="lab",
        lease_guard=Mock(), current_epoch=Mock(), visible_refs=Mock(),
        visibility_guard=Mock(), now=Mock(),
    )
    monkeypatch.setattr(publish, "_private", lambda path, **kwargs: path != marker, raising=False)
    opened = Mock(wraps=publish._file)
    monkeypatch.setattr(publish, "_file", opened)
    with pytest.raises(NotFound):
        publisher.current(ctx)
    opened.assert_not_called()


def test_m2_native_sidecars_and_independent_commits(tmp_path, monkeypatch):
    root = tmp_path / "registered"
    root.mkdir()
    path = root / "publication.sqlite"
    checked = set()

    def private(candidate, *, directory, **kwargs):
        checked.add(candidate)
        return True

    monkeypatch.setattr(publish, "_private", private, raising=False)
    with publish._connect(path) as db:
        assert {root, *root.parents} <= checked
        assert db.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY)")
        assert (root / "publication.sqlite-journal").is_file()
        db.commit()
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        with closing(sqlite3.connect(path, isolation_level=None)) as peer:
            for i in range(100):
                peer.execute("INSERT INTO events VALUES (?)", (2 * i,))
                db.execute("INSERT INTO events VALUES (?)", (2 * i + 1,))
            for suffix in ("-wal", "-shm"):
                assert (root / (path.name + suffix)).is_file()
            assert list(tmp_path.iterdir()) == [root]
    with closing(sqlite3.connect(path)) as reader:
        assert reader.execute("SELECT id FROM events ORDER BY id").fetchall() == [(i,) for i in range(200)]


def test_m2_overlapping_writers_preserve_both_commits(publication_root):
    path = publication_root / "publication.sqlite"
    with publish._connect(path) as first:
        assert first.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        first.execute("CREATE TABLE events(id INTEGER PRIMARY KEY)")
        with publish._connect(path, create=False) as second:
            second.execute("PRAGMA busy_timeout=0")
            first.execute("BEGIN IMMEDIATE")
            first.execute("INSERT INTO events VALUES (1)")
            second.execute("BEGIN DEFERRED")
            with pytest.raises(sqlite3.OperationalError) as busy:
                second.execute("INSERT INTO events VALUES (2)")
            assert busy.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
            assert first.in_transaction and second.in_transaction
            # Release only after contention is observed. Retry in the same transaction.
            first.commit()
            second.execute("INSERT INTO events VALUES (2)")
            second.commit()
    with publish._connect(path, create=False) as reader:
        assert reader.execute("SELECT id FROM events ORDER BY id").fetchall() == [(1,), (2,)]


def test_m2_rejects_insecure_projections_before_generation_creation(tmp_path, monkeypatch):
    projections = tmp_path / "projections"
    projections.mkdir()
    monkeypatch.setattr(publish, "_private", lambda path, **kwargs: path != projections)
    with pytest.raises(NotFound):
        publish.Publisher._staged(tmp_path, "generation", create=True)
    assert list(projections.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership")
def test_m2_posix_rejects_foreign_owner(tmp_path, monkeypatch):
    if tmp_path.stat().st_uid == 0:
        pytest.skip("Root is a trusted owner")
    monkeypatch.setattr(os, "geteuid", lambda: tmp_path.stat().st_uid + 1)
    assert not publish._private(tmp_path, directory=True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode and ownership")
@pytest.mark.parametrize("mode", [0o702, 0o720, 0o1777])
def test_m2_posix_writable_directory_is_unqualified(tmp_path: Path, mode):
    tmp_path.chmod(mode)
    assert not publish._private(tmp_path, directory=True)


@pytest.mark.parametrize("mask", [2, 4, 0x40, 0x10000, 0x40000, 0x80000, 0x40000000, 0x10000000])
def test_m2_foreign_mutation_rights_rejected_even_when_inherited(mask):
    from cognia.storage._ownership import _trusted_acl

    assert not _trusted_acl("service", {"service"}, [(0, 0x10, mask, "other")])


def test_m2_acl_requires_known_owner_and_safe_inheritance():
    from cognia.storage._ownership import _trusted_acl

    trusted = {"service"}
    assert _trusted_acl("service", trusted, [(0, 0, 0x1F01FF, "service"), (0, 0, 0x120089, "other")])
    assert not _trusted_acl("other", trusted, [])
    assert not _trusted_acl("service", trusted, [(0, 0x09, 2, "other")])
    assert not _trusted_acl("service", trusted, [(99, 0, 0, "other")])


def test_m2_shared_ancestor_must_protect_existing_entries_and_itself():
    from cognia.storage._ownership import _trusted_acl

    def qualifies(mask):
        return _trusted_acl("service", {"service"}, [(0, 0, mask, "other")], ancestor=True)

    assert qualifies(0x1200AF)  # read and create siblings
    for mask in (0x40, 0x10000, 0x40000, 0x80000, 0x10000000, 0x40000000):
        assert not qualifies(mask)
