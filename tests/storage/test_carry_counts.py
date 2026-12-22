"""CARRY/R1-R2: carrying a source reads metadata only, at a cost independent of S."""

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from cognia.storage import publish

from .test_generation import _commit
from .test_publish import CTX, Lab, _claim_publish, inputs
from .test_publish import lab as lab


def _publish_counted(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int):
    """Publish source S after S-1 committed sources; count work inside that publish's _carry only."""
    sources = {i: f"S{i}" for i in range(1, size + 1)}
    writer = lab.open(sources=sources)
    parent = None
    for revision in range(1, size):
        parent = _commit(lab, writer, revision, sources[revision]).generation
    event, evidence = inputs(size, source_id=sources[size])
    writer.stage(CTX, event, evidence)

    counts: Counter[str] = Counter()
    statements: list[str] = []
    inside = [False]
    projections = Path(os.path.abspath(lab.root)) / "projections"
    carry, file, digest = publish.Publisher._carry, publish._file, publish.file_digest
    private, handle, connect = publish._private, publish._windows_handle, publish._connect

    def counted_carry(self, *args, **kwargs):
        inside[0] = True
        try:
            return carry(self, *args, **kwargs)
        finally:
            inside[0] = False

    def counter(name, original):
        def wrapper(*args, **kwargs):
            if inside[0]:
                counts[name] += 1
            return original(*args, **kwargs)
        return wrapper

    def counted_private(path, *args, **kwargs):
        target = Path(path)
        if inside[0] and (target == projections or projections in target.parents):
            counts["acl"] += 1
        return private(path, *args, **kwargs)

    @contextmanager
    def traced(*args, **kwargs):
        with connect(*args, **kwargs) as conn:
            if inside[0]:
                conn.set_trace_callback(statements.append)
            yield conn

    monkeypatch.setattr(publish.Publisher, "_carry", counted_carry)
    monkeypatch.setattr(publish, "_file", counter("file", file))
    monkeypatch.setattr(publish, "file_digest", counter("digest", digest))
    monkeypatch.setattr(publish, "_windows_handle", counter("handle", handle))
    monkeypatch.setattr(publish, "_private", counted_private)
    monkeypatch.setattr(publish, "_connect", traced)
    result = writer.publish(CTX, event, evidence, expected=parent, lease=_claim_publish(lab.leases, event))
    assert result.swapped
    return counts, statements


@pytest.mark.parametrize("size", [3, 30])
def test_carry_opens_no_carried_file(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    counts, _ = _publish_counted(lab, monkeypatch, size)
    assert (counts["file"], counts["digest"], counts["acl"]) == (0, 0, 0)


@pytest.mark.skipif(os.name != "nt", reason="handles are Windows CreateFile calls")
@pytest.mark.parametrize("size", [3, 30])
def test_carry_handles_constant(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    counts, _ = _publish_counted(lab, monkeypatch, size)
    # Only the state-DB connection: anchor and each root part (d+1) plus the file = d+2 (8 on the fixture).
    assert counts["handle"] == len(Path(os.path.abspath(lab.root)).parts) + 1


@pytest.mark.parametrize("size", [3, 30])
def test_carry_sql_statements_equal(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    _, statements = _publish_counted(lab, monkeypatch, size)
    # One snapshot read and one batched suppression lookup, at any S.
    assert len(statements) == 2, statements


def test_lexical_stat_recorded(lab: Lab) -> None:
    staged = _commit(lab, lab.open(sources={1: "A"}), 1, "A")
    with closing(sqlite3.connect(lab.root / "publication.sqlite")) as db:
        manifest, = db.execute("SELECT manifest FROM publication_generation WHERE generation = ?",
                               (staged.generation,)).fetchone()
    info = os.stat(staged.lexical_path)
    assert json.loads(manifest)["lexical_stat"] == [info.st_size, info.st_mtime_ns]
