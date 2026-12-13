"""M2 publication namespace and SQLite concurrency controls."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.storage import publish
from cognia.storage._ownership import _trusted_acl


@pytest.mark.parametrize("entry", [
    "ancestor", "root", "publication.sqlite", "publication.sqlite-journal",
    "publication.sqlite-wal", "publication.sqlite-shm", "unknown",
])
def test_m2_unqualified_namespace_never_opens_sqlite(tmp_path, monkeypatch, entry):
    root = tmp_path / "registered"
    root.mkdir()
    target = {"ancestor": tmp_path, "root": root, "unknown": root}.get(entry, root / entry)
    if target.parent == root:
        target.touch()

    def private(path, *, directory):
        if path == target and entry == "unknown":
            raise PermissionError("ACL unavailable")
        return path != target

    monkeypatch.setattr(publish, "_private", private, raising=False)
    connect = Mock(side_effect=NotFound("unexpected SQLite open"))
    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(NotFound):
        publish.Publisher._initialize(root)
    connect.assert_not_called()


def test_m2_native_sidecars_and_independent_commits(tmp_path, monkeypatch):
    root = tmp_path / "registered"
    root.mkdir()
    path = root / "publication.sqlite"
    checked = set()

    def private(candidate, *, directory):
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


def test_m2_rejects_insecure_projections_before_generation_creation(tmp_path, monkeypatch):
    projections = tmp_path / "projections"
    projections.mkdir()
    monkeypatch.setattr(publish, "_private", lambda path, *, directory: path != projections)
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
    assert not _trusted_acl("service", {"service"}, [(0, 0x10, mask, "other")])


def test_m2_acl_requires_known_owner_and_safe_inheritance():
    trusted = {"service"}
    assert _trusted_acl("service", trusted, [(0, 0, 0x1F01FF, "service"), (0, 0, 0x120089, "other")])
    assert not _trusted_acl("other", trusted, [])
    assert not _trusted_acl("service", trusted, [(0, 0x09, 2, "other")])
    assert not _trusted_acl("service", trusted, [(99, 0, 0, "other")])
