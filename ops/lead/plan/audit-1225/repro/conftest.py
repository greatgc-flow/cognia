"""Shared setup for the audit-1225 repro tests. Writes only under AUDIT_PRIVATE_ROOT."""

import json
import os
import shutil
import sys
import traceback
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import pytest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
COGNIA = Path("D:/Engram2/workspace/cognia")
for entry_path in (COGNIA, COGNIA / "src"):
    sys.path.insert(0, str(entry_path))
# Python 3.15 removed this method; the product targets the 3.12 venv. Test harness only.
if not hasattr(PureWindowsPath, "is_reserved"):
    PureWindowsPath.is_reserved = lambda self: os.path.isreserved(self)
# cognia.application.wiring needs third-party packages that only the project venv has.
sys.path.append(str(COGNIA / ".venv/Lib/site-packages"))
# The product refuses data folders whose ACL (or an ancestor's) is broader than the
# current user. Folders under D:/Engram2/workspace are broader. These tests are not
# about ACLs, so the fixture stubs that one check and keeps all data next to the tests.
# Set AUDIT_PRIVATE_ROOT to a private folder to run with the real check.
REAL_ACL = "AUDIT_PRIVATE_ROOT" in os.environ
PRIVATE = Path(os.environ.get("AUDIT_PRIVATE_ROOT", HERE)) / "_private"
PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)


class Kb:
    """One machine: a fake per-user registry and any number of data folders."""

    def __init__(self, base, monkeypatch, capsys):
        from cognia.storage import namespace

        self.base, self.monkeypatch, self.capsys = base, monkeypatch, capsys
        self.registry = base / "registry"
        self.documents = base / "documents"
        self.registry.mkdir()
        self.documents.mkdir()
        (self.documents / ".cognia-root").write_bytes(b"audit root\n")
        monkeypatch.setattr(namespace, "_REGISTRY", self.registry)

    def configure(self, service):
        """Point service.toml at one data folder, as a user does after moving it."""
        fields = {
            "service_root": service.as_posix(), "namespace": "local", "actor": "service-user",
            "scopes": ["local"], "role": "owner", "policy_epoch": 1,
            "policy": "local-evidence", "root_id": "documents", "profile": "builtin-local",
        }
        lines = ["[[evidence]]", *(f"{key} = {json.dumps(value)}" for key, value in fields.items())]
        lines.append(f"import_roots = {{ documents = {json.dumps(self.documents.as_posix())} }}")
        config = self.base / "service.toml"
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
        self.service = service

    def run(self, *command):
        from cognia.cli import evidence
        from cognia.cli.main import main

        failure = evidence._failure

        def traced(*args, **kwargs):
            traceback.print_exc()  # the product hides the cause; show it in test output
            return failure(*args, **kwargs)

        self.monkeypatch.setattr(evidence, "_failure", traced)
        self.capsys.readouterr()  # drop earlier test prints
        code = main(["--data-root", str(self.service), "kb", *command])
        output = self.capsys.readouterr()
        return code, output.out, output.err

    def kb(self, *command):
        code, out, err = self.run(*command)
        print("kb", *command, "->", code, out.strip()[:400], err.strip()[:400])
        return json.loads(out)

    def ingest(self, name, text):
        (self.documents / name).write_text(text, encoding="utf-8")
        return self.kb("ingest", "--root-id", "documents", "--relative-path", name,
                       "--idempotency-key", uuid4().hex)


@pytest.fixture
def base(monkeypatch):
    from cognia.storage import _ownership, publish

    if not REAL_ACL:
        monkeypatch.setattr(_ownership, "_windows_private", lambda path, *, ancestor: True)

    root = PRIVATE / f"t-{uuid4().hex[:12]}"
    root.mkdir(mode=0o700)
    publish._qualify_tree(root)
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def kb(base, monkeypatch, capsys):
    return Kb(base, monkeypatch, capsys)
