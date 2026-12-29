"""F01–F06 and F10 through the configured local knowledge base CLI."""

import ctypes
import errno
import json
import os
import stat
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from cognia.application import evidence, ingest, kb_folder
from cognia.cli import evidence as cli_evidence
from cognia.contracts import cks
from cognia.storage import publish
from tests.application.test_facade import NEWER_SAVED, NEWER_UNCHANGED
from tests.application.test_private_folders import directory_alias
from tests.cli.test_evidence import durable_state
from tests.storage.test_migrations import add_newer_step


FOLDER = ("ingest", "--root-id", "documents")
OUTCOMES = ("added", "updated", "unchanged", "skipped", "failed", "missing", "not_run")
DENIED = "Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server."
BUSY = "The knowledge base is busy (another cognia command is writing). Retry when it has finished."
FULL = "A drive used by the knowledge base is full or over its quota. Free space, then retry the same request."
IO = "Reading or writing storage failed. Check the knowledge base and import drives, then retry the same request."
LOCKED = "A knowledge base or import file is locked. Close the program using it, then retry the same request."
DAMAGED = "A knowledge base database could not be read. Ask the operator to check or restore it, then retry the same request."
UNFINISHED = (
    "Processing did not finish. Retry the same request. If it repeats, check free space on the drive "
    "that holds the knowledge base."
)
PC_BUSY = "The PC is busy. Run the same command again."


def _mark(home):
    (home.documents / ".cognia-root").write_text("synthetic import root\n", encoding="utf-8")


@pytest.fixture
def marked_home(home):
    _mark(home)
    return home


def _write(home, name, word):
    path = home.documents / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"The inventory describes the {word} for visitors.\n", encoding="utf-8")
    return path


def _single(name, key):
    return (*FOLDER, "--relative-path", name, "--idempotency-key", key)


def _capture(home, capsys, name, key, *, selectors=()):
    code, result = home.kb([*selectors, *_single(name, key)], capsys)
    cks.validate_result("capture", result)
    assert (code, result["status"], result["error"]) == (0, "ACCEPTED", None)
    return result["data"]


def _files(home, capsys, expected, *, selectors=(), exit_code=0):
    code, result = home.kb([*selectors, *FOLDER], capsys)
    cks.validate("envelope.result", result)
    assert (code, result["status"], result["error"]) == (exit_code, "OK", None)
    rows = result["data"]["files"]
    assert [(row["path"], row["status"]) for row in rows] == expected
    assert result["data"]["counts"] == {
        status: sum(actual == status for _, actual in expected) for status in OUTCOMES
    }
    return {row["path"]: row for row in rows}


def _error(message, *, code="UNAVAILABLE", retryable=True):
    return {"code": code, "safe_message": message, "retryable": retryable}


def _failed(response, error):
    code, result = response
    cks.validate("envelope.result", result)
    assert (code, result["status"], result["data"], result["error"]) == (1, "FAILED", None, error)


def _hits(home, capsys, word, *, selectors=()):
    code, result = home.kb([*selectors, "search", word, "--mode", "fts"], capsys)
    cks.validate_result("search", result)
    assert (code, result["status"], result["error"]) == (0, "OK", None)
    return result["data"]["hits"]


def _one_hit(home, capsys, word, *, selectors=()):
    hit, = _hits(home, capsys, word, selectors=selectors)
    return hit["anchors"][0]["source"]


def _rows(home, sql, args=(), *, database="capture.sqlite"):
    with evidence._existing_database(home.documents / database) as db:
        return db.execute(sql, args).fetchall()


def _versions(home, name):
    return _rows(home, """
        SELECT source.source_id, source_version.revision
        FROM source JOIN source_version USING (source_id)
        WHERE source.origin_key=? ORDER BY source_version.revision, source.source_id
    """, (name,))


def _receipts(home):
    return _rows(home, "SELECT receipt_id FROM capture_receipt ORDER BY receipt_id")


def _generations(home):
    return _rows(home, "SELECT generation FROM evidence_generation ORDER BY event_id", database="publication.sqlite")


