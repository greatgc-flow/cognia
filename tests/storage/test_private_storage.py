"""M2 publication namespace and SQLite concurrency controls."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.storage import publish


def _invented_pkg(monkeypatch) -> Path:
    """Stand an invented workspace folder in for the checkout's, outside any user profile."""
    from . import conftest

    pkg = Path(Path(__file__).resolve().anchor) / "example" / "_pkg"
    monkeypatch.setattr(conftest, "_CHECKOUT_PKG", pkg)
    return pkg


@pytest.mark.parametrize("layout", ["clone", "worktree", "export"])
def test_m2_fixture_boundary_is_the_checkout_pkg(tmp_path, layout):
    from . import conftest

    clone = tmp_path / "workspace" / "cognia"
    root = clone / ".worktrees" / "lane" if layout == "worktree" else clone
    root.mkdir(parents=True)
    if layout == "clone":
        (root / ".git").mkdir()
    elif layout == "worktree":
        gitdir = clone / ".git" / "worktrees" / "lane"
        gitdir.mkdir(parents=True)
        (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
        (root / ".git").write_text(f"gitdir: {gitdir.as_posix()}\n", encoding="utf-8")
    expected = None if layout == "export" else (tmp_path / "workspace" / "_pkg").resolve()
    found = conftest._checkout_pkg(root)
    assert (found and found.resolve()) == expected


@pytest.mark.parametrize("case", ["empty", "relative", "traversal", "profile", "alias", "acl"])
def test_m2_fixture_rejects_before_mutation(monkeypatch, request, case):
    if os.name != "nt" and case == "acl":
        pytest.skip("Windows override ACL")
    base = _invented_pkg(monkeypatch) / "tmp" if os.name == "nt" else Path("/private")
    profile = base / "profile"
    overrides = {
        "empty": "", "relative": "relative", "traversal": str(base / ".." / "storage"),
        "profile": str(profile / "private"),
    }
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", overrides.get(case, str(base)))
    monkeypatch.setattr(Path, "home", lambda: profile)
    monkeypatch.setattr(publish, "_managed", Mock())
    if case == "alias":
        monkeypatch.setattr(Path, "resolve", lambda self, **kw: profile)
    mkdir = Mock(side_effect=AssertionError("unexpected creation"))
    monkeypatch.setattr(Path, "mkdir", mkdir)
    private = Mock(return_value=False)
    monkeypatch.setattr(publish, "_private", private)
    try:
        with pytest.raises(NotFound if case == "acl" else ValueError):
            request.getfixturevalue("publication_root")
    except pytest.skip.Exception:
        pytest.fail("Configured root rejection skipped")
    mkdir.assert_not_called()
    if case == "acl":
        private.assert_called_once()
    else:
        private.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Windows workspace boundary")
def test_m2_fixture_rejects_outside_pkg(monkeypatch, request):
    outside = _invented_pkg(monkeypatch).parent / "other"
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(outside))
    mkdir = Mock(side_effect=AssertionError("unexpected creation"))
    monkeypatch.setattr(Path, "mkdir", mkdir)
    monkeypatch.setattr(publish, "_managed", Mock(side_effect=AssertionError("unexpected probe")))
    with pytest.raises(ValueError):
        request.getfixturevalue("publication_root")
    mkdir.assert_not_called()


@pytest.mark.parametrize("reject", [False, True])
def test_m2_fixture_preserves_override_and_siblings(monkeypatch, reject):
    import shutil
    from . import conftest

    base = _invented_pkg(monkeypatch) / "tmp/private" if os.name == "nt" else Path("/private")
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(base))
    monkeypatch.setattr(Path, "resolve", lambda self, **kw: self)
    monkeypatch.setattr(publish, "_managed", Mock())
    monkeypatch.setattr(publish, "_private", lambda path, **kw: not (reject and path.name == "registered"))
    identity = Path(__file__).parent.stat()
    monkeypatch.setattr(Path, "lstat", lambda self: identity)
    created = []
    monkeypatch.setattr(Path, "mkdir", lambda self, **kw: created.append(self))
    remove = Mock()
    monkeypatch.setattr(shutil, "rmtree", remove)

    if os.name == "nt":
        assert conftest._private_base() == base
    if reject:
        with pytest.raises(NotFound):
            with conftest._fixture_cycle(base):
                pytest.fail("qualification accepted")
    else:
        with conftest._fixture_cycle(base) as registered:
            assert registered == created[1]
    parent, root = created
    assert parent.parent == base and parent.name.startswith(".cognia-test-")
    assert root == parent / "registered"
    remove.assert_called_once_with(parent)


