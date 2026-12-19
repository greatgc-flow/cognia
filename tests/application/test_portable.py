import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from cognia.application import portable
from cognia.application import snapshot
from cognia.storage import backup, deny
from tests.storage.test_deny import _CTX, FakeLedger, _connect, _revocation, _seed

_DB = "authority.sqlite3"
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_TRUSTED = lambda: {"trusted": True, "watermark": 0}  # noqa: E731


def _authority(root: Path) -> tuple[Path, FakeLedger]:
    """Seed a SQLite authority with one applied revocation (one deny_event, suppression, purge_intent)."""
    root.mkdir(parents=True, exist_ok=True)
    path = root / _DB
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


def _rehearse(tmp_path, source_root, target_root, *, read_ledger=_TRUSTED, ledger=None, db_name=_DB):
    path = source_root / _DB
    inventory, objects = _inventory(path, tmp_path)
    return portable.rehearse_relocation(
        _CTX, source_root=source_root, target_root=target_root, db_name=db_name,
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


@pytest.mark.parametrize("db_name", ["../escape.sqlite3", "nested/authority.sqlite3", ".."])
def test_portable_escape_db_name(tmp_path, db_name):
    source_root, target_root = tmp_path / "root-a", tmp_path / "root-b"
    target_root.mkdir()
    _, ledger = _authority(source_root)
    with pytest.raises(ValueError, match="^ESCAPE_DENIED$"):
        _rehearse(tmp_path, source_root, target_root, ledger=ledger, db_name=db_name)
    assert _no_db(target_root) and not (tmp_path / "escape.sqlite3").exists()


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
