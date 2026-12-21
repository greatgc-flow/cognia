import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from cognia.application import portable
from cognia.application import snapshot
from cognia.storage import backup, deny, publish
from tests.storage.test_deny import _CTX, FakeLedger, _connect, _revocation, _seed

_DB = "authority.sqlite3"
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_TRUSTED = lambda: {"trusted": True, "watermark": 0}  # noqa: E731


def _authority(root: Path, *, db_name: str = _DB) -> tuple[Path, FakeLedger]:
    """Seed a SQLite authority with one applied revocation (one deny_event, suppression, purge_intent)."""
    root.mkdir(parents=True, exist_ok=True)
    path = root / db_name
    _seed(path)
    ledger = FakeLedger()
    entry = _revocation(ledger)
    deny.apply_revocation(_CTX, entry, ledger=ledger, connect=lambda: _connect(path))
    return path, ledger


def _inventory(path: Path, tmp_path: Path) -> tuple[dict, dict]:
    copy = tmp_path / "backup-copy.sqlite3"
    copy.unlink(missing_ok=True)
    with closing(_connect(path)) as source:
        inventory = snapshot.build_sqlite_backup_inventory(
            source=source, destination_path=copy, object_id="authority",
            schema_version=1, config_version=1, revocation_watermark=0,
        )
    return inventory, {"authority": copy.read_bytes()}


def _rehearse(tmp_path, source_root, target_root, *, read_ledger=_TRUSTED, ledger=None):
    path = source_root / _DB
    inventory, objects = _inventory(path, tmp_path)
    return portable.rehearse_relocation(
        _CTX, source_root=source_root, target_root=target_root, db_name=_DB,
        inventory=inventory, objects=objects, read_ledger=read_ledger,
        deny_ledger=ledger if ledger is not None else FakeLedger(),
    )


def _identifiers(path: Path) -> dict[str, set]:
    with closing(_connect(path)) as conn:
        return {
            "source_version": set(conn.execute("SELECT source_id, revision FROM source_version").fetchall()),
            "deny_event": set(conn.execute("SELECT event_id FROM deny_event").fetchall()),
            "ref_id": set(conn.execute("SELECT ref_id FROM deny_suppression").fetchall()),
            "purge_intent": set(conn.execute("SELECT event_id FROM purge_intent").fetchall()),
        }


def _pending(path: Path) -> int:
    with closing(_connect(path)) as conn:
        return conn.execute("SELECT count(*) FROM purge_intent WHERE state = 'pending'").fetchone()[0]


def _no_db(root: Path) -> bool:
    return list(root.glob("*.sqlite*")) == []


