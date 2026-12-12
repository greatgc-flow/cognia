import errno
import os
from pathlib import Path

import pytest

from cognia.contracts.ports import CaptureContext, NotFound
from cognia.storage.registered_roots import RegisteredRoots


@pytest.fixture
def registered_root(tmp_path):
    root = tmp_path / "registered"
    root.mkdir()
    ctx = CaptureContext("actor-1", "fixture", ("engineering",), "M1")
    return root, RegisteredRoots({("fixture", "fixture"): root}), ctx


def test_mfx01_registered_roots_rejects_parent_traversal(registered_root):
    root, reader, ctx = registered_root
    (root.parent / "outside.md").write_bytes(b"outside")

    with pytest.raises(NotFound):
        reader.read(ctx, "fixture", "../outside.md", 100)


def test_mfx01_registered_roots_rejects_backslash(registered_root):
    root, reader, ctx = registered_root
    nested_path = "nested\\source.md"
    (root / "nested").mkdir()
    (root / nested_path).write_bytes(b"source")

    with pytest.raises(NotFound):
        reader.read(ctx, "fixture", nested_path, 100)


@pytest.mark.skipif(os.name != "nt", reason="Windows reserved names are checked on Windows")
@pytest.mark.parametrize("name", ["CON", "NUL.txt", "nested/COM1", "lpt9.md"])
def test_mfx01_registered_roots_rejects_windows_reserved_names(registered_root, name, monkeypatch):
    _, reader, ctx = registered_root

    def unexpected_resolve(*args, **kwargs):
        pytest.fail("Reserved paths must be rejected before filesystem resolution")

    monkeypatch.setattr(Path, "resolve", unexpected_resolve)
    with pytest.raises(NotFound):
        reader.read(ctx, "fixture", name, 100)


def test_mfx01_registered_roots_rejects_symlink_escape(registered_root):
    root, reader, ctx = registered_root
    outside = root.parent / "outside.md"
    outside.write_bytes(b"outside")
    try:
        (root / "escape.md").symlink_to(outside)
    except OSError as error:
        if error.errno in {errno.EACCES, errno.EPERM, errno.ENOSYS, errno.ENOTSUP} or (
            getattr(error, "winerror", None) == 1314
        ):
            pytest.skip(f"OS denied creation of the test symlink: {error}")
        raise

    with pytest.raises(NotFound):
        reader.read(ctx, "fixture", "escape.md", 100)