def test_folder_ingest_walks_nested_files(marked_home, capsys):
    """F01: sorted recursive ingest and the existing explicit capture contract."""
    home = marked_home
    nested = "회의/자료/notes.txt"
    _write(home, nested, "orchid")
    _write(home, "alpha.txt", "lantern")

    _files(home, capsys, [("alpha.txt", "added"), (nested, "added")])
    assert _one_hit(home, capsys, "orchid")["id"] == _versions(home, nested)[0][0]
    assert _one_hit(home, capsys, "lantern")["id"] == _versions(home, "alpha.txt")[0][0]
    assert len(_generations(home)) == 2
    assert (home.service / ".namespace.binding").is_file()

    _write(home, "manual.txt", "telescope")
    data = _capture(home, capsys, "manual.txt", "manual-capture")
    assert _one_hit(home, capsys, "telescope") == data["source_ref"]
    assert "files" not in data


def test_folder_ingest_cost_and_revisions(marked_home, capsys, monkeypatch):
    """F02: unchanged costs, successive revisions, re-add, missing and Windows spelling."""
    home = marked_home
    name, stable = "alpha.txt", "stable.txt"
    path = _write(home, name, "lantern")
    sibling = _write(home, stable, "orchid")
    _files(home, capsys, [(name, "added"), (stable, "added")])
    original = _one_hit(home, capsys, "lantern")
    receipts, generations = _receipts(home), _generations(home)
    assert len(receipts) == len(generations) == 2

    dispatch = evidence.LocalEvidence.dispatch
    capture_calls = []

    def record(self, operation, request):
        if operation == "capture":
            capture_calls.append(request["payload"]["relative_path"])
        return dispatch(self, operation, request)

    with monkeypatch.context() as patch:
        patch.setattr(evidence.LocalEvidence, "dispatch", record)
        _files(home, capsys, [(name, "unchanged"), (stable, "unchanged")])
    assert capture_calls == []
    assert (_receipts(home), _generations(home)) == (receipts, generations)

    for revision, (word, previous) in enumerate((("sundial", "lantern"), ("lantern", "sundial")), 2):
        _write(home, name, word)
        _files(home, capsys, [(name, "updated"), (stable, "unchanged")])
        assert len(_generations(home)) == len(generations) + 1
        generations = _generations(home)
        assert _one_hit(home, capsys, word) == {**original, "revision": revision}
        assert _hits(home, capsys, previous) == []
    versions = [(original["id"], revision) for revision in (1, 2, 3)]
    assert _versions(home, name) == versions

    code, removed = home.kb(["remove", "--root-id", "documents", "--relative-path", name], capsys)
    assert (code, removed["status"], removed["data"]["removed"]) == (0, "OK", True)
    assert _hits(home, capsys, "lantern") == []
    generations = _generations(home)
    _files(home, capsys, [(name, "added"), (stable, "unchanged")])
    assert len(_generations(home)) == len(generations) + 1
    assert _one_hit(home, capsys, "lantern") == {**original, "revision": 3}
    assert _versions(home, name) == versions

    sibling.unlink()
    _files(home, capsys, [(name, "unchanged"), (stable, "missing")])
    assert _one_hit(home, capsys, "orchid")["id"] == _versions(home, stable)[0][0]

    if os.name == "nt":
        receipts, generations = _receipts(home), _generations(home)
        path.rename(path.with_name("Alpha.txt"))
        _assert_case_rename_outcomes(home, capsys, name, stable)
        assert _one_hit(home, capsys, "lantern") == {**original, "revision": 3}
        assert _versions(home, name) == versions
        assert _versions(home, "Alpha.txt") == []
        assert (_receipts(home), _generations(home)) == (receipts, generations)


def _assert_case_rename_outcomes(home, capsys, original, missing):
    # The result may use the inventory spelling or the actual name on disk.
    code, result = home.kb(list(FOLDER), capsys)
    cks.validate("envelope.result", result)
    assert (code, result["status"], result["error"]) == (0, "OK", None)
    same, absent = result["data"]["files"]
    assert (same["path"].casefold(), same["status"]) == (original.casefold(), "unchanged")
    assert (absent["path"], absent["status"]) == (missing, "missing")


@pytest.mark.parametrize("file_to_folder", [True, False], ids=["file-to-folder", "folder-to-file"])
def test_f02_folder_ingest_reports_replaced_paths_missing(marked_home, capsys, file_to_folder):
    """F02: changing an entry's type leaves its captured text searchable and reports the missing path."""
    home = marked_home
    parent, child = "entry.txt", "entry.txt/notes.txt"
    old_name, new_name = (parent, child) if file_to_folder else (child, parent)
    path = _write(home, old_name, "lantern")
    _files(home, capsys, [(old_name, "added")])
    old_source = _one_hit(home, capsys, "lantern")

    path.unlink()
    if not file_to_folder:
        path.parent.rmdir()
    _write(home, new_name, "orchid")

    _files(home, capsys, sorted([(old_name, "missing"), (new_name, "added")]))
    assert _one_hit(home, capsys, "lantern") == old_source
    assert _one_hit(home, capsys, "orchid")["id"] != old_source["id"]