def test_at43_move(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    source, ledger = _authority(source_root)
    result = _rehearse(tmp_path, source_root, target_root, ledger=ledger)

    before, after = _identifiers(source), _identifiers(result.relocated_path)
    changed = sum(len(before[kind] ^ after[kind]) for kind in before)
    assert (result.relocated_path, result.activated, result.replayed_count) == (
        target_root / _DB, False, 0,
    )
    assert all(before[kind] for kind in before)
    assert (changed, after) == (0, before)


def test_portable_replays_ledger_event_missing_from_backup(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    source_root.mkdir()
    target_root.mkdir()
    source = source_root / _DB
    _seed(source)
    ledger = FakeLedger()
    entry = _revocation(ledger)
    assert _identifiers(source)["deny_event"] == set()

    result = _rehearse(tmp_path, source_root, target_root, ledger=ledger)

    after = _identifiers(result.relocated_path)
    assert result.replayed_count == 1
    assert result.preserved_ids == (entry.event_id,)
    assert after["deny_event"] == after["purge_intent"] == {(entry.event_id,)}
    assert _identifiers(source)["deny_event"] == set()


def test_portable_uses_default_authority_db(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    source, ledger = _authority(source_root, db_name=publish._STATE)
    inventory, objects = _inventory(source, tmp_path)

    result = portable.rehearse_relocation(
        _CTX, source_root=source_root, target_root=target_root,
        inventory=inventory, objects=objects, read_ledger=_TRUSTED, deny_ledger=ledger,
    )

    assert result.relocated_path == target_root / publish._STATE
    assert _identifiers(result.relocated_path) == _identifiers(source)


def test_portable_rejects_conflicting_target_ids(tmp_path, monkeypatch):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)
    replay = backup.replay_deny_ledger

    def replay_with_extra_revision(*args, **kwargs):
        receipts = replay(*args, **kwargs)
        with closing(_connect(target_root / _DB)) as conn:
            conn.execute(
                "INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) "
                "SELECT source_id, revision + 1, namespace, scope_ids, raw_hash "
                "FROM source_version WHERE source_id = 'source-b'"
            )
        return receipts

    monkeypatch.setattr(backup, "replay_deny_ledger", replay_with_extra_revision)
    with pytest.raises(ValueError, match="^CONFLICT$"):
        _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    assert _no_db(target_root)


def test_portable_lock(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)

    with portable.RootLock(target_root):
        with pytest.raises(ValueError, match="^ROOT_BUSY$"):
            with portable.RootLock(target_root):
                pass
        with pytest.raises(ValueError, match="^ROOT_BUSY$"):
            _rehearse(tmp_path, source_root, target_root, ledger=ledger)
        assert _no_db(target_root)

    result = _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    assert (result.activated, (target_root / _DB).is_file()) == (False, True)


@pytest.mark.parametrize(
    "db_name",
    ["C:x.sqlite3", r"\x.sqlite3", "a/b.sqlite3", "../escape.sqlite3", ".."],
)
def test_portable_escape_db_name(tmp_path, monkeypatch, db_name):
    def unexpected_probe(path):
        pytest.fail(f"Invalid database name reached filesystem validation for {path}")

    monkeypatch.setattr(portable, "_check_entry", unexpected_probe)
    with pytest.raises(ValueError, match="^ESCAPE_DENIED$"):
        portable.rehearse_relocation(
            _CTX, source_root=tmp_path / "root-a", target_root=tmp_path / "root-b", db_name=db_name,
            inventory={}, objects={}, read_ledger=_TRUSTED, deny_ledger=FakeLedger(),
        )


def test_portable_escape_dotdot_target(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    (tmp_path / "x").mkdir()
    _, ledger = _authority(source_root)
    with pytest.raises(ValueError, match="^ESCAPE_DENIED$"):
        _rehearse(tmp_path, source_root, tmp_path / "x" / ".." / "root-b", ledger=ledger)
    assert _no_db(target_root)


@pytest.mark.parametrize("mode", ["reparse", "symlink"])
def test_portable_escape_reparse_or_link(tmp_path, monkeypatch, mode):
    source_root, real_target = tmp_path / "root-a", tmp_path / "root-b"
    real_target.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    _, ledger = _authority(source_root)

    if mode == "symlink":
        link = tmp_path / "junction-b"
        try:
            os.symlink(real_target, link, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable on this platform")
        target_root = link
    else:
        target_root = real_target
        wanted = os.path.normcase(os.path.abspath(target_root))
        real_lstat = os.lstat

        class _ReparseStat:
            def __init__(self, base):
                self._base = base

            def __getattr__(self, name):
                return getattr(self._base, name)

            @property
            def st_file_attributes(self):
                return _REPARSE

        def fake_lstat(path, *args, **kwargs):
            result = real_lstat(path, *args, **kwargs)
            if os.path.normcase(os.path.abspath(os.fspath(path))) == wanted:
                return _ReparseStat(result)
            return result

        monkeypatch.setattr(os, "lstat", fake_lstat)

    with pytest.raises(ValueError, match="^ESCAPE_DENIED$"):
        _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    assert _no_db(real_target) and list(outside.iterdir()) == []


@pytest.mark.parametrize("ledger_value", [None, {"trusted": False}])
def test_mfx26_portable(tmp_path, ledger_value):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)
    with pytest.raises(ValueError, match="^QUARANTINED$"):
        _rehearse(tmp_path, source_root, target_root, ledger=ledger, read_ledger=lambda: ledger_value)
    assert _no_db(target_root)


def test_mfx37_purge_intent_preserved(tmp_path):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    source, ledger = _authority(source_root)
    assert _pending(source) == 1
    result = _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    assert (_pending(result.relocated_path), result.pending_purges) == (1, 1)


def test_mfx37_replay_failure_rolls_back(tmp_path, monkeypatch):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)

    def failing_replay(*args, **kwargs):
        raise RuntimeError("synthetic replay failure")

    monkeypatch.setattr(backup, "replay_deny_ledger", failing_replay)
    with pytest.raises(RuntimeError, match="^synthetic replay failure$"):
        _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    assert _no_db(target_root)


@pytest.mark.parametrize("mode", ["existing_lock", "absent_lock", "wal"])
def test_o4_doctor_healthy_relocated_root(tmp_path, mode):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)
    result = _rehearse(tmp_path, source_root, target_root, ledger=ledger)
    if mode == "absent_lock":
        (target_root / ".portable.lock").unlink()
    if mode == "wal":
        with closing(sqlite3.connect(result.relocated_path)) as conn:
            assert conn.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        assert not Path(f"{result.relocated_path}-wal").exists()
        assert not Path(f"{result.relocated_path}-shm").exists()
    before = result.relocated_path.read_bytes()
    entries_before = {path.relative_to(target_root) for path in target_root.rglob("*")}

    report = portable.doctor_root(_CTX, root=target_root, db_name=_DB)

    assert (report.healthy, report.lock_available, report.db_present, report.integrity_ok) == (
        True, True, True, True,
    )
    assert (report.policy_epoch, report.pending_purges, report.issues) == (result.policy_epoch, 1, ())
    assert result.relocated_path.read_bytes() == before
    assert {path.relative_to(target_root) for path in target_root.rglob("*")} == entries_before


def test_o4_doctor_detects_lock_and_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with portable.RootLock(root):
        report = portable.doctor_root(_CTX, root=root, db_name=_DB)
    assert (report.healthy, report.lock_available, report.issues) == (False, False, ("ROOT_BUSY",))
    report = portable.doctor_root(_CTX, root=root, db_name="../x.sqlite3")
    assert (report.healthy, report.issues) == (False, ("ESCAPE_DENIED",))
    link = tmp_path / "linked-root"
    try:
        if os.name == "nt":
            subprocess.run(
                [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", "mklink", "/J", str(link), str(root)],
                check=True, capture_output=True,
            )
        else:
            link.symlink_to(root, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"could not create the directory junction or symlink: {exc}")
    report = portable.doctor_root(_CTX, root=link, db_name=_DB)
    assert (report.healthy, report.issues) == (False, ("ESCAPE_DENIED",))


def test_o4_doctor_detects_missing_and_corrupt_db(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)
    assert (report.healthy, report.db_present, report.issues) == (False, False, ("MISSING_DB",))
    (root / _DB).write_bytes(b"not sqlite")
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)
    assert (report.healthy, report.db_present, report.integrity_ok, report.issues) == (
        False, True, False, ("INTEGRITY_FAILED",),
    )
    empty_policy_root = tmp_path / "no-policy"
    empty_policy_root.mkdir()
    with closing(sqlite3.connect(empty_policy_root / _DB)) as conn:
        conn.execute("CREATE TABLE namespace_policy (namespace TEXT PRIMARY KEY, policy_epoch INTEGER)")
        conn.execute("CREATE TABLE purge_intent (state TEXT)")
        conn.execute("INSERT INTO namespace_policy VALUES (?, ?)", (_CTX.namespace, _CTX.policy_epoch))
        conn.execute("DELETE FROM namespace_policy WHERE namespace = ?", (_CTX.namespace,))
        conn.commit()
    report = portable.doctor_root(_CTX, root=empty_policy_root, db_name=_DB)
    assert (report.healthy, report.db_present, report.integrity_ok, report.issues) == (
        False, True, False, ("INTEGRITY_FAILED",),
    )


def test_o4_doctor_reports_lock_path_escape(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    check_entry = portable._check_entry

    def reject_lock(path):
        if path == root / ".portable.lock":
            raise ValueError("ESCAPE_DENIED")
        check_entry(path)

    monkeypatch.setattr(portable, "_check_entry", reject_lock)
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)

    assert report == portable.RootDoctorReport(root, False, False, False, False, None, 0, ("ESCAPE_DENIED",))


def test_o4_doctor_reports_nonexistent_root(tmp_path):
    root = tmp_path / "absent"
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)
    assert report == portable.RootDoctorReport(root, False, False, False, False, None, 0, ("MISSING_DB",))


