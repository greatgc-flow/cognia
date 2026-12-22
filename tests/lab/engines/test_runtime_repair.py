"""RTREPAIR-A: a damaged llama.cpp runtime is repaired by install, rolled back if busy, and old ones are pruned."""

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import pytest

from cognia.contracts.lab import HostCapabilities, LabError
from cognia.lab.engines.llamacpp_dist import _RECEIPT, RuntimeRelease, install_runtime
from cognia.lab.engines.runtime_bundle import RuntimeBundle, RuntimeSource, read_bundles

BASE = "https://github.com/ggml-org/llama.cpp/releases/download/"
IN_USE = "Close any running model and run the install command again."


def _zip(**members: bytes) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zipped:
        for name, content in members.items():
            zipped.writestr(name, content)
    return data.getvalue()


def _host() -> HostCapabilities:
    return HostCapabilities(os="Windows 11", python="3.12", cpu_logical=8, ram_total_bytes=16 << 30,
                            ram_free_bytes=12 << 30, disk_free_bytes=16 << 30)


def _cpu(tag: str = "b1"):
    data = _zip(**{"llama-server.exe": b"server"})
    release = RuntimeRelease(tag, "llama-main.zip", f"{BASE}{tag}/llama-main.zip", len(data),
                             hashlib.sha256(data).hexdigest(), "cpu")
    return release, (lambda url: io.BytesIO(data))


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    return root.resolve()


def _cuda(tmp_path: Path):
    zips = tmp_path / "zips"
    zips.mkdir()
    base = BASE + "b1/"
    main, dll = _zip(**{"llama-server.exe": b"server"}), _zip(**{"cudart64_13.dll": b"cuda"})
    (zips / "llama-main.zip").write_bytes(main)
    (zips / "cudart-llama-test.zip").write_bytes(dll)
    release = RuntimeRelease("b1", "llama-main.zip", base + "llama-main.zip", len(main),
                             hashlib.sha256(main).hexdigest(), "cuda13")
    bundle = RuntimeBundle(release, "cudart-llama-test.zip", len(dll), hashlib.sha256(dll).hexdigest())
    return bundle, RuntimeSource(bundle, zips)


@pytest.mark.usefixtures("runtime_install_scratch")
def test_reinstall_repairs_a_cuda_bundle_with_a_missing_dll(tmp_path):
    root = _root(tmp_path)
    bundle, source = _cuda(tmp_path)
    executable = bundle.install(root, source, _host())
    executable.with_name("cudart64_13.dll").unlink()
    repaired = bundle.install(root, source, _host())
    assert repaired.with_name("cudart64_13.dll").read_bytes() == b"cuda"
    assert bundle.installed(root) == repaired


@pytest.mark.usefixtures("runtime_install_scratch")
def test_cpu_repair(tmp_path):
    root = _root(tmp_path)
    release, http = _cpu()
    executable = install_runtime(root, release, http, _host())
    executable.unlink()
    repaired = install_runtime(root, release, http, _host())
    assert repaired.read_bytes() == b"server"
    assert not [p for p in repaired.parents[1].iterdir() if p.name.startswith(".damaged-")]


@pytest.mark.usefixtures("runtime_install_scratch")
def test_repair_rollback_cpu(tmp_path, monkeypatch):
    root = _root(tmp_path)
    release, http = _cpu()
    install_runtime(root, release, http, _host()).unlink()
    real = os.rename

    def rename(src, dst, *args, **kwargs):
        if Path(src).name == "runtime":
            raise PermissionError("in use")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(LabError) as raised:
        install_runtime(root, release, http, _host())
    assert raised.value.info.code == "INTEGRITY_FAILED"
    assert IN_USE in raised.value.info.message
    destination = root / "runtimes" / "llama.cpp" / "b1-cpu"
    assert (destination / _RECEIPT).is_file()  # the damaged directory is back in place
    assert not any(p.name.startswith(".damaged-") for p in destination.parent.iterdir())


