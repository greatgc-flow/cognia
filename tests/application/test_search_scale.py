"""Search visibility opens the capture store once per batch, not once per source."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from cognia.application import evidence
from tests.application.test_evidence import config as config, import_notes, kb as kb
from tests.application.test_evidence import _publication_run as _publication_run
from tests.application.test_evidence import publication_root as publication_root


def clone_sources(config, count):
    """Copy the one ingested source into `count` sources and return their source_version refs."""
    with closing(sqlite3.connect(config.import_root / "capture.sqlite")) as db:
        (source_id, namespace, scopes, kind, root_id, key), = db.execute(
            "SELECT source_id, namespace, scope_ids, origin_kind, root_id, origin_key FROM source"
        ).fetchall()
        (digest,), = db.execute("SELECT raw_hash FROM source_version WHERE source_id = ?", (source_id,))
        ids = [source_id]
        for index in range(1, count):
            clone = f"clone-{index:04d}"
            db.execute("INSERT INTO source VALUES (?, ?, ?, ?, ?, ?)",
                       (clone, namespace, scopes, kind, root_id, f"{key}.{index}"))
            db.execute("INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) "
                       "VALUES (?, 1, ?, ?, ?)", (clone, namespace, scopes, digest))
            ids.append(clone)
        db.commit()
    return tuple({"namespace": namespace, "kind": "source_version", "id": item, "revision": 1} for item in ids)


@pytest.mark.parametrize("count", [3, 30])
def test_visible_opens_capture_once(config, kb, monkeypatch, count):
    import_notes(kb)
    refs = clone_sources(config, count)
    origins = {}
    visible = evidence.LocalEvidence(config)._publisher("search", origins=origins)._visible
    opened = []
    existing = evidence._existing_database

    def counted(path):
        opened.append(path)
        return existing(path)

    monkeypatch.setattr(evidence, "_existing_database", counted)
    ctx = replace(config.identity, snapshot="latest")
    assert visible(ctx, refs) == refs
    assert len(opened) == 1
    assert set(origins) == {ref["id"] for ref in refs}