def test_f02_folder_walk_reports_missing_except_below_opaque_entries(monkeypatch):
    root = Path("documents")
    listings = {root: ("now-folder", "now-file", "link"), root / "now-folder": ("new.txt",)}
    modes = {
        root / "now-folder": stat.S_IFDIR,
        root / "now-folder/new.txt": stat.S_IFREG,
        root / "now-file": stat.S_IFREG,
        root / "link": stat.S_IFLNK,
    }
    captured = dict.fromkeys(("now-folder", "now-file/old.txt", "link/old.txt"),
                             kb_folder.Captured("old", 1, "digest"))
    inventory = SimpleNamespace(root=root, captured=captured, published=set())

    def scandir(path):
        return nullcontext([SimpleNamespace(name=name) for name in listings[path]])

    with monkeypatch.context() as patch:
        patch.setattr(kb_folder.os, "scandir", scandir)
        patch.setattr(Path, "lstat", lambda path: SimpleNamespace(st_mode=modes[path], st_nlink=1))
        patch.setattr(kb_folder, "_read", lambda inventory, name: b"new text")
        result = kb_folder.ingest_folder(inventory, lambda name, ordinal: {
            "error": None, "data": {"source_ref": {"id": "new", "revision": 1}},
        })

    assert [(row["path"], row["status"]) for row in result["files"]] == [
        ("link", "skipped"), ("now-file", "added"), ("now-file/old.txt", "missing"),
        ("now-folder", "missing"), ("now-folder/new.txt", "added"),
    ]


def test_folder_ingest_reuses_unpublished_capture(marked_home, capsys, monkeypatch):
    """F03: a failed publication leaves one durable revision for the next walk."""
    home = marked_home
    _write(home, "a-control.txt", "orchid")
    _files(home, capsys, [("a-control.txt", "added")])
    control = _one_hit(home, capsys, "orchid")
    generations = _generations(home)
    name = "z-retry.txt"
    _write(home, name, "lantern")
    attempted = []

    def interrupt(self, ctx, event, **kwargs):
        attempted.append(_versions(home, name))
        raise ValueError("UNAVAILABLE")

    with monkeypatch.context() as patch:
        patch.setattr(ingest.EvidenceWorkflow, "publish_capture", interrupt)
        rows = _files(home, capsys, [("a-control.txt", "unchanged"), (name, "failed")], exit_code=1)
    assert rows[name]["reason"] == rows[name]["error"]["code"] == "UNAVAILABLE"
    [(source_id, revision)] = _versions(home, name)
    assert revision == 1
    assert attempted == [[(source_id, revision)]]
    assert _rows(home, "SELECT source_revision FROM capture_receipt WHERE source_id=?", (source_id,)) == [(1,)]
    assert _generations(home) == generations
    assert _hits(home, capsys, "lantern") == []
    assert _one_hit(home, capsys, "orchid") == control

    _files(home, capsys, [("a-control.txt", "unchanged"), (name, "added")])
    assert _versions(home, name) == [(source_id, revision)]
    source = _one_hit(home, capsys, "lantern")
    assert (source["id"], source["revision"]) == (source_id, revision)
    assert len(_generations(home)) == len(generations) + 1


