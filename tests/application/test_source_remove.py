"""Removing a published source hides it from the next generation and nothing else."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest

from cognia.application import evidence
from cognia.application.refusal import REASONS, Refused, explain
from cognia.contracts import cks
from cognia.runtime.leases import LeaseStore
from cognia.storage import publish
from cognia.storage.namespace import NamespaceBusy
from tests.application.test_evidence import (
    FTS, RAW, REPAIR_RAW, ROOT_ID, config as config, failed_read, import_notes, ingest_args, kb as kb, success,
    trace_args,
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


SEALANT = ("search", "sealant", "--mode", "fts")
REMOVE = ("remove", "--root-id", ROOT_ID, "--relative-path", PATH)


def remove_other(config, path="repair-notes.txt"):
    return evidence.open_evidence(config.service_root).unpublish(ROOT_ID, path)


def assert_refused_since_removal(config, kb, key):
    """Replaying `key` is refused and writes no generation."""
    state = evidence_state(config)
    code, result = kb(ingest_args(PATH, key))
    cks.validate_result("capture", result)
    assert (code, result["status"]) == (1, "FAILED"), result
    assert (result["error"]["code"], result["error"]["safe_message"]) == REASONS["REMOVED_SINCE"]
    assert evidence_state(config) == state


def test_trace_of_each_removed_source_reads_its_own_unit(config, kb):
    first = import_notes(kb)["source_ref"]
    target_a = hits(kb)[0]["target"]
    traced_a = success(kb(trace_args(target_a)))["data"]
    unpublish(config)
    second = import_notes(kb, "repair-notes.txt", "other")["source_ref"]
    target_b = hits(kb, SEALANT)[0]["target"]
    traced_b = success(kb(trace_args(target_b)))["data"]
    remove_other(config)

    assert success(kb(trace_args(target_a)))["data"] == traced_a
    assert success(kb(trace_args(target_b)))["data"] == traced_b
    assert first in traced_a["nodes"] and second in traced_b["nodes"]


def test_replayed_key_does_not_undo_remove(config, kb):
    import_notes(kb, key="k")
    unpublish(config)

    assert_refused_since_removal(config, kb, "k")
    assert hits(kb) == []

    import_notes(kb, key="k2")
    assert len(hits(kb)) == 1
    import_notes(kb, key="k2")
    assert len(hits(kb)) == 1
    unpublish(config)
    assert_refused_since_removal(config, kb, "k2")


def test_new_key_that_failed_to_publish_still_adds_the_file_again(config, kb, monkeypatch):
    import_notes(kb, key="k")
    unpublish(config)
    with monkeypatch.context() as patch:
        patch.setattr(publish.Publisher, "_swap", lambda *args, **kwargs: False)
        assert kb(ingest_args(PATH, "k2"))[1]["error"]["code"] == "UNAVAILABLE"

    import_notes(kb, key="k2")

    assert len(hits(kb)) == 1


def test_replay_of_an_older_revision_does_not_undo_remove(config, kb):
    import_notes(kb, key="k1")
    (config.import_root / PATH).write_bytes(REPAIR_RAW)
    import_notes(kb, key="k2")
    unpublish(config)
    (config.import_root / PATH).write_bytes(RAW)  # a key replays only with the bytes it captured

    assert_refused_since_removal(config, kb, "k1")
    assert hits(kb) == [] and hits(kb, SEALANT) == []


def test_file_changed_and_changed_back_is_searchable_after_remove(config, kb):
    import_notes(kb, key="k1")
    unpublish(config)
    (config.import_root / PATH).write_bytes(REPAIR_RAW)
    import_notes(kb, key="k2")
    assert len(hits(kb, SEALANT)) == 1
    (config.import_root / PATH).write_bytes(RAW)

    import_notes(kb, key="k3")

    assert len(hits(kb)) == 1 and hits(kb, SEALANT) == []


@pytest.mark.parametrize("patched", [True, False], ids=["long-path", "short-path"])
def test_missing_file_warning_fits_the_contract(config, kb, patched):
    import_notes(kb)
    key = "d/" * 300 + "tail-notes.txt" if patched else "gone.txt"
    with closing(sqlite3.connect(config.import_root / "capture.sqlite")) as db, db:
        db.execute("UPDATE source SET origin_key = ?", (key,))

    result = success(kb(FTS))

    cks.validate_result("search", result)
    message, = [w["safe_message"] for w in result["warnings"] if w["code"] == "SOURCE_FILE_MISSING"]
    if patched:
        assert len(message) == 512 and message.startswith("File ...") and "tail-notes.txt is no longer" in message
    else:
        assert message == f"File gone.txt is no longer in import root {ROOT_ID}; run kb remove to drop it."


def test_missing_file_is_reported_when_warnings_are_full(config, kb, monkeypatch):
    ref = import_notes(kb)["source_ref"]
    service = evidence.open_evidence(config.service_root)
    origin = SimpleNamespace(kind="path", root_id=ROOT_ID, key="gone.txt")
    found = {(ref["namespace"], ref["kind"], ref["id"], ref["revision"]): SimpleNamespace(origin=origin)}
    monkeypatch.setattr(service, "_capture_reader",
                        lambda: SimpleNamespace(resolve_sources=lambda ctx, refs: found))
    warnings = [{"code": "RESULT_TRUNCATED", "ref": str(n), "safe_message": "x"} for n in range(100)]

    service._warn_missing_files(service.identity, [SimpleNamespace(anchor={"source": ref})], warnings)

    cks.validate("common#Warnings", warnings)
    assert warnings == [
        {"code": "RESULT_TRUNCATED", "ref": None, "safe_message": "100 notices. x"},
        {"code": "SOURCE_FILE_MISSING", "ref": None,
         "safe_message": f"1 files are no longer in import root {ROOT_ID}; run kb remove to drop them."},
    ]


def test_waiting_job_text_says_to_run_the_same_ingest_again(config, kb):
    text = explain(Refused("JOB_WAITING", job_id="capture-x"))[1]
    assert "capture-x" in text and "same `kb ingest` command" in text and "same key" in text
    assert "kb job status" not in text


def test_hidden_published_source_is_not_published_to_this_caller(config, kb):
    config.policy.denied_ref = import_notes(kb)["source_ref"]
    state = evidence_state(config)

    with pytest.raises(Refused) as caught:
        unpublish(config)

    assert explain(caught.value) == REASONS["NOT_PUBLISHED"]
    assert evidence_state(config) == state


def _busy(patch):
    def busy(*args, **kwargs):
        raise NamespaceBusy("busy")

    patch.setattr(evidence, "open_namespace", busy)


def _lost_lease(patch):
    def claim(*args, **kwargs):
        raise ValueError("DEADLINE")

    patch.setattr(LeaseStore, "claim", claim)


def _moved_pointer(patch):
    current, calls = publish.Publisher.current, []

    def stale_once(self, ctx, *, view="canonical"):
        calls.append(view)
        return "0" * 64 if len(calls) == 1 else current(self, ctx, view=view)

    patch.setattr(publish.Publisher, "current", stale_once)


def _file_error(error):
    def install(patch):
        def swap(*args, **kwargs):
            raise error

        patch.setattr(publish.Publisher, "_swap", swap)

    return install


@pytest.mark.parametrize(("fault", "message"), [
    (_busy, "Remove could not finish. Run it again."),
    (_lost_lease, "Remove could not finish. Run it again."),
    (_moved_pointer, "Remove could not finish. Run it again."),
    (_file_error(OSError(28, "full")),
     "A drive used by the knowledge base is full or over its quota. Free space, then retry the same request."),
    (_file_error(PermissionError(13, "in use")), "Remove could not finish. Run it again."),
], ids=["busy", "lease", "pointer", "file", "sharing"])
def test_remove_that_can_be_run_again_says_so(config, kb, monkeypatch, fault, message):
    import_notes(kb)
    state = evidence_state(config)
    with monkeypatch.context() as patch:
        fault(patch)
        code, result = kb(REMOVE)

    assert (code, result["status"], result["snapshot"], result["data"], result["warnings"]) == (
        1, "FAILED", None, None, [],
    )
    assert result["error"] == {"code": "UNAVAILABLE", "retryable": True, "safe_message": message}
    assert str(config.import_root) not in json.dumps(result, ensure_ascii=False).replace("\\\\", "\\")
    assert evidence_state(config) == state
    success(kb(REMOVE))


def test_remove_with_an_index_that_needs_rebuild_names_the_command(config, kb, monkeypatch):
    import_notes(kb)

    def carry(*args, **kwargs):
        raise RuntimeError("rebuild required: re-ingest from source")

    monkeypatch.setattr(publish.Publisher, "_carry", carry)

    code, result = kb(REMOVE)

    assert (code, result["status"]) == (1, "FAILED")
    assert (result["error"]["code"], result["error"]["safe_message"]) == REASONS["REBUILD_REQUIRED"]
    assert "kb ingest" in result["error"]["safe_message"]


def test_removed_sources_survive_an_unrelated_publication(config, kb):
    job_id = import_notes(kb)["job_id"]
    target = hits(kb)[0]["target"]
    traced = success(kb(trace_args(target)))["data"]
    unpublish(config)

    import_notes(kb, "repair-notes.txt", "other")

    with pytest.raises(Refused) as caught:
        unpublish(config)
    assert explain(caught.value) == REASONS["NOT_PUBLISHED"]
    assert success(kb(trace_args(target)))["data"] == traced
    assert job_status(kb, job_id)["state"] == "SUCCEEDED"


def test_removed_hit_is_not_read_or_packed(config, kb):
    import_notes(kb)
    target = hits(kb)[0]["target"]
    read = ("read", target["id"], "--revision", str(target["revision"]))
    success(kb(read))
    assert success(kb(("context", "watermark")))["data"]["groups"]
    unpublish(config)

    failed_read(kb(read), "NOT_FOUND")
    assert success(kb(("context", "watermark")))["data"]["groups"] == []


def test_remove_is_denied_to_other_scopes_and_non_owners(config, kb):
    import_notes(kb)
    state = evidence_state(config)
    service = evidence.open_evidence(config.service_root)
    with pytest.raises(PermissionError):
        service.unpublish(ROOT_ID, PATH, scope_ids=("outside-grant",))
    config.identity = replace(config.identity, role="reader")
    with pytest.raises(PermissionError):
        unpublish(config)

    assert evidence_state(config) == state


def test_removed_and_suppressed_source_is_not_traced(config, kb, monkeypatch):
    import_notes(kb)
    target = hits(kb)[0]["target"]
    unpublish(config)
    success(kb(trace_args(target)))

    monkeypatch.setattr(publish, "suppressed", lambda *args: True)

    failed_read(kb(trace_args(target)), "NOT_FOUND")


@pytest.mark.parametrize("others", [True, False], ids=["one-of-two", "only-source"])
def test_service_works_after_remove(config, kb, others):
    job_id = import_notes(kb)["job_id"]
    if others:
        import_notes(kb, "repair-notes.txt", "other")
    unpublish(config)

    doctor = success(kb(("doctor",)))["data"]
    assert [check for check in doctor["checks"] if check["state"] == "FAIL"] == []
    assert success(kb(("reindex",)))["data"] == {"reindexed": [], "failed": [], "skipped": [], "remaining": 0}
    assert hits(kb) == []
    assert len(hits(kb, SEALANT)) == int(others)
    assert job_status(kb, job_id)["state"] == "SUCCEEDED"