@pytest.mark.skipif(os.name != "nt", reason="Windows profile boundary")
def test_m2_fixture_default_and_local_override(monkeypatch):
    from . import conftest

    home = Path("C:/example")
    local = home / "AppData/Local"
    base = local / "cognia-tests"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(Path, "resolve", lambda self, **kw: self)
    monkeypatch.setattr(publish, "_managed", Mock())
    monkeypatch.setattr(publish, "_private", Mock(return_value=True))
    monkeypatch.delenv("COGNIA_TEST_PRIVATE_ROOT", raising=False)
    monkeypatch.setattr(Path, "mkdir", Mock())
    try:
        assert conftest._private_base() == base
    except pytest.skip.Exception:
        pytest.fail("Default root skipped")
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(base / "custom"))
    assert conftest._private_base() == base / "custom"
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(local / "other"))
    with pytest.raises(ValueError):
        conftest._private_base()


@pytest.mark.parametrize("layout", ["standalone", "worktree"])
@pytest.mark.parametrize("case", ["unset", "outside", "inside", "redirected", "repo", "worktrees"])
def test_m2_posix_fixture_requires_private_root_inside_pkg(monkeypatch, layout, case):
    import tempfile
    from types import SimpleNamespace
    from . import conftest

    workspace = Path(__file__).resolve().anchor
    repo = Path(workspace) / "workspace" / "cognia"
    worktrees = repo / ".worktrees"
    checkout = repo if layout == "standalone" else worktrees / "lane"
    common = repo / ".git"
    gitdir = common / "worktrees/lane"
    metadata = {
        worktrees / "lane/.git": f"gitdir: {gitdir}\n",
        gitdir / "commondir": "../..\n",
    } if layout == "worktree" else {}
    monkeypatch.setattr(Path, "is_dir", lambda self: self == common)
    monkeypatch.setattr(Path, "read_text", lambda self, **kw: metadata[self])
    roots = {"outside": repo, "repo": repo / "_pkg", "worktrees": worktrees / "_pkg"}
    base = roots.get(case, repo.parent / "_pkg") / "private"
    monkeypatch.setattr(conftest, "__file__", str(checkout / "tests/storage/conftest.py"))
    monkeypatch.setattr(conftest, "os", SimpleNamespace(name="posix", environ=os.environ))
    monkeypatch.setattr(tempfile, "gettempdir", Mock(side_effect=AssertionError("temp discovery")))
    monkeypatch.setattr(Path, "resolve", lambda self, **kw:
                        repo if case == "redirected" and self == base else Path(os.path.abspath(self)))
    monkeypatch.setattr(publish, "_managed", Mock())
    qualify = Mock()
    monkeypatch.setattr(publish, "_qualify", qualify)
    if case == "unset":
        monkeypatch.delenv("COGNIA_TEST_PRIVATE_ROOT", raising=False)
        with pytest.raises(pytest.skip.Exception, match="COGNIA_TEST_PRIVATE_ROOT"):
            conftest._private_base()
        return
    monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(base))
    if case == "inside":
        assert conftest._private_base() == base
        qualify.assert_called_with(base, directory=True)
    else:
        with pytest.raises(ValueError):
            conftest._private_base()
        qualify.assert_not_called()


def test_m2_fixture_cycle_leaves_no_residue(publication_root):
    from . import conftest

    run = publication_root.parent.parent
    assert run.name.startswith("run-")
    before = set(run.iterdir())
    with conftest._fixture_cycle(run) as root:
        (root / "payload").write_bytes(b"fixture")
    assert not root.parent.exists()
    assert set(run.iterdir()) == before


def test_m2_fixture_session_refuses_residue(monkeypatch):
    from . import conftest

    base = Path("synthetic")
    identity = Path(__file__).stat()
    monkeypatch.setattr(Path, "mkdir", Mock())
    monkeypatch.setattr(Path, "lstat", lambda self: identity)
    monkeypatch.setattr(Path, "resolve", lambda self, **kw: self)
    monkeypatch.setattr(publish, "_qualify_tree", Mock())
    remove = Mock(side_effect=OSError("not empty"))
    monkeypatch.setattr(Path, "rmdir", remove)
    monkeypatch.setattr(conftest, "_run_lock", lambda path: closing(Mock()))
    with pytest.raises(OSError, match="not empty"):
        with conftest._run_directory(base) as run:
            assert run.parent == base and run.name.startswith("run-")
    remove.assert_called_once()