@pytest.mark.parametrize("platform_entries", [
    pytest.param(False, id="portable"),
    pytest.param(True, marks=pytest.mark.skipif(os.name != "nt", reason="Windows hidden attribute and junction"),
                 id="windows"),
])
def test_folder_ingest_skips_unsafe_and_non_utf8_entries(marked_home, capsys, platform_entries):
    """F04: rejected bytes and descendants never reach capture."""
    home = marked_home
    first = _write(home, "a-valid.txt", "lantern")
    last = _write(home, "z-valid.txt", "orchid")
    hidden = _write(home, ".hidden.txt", "sundial")
    hard = _write(home, "hard-a.txt", "sextant")
    os.link(hard, home.documents / "hard-b.txt")
    (home.documents / "empty.txt").touch()
    (home.documents / "large.txt").write_bytes(b"x" * (1_048_576 + 1))
    (home.documents / "legacy.txt").write_bytes("한글".encode("cp949"))
    skips = {
        hidden.name: "hidden", "empty.txt": "empty", "large.txt": "too_large", "legacy.txt": "not_utf8",
        "hard-a.txt": "hard_link", "hard-b.txt": "hard_link",
    }
    if platform_entries or os.name != "nt":
        outside = home.base / "outside"
        outside.mkdir()
        (outside / "canary.txt").write_text("The outside astrolabe stays private.\n", encoding="utf-8")
        alias = home.documents / "alias"
        if platform_entries:
            directory_alias(alias, outside)
            attribute_hidden = _write(home, "attribute.txt", "telescope")
            assert ctypes.windll.kernel32.SetFileAttributesW(str(attribute_hidden), stat.FILE_ATTRIBUTE_HIDDEN)
            skips[attribute_hidden.name] = "hidden"
        else:
            alias.symlink_to(outside, target_is_directory=True)
        skips[alias.name] = "link"

    rows = _files(home, capsys, sorted([(first.name, "added"), (last.name, "added"),
                                       *((name, "skipped") for name in skips)]))
    assert {name: rows[name]["reason"] for name in skips} == skips
    assert _rows(home, "SELECT origin_key FROM source ORDER BY origin_key") == [(first.name,), (last.name,)]
    assert {raw for (raw,) in _rows(home, "SELECT content FROM raw_object")} == {first.read_bytes(), last.read_bytes()}
    _one_hit(home, capsys, "lantern")
    _one_hit(home, capsys, "orchid")
    assert _hits(home, capsys, "astrolabe") == []


@pytest.mark.parametrize("case", [
    "path-only", "key-only", "unconfigured", "reader", "wrong-namespace", "extra-scope", "wrong-root",
    "missing-marker", "partition",
])
def test_folder_ingest_preserves_selector_and_marker_refusals(home, capsys, monkeypatch, case):
    """F05: reject invalid selectors before opening inventory and keep partitions separate."""
    if case != "missing-marker":
        _mark(home)
    name = "partition.txt"
    path = _write(home, name, "lantern")

    def config_replace(old, new):
        config = home.config.read_text(encoding="utf-8")
        assert old in config
        home.config.write_text(config.replace(old, new), encoding="utf-8")

    if case == "partition":
        config_replace('scopes = ["local"]', 'scopes = ["local", "private"]')
        private = ("--scope-id", "private")
        captured = _capture(home, capsys, name, "private-first", selectors=private)["source_ref"]
        raw = path.read_bytes()
        path.unlink()
        receipts = _receipts(home)
        _files(home, capsys, [])
        assert _receipts(home) == receipts

        path.write_bytes(raw)
        _files(home, capsys, [(name, "added")])
        public = _one_hit(home, capsys, "lantern")
        assert public["id"] != captured["id"]
        assert public["revision"] == captured["revision"] == 1
        assert _one_hit(home, capsys, "lantern", selectors=private) == captured
        assert set(_versions(home, name)) == {(public["id"], 1), (captured["id"], 1)}
        return

    def forbidden(*args, **kwargs):
        pytest.fail(f"{case} reached capture dispatch, root qualification or inventory")

    monkeypatch.setattr(evidence, "_existing_database", forbidden)
    monkeypatch.setattr(publish.Publisher, "current", forbidden)
    monkeypatch.setattr(evidence.LocalEvidence, "dispatch", forbidden)
    if case != "missing-marker":
        monkeypatch.setattr(ingest, "qualify_import_root", forbidden)

    if case in {"path-only", "key-only"}:
        option = ("--relative-path", name) if case == "path-only" else ("--idempotency-key", "half")
        command = [*FOLDER, *option]
        error = _error("Give both --relative-path and --idempotency-key, or neither.",
                       code="INVALID_REQUEST", retryable=False)
    elif case == "unconfigured":
        config_replace("policy_epoch = 1", "policy_epoch = 0")
        command = list(FOLDER)
        error = _error(cli_evidence.UNCONFIGURED.format(
            root=str(home.service), config=str(home.config), problem=" Problem: OUT_OF_RANGE: evidence.policy_epoch.",
        ))
    elif case == "wrong-root":
        command = ["ingest", "--root-id", "other"]
        error = _error("Not found.", code="NOT_FOUND", retryable=False)
    elif case == "missing-marker":
        command = list(FOLDER)
        error = _error("Import root 'documents' has no usable .cognia-root file. "
                       "Create a small text file with that name in the folder, then retry.",
                       code="NOT_FOUND", retryable=False)
    else:
        selectors = {
            "reader": (),
            "wrong-namespace": ("--namespace", "other"),
            "extra-scope": ("--scope-id", "local", "--scope-id", "other"),
        }[case]
        if case == "reader":
            config_replace('role = "owner"', 'role = "reader"')
        command = [*selectors, *FOLDER]
        error = _error(DENIED, code="DENIED", retryable=False)

    _failed(home.kb(command, capsys), error)
    assert not (home.documents / "capture.sqlite").exists()
    assert not (home.service / ".namespace.binding").exists()


