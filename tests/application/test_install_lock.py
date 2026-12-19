"""G4 offline lock-closure oracles (NN2 / O7). Offline only: no network, no pip/uv, no installs."""

import socket
import subprocess
from pathlib import Path

import pytest
from packaging.tags import Tag

from cognia.application.install_lock import check_offline_lock


ROOT = Path(__file__).resolve().parents[2]
HEADER = 'version = 1\nrevision = 5\nrequires-python = ">=3.12"\n\n'
REGISTRY = 'source = { registry = "https://pypi.org/simple" }'
DIGEST = "0" * 64
WIN_CP312_TAGS = [
    Tag("cp312", "cp312", "win_amd64"),
    Tag("cp312", "abi3", "win_amd64"),
    Tag("cp39", "abi3", "win_amd64"),
    Tag("cp37", "abi3", "win_amd64"),
    Tag("py3", "none", "any"),
]
WIN_ENVIRONMENT = {
    "implementation_name": "cpython",
    "implementation_version": "3.12.0",
    "os_name": "nt",
    "platform_machine": "AMD64",
    "platform_python_implementation": "CPython",
    "platform_release": "10",
    "platform_system": "Windows",
    "platform_version": "10.0",
    "python_full_version": "3.12.0",
    "python_version": "3.12",
    "sys_platform": "win32",
    "extra": "",
}


