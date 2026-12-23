"""Removing a published source hides it from the next generation and nothing else."""

import pytest

from cognia.application import evidence
from cognia.application.refusal import REASONS, Refused, explain
from cognia.storage import publish
from tests.application.test_evidence import (
    FTS, REPAIR_RAW, ROOT_ID, config as config, import_notes, kb as kb, success,
)
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


PATH = "review-notes.txt"


class Crash(RuntimeError):
    pass


def unpublish(config):
    return evidence.open_evidence(config.service_root).unpublish(ROOT_ID, PATH)


def hits(kb, command=FTS):
    return success(kb(command))["data"]["hits"]


def job_status(kb, job_id):
    result = success(kb(("job", "status", job_id)))
    assert result["warnings"] == []
    return result["data"]


def evidence_state(config):
    """The evidence pointer and the number of evidence generations."""
    return (
        config.rows("SELECT generation FROM evidence_pointer", database="publication.sqlite"),
        config.rows("SELECT COUNT(*) FROM evidence_generation", database="publication.sqlite"),
    )


def test_remove_twice_is_not_found(config, kb):
    """A removed source leaves search, its job stays SUCCEEDED, and a second remove writes nothing."""
    job_id = import_notes(kb)["job_id"]
    published = job_status(kb, job_id)
    assert published["state"] == "SUCCEEDED"
    assert len(hits(kb)) == 1

    unpublish(config)

    assert hits(kb) == []
    assert job_status(kb, job_id) == published | {"searchable_snapshot": None}
    state = evidence_state(config)
    with pytest.raises(Refused) as caught:
        unpublish(config)
    assert explain(caught.value) == REASONS["NOT_PUBLISHED"]
    assert evidence_state(config) == state


def test_remove_refused_while_job_waits(config, kb, monkeypatch):
    """A captured revision that is not published yet blocks remove until its job completes."""
    import_notes(kb)
    (config.import_root / PATH).write_bytes(REPAIR_RAW)
    with monkeypatch.context() as patch:
        patch.setattr(
            evidence.ingest.EvidenceWorkflow, "publish_capture",
            lambda *args, **kwargs: publish.PublishResult("0" * 64, swapped=True),
        )
        waiting = import_notes(kb, key="review-second")["job_id"]
    state = evidence_state(config)

    with pytest.raises(Refused) as caught:
        unpublish(config)

    code, text = REASONS["JOB_WAITING"]
    assert explain(caught.value) == (code, text.format(job_id=waiting))
    assert evidence_state(config) == state
    assert len(hits(kb)) == 1

    import_notes(kb, key="review-second")  # the replay completes the waiting job
    assert job_status(kb, waiting)["state"] == "SUCCEEDED"
    sealant = ("search", "sealant", "--mode", "fts")
    assert len(hits(kb, sealant)) == 1
    unpublish(config)
    assert hits(kb, sealant) == []


def test_readd_same_bytes_is_found_once(config, kb):
    """The same bytes added again after remove are searchable exactly once."""
    import_notes(kb)
    unpublish(config)
    assert hits(kb) == []

    again = import_notes(kb, key="review-again")

    hit, = hits(kb)
    assert hit["anchors"][0]["source"] == again["source_ref"]
    assert job_status(kb, again["job_id"])["state"] == "SUCCEEDED"


def test_readd_twice_does_not_republish(config, kb):
    """A second add after the re-add is accepted and writes no new generation."""
    import_notes(kb)
    unpublish(config)
    import_notes(kb, key="review-again")
    assert len(hits(kb)) == 1
    state = evidence_state(config)

    third = import_notes(kb, key="review-third")

    assert len(hits(kb)) == 1
    assert evidence_state(config) == state
    assert job_status(kb, third["job_id"])["state"] == "SUCCEEDED"


def test_remove_crash_before_swap_writes_nothing(config, kb, monkeypatch):
    """A remove that dies before the pointer swap changes nothing and can be run again."""
    import_notes(kb)
    state = evidence_state(config)

    def crash(*args, **kwargs):
        raise Crash("before the swap")

    with monkeypatch.context() as patch:
        patch.setattr(publish.Publisher, "_swap", crash)
        with pytest.raises(Crash):
            unpublish(config)

    assert evidence_state(config) == state
    assert len(hits(kb)) == 1
    unpublish(config)  # control: without the crash the same call does move the pointer
    assert evidence_state(config) != state
    assert hits(kb) == []
