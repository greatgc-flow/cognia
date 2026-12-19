"""NN2 / O7 offline lock-closure diagnostic.

Reads a uv.lock file and walks the dependency closure of the project offline:
no network, no subprocesses, no installs.
"""

from __future__ import annotations

import tomllib
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import Marker, _evaluate_markers
from packaging.utils import canonicalize_name, parse_wheel_filename


@dataclass
class OfflineLockReport:
    closure: int = 0
    missing: list = field(default_factory=list)
    no_wheel: list = field(default_factory=list)


def _wheel_tags(package, tagset):
    """True when the package has at least one wheel compatible with tagset."""
    for wheel in package.get("wheels", []):
        filename = wheel["url"].rsplit("/", 1)[-1]
        try:
            _, _, _, tags = parse_wheel_filename(filename)
        except Exception:
            continue
        if tags & tagset:
            return True
    return False


def _marker_ok(dep, environment):
    marker = dep.get("marker")
    if marker is None:
        return True
    return _evaluate_markers(Marker(marker)._markers, environment or _marker_environment())


def _marker_environment():
    """Build marker values without platform probes or subprocesses."""
    version = "%s.%s" % sys.version_info[:2]
    full_version = "%s.%s.%s" % sys.version_info[:3]
    system = {"win32": "Windows", "darwin": "Darwin"}.get(sys.platform, "Linux")
    return {
        "implementation_name": sys.implementation.name,
        "platform_python_implementation": "CPython" if sys.implementation.name == "cpython" else sys.implementation.name,
        "os_name": os.name,
        "platform_machine": "",
        "platform_release": "",
        "platform_system": system,
        "platform_version": "",
        "python_full_version": full_version,
        "python_version": version,
        "sys_platform": sys.platform,
    }


def check_offline_lock(lock_path, *, project="cognia", extras=(), environment=None, tags=None):
    data = tomllib.loads(Path(lock_path).read_text(encoding="utf-8"))
    by_name = {}
    for package in data.get("package", []):
        by_name.setdefault(canonicalize_name(package["name"]), []).append(package)

    if tags is None:
        raise ValueError("target wheel tags must be provided")
    tagset = frozenset(tags)
    root_name = canonicalize_name(project)
    if root_name not in by_name:
        raise ValueError("project %r not found in lock file" % project)

    report = OfflineLockReport()
    reached = set()
    seen = set()
    # Each queue item: (package name, extras requested on that package).
    queue = []
    root_deps = []
    for root in by_name[root_name]:
        root_deps.extend(root.get("dependencies", []))
        for extra in extras:
            root_deps.extend(root.get("optional-dependencies", {}).get(extra, []))
    queue.extend(_expand(root_deps, environment, reached, report, by_name))

    while queue:
        name, requested = queue.pop(0)
        if (name, requested) in seen:
            continue
        seen.add((name, requested))
        candidates = by_name.get(name)
        if candidates is None:
            continue
        deps = []
        for package in candidates:
            deps.extend(package.get("dependencies", []))
            for extra in requested:
                deps.extend(package.get("optional-dependencies", {}).get(extra, []))
        queue.extend(_expand(deps, environment, reached, report, by_name))

    report.closure = len(reached)
    for name in sorted(reached):
        if name not in by_name or name in report.missing:
            continue
        if not any(_wheel_tags(p, tagset) for p in by_name[name]):
            report.no_wheel.append(name)
    report.missing.sort()
    report.no_wheel.sort()
    return report


def _expand(deps, environment, reached, report, by_name):
    """Record reachable dependencies and return queue items for them."""
    items = []
    for dep in deps:
        if not _marker_ok(dep, environment):
            continue
        name = canonicalize_name(dep["name"])
        if name not in by_name:
            if name not in report.missing:
                report.missing.append(name)
            continue
        reached.add(name)
        items.append((name, frozenset(dep.get("extra", []))))
    return items
