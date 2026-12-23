"""Lane INDEX: the catalogue never changes which sources a caller sees, and `kb doctor` checks it."""

import json
import logging
import sqlite3
from contextlib import closing

import pytest

from tests.application.test_doctor_projections import check, doctor, failed, first_key, integrity, projections
from tests.application.test_evidence import (
    EXACT, FTS, config as config, import_notes, kb as kb, success, two_sources,
)
from tests.application.test_source_remove import hits, unpublish
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root
from tests.storage.test_catalogue import _catalogue_file, _lexical_opens, _members


def shown(result):
    """What the caller reads, without the request and snapshot IDs."""
    return {name: result[name] for name in ("status", "data", "warnings")}


@pytest.mark.parametrize("command", [FTS, EXACT], ids=["fts", "exact"])
def test_hidden_source_identical_output(config, kb, caplog, command):
    """A hidden source changes nothing against a store that never captured it."""
    caplog.set_level(logging.DEBUG)
    import_notes(kb)
    never_captured = shown(success(kb(command)))
    assert never_captured["data"]["hits"]
    hidden = import_notes(kb, "review-copy.txt", "k-hidden")["source_ref"]
    config.policy.denied_ref = hidden
    caplog.clear()

    result = success(kb(command))

    assert shown(result) == never_captured
    assert hidden["id"] not in json.dumps(result) and hidden["id"] not in caplog.text


def pointer_key(config):
    return config.rows("SELECT generation FROM evidence_pointer", database="publication.sqlite")[0][0]


def test_removed_source_never_served_from_catalogue(config, kb, monkeypatch):
    import cognia.storage.catalogue  # noqa: F401

    import_notes(kb)
    removed = first_key(config)
    import_notes(kb, "repair-notes.txt", "other")
    assert removed in _members(config.import_root)
    assert len(hits(kb, EXACT)) == 1

    unpublish(config)
    opened = _lexical_opens(monkeypatch)

    assert hits(kb, EXACT) == []
    assert not any(removed in path for path in opened), opened


def test_added_again_source_is_found_from_catalogue(config, kb):
    import cognia.storage.catalogue  # noqa: F401

    import_notes(kb)
    removed = first_key(config)
    unpublish(config)
    assert hits(kb, EXACT) == []

    again = import_notes(kb, key="review-again")["source_ref"]

    hit, = hits(kb, EXACT)
    assert hit["anchors"][0]["source"] == again
    added = pointer_key(config)
    assert added != removed and added in _members(config.import_root)


def member_gone(db, key):
    return db.execute("DELETE FROM catalogue_member WHERE gen = ?", (key,))


def units_gone(db, key):
    return db.execute("DELETE FROM catalogue_units WHERE gen = ?", (key,))


def other_hash(db, key):
    return db.execute("UPDATE catalogue_member SET lexical_hash = ? WHERE gen = ?", ("0" * 64, key))


def other_row_count(db, key):
    return db.execute("UPDATE catalogue_member SET rows = rows + 1 WHERE gen = ?", (key,))


@pytest.mark.parametrize("damage", [member_gone, units_gone, other_hash, other_row_count])
def test_catalogue_tamper_doctor(config, kb, damage):
    import cognia.storage.catalogue  # noqa: F401

    first, _ = two_sources(kb)
    old = first_key(config)
    assert integrity(doctor(kb)) == [check("PASS")]
    with closing(sqlite3.connect(_catalogue_file(config.import_root))) as db, db:
        assert damage(db, old).rowcount >= 1

    result = doctor(kb)
    assert integrity(result) == [check("FAIL")]
    assert projections(result) == [failed(f"catalogue:{old}")]

    config.policy.denied_ref = first
    result = doctor(kb)
    assert integrity(result) == [check("PASS")]
    assert projections(result) == []
    assert old not in str(result)
