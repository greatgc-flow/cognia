"""Lane INDEX: the catalogue never changes which sources a caller sees, and `kb doctor` checks it."""

import json
import logging
import sqlite3
from contextlib import closing

import pytest

from cognia.storage import publish
from tests.application.test_doctor_projections import check, doctor, failed, first_key, integrity, projections
from tests.application.test_evidence import (
    EXACT, FTS, config as config, import_notes, kb as kb, legacy_capture, success, two_sources,
)
from tests.application.test_source_remove import hits, unpublish
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root
from tests.storage.test_catalogue import _catalogue_file, _drop_catalogue, _lexical_opens, _members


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


@pytest.mark.parametrize("command", [FTS, EXACT], ids=["fts", "exact"])
def test_hidden_source_file_not_opened(config, kb, monkeypatch, command):
    import_notes(kb)
    shown_key = pointer_key(config)
    hidden = import_notes(kb, "review-copy.txt", "k-hidden")["source_ref"]
    hidden_key = pointer_key(config)
    config.policy.denied_ref = hidden
    opened: list[str] = []

    def watch(module, name):
        real = getattr(module, name)

        def wrapper(path, *args, **kwargs):
            if "lexical.sqlite" in str(path):
                opened.append(str(path))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(module, name, wrapper)

    watch(sqlite3, "connect")
    watch(publish, "_file")
    watch(publish, "_windows_handle")

    assert hits(kb, command)

    assert any(shown_key in path for path in opened), opened
    assert not any(hidden_key in path for path in opened), opened


def test_doctor_passes_store_published_before_catalogue(config, kb):
    two_sources(kb)
    _drop_catalogue(config.import_root)

    result = doctor(kb)

    assert integrity(result) == [check("PASS")]
    assert projections(result) == []


def test_doctor_passes_with_legacy_member(config, kb, monkeypatch):
    with legacy_capture(monkeypatch):
        import_notes(kb)
    old = first_key(config)
    import_notes(kb, "repair-notes.txt", "other")
    assert _members(config.import_root)[old][2] == 1

    result = doctor(kb)

    assert integrity(result) == [check("PASS")]
    assert projections(result) == []


def sources_hit(kb):
    return {hit["anchors"][0]["source"]["id"] for hit in hits(kb, EXACT)}


def assert_repaired(config, kb, old, before):
    """The next publication leaves a catalogue that doctor accepts and search finds the hit in."""
    import_notes(kb, "repair-notes.txt", "other")
    result = doctor(kb)
    assert integrity(result) == [check("PASS")]
    assert projections(result) == []
    assert old in _members(config.import_root)
    assert before <= sources_hit(kb)


def test_publication_rewrites_lost_catalogue_rows(config, kb):
    import_notes(kb)
    old = first_key(config)
    before = sources_hit(kb)
    assert before
    with closing(sqlite3.connect(_catalogue_file(config.import_root))) as db, db:
        assert db.execute("DELETE FROM catalogue_units WHERE gen = ?", (old,)).rowcount >= 1
    assert sources_hit(kb) == set()
    assert projections(doctor(kb)) == [failed(f"catalogue:{old}")]

    assert_repaired(config, kb, old, before)


def test_publication_replaces_junk_catalogue(config, kb):
    import_notes(kb)
    old = first_key(config)
    before = sources_hit(kb)
    assert before
    _catalogue_file(config.import_root).write_bytes(b"not a database\n" * 100)
    assert projections(doctor(kb)) == [failed(f"catalogue:{old}")]

    assert_repaired(config, kb, old, before)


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


@pytest.mark.parametrize("damage", [member_gone, units_gone, other_hash, other_row_count])
def test_publication_repairs_what_doctor_reports(config, kb, damage):
    import_notes(kb)
    old = first_key(config)
    before = sources_hit(kb)
    with closing(sqlite3.connect(_catalogue_file(config.import_root))) as db, db:
        assert damage(db, old).rowcount >= 1
    assert projections(doctor(kb)) == [failed(f"catalogue:{old}")]

    assert_repaired(config, kb, old, before)


def cli_view(result):
    """CLI output fields that must match across catalogue and file search."""
    return {name: result[name] for name in ("status", "snapshot", "data", "warnings")}


@pytest.mark.parametrize("fault", ["intact", "deleted_unit", "deleted_fts"])
def test_ranked_cli_catalogue_parity(config, kb, monkeypatch, fault):
    """SS-4/SS-6: ranked CLI FTS matches file search on an intact store and recovers from unit/FTS loss."""
    import_notes(kb)
    match_gen = first_key(config)
    import_notes(kb, "repair-notes.txt", "other")
    if fault != "intact":
        with closing(sqlite3.connect(_catalogue_file(config.import_root))) as db, db:
            if fault == "deleted_unit":
                db.execute("DELETE FROM catalogue_units WHERE gen = ? AND unit_id = ?", (match_gen, "body"))
            else:
                row_id, = db.execute(
                    "SELECT row_id FROM catalogue_units WHERE gen = ? AND unit_id = ?", (match_gen, "body"),
                ).fetchone()
                db.execute("DELETE FROM catalogue_fts WHERE rowid = ?", (row_id,))

    assert match_gen in _members(config.import_root)
    with closing(sqlite3.connect(_catalogue_file(config.import_root))) as db:
        cat_hits = db.execute("""
            SELECT u.unit_id FROM catalogue_fts
            JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid
            WHERE catalogue_fts MATCH ? AND u.gen = ?
        """, ("watermark", match_gen)).fetchall()
    assert cat_hits == ([("body",)] if fault == "intact" else [])

    opened = _lexical_opens(monkeypatch)
    ranked = success(kb(FTS))
    assert {path.split("/")[-2] for path in opened} == {match_gen}

    _drop_catalogue(config.import_root)
    reference = success(kb(FTS))
    assert [hit["unit_id"] for hit in reference["data"]["hits"]] == ["body"]
    assert cli_view(ranked) == cli_view(reference)