def test_o4_doctor_reports_unreadable_lock(tmp_path):
    root = tmp_path / "root"
    (root / ".portable.lock").mkdir(parents=True)

    report = portable.doctor_root(_CTX, root=root, db_name=_DB)

    assert report.issues == ("UNREADABLE_ROOT",)


@pytest.mark.parametrize("entry", ["root", "sidecar"])
def test_o4_doctor_reports_unreadable_entry(tmp_path, monkeypatch, entry):
    root = tmp_path / "root"
    root.mkdir()
    (root / _DB).touch()
    unreadable = root if entry == "root" else root / f"{_DB}-journal"
    lstat = portable._lstat

    def fail_lstat(path):
        if path == unreadable:
            raise PermissionError("unreadable entry")
        return lstat(path)

    monkeypatch.setattr(portable, "_lstat", fail_lstat)
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)

    assert report.issues == ("UNREADABLE_ROOT",)


@pytest.mark.parametrize("message", ["x", "ROOT_BUSY"])
def test_o4_doctor_reports_unexpected_check_error(tmp_path, monkeypatch, message):
    root = tmp_path / "root"
    root.mkdir()
    (root / _DB).touch()
    check_entry = portable._check_entry

    def fail_sidecar_check(path):
        if path == root / f"{_DB}-journal":
            raise ValueError(message)
        check_entry(path)

    monkeypatch.setattr(portable, "_check_entry", fail_sidecar_check)
    report = portable.doctor_root(_CTX, root=root, db_name=_DB)

    assert report.issues == ("UNREADABLE_ROOT",)


def test_o4_read_only_sqlite_accepts_string_path(tmp_path):
    path = tmp_path / _DB
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA user_version = 42")

    with closing(portable._open_sqlite(str(path), read_only=True)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (42,)


def test_o4_doctor_reports_uncheckpointed_wal(tmp_path):
    root = tmp_path / "root"
    path, _ = _authority(root)
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint = 0")
        writer.execute("PRAGMA user_version = 1")
        assert Path(f"{path}-wal").stat().st_size > 0
        report = portable.doctor_root(_CTX, root=root, db_name=_DB)

    assert report == portable.RootDoctorReport(root, False, True, True, False, None, 0, ("INTEGRITY_FAILED",))
