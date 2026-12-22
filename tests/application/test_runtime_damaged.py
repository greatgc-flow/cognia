import json
import logging
from pathlib import Path

from tests.application.test_wiring import startup_root as startup_root  # fixture
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


def _damaged_directory(root) -> Path:
    from cognia.lab.engines.llamacpp_dist import _RECEIPT
    from cognia.lab.engines.runtime_bundle import read_bundles

    release = read_bundles()["cpu"].release  # the startup host has no GPU, so cpu is selected
    destination = Path(root).resolve() / "runtimes" / "llama.cpp" / f"{release.tag}-{release.variant}"
    destination.mkdir(parents=True)
    (destination / _RECEIPT).write_text(json.dumps({
        "executable": "llama-server.exe", "sha256": release.sha256, "size": release.size, "asset": release.asset,
    }), encoding="utf-8")  # llama-server.exe itself is gone
    return destination


def test_service_starts_when_the_installed_runtime_is_damaged(startup_root):
    """A receipt without its executable must not stop the service from starting."""
    from cognia.application import wiring

    _damaged_directory(startup_root)
    service = wiring.build_service(startup_root)
    try:
        engine = service.engines.get("llama.cpp")
        assert engine is None or engine.version() is None
    finally:
        service.store.close()


def test_damaged_runtime_logged_and_doctor_says_damaged(startup_root, caplog):
    """One warning names the damaged directory and doctor reports it with the repair command."""
    from cognia.application import wiring

    destination = _damaged_directory(startup_root)
    with caplog.at_level(logging.WARNING, logger="cognia.lab"):
        service = wiring.build_service(startup_root)
    try:
        engine = service.engines.get("llama.cpp")
        assert engine.version() is None
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and destination.name in r.getMessage()]
        assert len(warnings) == 1
        assert "damaged" in warnings[0].getMessage()
        check = next(c for c in service.doctor().checks if c.id == "engine")
        assert "damaged" in check.message and destination.name in check.message
        assert check.action is not None and "--install-runtime" in check.action
    finally:
        service.store.close()
