"""User-level fixtures: a data root set up only from the shipped template."""

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from cognia.cli.main import main
from cognia.storage import namespace as namespace_storage
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root

TEMPLATE = Path(__file__).resolve().parents[2] / "src" / "cognia" / "application" / "service.example.toml"
FOLDER_SERVICE = "D:/Cognia/service"
FOLDER_DOCUMENTS = "D:/Cognia/documents"


def filled_template(service_root: Path, import_root: Path) -> str:
    """Uncomment the [[evidence]] block and replace only the two folders."""
    lines = []
    in_block = False
    for line in TEMPLATE.read_text(encoding="utf-8").splitlines():
        if line == "# [[evidence]]":
            in_block = True
        elif in_block and not line.startswith("# "):
            in_block = False
        if in_block:
            line = line[2:] if line.startswith("# ") else line
        lines.append(line)
    text = "\n".join(lines) + "\n"
    assert FOLDER_SERVICE in text and FOLDER_DOCUMENTS in text
    return text.replace(FOLDER_SERVICE, service_root.as_posix()).replace(FOLDER_DOCUMENTS, import_root.as_posix())


@dataclass
class Home:
    base: Path
    service: Path
    documents: Path
    config: Path

    def run(self, argv, capsys):
        """Run `cognia <argv>` with the default data root of this home; return (code, stdout, stderr)."""
        code = main(["--data-root", str(self.service), *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    def kb(self, argv, capsys):
        code, out, err = self.run(["kb", *argv], capsys)
        assert err == ""
        return code, json.loads(out)


@pytest.fixture
def home(publication_root, monkeypatch):
    service, documents = publication_root / "service", publication_root / "documents"
    registry = publication_root / "registry"
    for directory in (service, documents, registry):
        directory.mkdir()
    monkeypatch.setattr(namespace_storage, "_REGISTRY", registry)
    config = publication_root / "service.toml"
    config.write_text(filled_template(service, documents), encoding="utf-8")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return Home(publication_root, service, documents, config)
