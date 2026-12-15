import json
import multiprocessing
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from threading import Barrier

import pytest

from cognia.contracts.cks import default_root, validate_result


def _request(path="a.md", key="idem-1"):
    vectors = json.loads((default_root() / "vectors" / "capture.json").read_text(encoding="utf-8"))
    request = vectors["cases"][0]["instance"]
    request["payload"]["relative_path"] = path
    request["idempotency_key"] = key
    return request


def _service(database, root):
    from cognia.contracts.ports import CaptureContext
    from cognia.domain.capture import Capture
    from cognia.storage.capture import SQLiteCaptureStore
    from cognia.storage.registered_roots import RegisteredRoots

    store = SQLiteCaptureStore(database)
    ctx = CaptureContext("actor-1", "fixture", ("engineering",), "M1")
    return Capture(store, store, RegisteredRoots({("fixture", "fixture"): root}).read), store, ctx


def _counts(database):
    with closing(sqlite3.connect(database)) as connection:
        return tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("raw_object", "source", "source_version", "capture_receipt", "outbox"))


@pytest.fixture
def capture_files(tmp_path):
    root = tmp_path / "registered"
    root.mkdir()
    content = "\uc2b9\uc778 \ud544\uc694".encode()
    (root / "a.md").write_bytes(content)
    (root / "b.md").write_bytes(content)
    return tmp_path / "authority.sqlite", root, content


def test_mfx01_at01_deduplicates_bytes_and_preserves_origins_and_versions(capture_files):
    database, root, raw = capture_files
    capture, store, ctx = _service(database, root)
    first = capture.execute(_request(), ctx)
    second = capture.execute(_request("b.md", "idem-2"), ctx)
    validate_result("capture", first)
    one = first["data"]["source_ref"]
    two = second["data"]["source_ref"]
    assert one["id"] != two["id"]
    assert one["revision"] == two["revision"] == 1
    assert store.resolve_source(ctx, one).origin.key == "a.md"
    assert store.resolve_source(ctx, two).origin.key == "b.md"
    assert store.resolve_source(ctx, one).raw_ref == store.resolve_source(ctx, two).raw_ref
    assert _counts(database) == (1, 2, 2, 2, 2)
    assert capture.execute(_request(), ctx)["data"] == first["data"]
    assert _counts(database) == (1, 2, 2, 2, 2)
    same_version = capture.execute(_request(key="idem-new"), ctx)
    assert same_version["data"]["source_ref"] == one
    assert same_version["data"]["job_id"] == first["data"]["job_id"]
    (root / "a.md").write_bytes(b"changed")
    changed = capture.execute(_request(key="idem-3"), ctx)["data"]["source_ref"]
    assert changed == {**one, "revision": 2}
    assert store.get(ctx, store.resolve_source(ctx, one).raw_ref, None) == raw
    assert _counts(database) == (2, 2, 3, 4, 3)


def test_mfx01_capture_plan_persists_the_same_scoped_source_and_revision(capture_files):
    from cognia.contracts.ports import SourceOrigin

    database, root, raw = capture_files
    _, store, ctx = _service(database, root)
    origin = SourceOrigin("path", "fixture", "a.md")
    other = replace(ctx, effective_scope_ids=("research",))
    refs = []
    for identity, content in ((ctx, raw), (ctx, raw), (ctx, b"changed"), (other, raw)):
        with store.unit_of_work(identity) as unit:
            plan = unit.plan_capture(origin, sha256(content).hexdigest())
            assert unit.connection.total_changes == 0
            unit.persist_capture(plan, raw=content)
            unit.commit()
        source = store.resolve_source(identity, plan.source_ref)
        assert source.origin == origin
        assert store.get(identity, source.raw_ref, None) == content
        refs.append(source.source_ref)

    first, duplicate, next_revision, scoped = refs
    assert duplicate == first
    assert next_revision == {**first, "revision": 2}
    assert scoped["id"] != first["id"] and scoped["revision"] == 1
    assert _counts(database) == (3, 2, 3, 0, 0)


def test_mfx01_rejects_scope_outside_effective_scopes(capture_files):
    database, root, _ = capture_files
    capture, _, ctx = _service(database, root)
    request = {**_request(), "scope_ids": ["engineering", "other"]}

    assert capture.execute(request, ctx)["error"]["code"] == "DENIED"
    assert _counts(database) == (0, 0, 0, 0, 0)


def test_mfx02_at26_resolves_captured_anchor_after_file_changes(capture_files):
    from cognia.contracts.ports import NotFound
    from cognia.domain.anchors import make_anchor, trace_anchor

    database, root, _ = capture_files
    raw = bytes.fromhex("eab080410d0a")
    (root / "a.md").write_bytes(raw)
    capture, store, ctx = _service(database, root)
    source = capture.execute(_request(), ctx)["data"]["source_ref"]
    fp = sha256(b"fixture-parser").hexdigest()
    anchor = make_anchor(source, raw, 4, 6, fp)
    (root / "a.md").unlink()
    assert trace_anchor(ctx, anchor, fp, store, store) == b"\r\n"
    with pytest.raises(NotFound):
        trace_anchor(replace(ctx, effective_scope_ids=("other",)), anchor, fp, store, store)


def _capture_and_die(database, root):
    from cognia.storage.capture import SQLiteCaptureUnitOfWork

    commit = SQLiteCaptureUnitOfWork.commit

    def commit_then_die(self):
        commit(self)
        os._exit(42)

    SQLiteCaptureUnitOfWork.commit = commit_then_die
    capture, _, ctx = _service(database, root)
    capture.execute(_request(), ctx)


