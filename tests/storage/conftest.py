import shutil
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.fixture
def publication_root():
    from cognia.storage import publish

    # System temp may be sticky on POSIX or grant Modify on Windows. Use a
    # fresh private directory below the runner's own profile on both systems.
    home = Path.home()
    publish._qualify_tree(home, root=home / "registered")
    # mkdtemp can retry PermissionError as a name collision on Windows.
    parent = home / f".cognia-test-{uuid4().hex}"
    parent.mkdir(mode=0o700)
    try:
        root = parent / "registered"
        root.mkdir(mode=0o700)
        publish._qualify_tree(root)
        yield root
    finally:
        shutil.rmtree(parent)
