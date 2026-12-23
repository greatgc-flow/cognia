"""`kb doctor` names damaged projections that the caller may see, and no others."""

import json
import os
import sqlite3
from contextlib import closing

import pytest

from cognia.contracts import cks
from cognia.storage import publish
from cognia.storage.publish import Publisher
from tests.application.test_evidence import (
    GENERATIONS,
    config as config,
    import_notes,
    kb as kb,
    success,
    two_sources,
)
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


@pytest.fixture(autouse=True)
def doctor_grants_no_source(config, monkeypatch):
    """As in the built-in policy, "doctor" allows no source ref: visibility has to come from search."""
    authorize = config.policy.authorize
    monkeypatch.setattr(config.policy, "authorize", lambda actor, action, ref, epoch: (
        (action != "doctor" or ref is None) and authorize(actor, action, ref, epoch)
    ))


def doctor(kb):
    result = success(kb(("doctor",)))
    cks.validate_result("doctor", result)
    return result


def integrity(result):
    return [check for check in result["data"]["checks"] if check["check"] == "sqlite_integrity"]


def projections(result):
    return [item for item in result["data"]["dependency_status"] if item["name"] == "evidence-projections"]


def check(state):
    return {"check": "sqlite_integrity", "required": False, "state": state}


def failed(detail_code):
    return {"name": "evidence-projections", "required": False, "state": "FAILED", "detail_code": detail_code}


def first_key(config):
    return config.rows(GENERATIONS, database="publication.sqlite")[0][0]


def flip_byte(config, key, name):
    """Change one byte and restore the mtime, so only a content hash can see the damage."""
    path = config.import_root / "projections" / key / name
    before = path.stat()
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 1
    path.write_bytes(raw)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


def assert_damage_named(config, kb, name):
    two_sources(kb)
    old = first_key(config)
    flip_byte(config, old, name)
    result = doctor(kb)
    assert integrity(result) == [check("FAIL")]
    assert projections(result) == [failed(f"projection:{old}")]


def test_doctor_reports_hidden_bitrot(config, kb):
    assert_damage_named(config, kb, "lexical.sqlite")


def test_doctor_reports_damaged_wiki(config, kb):
    assert_damage_named(config, kb, "wiki.md")


def refused_file(config, key):
    """A second hard link makes the publisher refuse the file."""
    wiki = config.import_root / "projections" / key / "wiki.md"
    os.link(wiki, wiki.with_name("second-link"))


def unverified_artifact(config, key):
    """A pre-IMP-5 manifest entry, which search and carry refuse until a rebuild."""
    with closing(sqlite3.connect(config.import_root / "publication.sqlite")) as db, db:
        generation, raw = db.execute(
            "SELECT generation, manifest FROM evidence_generation ORDER BY event_id DESC LIMIT 1").fetchone()
        manifest = json.loads(raw)
        del manifest["carried"][key]["verified_lexical_hash"]
        db.execute("UPDATE evidence_generation SET manifest=? WHERE generation=?", (json.dumps(manifest), generation))


@pytest.mark.parametrize("damage", [refused_file, unverified_artifact])
def test_doctor_names_unreadable_source(config, kb, damage):
    two_sources(kb)
    old = first_key(config)
    damage(config, old)
    result = doctor(kb)
    assert integrity(result) == [check("FAIL")]
    assert projections(result) == [failed(f"projection:{old}")]


def test_doctor_hidden_source_not_named(config, kb):
    first, _ = two_sources(kb)
    old = first_key(config)
    flip_byte(config, old, "lexical.sqlite")
    config.policy.denied_ref = first
    result = doctor(kb)
    assert integrity(result) == [check("PASS")]
    assert projections(result) == []
    assert old not in str(result) and first["id"] not in str(result)


def test_doctor_source_revoked_mid_sweep_not_named(config, kb, monkeypatch):
    first, _ = two_sources(kb)
    old = first_key(config)
    flip_byte(config, old, "lexical.sqlite")
    real = publish._verified_and_intact

    def revoke(staged, artifact):
        config.policy.denied_ref = first
        return real(staged, artifact)

    monkeypatch.setattr(publish, "_verified_and_intact", revoke)
    result = doctor(kb)
    assert config.policy.denied_ref == first
    assert integrity(result) == [check("PASS")]
    assert projections(result) == []


def test_doctor_not_run_without_publication(kb):
    result = doctor(kb)
    assert integrity(result) == [check("NOT_RUN")]
    assert projections(result) == []


def test_doctor_cap_256(kb, monkeypatch):
    import_notes(kb)
    codes = tuple(f"projection:{number:064x}" for number in range(300))
    monkeypatch.setattr(Publisher, "damaged_pinned", lambda self, ctx, token: codes)
    result = doctor(kb)
    assert integrity(result) == [check("FAIL")]
    assert projections(result) == [failed(code) for code in (*codes[:253], "projection:more")]
    assert len(result["data"]["dependency_status"]) == 256
