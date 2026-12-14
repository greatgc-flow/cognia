"""Host capability probe (OS, CPU, RAM, disk, NVIDIA GPUs). No network unless asked."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import psutil

from cognia.contracts.lab import GpuInfo, HostCapabilities

Runner = Callable[[list[str], float], tuple[int, str]]
_MIB = 1024 * 1024
_SMI = ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free", "--format=csv,noheader,nounits"]
_HINT_NO_SMI = "nvidia-smi not found: install the NVIDIA driver (and put nvidia-smi on PATH) to use GPU acceleration."


def _default_runner(argv: list[str], timeout: float) -> tuple[int, str]:
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False, shell=False)
    return p.returncode, p.stdout


def parse_nvidia_smi(out: str) -> list[GpuInfo]:
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        # name may itself contain commas: index first, memory.total/free last
        try:
            idx, total = int(parts[0]), int(parts[-2])
        except ValueError:
            continue
        name = ", ".join(parts[1:-2])
        if total <= 0 or not name:
            continue
        free_field = parts[-1]
        if free_field.casefold().strip(" []\t") == "n/a":
            free = None
        else:
            try:
                free = int(free_field)
            except ValueError:
                continue
        if free is not None and free < 0:
            continue
        gpus.append(GpuInfo(index=idx, name=name, vram_total_bytes=total * _MIB,
                            vram_free_bytes=free * _MIB if free is not None else None, backend="cuda"))
    return gpus


class SystemHostProbe:
    def __init__(self, data_root: str | Path, *, engines: dict[str, str] | None = None,
                 runner: Runner | None = None, online_check: Callable[[], bool] | None = None,
                 timeout: float = 5.0):
        self._root = Path(data_root)
        self._engines = dict(engines or {})
        self._run = runner or _default_runner
        self._online = online_check
        self._timeout = timeout

    def _disk_free(self) -> int:
        p = self._root.absolute()
        while not p.exists() and p != p.parent:
            p = p.parent
        return shutil.disk_usage(p).free

    def _gpus(self) -> tuple[list[GpuInfo], list[str]]:
        try:
            rc, out = self._run(list(_SMI), self._timeout)
        except FileNotFoundError:
            return [], [_HINT_NO_SMI]
        except subprocess.TimeoutExpired:
            return [], ["nvidia-smi timed out: check the NVIDIA driver state."]
        except OSError:
            return [], ["nvidia-smi could not be executed: check permissions and the NVIDIA driver."]
        if rc != 0:
            return [], [f"nvidia-smi exited with code {rc}: check the NVIDIA driver."]
        return parse_nvidia_smi(out), []

    def probe(self) -> HostCapabilities:
        vm = psutil.virtual_memory()
        gpus, hints = self._gpus()
        return HostCapabilities(
            os=f"{platform.system()} {platform.release()}".strip(), python=sys.version.split()[0],
            cpu_logical=os.cpu_count() or 1, ram_total_bytes=int(vm.total), ram_free_bytes=int(vm.available),
            disk_free_bytes=int(self._disk_free()), gpus=tuple(gpus), engines=self._engines,
            online=self._online() if self._online else None, remediation=tuple(hints),
        )
