import subprocess

import pytest

from cognia.contracts.lab import HostProbe
from cognia.system.host import SystemHostProbe

GiB = 1 << 30


def runner_ok(out):
    def run(argv, timeout):
        assert isinstance(argv, list) and timeout > 0
        assert argv[0] == "nvidia-smi"
        assert "--query-gpu=index,name,memory.total,memory.free" in argv
        return 0, out
    return run


def test_host_probe_port(tmp_path):
    assert isinstance(SystemHostProbe(tmp_path, runner=runner_ok("")), HostProbe)


def test_host_basic_fields(tmp_path):
    c = SystemHostProbe(tmp_path, runner=runner_ok(""), engines={"llama.cpp": "missing"}).probe()
    assert c.os and c.python and c.cpu_logical >= 1
    assert c.ram_total_bytes >= c.ram_free_bytes > 0
    assert c.disk_free_bytes > 0
    assert c.engines == {"llama.cpp": "missing"}
    assert c.online is None


def test_host_parses_gpus_mib_to_bytes(tmp_path):
    out = "0, NVIDIA GeForce RTX 3060, 12288, 11000\n1, Tesla, X, Y\n\n2, Name, with, comma, 8192, 100\n"
    c = SystemHostProbe(tmp_path, runner=runner_ok(out)).probe()
    assert len(c.gpus) == 2
    assert [g.index for g in c.gpus] == [0, 2]
    g = c.gpus[0]
    assert g.name == "NVIDIA GeForce RTX 3060" and g.vram_total_bytes == 12288 * 1024 * 1024
    assert g.vram_free_bytes == 11534336000 and g.backend == "cuda"
    assert c.gpus[1].name == "Name, with, comma"


def test_host_preserves_gpu_when_free_vram_unavailable(tmp_path):
    out = "3, NVIDIA GeForce RTX 3060, 12288, [ n/a ]\n"
    c = SystemHostProbe(tmp_path, runner=runner_ok(out)).probe()
    assert len(c.gpus) == 1
    gpu = c.gpus[0]
    assert gpu.index == 3
    assert gpu.name == "NVIDIA GeForce RTX 3060"
    assert gpu.vram_total_bytes == 12288 * 1024 * 1024
    assert gpu.vram_free_bytes is None
    assert gpu.backend == "cuda"


@pytest.mark.parametrize("free_vram", ["", "[Unknown Error]", "garbage"])
def test_host_rejects_gpu_with_invalid_free_vram(tmp_path, free_vram):
    out = f"3, NVIDIA GeForce RTX 3060, 12288, {free_vram}\n"
    c = SystemHostProbe(tmp_path, runner=runner_ok(out)).probe()
    assert c.gpus == ()


def test_host_absent_nvidia_smi_gives_hint(tmp_path):
    def run(argv, timeout):
        raise FileNotFoundError(argv[0])
    c = SystemHostProbe(tmp_path, runner=run).probe()
    assert c.gpus == () and any("nvidia-smi" in r for r in c.remediation)


@pytest.mark.parametrize("exc", [subprocess.TimeoutExpired("x", 1), OSError("denied")])
def test_host_runner_failures_degrade(tmp_path, exc):
    def run(argv, timeout):
        raise exc
    c = SystemHostProbe(tmp_path, runner=run).probe()
    assert c.gpus == () and c.remediation


def test_host_nonzero_exit_degrades(tmp_path):
    c = SystemHostProbe(tmp_path, runner=lambda a, t: (9, "garbage")).probe()
    assert c.gpus == () and c.remediation


def test_host_online_only_when_asked(tmp_path):
    p = SystemHostProbe(tmp_path, runner=runner_ok(""), online_check=lambda: True)
    assert p.probe().online is True


def test_host_missing_data_root_is_walked_up(tmp_path):
    c = SystemHostProbe(tmp_path / "not" / "yet", runner=runner_ok("")).probe()
    assert c.disk_free_bytes > 0


@pytest.mark.live
def test_live_host_probe(tmp_path):
    c = SystemHostProbe(tmp_path).probe()
    print(c.model_dump_json(indent=1))
    assert c.gpus, c.remediation
    assert abs(c.gpus[0].vram_total_bytes - 12 * GiB) < 1 * GiB
