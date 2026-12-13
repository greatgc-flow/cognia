import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.fixture
def publication_root():
    from cognia.contracts.ports import NotFound
    from cognia.storage import publish

    default = Path(__file__).resolve().parents[2] / ".tmp-private"
    base = Path(os.environ.get("COGNIA_TEST_PRIVATE_ROOT", str(default)))
    if not base.is_absolute() or ".." in base.parts or base.is_relative_to(Path.home()):
        pytest.skip("Invalid private fixture root outside the permitted hierarchy")
    try:
        # Only the fixture base and its children need full private access.
        for path in reversed(base.parents):
            publish._managed(path, directory=True)
            publish._qualify(path, directory=True, ancestor=True)
        if not publish._managed_exists(base, directory=True):
            base.mkdir(mode=0o700, exist_ok=True)
        publish._qualify_tree(base, root=base / "registered")
    except NotFound:
        pytest.skip("Unqualified private fixture root or ancestor under the owner threat model")

    # mkdtemp can retry PermissionError as a name collision on Windows.
    qualified = base.resolve(strict=True)
    parent = base / f".cognia-test-{uuid4().hex}"
    parent.mkdir(mode=0o700)
    created = parent.stat()
    try:
        root = parent / "registered"
        root.mkdir(mode=0o700)
        try:
            publish._qualify_tree(root)
        except NotFound:
            pytest.skip("Unqualified private fixture root after directory creation")
        yield root
    finally:
        if (parent.resolve(strict=True).parent != qualified
                or not os.path.samestat(created, parent.lstat())):
            raise RuntimeError("Refusing cleanup of a redirected or replaced fixture directory")
        shutil.rmtree(parent)