def test_m2_fixture_reports_stale_runs_without_cleanup(monkeypatch, request):
    from contextlib import contextmanager, nullcontext
    from . import conftest

    base = Path("synthetic")
    old = base / ("run-" + "b" * 32)
    identity = Path(__file__).parent.lstat()
    monkeypatch.setattr(conftest, "_private_base", lambda: base)
    monkeypatch.setattr(conftest, "_run_directory", lambda path: nullcontext())
    monkeypatch.setattr(Path, "iterdir", lambda self: iter([old]))
    monkeypatch.setattr(Path, "lstat", lambda self: identity)
    clock = Mock()
    clock.time.return_value = identity.st_mtime + 172800
    monkeypatch.setattr(conftest, "time", clock)
    monkeypatch.setattr(conftest, "_owned", lambda path: True)
    monkeypatch.setattr(conftest, "_active", lambda path: False)
    cleanup = Mock()
    monkeypatch.setattr(conftest, "_cleanup", cleanup)
    session = contextmanager(conftest._publication_run.__wrapped__)
    with pytest.warns(pytest.PytestWarning, match="1 stale") as reports:
        with session(request):
            pass
    cleanup.assert_not_called()
    assert str(old) in str(reports[0].message)


def test_m2_stale_warning_excludes_recent_foreign_unrelated_and_active(publication_root, monkeypatch):
    import time
    from . import conftest

    base = publication_root
    old, recent, foreign, active = [base / ("run-" + digit * 32) for digit in "abcd"]
    unrelated = base / "unrelated"
    entries = {old, recent, foreign, active, unrelated}
    for path in entries:
        path.mkdir(mode=0o700)
        (path / "payload").write_bytes(b"preserve")
    now = time.time() + 172800
    os.utime(recent, (now, now))
    monkeypatch.setattr(conftest, "_owned", lambda path: path != foreign)
    with conftest._run_lock(active):
        identities = {path: path.lstat() for path in entries}
        with pytest.warns(pytest.PytestWarning) as reports:
            conftest._report_stale(base, now=now)
        assert [str(report.message) for report in reports] == [
            f"1 stale private storage runs preserved: {old}"
        ]
        assert (active / ".cognia-lock").exists()
        for path, identity in identities.items():
            assert os.path.samestat(identity, path.lstat())
            assert (path / "payload").read_bytes() == b"preserve"


def test_m2_fixture_reports_and_preserves_old_unmarked_run(monkeypatch, request):
    import time
    from contextlib import contextmanager
    from . import conftest

    with conftest._fixture_cycle(conftest._private_base()) as base:
        old = base / ("run-" + "a" * 32)
        old.mkdir(mode=0o700)
        payload = old / "payload"
        payload.write_bytes(b"preserve")
        past = time.time() - 172800
        os.utime(old, (past, past))
        identity = old.lstat()
        monkeypatch.setenv("COGNIA_TEST_PRIVATE_ROOT", str(base))
        session = contextmanager(conftest._publication_run.__wrapped__)
        with pytest.warns(pytest.PytestWarning, match="1 stale") as reports:
            with session(request) as run:
                assert run.parent == base
                assert old.is_dir()
        assert str(old) in str(reports[0].message)
        assert os.path.samestat(identity, old.lstat())
        assert payload.read_bytes() == b"preserve"
        assert list(base.iterdir()) == [old]


@pytest.mark.parametrize("case", ["outside", "replaced", "owned"])
def test_m2_fixture_cleanup_checks_location_and_identity(monkeypatch, case):
    import shutil
    from . import conftest

    # Use existing identities as stand-ins. No real deletion is permitted.
    parent = Path(__file__).resolve().parent
    base = parent.parent.parent if case == "outside" else parent.parent
    created = base.stat() if case == "replaced" else parent.stat()
    remove = Mock()
    monkeypatch.setattr(shutil, "rmtree", remove)
    if case == "owned":
        conftest._cleanup(base, parent, created)
        remove.assert_called_once_with(parent)
    else:
        with pytest.raises(RuntimeError, match="Refusing cleanup"):
            conftest._cleanup(base, parent, created)
        remove.assert_not_called()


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