@pytest.mark.parametrize("message", [BUSY, FULL, IO, LOCKED, DAMAGED, UNFINISHED, None],
                         ids=["busy", "full", "io", "locked", "damaged", "ordinary", "inventory"])
def test_folder_ingest_stops_on_busy_or_classified_storage(marked_home, capsys, monkeypatch, message):
    """F06: stop the walk on classified faults and continue on an ordinary per-file failure."""
    home = marked_home
    for name, word in (("a.txt", "lantern"), ("b.txt", "orchid"), ("c.txt", "sundial")):
        _write(home, name, word)

    if message is None:
        control = _capture(home, capsys, "a.txt", "inventory-control")["source_ref"]
        receipts = _receipts(home)
        read = evidence._existing_database
        calls = []

        def inventory_fault(path):
            if path == home.documents / "capture.sqlite":
                calls.append(path)
                raise OSError(errno.EIO, "synthetic inventory read failure")
            return read(path)

        with monkeypatch.context() as patch:
            patch.setattr(evidence, "_existing_database", inventory_fault)
            _failed(home.kb(list(FOLDER), capsys), _error(IO))
        assert calls == [home.documents / "capture.sqlite"]
        assert _receipts(home) == receipts
        assert _one_hit(home, capsys, "lantern") == control
        return

    dispatch = evidence.LocalEvidence.dispatch
    dispatched = []

    def fail_second(self, operation, request):
        if operation == "capture":
            name = request["payload"]["relative_path"]
            dispatched.append(name)
            if name == "b.txt":
                return cli_evidence._failure(request["request_id"], "UNAVAILABLE", message, retryable=True)
        return dispatch(self, operation, request)

    monkeypatch.setattr(evidence.LocalEvidence, "dispatch", fail_second)
    ordinary = message == UNFINISHED
    second, third = ("failed", "added") if ordinary else ("not_run", "not_run")
    rows = _files(home, capsys, [("a.txt", "added"), ("b.txt", second), ("c.txt", third)], exit_code=1)
    for name in ("b.txt",) if ordinary else ("b.txt", "c.txt"):
        assert rows[name]["reason"] == "UNAVAILABLE"
        assert rows[name]["error"] == _error(message)
    assert dispatched == (["a.txt", "b.txt", "c.txt"] if ordinary else ["a.txt", "b.txt"])
    _one_hit(home, capsys, "lantern")
    assert _hits(home, capsys, "orchid") == []
    if ordinary:
        _one_hit(home, capsys, "sundial")
    else:
        assert _hits(home, capsys, "sundial") == []


@pytest.mark.parametrize("route", ["single-file", "folder"])
@pytest.mark.parametrize("timing", ["in-budget", "expired"])
def test_ingest_deadline_on_busy_pc(marked_home, capsys, monkeypatch, route, timing):
    """F10: 50.7 seconds fits, and expiry after preparation preserves a retryable revision."""
    home = marked_home
    name = "deadline.txt"
    _write(home, name, "lantern")
    folder = route == "folder"
    command = list(FOLDER if folder else _single(name, "repeat-after-timeout"))
    started = now = datetime.now(UTC).replace(microsecond=0)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(cli_evidence, "datetime", FrozenDatetime)
    monkeypatch.setattr(evidence, "_now", lambda: now)
    dispatch = evidence.LocalEvidence.dispatch
    requests = []

    def admit(self, operation, request):
        nonlocal now
        if operation == "capture":
            requests.append((request["idempotency_key"], datetime.fromisoformat(request["deadline_at"]) - now))
            if len(requests) == 1 and timing == "in-budget":
                now = started + timedelta(seconds=50.7)
        return dispatch(self, operation, request)

    monkeypatch.setattr(evidence.LocalEvidence, "dispatch", admit)
    real_publish = ingest.EvidenceWorkflow.publish_capture

    def expire_before_publish(self, *args, **kwargs):
        nonlocal now
        now = started + timedelta(seconds=121)
        return real_publish(self, *args, **kwargs)

    durable = None
    if timing == "expired":
        with monkeypatch.context() as patch:
            patch.setattr(ingest.EvidenceWorkflow, "publish_capture", expire_before_publish)
            timeout = _error(PC_BUSY, code="TIMEOUT")
            if folder:
                rows = _files(home, capsys, [(name, "failed")], exit_code=1)
                assert (rows[name]["reason"], rows[name]["error"]) == ("TIMEOUT", timeout)
            else:
                response = home.kb(command, capsys)
                cks.validate_result("capture", response[1])
                _failed(response, timeout)
        [durable] = _versions(home, name)
        assert durable[1] == 1
        assert _hits(home, capsys, "lantern") == []

    if folder:
        _files(home, capsys, [(name, "added")])
    else:
        _capture(home, capsys, name, "repeat-after-timeout")
    source = _one_hit(home, capsys, "lantern")
    version = (source["id"], source["revision"])
    assert version[1] == 1
    assert _versions(home, name) == [version]
    assert len(_generations(home)) == 1
    assert [duration.total_seconds() for _, duration in requests] == ([120, 120] if durable else [120])
    if durable is not None:
        assert version == durable
        assert (requests[0][0] != requests[1][0]) == folder