@pytest.mark.usefixtures("runtime_install_scratch")
def test_repair_rollback_cuda(tmp_path, monkeypatch):
    root = _root(tmp_path)
    bundle, source = _cuda(tmp_path)
    bundle.install(root, source, _host()).with_name("cudart64_13.dll").unlink()
    real = os.rename

    def rename(src, dst, *args, **kwargs):
        if ".bundle-" in str(src) and Path(src).name == "b1-cuda13":
            raise PermissionError("in use")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(LabError) as raised:
        bundle.install(root, source, _host())
    assert raised.value.info.code == "INTEGRITY_FAILED"
    assert IN_USE in raised.value.info.message
    destination = root / "runtimes" / "llama.cpp" / "b1-cuda13"
    assert (destination / _RECEIPT).is_file()
    assert not any(p.name.startswith(".damaged-") for p in destination.parent.iterdir())


@pytest.mark.usefixtures("runtime_install_scratch")
def test_prune_after_success_only(tmp_path):
    root = _root(tmp_path)
    parent = root / "runtimes" / "llama.cpp"
    (parent / "b7000-cpu").mkdir(parents=True)
    release, http = _cpu()

    def failing(url):
        raise OSError("offline")

    with pytest.raises(LabError):
        RuntimeBundle(release).install(root, failing, _host())
    assert (parent / "b7000-cpu").is_dir()
    RuntimeBundle(release).install(root, http, _host())
    assert not (parent / "b7000-cpu").exists()
    assert (parent / "b1-cpu").is_dir()


@pytest.mark.usefixtures("runtime_install_scratch")
def test_prune_skips_busy(tmp_path, monkeypatch):
    import shutil

    root = _root(tmp_path)
    parent = root / "runtimes" / "llama.cpp"
    (parent / "b7000-cpu").mkdir(parents=True)
    release, http = _cpu()
    real = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if Path(path).name == "b7000-cpu":
            raise PermissionError("locked")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    executable = RuntimeBundle(release).install(root, http, _host())
    assert executable.is_file()
    assert (parent / "b7000-cpu").is_dir()


@pytest.mark.usefixtures("runtime_install_scratch")
def test_prune_keeps_manifest_pins(tmp_path):
    root = _root(tmp_path)
    parent = root / "runtimes" / "llama.cpp"
    pins = {f"{b.release.tag}-{b.release.variant}" for b in read_bundles().values()}
    assert {"b13171-cuda13", "b13171-vulkan"} <= pins
    for name in ("b13171-cuda13", "b13171-vulkan", "b7000-cpu", ".install-x", ".damaged-y"):
        (parent / name).mkdir(parents=True)
    release, http = _cpu("b9")
    RuntimeBundle(release).install(root, http, _host())
    left = {p.name for p in parent.iterdir()}
    assert {"b13171-cuda13", "b13171-vulkan", ".install-x", "b9-cpu"} <= left
    assert "b7000-cpu" not in left and ".damaged-y" not in left


def test_profile_pin_check_names_repair(tmp_path):
    from cognia.runtime import profiles

    bundle = read_bundles()["cuda13"]
    root = _root(tmp_path)
    destination = root / "runtimes" / "llama.cpp" / f"{bundle.release.tag}-cuda13"
    destination.mkdir(parents=True)
    (destination / _RECEIPT).write_text(json.dumps({
        "executable": "llama-server.exe", "sha256": bundle.release.sha256,
        "size": bundle.release.size, "asset": bundle.release.asset}), encoding="utf-8")
    spec = next(s for s in profiles.DEFAULT_PROFILES.values()
                if profiles._is_llm_profile(s) and s.runtime_variant == "cuda13")
    with pytest.raises(LabError) as raised:
        profiles._verify_profile_pins(spec, root)
    assert raised.value.info.code == "INTEGRITY_FAILED"
    assert "--install-runtime" in raised.value.info.message
    with pytest.raises(LabError) as direct:
        bundle.installed(root)
    assert "--install-runtime" in direct.value.info.message
