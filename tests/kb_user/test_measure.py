"""Comparable size and time numbers (opt-in), and a reopened store that keeps its hits.

Measure with COGNIA_MEASURE=1; COGNIA_MEASURE_SIZES and COGNIA_MEASURE_LIMIT (seconds) change the run.
"""

import os
import subprocess
import time
from pathlib import Path

import pytest

from cognia.storage import namespace as namespace_storage
from tests.kb_user.conftest import Home, filled_template


LINES_PER_FILE = 60
SEARCH = ["search", "watermark", "--mode", "fts"]


def write_file(home, index):
    name = f"note-{index:05d}.txt"
    lines = [f"file {index} line {line}: check the watermark of batch {index * 100 + line}" for line in range(LINES_PER_FILE)]
    (home.documents / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return name


def add(home, capsys, name, key):
    command = ["ingest", "--root-id", "documents", "--relative-path", name, "--idempotency-key", key]
    code, result = home.kb(command, capsys)
    assert (code, result["error"]) == (0, None), result


def search(home, capsys):
    code, result = home.kb(SEARCH, capsys)
    assert (code, result["status"]) == (0, "OK"), result
    return result["data"]["hits"]


def fresh_home(base, monkeypatch):
    """A separate empty knowledge base, so one size does not carry over into the next."""
    service, documents, registry = base / "service", base / "documents", base / "registry"
    for directory in (base, service, documents, registry):
        directory.mkdir()
    (documents / ".cognia-root").write_bytes(b"cognia\n")
    config = base / "service.toml"
    config.write_text(filled_template(service, documents), encoding="utf-8")
    monkeypatch.setattr(namespace_storage, "_REGISTRY", registry)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    return Home(base, service, documents, config)


def commit():
    command = ["git", "rev-parse", "--short=12", "HEAD"]
    done = subprocess.run(command, cwd=Path(__file__).parent, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def stored_mb(home):
    folders = (home.service, home.documents)
    return sum(path.stat().st_size for folder in folders for path in folder.rglob("*") if path.is_file()) / 1024**2


def measure(home, capsys, size, deadline):
    """Return (files added, numbers); numbers is None when the deadline stopped this size."""
    names = [write_file(home, index) for index in range(size)]
    added = 0
    wall, cpu = time.perf_counter(), time.process_time()
    for name in names:
        if time.monotonic() >= deadline:
            return added, None
        add(home, capsys, name, f"first-{name}")
        added += 1
    add_s, add_cpu_s = time.perf_counter() - wall, time.process_time() - cpu
    mb = stored_mb(home)

    wall = time.perf_counter()
    for name in names:
        if time.monotonic() >= deadline:
            return added, None
        add(home, capsys, name, f"again-{name}")
    again_s = time.perf_counter() - wall

    wall = time.perf_counter()
    assert search(home, capsys)
    search_s = time.perf_counter() - wall
    return added, f"add_s={add_s:.3f} add_cpu_s={add_cpu_s:.3f} again_s={again_s:.3f} search_s={search_s:.3f} mb={mb:.1f}"


@pytest.mark.skipif(os.environ.get("COGNIA_MEASURE") != "1", reason="set COGNIA_MEASURE=1 to measure")
def test_measure(publication_root, monkeypatch, capsys):
    """One MEASURE line per size; stop at the time limit and say how far it got."""
    sizes = [int(size) for size in os.environ.get("COGNIA_MEASURE_SIZES", "100,300,1000").split(",")]
    limit = float(os.environ.get("COGNIA_MEASURE_LIMIT", "900"))
    deadline = time.monotonic() + limit
    sha = commit()
    for position, size in enumerate(sizes):
        home = fresh_home(publication_root / f"size{position}", monkeypatch)
        added, numbers = measure(home, capsys, size, deadline)
        line = f"MEASURE commit={sha} n={size} {numbers}" if numbers else f"MEASURE reached n={added} limit_s={limit:g}"
        with capsys.disabled():
            print(f"\n{line}")
        if numbers is None:
            break


def test_reopen_keeps_hits(home, capsys):
    """A store made by the public commands gives the same hits when it is opened again."""
    (home.documents / ".cognia-root").write_bytes(b"cognia\n")
    for index in range(2):
        add(home, capsys, write_file(home, index), f"key-{index}")
    before = search(home, capsys)
    assert before

    # Every command opens its own facade from the files on disk, so this search is a reopen.
    assert search(home, capsys) == before
