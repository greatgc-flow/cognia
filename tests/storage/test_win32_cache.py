"""WINAPI: ctypes set-up once per process; the ACL is still read on every call (R8, S4)."""

import ctypes
import os
from pathlib import Path

import pytest

from cognia.storage import _ownership

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows ctypes set-up")


def _count_windll(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    built: list[str] = []
    real = ctypes.WinDLL

    def counting(name, *args, **kwargs):
        built.append(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(ctypes, "WinDLL", counting)
    return built


def test_private_builds_no_dll_after_warmup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ownership._private(tmp_path, directory=True)
    built = _count_windll(monkeypatch)
    for _ in range(100):
        _ownership._private(tmp_path, directory=True)
    assert len(built) == 0


def test_process_sid_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.storage import _win32

    first = _win32.process_sid()
    assert first.startswith("S-1-")
    assert _win32.kernel32() is _win32.kernel32()
    assert _win32.advapi32() is _win32.advapi32()
    built = _count_windll(monkeypatch)
    assert {_win32.process_sid() for _ in range(100)} == {first}
    assert len(built) == 0


def test_private_reads_acl_each_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    verdict = [True]

    def judged(owner, trusted, entries, *, ancestor=False):
        calls.append(owner)
        return verdict[0]

    monkeypatch.setattr(_ownership, "_trusted_acl", judged)
    for _ in range(5):
        assert _ownership._private(tmp_path, directory=True) is True
    assert len(calls) == 5
    verdict[0] = False
    assert _ownership._private(tmp_path, directory=True) is False
    assert len(calls) == 6