@pytest.fixture
def network(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append((args, kwargs))
        raise AssertionError("network or process access attempted")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    return attempts


def _wheel(name, tag):
    return '{ url = "https://files.invalid/%s-1.0-%s.whl", hash = "sha256:%s", size = 1 }' % (
        name, tag, DIGEST,
    )


def _sdist(name):
    return 'sdist = { url = "https://files.invalid/%s-1.0.tar.gz", hash = "sha256:%s", size = 1 }' % (
        name, DIGEST,
    )


def _dep(name, marker=None):
    suffix = "" if marker is None else ', marker = "%s"' % marker
    return '{ name = "%s"%s }' % (name, suffix)


def _package(name, *, deps=(), wheels=(), sdist=True):
    lines = ["[[package]]", 'name = "%s"' % name, 'version = "1.0"', REGISTRY]
    if deps:
        lines.append("dependencies = [%s]" % ", ".join(deps))
    if sdist:
        lines.append(_sdist(name))
    if wheels:
        lines.append("wheels = [%s]" % ", ".join(_wheel(name, tag) for tag in wheels))
    return "\n".join(lines) + "\n"


def _project(deps, optional):
    lines = [
        "[[package]]", 'name = "cognia"', 'version = "0.0.1"', 'source = { editable = "." }',
        "dependencies = [%s]" % ", ".join(deps),
        "", "[package.optional-dependencies]",
        "x = [%s]" % ", ".join(optional["x"]),
    ]
    return "\n".join(lines) + "\n"


def _write_lock(tmp_path, blocks):
    path = tmp_path / "uv.lock"
    path.write_text(HEADER + "\n".join(blocks), encoding="utf-8")
    return path


def _synthetic(tmp_path, *, include_b=True, b_wheels=("py3-none-any",), b_sdist=True):
    # project -> a -> b; c is behind a false marker; project extra x -> d (wheel).
    blocks = [
        _project([_dep("a")], {"x": [_dep("d")]}),
        _package("a", deps=[_dep("b"), _dep("c", "sys_platform == 'never'")], wheels=("py3-none-any",)),
    ]
    if include_b:
        blocks.append(_package("b", wheels=b_wheels, sdist=b_sdist))
    blocks.append(_package("c", sdist=True))
    blocks.append(_package("d", wheels=("py3-none-any",)))
    return _write_lock(tmp_path, blocks)


def test_g4_offline_lock_closure(tmp_path, network):
    path = _synthetic(tmp_path)
    report = check_offline_lock(path, tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT)
    assert (report.closure, report.missing, report.no_wheel) == (2, [], [])
    assert network == []


def test_g4_offline_lock_closure_extras(tmp_path, network):
    path = _synthetic(tmp_path)
    with_extra = check_offline_lock(
        path, extras=("x",), tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT
    )
    assert (with_extra.closure, with_extra.missing, with_extra.no_wheel) == (3, [], [])
    assert check_offline_lock(path, tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT).closure == 2
    assert network == []


def test_g4_offline_lock_closure_missing(tmp_path, network):
    path = _synthetic(tmp_path, include_b=False)
    report = check_offline_lock(path, tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT)
    assert report.missing == ["b"]
    assert report.no_wheel == []
    assert network == []


def test_g4_offline_lock_closure_no_wheel_sdist_only(tmp_path, network):
    path = _synthetic(tmp_path, b_wheels=(), b_sdist=True)
    report = check_offline_lock(path, tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT)
    assert report.no_wheel == ["b"]
    assert report.missing == []
    assert network == []


def test_g4_offline_lock_closure_no_wheel_platform(tmp_path, network):
    path = _synthetic(tmp_path, b_wheels=("cp312-cp312-manylinux_2_17_x86_64",))
    report = check_offline_lock(path, tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT)
    assert report.no_wheel == ["b"]
    assert len(report.no_wheel) == 1
    assert report.missing == []
    assert network == []


def test_g4_offline_follows_dependency_extra(tmp_path, network):
    # project -> a[x]; a's optional-dependencies x -> b. Without following the extra, closure is 1.
    a = _package("a", wheels=("py3-none-any",)) + "\n[package.optional-dependencies]\nx = [%s]\n" % _dep("b")
    blocks = [
        '[[package]]\nname = "cognia"\nversion = "0.0.1"\nsource = { editable = "." }\n'
        'dependencies = [{ name = "a", extra = ["x"] }]\n',
        a,
        _package("b", wheels=("py3-none-any",)),
    ]
    report = check_offline_lock(
        _write_lock(tmp_path, blocks), tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT
    )
    assert (report.closure, report.missing, report.no_wheel) == (2, [], [])
    assert network == []


def test_g4_offline_follows_platform_machine_marker(tmp_path, network):
    blocks = [
        _project([_dep("a")], {"x": []}),
        _package("a", deps=[_dep("b", "platform_machine == 'AMD64'")], wheels=("py3-none-any",)),
        _package("b", wheels=("py3-none-any",)),
    ]
    report = check_offline_lock(
        _write_lock(tmp_path, blocks), tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT
    )
    assert (report.closure, report.missing, report.no_wheel) == (2, [], [])
    assert network == []


def test_g4_offline_extra_marker_does_not_raise(tmp_path, network):
    blocks = [
        _project([_dep("a")], {"x": []}),
        _package("a", deps=[_dep("b", "extra == 'x'")], wheels=("py3-none-any",)),
        _package("b", wheels=("py3-none-any",)),
    ]
    report = check_offline_lock(
        _write_lock(tmp_path, blocks), tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT
    )
    assert (report.closure, report.missing, report.no_wheel) == (1, [], [])
    assert network == []


def test_g4_offline_local_sources_do_not_require_wheels(tmp_path, network):
    blocks = [
        _project([_dep("editable"), _dep("virtual"), _dep("directory")], {"x": []}),
        '[[package]]\nname = "editable"\nversion = "1.0"\nsource = { editable = "../editable" }\n',
        '[[package]]\nname = "virtual"\nversion = "1.0"\nsource = { virtual = "../virtual" }\n',
        '[[package]]\nname = "directory"\nversion = "1.0"\nsource = { directory = "../directory" }\n',
    ]
    report = check_offline_lock(
        _write_lock(tmp_path, blocks), tags=WIN_CP312_TAGS, environment=WIN_ENVIRONMENT
    )
    assert (report.closure, report.missing, report.no_wheel) == (3, [], [])
    assert network == []


def test_g4_offline_public_defaults_match_packaging(tmp_path):
    from packaging.markers import default_environment
    from packaging.tags import sys_tags

    blocks = [_project([_dep("a")], {"x": []}), _package("a", wheels=("py3-none-any",))]
    path = _write_lock(tmp_path, blocks)
    report = check_offline_lock(path)
    assert (report.closure, report.missing, report.no_wheel) == (1, [], [])
    assert list(sys_tags())
    assert default_environment()["platform_machine"]


def test_g4_offline_repo_lock(network):
    report = check_offline_lock(ROOT / "uv.lock")
    assert (report.missing, report.no_wheel) == ([], [])
    assert report.closure >= 20
    assert network == []
