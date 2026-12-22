"""Windows ctypes set-up built once per process (libraries, argtypes, process SID)."""

import ctypes
import threading
from ctypes import wintypes
from typing import Any


class TokenUnavailable(OSError):
    """The process token user could not be read; callers fail closed."""


_lock = threading.Lock()
# Separate lock: reading the SID loads the libraries under _lock.
_lock_sid = threading.Lock()
_libraries: tuple[Any, Any] | None = None
_sid: str | None = None


def _build() -> tuple[Any, Any]:
    ptr = ctypes.c_void_p
    out = ctypes.POINTER(ptr)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.LocalFree.argtypes = [ptr]
    kernel.LocalFree.restype = ptr
    adv.ConvertSidToStringSidW.argtypes = [ptr, ctypes.POINTER(wintypes.LPWSTR)]
    adv.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ptr, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    adv.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, out, out, out, out, out,
    ]
    adv.GetAce.argtypes = [ptr, wintypes.DWORD, out]
    adv.IsValidAcl.argtypes = [ptr]
    return kernel, adv


def _loaded() -> tuple[Any, Any]:
    global _libraries
    libraries = _libraries
    if libraries is None:
        with _lock:
            if _libraries is None:
                _libraries = _build()
            libraries = _libraries
    return libraries


def kernel32() -> Any:
    return _loaded()[0]


def advapi32() -> Any:
    return _loaded()[1]


def sid_string(address: int | None) -> str:
    kernel, adv = _loaded()
    value = wintypes.LPWSTR()
    if not address or not adv.ConvertSidToStringSidW(address, ctypes.byref(value)):
        raise OSError("Unknown SID")
    try:
        if not value.value:
            raise OSError("Empty SID")
        return value.value
    finally:
        kernel.LocalFree(value)


def _read_process_sid() -> str:
    adv = advapi32()
    # GetCurrentProcessToken pseudo-handle, TokenUser. Maximum SID size is 68 bytes.
    token = ctypes.create_string_buffer(128)
    size = wintypes.DWORD()
    if not adv.GetTokenInformation(wintypes.HANDLE(-4), 1, token, len(token), ctypes.byref(size)):
        raise TokenUnavailable("TokenUser unavailable")
    return sid_string(ctypes.c_void_p.from_buffer(token).value)


def process_sid() -> str:
    """Return the process user SID; cached only after a successful read."""
    global _sid
    sid = _sid
    if sid is None:
        with _lock_sid:
            if _sid is None:
                _sid = _read_process_sid()
            sid = _sid
    return sid
