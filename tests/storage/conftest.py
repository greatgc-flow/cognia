import os
import re
import shutil
import stat
import time
import warnings
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from cognia.storage import publish


def _workspace_pkg(root: Path | None = None) -> Path:
    marker = (root or Path(__file__).absolute().parents[2]) / ".git"
    if marker.is_dir():
        common = marker
    else:
        pointer = marker.read_text(encoding="utf-8").rstrip("\r\n")
        if not pointer.startswith("gitdir: "):
            raise ValueError("Invalid worktree gitdir")
        gitdir = marker.parent / pointer.removeprefix("gitdir: ")
        target = (gitdir / "commondir").read_text(encoding="utf-8").rstrip("\r\n")
        common = (gitdir / target).resolve(strict=True)
        if common.name != ".git" or not common.is_dir():
            raise ValueError("Invalid Git common directory")
    return common.parent.parent / "_pkg"


def _checkout_pkg(root: Path | None = None) -> Path | None:
    try:
        return _workspace_pkg(root)
    except (OSError, ValueError):
        return None


# Read at import, before any test replaces Path methods. Without it only LOCALAPPDATA is accepted.
_CHECKOUT_PKG = _checkout_pkg()


def _private_base() -> Path:
    raw = os.environ.get("COGNIA_TEST_PRIVATE_ROOT")
    if os.name == "nt":
        local = Path(os.environ["LOCALAPPDATA"]) / "cognia-tests"
        base = local if raw is None else Path(raw)
        home = Path.home()
        if (not base.is_absolute() or ".." in base.parts
                or (raw is not None and os.path.normpath(raw) != raw.replace("/", os.sep))
                or (not base.is_relative_to(local) and (
                    _CHECKOUT_PKG is None
                    or not base.is_relative_to(_CHECKOUT_PKG)
                    or base.is_relative_to(home)))
                or any(part.endswith((" ", ".")) or ":" in part for part in base.parts[1:])):
            raise ValueError("Invalid Windows COGNIA_TEST_PRIVATE_ROOT")
    else:
        if raw is None:
            pytest.skip("Set COGNIA_TEST_PRIVATE_ROOT inside _pkg for POSIX storage tests")
        pkg = _workspace_pkg()
        base = Path(raw)
        if ".." in base.parts or pkg not in base.parents:
            raise ValueError("COGNIA_TEST_PRIVATE_ROOT must be inside _pkg")

    for path in reversed(base.parents):
        publish._managed(path, directory=True)
    if base.resolve() != base:
        raise ValueError("Redirected COGNIA_TEST_PRIVATE_ROOT")
    for path in reversed(base.parents):
        publish._qualify(path, directory=True, ancestor=True)
    if raw is None:
        base.mkdir(mode=0o700, exist_ok=True)
    publish._managed(base, directory=True)
    publish._qualify(base, directory=True)
    return base


def _check_identity(base: Path, parent: Path, created: os.stat_result) -> None:
    if (parent.parent != base or parent.resolve(strict=True) != parent
            or not os.path.samestat(created, parent.lstat())):
        raise RuntimeError("Refusing cleanup of a redirected or replaced fixture directory")


def _cleanup(base: Path, parent: Path, created: os.stat_result) -> None:
    _check_identity(base, parent, created)
    shutil.rmtree(parent)


def _owned(path: Path) -> bool:
    if os.name != "nt":
        return path.lstat().st_uid == os.geteuid()

    # Compare the owner SID with TokenUser. Trusted administrators need not be us.
    import ctypes as ct
    from ctypes import wintypes as win

    api = ct.WinDLL("advapi32", use_last_error=True)
    owner, descriptor = win.LPVOID(), win.LPVOID()
    error = api.GetNamedSecurityInfoW(
        win.LPCWSTR(str(path)), 1, 1, ct.byref(owner), None, None, None, ct.byref(descriptor)
    )
    if error:
        raise ct.WinError(error)
    try:
        token = win.HANDLE(-4)  # GetCurrentProcessToken pseudo-handle
        size = win.DWORD()
        api.GetTokenInformation(token, 1, None, 0, ct.byref(size))
        user = ct.create_string_buffer(size.value)
        if not api.GetTokenInformation(token, 1, user, size, ct.byref(size)):
            raise ct.WinError(ct.get_last_error())
        sid = win.LPVOID.from_buffer(user)
        return bool(owner and sid and api.EqualSid(owner, sid))
    finally:
        ct.windll.kernel32.LocalFree(descriptor)


def _lock(stream):
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def _run_lock(run: Path):
    marker = run / ".cognia-lock"
    with marker.open("xb") as stream:
        created = marker.lstat()
        try:
            _lock(stream)
            yield
        finally:
            stream.close()
            _check_identity(run, marker, created)
            marker.unlink()


def _active(run: Path) -> bool:
    try:
        with (run / ".cognia-lock").open("rb") as stream:
            _lock(stream)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _report_stale(base: Path, *, now: float) -> None:
    stale = []
    for path in base.iterdir():
        if not re.fullmatch(r"run-[0-9a-f]{32}", path.name):
            continue
        try:
            info = path.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or now - info.st_mtime <= 86400 or not _owned(path) or _active(path)):
                continue
            # Same-user ownership does not establish session ownership.
            stale.append(str(path))
        except FileNotFoundError:
            if path.exists():
                raise
    if stale:
        warnings.warn(pytest.PytestWarning(
            f"{len(stale)} stale private storage runs preserved: {', '.join(sorted(stale))}"
        ), stacklevel=2)


@contextmanager
def _run_directory(base: Path):
    run = base / f"run-{uuid4().hex}"
    run.mkdir(mode=0o700)
    created = run.lstat()
    try:
        publish._qualify_tree(run)
        with _run_lock(run):
            yield run
    finally:
        _check_identity(base, run, created)
        run.rmdir()  # Unexpected residue must fail session teardown.


@contextmanager
def _fixture_cycle(base: Path):
    parent = base / f".cognia-test-{uuid4().hex}"
    parent.mkdir(mode=0o700)
    created = parent.lstat()
    try:
        root = parent / "registered"
        root.mkdir(mode=0o700)
        publish._qualify_tree(root)
        yield root
    finally:
        _cleanup(base, parent, created)


@pytest.fixture(scope="session")
def _publication_run(request):
    base = _private_base()
    _report_stale(base, now=time.time())
    with _run_directory(base) as run:
        yield run


@pytest.fixture
def publication_root(request):
    base = _private_base()
    run = request.getfixturevalue("_publication_run")
    if run.parent != base:
        raise ValueError("COGNIA_TEST_PRIVATE_ROOT changed during session")
    with _fixture_cycle(run) as root:
        yield root
