"""Fail closed on unknown publication ownership or mutation rights."""

import os
import stat
from collections.abc import Iterable
from pathlib import Path

from cognia.storage.faults import storage_fault


def _trusted_acl(
    owner: str, trusted: set[str], entries: Iterable[tuple[int, int, int, str]],
    *, ancestor: bool = False,
) -> bool:
    if owner not in trusted:
        return False
    # Read, execute, read attributes/EA, READ_CONTROL, SYNCHRONIZE and generic equivalents.
    allowed = 0xA01200A9
    if ancestor:
        # Above the private parent, new siblings are harmless. Never grant
        # DELETE_CHILD, DELETE, attribute changes or security descriptor writes.
        allowed |= 0x06
    for kind, flags, mask, sid in entries:
        if kind not in (0, 1):
            return False
        # OWNER RIGHTS refers to the object owner, already verified above.
        # Inherited allow ACEs are just as effective as explicit grants.
        if kind == 1 or sid in trusted or sid == "S-1-3-4":
            continue
        # CREATOR OWNER on children denotes their creator in this protected directory.
        if sid == "S-1-3-0" and flags & 8:
            continue
        # Each existing descendant is checked separately. Only within the
        # private subtree must grants for future children also be safe.
        if ancestor and flags & 8:
            continue
        if mask & ~allowed:
            return False
    return True


def _windows_private(path: Path, *, ancestor: bool) -> bool:
    import ctypes as c
    from ctypes import wintypes as w

    from cognia.storage import _win32

    # Libraries, argtypes and the process SID are built once; the ACL is read every call.
    adv = _win32.advapi32()
    kernel = _win32.kernel32()
    sid_string = _win32.sid_string
    ptr = c.c_void_p
    try:
        service = _win32.process_sid()
    except _win32.TokenUnavailable:
        return False
    trusted = {
        service,
        "S-1-5-18",  # Local System
        "S-1-5-32-544",  # BUILTIN\Administrators
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
    }
    owner, acl, descriptor = ptr(), ptr(), ptr()
    # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    status = adv.GetNamedSecurityInfoW(str(path), 1, 5, c.byref(owner), None, c.byref(acl),
                                      None, c.byref(descriptor))
    try:
        if status:
            error = c.WinError(status)
            if storage_fault(error):
                raise error
            return False
        if not acl.value or not adv.IsValidAcl(acl):
            return False
        entries = []
        count = w.WORD.from_address(acl.value + 4).value
        for index in range(count):
            ace = ptr()
            if not adv.GetAce(acl, index, c.byref(ace)) or not ace.value:
                return False
            kind, flags = (c.c_ubyte * 2).from_address(ace.value)
            if kind not in (0, 1):
                return False
            mask = w.DWORD.from_address(ace.value + 4).value
            entries.append((kind, flags, mask, sid_string(ace.value + 8)))
        return _trusted_acl(sid_string(owner.value), trusted, entries, ancestor=ancestor)
    finally:
        if descriptor.value:
            kernel.LocalFree(descriptor)


def _private(path: Path, *, directory: bool, ancestor: bool = False) -> bool:
    if os.name == "nt":
        return _windows_private(path, ancestor=ancestor)
    if os.name != "posix":
        return False
    info = path.lstat()
    if info.st_uid not in (0, os.geteuid()) or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return False
    if directory:
        # A default ACL can grant more than the directory's own effective mask.
        return hasattr(os, "listxattr") and "system.posix_acl_default" not in os.listxattr(path)
    return True
