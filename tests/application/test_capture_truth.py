"""The capture result and the job status report what was really published and indexed."""

from hashlib import sha256

import pytest

from cognia.application import evidence
from cognia.application.evidence_config import _LocalEvidenceConfig
from cognia.storage import publish
from tests.application.test_evidence import config as config, import_notes, ingest_args, kb as kb, success
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


NOT_SEARCHABLE = (
    "{} of {} lines ({} bytes) are not valid UTF-8 and are not searchable; save the file as UTF-8."
)


def job_status(kb, job_id):
    return success(kb(("job", "status", job_id)))


def test_status_reads_publication(config, kb):
    job_id = import_notes(kb)["job_id"]
    [(generation, event_id)] = config.rows(
        "SELECT g.generation, g.event_id FROM evidence_pointer p"
        " JOIN evidence_generation g USING (namespace, generation)",
        database="publication.sqlite",
    )

    status = job_status(kb, job_id)
    data = status["data"]

    assert data["state"] == "SUCCEEDED"
    assert data["counts"] == {"total": 1, "succeeded": 1, "failed": 0, "pending": 0, "cancelled": 0}
    assert data["committed_revision"] == event_id
    assert data["searchable_snapshot"] == generation != "evidence-empty"
    assert status["warnings"] == []


def test_status_before_publication_is_projecting(config, kb, monkeypatch):
    monkeypatch.setattr(
        evidence.ingest.EvidenceWorkflow, "publish_capture",
        lambda *args, **kwargs: publish.PublishResult("0" * 64, swapped=True),
    )
    job_id = import_notes(kb)["job_id"]

    status = job_status(kb, job_id)
    data = status["data"]

    assert data["counts"] == {"total": 1, "succeeded": 0, "failed": 0, "pending": 1, "cancelled": 0}
    assert data["state"] == "PROJECTING"
    assert (data["committed_revision"], data["searchable_snapshot"]) == (None, None)
    assert [warning["code"] for warning in status["warnings"]] == ["PROJECTION_PENDING"]


@pytest.mark.parametrize(("raw", "counted"), [
    pytest.param(
        b"meeting notes\r\n" + "회의 자료\r\n".encode("cp949") + b"watermark\n", (1, 3, 11), id="cp949",
    ),
    # Only the line holding the byte order mark fails to decode; the trailing NUL is a line of its own.
    pytest.param(b"\xff\xfe" + "notes\n".encode("utf-16-le"), (1, 2, 13), id="utf-16"),
    # No line at all is searchable: the job still ends once its publication is done.
    pytest.param("회의 자료\r\n".encode("cp949") * 2, (2, 2, 22), id="cp949-only"),
    pytest.param(b"\xff\xfe" + "notes".encode("utf-16-le"), (1, 1, 12), id="utf-16-one-line"),
])
def test_non_utf8_lines_are_counted_in_capture_and_status(config, kb, raw, counted):
    # The built-in renderer assigns one unit per searchable line of any file.
    config.render = _LocalEvidenceConfig.render
    (config.import_root / "minutes.txt").write_bytes(raw)
    expected = [{"code": "LINES_NOT_SEARCHABLE", "ref": None, "safe_message": NOT_SEARCHABLE.format(*counted)}]

    captured = success(kb(ingest_args("minutes.txt", "minutes")), "ACCEPTED")

    assert captured["warnings"] == expected
    status = job_status(kb, captured["data"]["job_id"])
    assert status["warnings"] == expected
    assert (status["data"]["state"], status["data"]["counts"]["pending"]) == ("SUCCEEDED", 0)
    source = captured["data"]["source_ref"]
    assert config.rows(f"SELECT raw_hash FROM source_version WHERE source_id = '{source['id']}'") == [
        (sha256(raw).hexdigest(),),
    ]

    clean = success(kb(ingest_args("review-notes.txt", "review-primary")), "ACCEPTED")
    assert clean["warnings"] == []
    assert job_status(kb, clean["data"]["job_id"])["warnings"] == []
