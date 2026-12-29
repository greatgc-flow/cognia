"""`cognia kb remove` as a user runs it, and what search says about a file that is gone."""

import sqlite3
from contextlib import closing

import pytest

from cognia.application.refusal import REASONS
from cognia.contracts import cks
from tests.application.test_facade import NEWER_UNCHANGED
from tests.cli.test_evidence import durable_state, refused
from tests.storage.test_migrations import add_newer_step, crash_after_newer_step, ledger_files


PATH = "회의 자료/notes.txt"
RENAMED = "회의 자료/minutes.txt"
SEARCH = ["search", "watermark", "--mode", "fts"]
REMOVE = ["remove", "--root-id", "documents", "--relative-path"]


def write_notes(home):
    (home.documents / ".cognia-root").write_bytes(b"cognia\n")
    path = home.documents / PATH
    path.parent.mkdir()
    path.write_bytes("첫 줄\r\n검토 watermark\r\n".encode())
    return path


def run(home, capsys, command, status="OK"):
    code, result = home.kb(command, capsys)
    cks.validate("envelope.result", result)
    assert (code, result["status"], result["error"]) == (0, status, None), result
    return result


def ingest(home, capsys, path, key):
    command = ["ingest", "--root-id", "documents", "--relative-path", path, "--idempotency-key", key]
    return run(home, capsys, command, "ACCEPTED")["data"]


def missing_warnings(result):
    return [warning for warning in result["warnings"] if warning["code"] == "SOURCE_FILE_MISSING"]


def missing_warning(source_id):
    return {
        "code": "SOURCE_FILE_MISSING", "ref": source_id,
        "safe_message": f"File {PATH} is no longer in import root documents; run kb remove to drop it.",
    }


def capture_rows(home):
    uri = (home.documents / "capture.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        tables = [name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
        return {table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}


def evidence_pointer(home):
    uri = (home.documents / "publication.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        (generation,), = db.execute("SELECT generation FROM evidence_pointer").fetchall()
    return generation


def test_remove_unpublishes_and_keeps_raw(home, capsys):
    """Remove drops the source from search; the capture, and the trace of an old hit, stay."""
    write_notes(home)
    added = ingest(home, capsys, PATH, "first")
    hit, = run(home, capsys, SEARCH)["data"]["hits"]
    target = hit["target"]
    trace = ["trace", target["id"], "--kind", target["kind"], "--revision", str(target["revision"])]
    traced = run(home, capsys, trace)["data"]
    rows = capture_rows(home)

    removed = run(home, capsys, [*REMOVE, PATH])["data"]

    assert removed == {"removed": True, "generation": evidence_pointer(home), "source_ref": added["source_ref"]}
    assert run(home, capsys, SEARCH)["data"]["hits"] == []
    assert run(home, capsys, trace)["data"] == traced
    assert capture_rows(home) == rows
    code, again = home.kb([*REMOVE, PATH], capsys)
    cks.validate("envelope.result", again)
    assert (code, again["status"]) == (1, "FAILED")
    assert (again["error"]["code"], again["error"]["safe_message"]) == REASONS["NOT_PUBLISHED"]


def test_deleted_source_is_not_silent_evidence(home, capsys):
    """A hit whose file is gone says so, and remove drops it."""
    path = write_notes(home)
    source_id = ingest(home, capsys, PATH, "first")["source_ref"]["id"]
    assert missing_warnings(run(home, capsys, SEARCH)) == []

    path.unlink()
    found = run(home, capsys, SEARCH)

    assert len(found["data"]["hits"]) == 1
    assert missing_warnings(found) == [missing_warning(source_id)]
    run(home, capsys, [*REMOVE, PATH])
    assert run(home, capsys, SEARCH)["data"]["hits"] == []


def test_renamed_file_is_found_once_after_remove(home, capsys):
    """After a rename, removing the old path leaves only the new one in search."""
    path = write_notes(home)
    first = ingest(home, capsys, PATH, "first")["source_ref"]
    path.rename(home.documents / RENAMED)
    second = ingest(home, capsys, RENAMED, "second")["source_ref"]
    both = run(home, capsys, SEARCH)
    assert len(both["data"]["hits"]) == 2
    assert missing_warnings(both) == [missing_warning(first["id"])]

    run(home, capsys, [*REMOVE, PATH])

    found = run(home, capsys, SEARCH)
    hit, = found["data"]["hits"]
    assert hit["anchors"][0]["source"] == second
    assert missing_warnings(found) == []


def test_remove_newer_import_ledger_preserves_generation_and_pointer(home, capsys):
    """A still removable source stays published when a later release wrote the import ledger."""
    write_notes(home)
    ingest(home, capsys, PATH, "first")
    pointer = evidence_pointer(home)
    add_newer_step(home.documents / "publication.sqlite")
    before = durable_state(home)

    refused(home, capsys, [*REMOVE, PATH], NEWER_UNCHANGED)

    assert evidence_pointer(home) == pointer
    assert durable_state(home) == before


@pytest.mark.parametrize("shm", [True, False], ids=["shm", "no-shm"])
@pytest.mark.parametrize("ledger", ["documents", "service"])
def test_remove_keeps_the_unmerged_wal_of_a_newer_ledger(home, capsys, ledger, shm):
    """The refused command changes no byte of the ledger or its WAL and adds no side file."""
    write_notes(home)
    ingest(home, capsys, PATH, "first")
    path = getattr(home, ledger) / "publication.sqlite"
    crash_after_newer_step(path, shm=shm)
    before = ledger_files(path)

    refused(home, capsys, [*REMOVE, PATH], NEWER_UNCHANGED)

    assert ledger_files(path) == before


def test_remove_newer_service_ledger_explains_refusal(home, capsys):
    write_notes(home)
    ingest(home, capsys, PATH, "first")
    add_newer_step(home.service / "publication.sqlite")
    before = durable_state(home)

    refused(home, capsys, [*REMOVE, PATH], NEWER_UNCHANGED)

    assert durable_state(home) == before