def test_mfx14_x03_x21_replays_after_process_dies_at_commit(capture_files):
    database, root, _ = capture_files
    process = multiprocessing.get_context("spawn").Process(target=_capture_and_die, args=(database, root))
    process.start()
    try:
        process.join(15)
        assert process.exitcode == 42
    finally:
        if process.is_alive():
            process.kill()
            process.join()
        process.close()

    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        original = json.loads(connection.execute("SELECT result_json FROM capture_receipt").fetchone()[0])
    (root / "a.md").unlink()
    capture, _, ctx = _service(database, root)
    with capture.authority.unit_of_work(ctx) as unit:
        assert unit.connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
    replay = capture.execute(_request(), ctx)
    assert replay.pop("warnings")[0]["code"] == "IDEMPOTENT_REPLAY"
    assert replay == {key: value for key, value in original.items() if key != "warnings"}
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx15_x21_conflict_preserves_original_receipt(capture_files):
    database, root, _ = capture_files
    capture, _, ctx = _service(database, root)
    original = capture.execute(_request(), ctx)
    conflict = capture.execute(_request("b.md"), ctx)
    assert conflict["status"] == "FAILED"
    assert conflict["error"]["code"] == "CONFLICT"
    validate_result("capture", conflict)
    with closing(sqlite3.connect(database)) as connection:
        assert json.loads(connection.execute("SELECT result_json FROM capture_receipt").fetchone()[0]) == original
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx15_same_key_different_scopes_conflicts(capture_files):
    database, root, _ = capture_files
    capture, _, ctx = _service(database, root)
    ctx = replace(ctx, effective_scope_ids=("engineering", "other"))
    request = {**_request(), "scope_ids": ["engineering", "other"]}

    original = capture.execute(request, ctx)
    assert original["status"] == "ACCEPTED"
    equivalent = {**request, "scope_ids": ["other", "engineering", "engineering"]}
    replay = capture.execute(equivalent, ctx)
    assert replay["data"] == original["data"]
    assert replay["warnings"][0]["code"] == "IDEMPOTENT_REPLAY"

    conflict = capture.execute(_request(), ctx)
    assert conflict["error"]["code"] == "CONFLICT"
    assert capture.execute(request, ctx)["data"] == original["data"]
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx15_x21_conflicting_concurrent_retry_leaves_no_unreferenced_raw_object(capture_files):
    from cognia.domain.capture import Capture

    database, root, _ = capture_files
    (root / "b.md").write_bytes(b"different bytes")
    capture, store, ctx = _service(database, root)
    both_passed_receipt_lookup = Barrier(2, timeout=10)

    def read(ctx, root_id, path, limit):
        both_passed_receipt_lookup.wait()
        return capture.read_registered(ctx, root_id, path, limit)

    concurrent_capture = Capture(store, store, read)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda request: concurrent_capture.execute(request, ctx),
                                    [_request(), _request("b.md")]))
    accepted, rejected = sorted(results, key=lambda result: result["status"])
    assert accepted["status"] == "ACCEPTED"
    assert rejected["error"]["code"] == "CONFLICT"
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx14_x03_x21_concurrent_retries_share_one_receipt_and_outbox_event(capture_files):
    from cognia.domain.capture import Capture

    database, root, _ = capture_files
    capture, store, ctx = _service(database, root)
    both_passed_receipt_lookup = Barrier(2, timeout=10)

    def read(ctx, root_id, path, limit):
        both_passed_receipt_lookup.wait()
        return capture.read_registered(ctx, root_id, path, limit)

    concurrent_capture = Capture(store, store, read)
    requests = [_request(), {**_request(), "request_id": "req-retry"}]
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.map(lambda request: concurrent_capture.execute(request, ctx), requests)
    assert first["data"] == second["data"]
    assert first["request_id"] == second["request_id"]
    assert sorted([len(first["warnings"]), len(second["warnings"])]) == [0, 1]
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx14_x03_failed_authority_write_leaves_only_staged_object(capture_files, monkeypatch):
    from cognia.storage.capture import SQLiteCaptureUnitOfWork

    database, root, _ = capture_files
    capture, _, ctx = _service(database, root)

    def fail_append(self, event):
        raise RuntimeError("simulated failure before commit")

    with monkeypatch.context() as patch:
        patch.setattr(SQLiteCaptureUnitOfWork, "append_outbox", fail_append)
        with pytest.raises(RuntimeError, match="before commit"):
            capture.execute(_request(), ctx)
    assert _counts(database) == (1, 0, 0, 0, 0)
    assert capture.execute(_request(), ctx)["status"] == "ACCEPTED"
    assert _counts(database) == (1, 1, 1, 1, 1)


def test_mfx01_at01_rejects_unregistered_root_and_contract_invalid_path(capture_files):
    from cognia.contracts.cks import ContractViolation

    database, root, _ = capture_files
    capture, _, ctx = _service(database, root)
    with pytest.raises(ContractViolation):
        capture.execute(_request("../outside.md"), ctx)
    request = _request()
    request["payload"]["root_id"] = "unknown"
    assert capture.execute(request, ctx)["error"]["code"] == "NOT_FOUND"
    assert _counts(database) == (0, 0, 0, 0, 0)


def test_mfx01_at01_captures_inline_contract_form(capture_files):
    database, root, _ = capture_files
    capture, store, ctx = _service(database, root)
    request = _request()
    request["payload"] = {"content_utf8": "\uac00A\r\n", "origin_key": "clip-1"}
    result = capture.execute(request, ctx)
    version = store.resolve_source(ctx, result["data"]["source_ref"])
    assert version.origin.key == "clip-1"
    assert store.get(ctx, version.raw_ref, None) == bytes.fromhex("eab080410d0a")