def _refused_folder(home, capsys):
    """Run a folder ingest and return its statuses and per-file errors, and the redirected stderr."""
    code, out, err = home.run(["kb", *FOLDER], capsys)
    result = json.loads(out)
    cks.validate("envelope.result", result)
    assert (code, result["status"], result["error"]) == (1, "OK", None)
    return [(row["path"], row["status"], row.get("error")) for row in result["data"]["files"]], err


def test_folder_reports_newer_refusal_for_changed_file(marked_home, capsys):
    home = marked_home
    _write(home, "alpha.txt", "lantern")
    beta = _write(home, "beta.txt", "orchid")
    original = beta.read_bytes()
    _files(home, capsys, [("alpha.txt", "added"), ("beta.txt", "added")])
    add_newer_step(home.documents / "publication.sqlite")
    _files(home, capsys, [("alpha.txt", "unchanged"), ("beta.txt", "unchanged")])
    _write(home, "beta.txt", "sundial")
    before = durable_state(home)

    rows, err = _refused_folder(home, capsys)

    assert rows == [
        ("alpha.txt", "unchanged", None),
        ("beta.txt", "failed", _error(NEWER_UNCHANGED, code="PERMANENT_FAILURE", retryable=False)),
    ]
    assert err == f"beta.txt: {NEWER_UNCHANGED}\n"
    assert durable_state(home) == before
    beta.write_bytes(original)
    _files(home, capsys, [("alpha.txt", "unchanged"), ("beta.txt", "unchanged")])


@pytest.mark.parametrize("upgraded", ["before-run", "after-first-item"])
def test_folder_newer_refusal_counts_earlier_captures(marked_home, capsys, monkeypatch, upgraded):
    """A later item says that changes may be saved only when an earlier one could have written."""
    home = marked_home
    _write(home, "alpha.txt", "lantern")
    _files(home, capsys, [("alpha.txt", "added")])
    _write(home, "beta.txt", "orchid")
    _write(home, "gamma.txt", "sundial")
    ledger = home.documents / "publication.sqlite"
    states = []
    if upgraded == "before-run":
        add_newer_step(ledger)
        states.append(durable_state(home))
    else:
        dispatch, calls = evidence.LocalEvidence.dispatch, []

        def upgrade_after_first(self, operation, request):
            result = dispatch(self, operation, request)
            calls.append(operation)
            if len(calls) == 1:
                add_newer_step(ledger)
                states.append(durable_state(home))
            return result

        monkeypatch.setattr(evidence.LocalEvidence, "dispatch", upgrade_after_first)

    rows, err = _refused_folder(home, capsys)

    assert [durable_state(home)] == states
    early, late = (_error(text, code="PERMANENT_FAILURE", retryable=False) for text in (NEWER_UNCHANGED, NEWER_SAVED))
    if upgraded == "before-run":
        assert rows[1:] == [("beta.txt", "failed", early), ("gamma.txt", "failed", early)]
        assert err == f"beta.txt: {NEWER_UNCHANGED}\ngamma.txt: {NEWER_UNCHANGED}\n"
    else:
        assert rows[1:] == [("beta.txt", "added", None), ("gamma.txt", "failed", late)]
        assert err == f"gamma.txt: {NEWER_SAVED}\n"
