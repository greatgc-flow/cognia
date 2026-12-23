"""E2 acceptance through the D6 CLI and the registered evidence namespace."""

import json
import os
import sqlite3
import subprocess
from argparse import ArgumentParser
from contextlib import closing, nullcontext
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from cognia.application import evidence, private_folders
from cognia.cli import evidence as cli_evidence
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, NotFound, RefV1
from cognia.domain.anchors import InvalidAnchor, trace_anchor
from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import namespace as namespace_storage
from cognia.storage import publish
from cognia.storage.capture import SQLiteCaptureStore, _SCHEMA
from cognia.storage.publish import Publisher
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


WORKTREE = Path(__file__).resolve().parents[2]
PYTHON = "D:/Engram2/workspace/cognia/.venv/Scripts/python.exe"
ROOT_ID = "documents"
ACTOR = "local-evidence-service"
SCOPE = "local"
EPOCH = 7
PARSER_FP = sha256(b"e2 test parser, UTF-8 lines with endings").hexdigest()
QUOTES = ("검토 기록 12\r\n".encode(), "항목 0012\n".encode(), b"watermark evidence\n")
RAW = b"".join(QUOTES)
REPAIR_RAW = "보완 sealant\n".encode()
UNIT_IDS = {0: "0012", len(QUOTES[0]): "12", len(QUOTES[0]) + len(QUOTES[1]): "body"}
EXACT = ("search", "0012", "--mode", "exact")
FTS = ("search", "watermark", "--mode", "fts")


@dataclass
class ServicePolicy:
    denied_ref: RefV1 | None = None
    checks: list[tuple[str, str, RefV1 | None, int]] = field(default_factory=list)

    def authorize(self, actor_ref, action, ref, epoch):
        self.checks.append((actor_ref, action, ref, epoch))
        return (actor_ref, epoch) == (ACTOR, EPOCH) and (ref is None or ref != self.denied_ref)


def parse_lines(raw):
    offset = 0
    ranges = []
    for line in raw.splitlines(keepends=True):
        ranges.append((offset, offset + len(line)))
        offset += len(line)
    return ranges


class ServiceConfiguration:
    """Dependencies supplied by the test host at the proposed configuration seam."""

    root_id = ROOT_ID
    parser_fp = PARSER_FP
    parse = staticmethod(parse_lines)
    model_profiles = ()
    max_approval_ttl_seconds = None

    def __init__(self, layout: Path):
        self.service_root = layout / "service"
        self.import_root = layout / "documents"
        self.registry = layout / "registry"
        # Derive a stable CKS namespace from the disposable root for child processes.
        namespace = f"e2-{sha256(layout.parent.name.encode()).hexdigest()}"
        self.identity = AuthorityContext(ACTOR, namespace, (SCOPE,), None, "owner", EPOCH)
        self.registered_roots = {(self.identity.namespace, self.root_id): self.import_root}
        self.policy = ServicePolicy()
        self.model = Mock(side_effect=AssertionError("Evidence called a model"))

    def load(self, data_root):
        if data_root == self.service_root:
            return self
        return None

    def current_epoch(self, namespace):
        assert namespace == self.identity.namespace
        return EPOCH

    def run_batch(self, handler, payload):
        if handler == "evidence":
            return payload.hex().encode("ascii")
        return self.model(handler, payload)

    def render(self, batch, pieces):
        raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
        ids = UNIT_IDS if raw == RAW else {0: "repair-body"}
        return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}

    def argv(self, command, *, namespace=None, scope=SCOPE):
        return [
            "--data-root", str(self.service_root), "kb",
            "--namespace", self.identity.namespace if namespace is None else namespace,
            "--scope-id", scope, *command,
        ]

    def rows(self, sql, *, database="capture.sqlite"):
        uri = (self.import_root / database).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            return db.execute(sql).fetchall()


@pytest.fixture
def config(publication_root, monkeypatch):
    service = ServiceConfiguration(publication_root)
    for directory in (service.service_root, service.import_root, service.registry):
        directory.mkdir()
    (service.import_root / ".cognia-root").write_bytes(b"synthetic E2 import root\n")
    for name in ("review-notes.txt", "review-copy.txt"):
        (service.import_root / name).write_bytes(RAW)
    (service.import_root / "repair-notes.txt").write_bytes(REPAIR_RAW)
    monkeypatch.setattr(namespace_storage, "_REGISTRY", service.registry)
    monkeypatch.setattr(evidence, "load_local_config", service.load, raising=False)
    return service


@pytest.fixture
def kb(config, capsys):
    def invoke(command, **scope):
        code = main(config.argv(command, **scope))
        output = capsys.readouterr()
        assert output.err == ""
        result = json.loads(output.out)
        cks.validate("envelope.result", result)
        return code, result

    return invoke


def ingest_args(path, key, *, root_id=ROOT_ID):
    return ("ingest", "--root-id", root_id, "--relative-path", path, "--idempotency-key", key)


def success(response, status="OK"):
    code, result = response
    assert (code, result["status"], result["error"]) == (0, status, None), result
    return result


def import_notes(kb, path="review-notes.txt", key="review-primary"):
    return success(kb(ingest_args(path, key)), "ACCEPTED")["data"]


def trace_args(ref):
    return ("trace", ref["id"], "--kind", ref["kind"], "--revision", str(ref["revision"]))


@pytest.mark.parametrize("command", [
    ("doctor",),
    ingest_args("review-notes.txt", "review-primary"),
    ("job", "status", f"capture-{'a' * 32}-1"),
    EXACT,
    FTS,
    ("trace", "a" * 64, "--kind", "span"),
    ("trace", "a" * 32, "--kind", "source_version"),
])
def test_e2_configured_cli_request_matches_cks(command):
    import_path = WORKTREE / ".cognia-test-0123456789abcdef0123456789abcdef" / "registered"
    service = ServiceConfiguration(import_path)
    parser = ArgumentParser()
    cli_evidence.register(parser)
    args = parser.parse_args(service.argv(command)[3:])
    request = cli_evidence._request(args, "e2-contract-check", cli_evidence._payload(args))
    cks.validate_request(args.operation, request)
    assert request["namespace"] == service.identity.namespace


def failed_read(response, *allowed_codes):
    code, result = response
    assert (code, result["status"], result["data"], result["snapshot"], result["warnings"]) == (
        1, "FAILED", None, None, [],
    ), result
    assert result["error"]["code"] in allowed_codes
    return result


@pytest.fixture
def marker_capture_boundaries(tmp_path, monkeypatch):
    service = ServiceConfiguration(tmp_path)
    service.service_root.mkdir()
    service.import_root.mkdir()
    (service.import_root / "review-notes.txt").write_bytes(RAW)
    # These folders are not private; test_private_folders.py covers the folder probe.
    monkeypatch.setattr(private_folders, "problem", lambda *args, **kwargs: None)
    namespace_open = Mock(return_value=nullcontext())
    reader = Mock(spec=evidence.ingest.RegisteredRoots)
    store_open = Mock(side_effect=AssertionError("Unexpected capture store open"))
    monkeypatch.setattr(evidence, "load_local_config", service.load)
    monkeypatch.setattr(evidence, "open_namespace", namespace_open)
    monkeypatch.setattr(evidence.ingest, "RegisteredRoots", Mock(return_value=reader))
    monkeypatch.setattr(evidence.ingest, "qualified_capture_store", store_open)
    return service, namespace_open, reader.read, store_open


@pytest.mark.parametrize(("marker", "expected_opens"), [
    (None, 0), (b"", 0), (b"synthetic E2 import root\n", 1),
], ids=["missing", "empty", "valid"])
def test_g4_root_rejects_invalid_marker_before_namespace(
    marker_capture_boundaries, capsys, marker, expected_opens,
):
    service, namespace_open, read, store_open = marker_capture_boundaries
    marker_path = service.import_root / ".cognia-root"
    if marker is not None:
        marker_path.write_bytes(marker)

    def read_registered(_ctx, _root_id, path, _limit):
        if path == marker_path.name:
            return marker_path.read_bytes()
        # End the control in capture before it can open a store.
        raise NotFound("Synthetic source unavailable")

    read.side_effect = read_registered
    code = main(service.argv(ingest_args("review-notes.txt", "marker-admission")))

    output = capsys.readouterr()
    assert output.err == ""
    result = json.loads(output.out)
    cks.validate("envelope.result", result)
    failed_read((code, result), "NOT_FOUND")
    source_reads = [call.args[2] for call in read.call_args_list if call.args[2] != marker_path.name]
    assert source_reads == ["review-notes.txt"] * expected_opens
    store_open.assert_not_called()
    assert namespace_open.call_count == expected_opens


@pytest.mark.parametrize(("marker_read", "reader_failure"), [
    (FileNotFoundError("marker deleted after qualification"), "read-not-found"),
    (b"x" * 4097, "oversize"),
], ids=["read-not-found", "oversize"])
def test_g4_root_reader_failure_on_present_marker_returns_not_found(
    marker_capture_boundaries, capsys, marker_read, reader_failure,
):
    service, namespace_open, read, store_open = marker_capture_boundaries
    marker_path = service.import_root / ".cognia-root"
    # The marker is physically present with valid bytes, so the component check passes.
    marker_path.write_bytes(b"synthetic E2 import root\n")

    def read_marker_only(_ctx, _root_id, path, _limit):
        if path == marker_path.name:
            if isinstance(marker_read, BaseException):
                raise marker_read
            return marker_read
        raise AssertionError(f"Unexpected source read before marker admission: {path}")

    read.side_effect = read_marker_only
    code = main(service.argv(ingest_args("review-notes.txt", "marker-admission")))

    output = capsys.readouterr()
    assert output.err == "", reader_failure
    result = json.loads(output.out)
    cks.validate("envelope.result", result)
    failed_read((code, result), "NOT_FOUND")
    source_reads = [call.args[2] for call in read.call_args_list if call.args[2] != marker_path.name]
    assert source_reads == [], reader_failure
    store_open.assert_not_called()
    assert namespace_open.call_count == 0, reader_failure


@pytest.mark.parametrize(("denied_kind", "replay"), [
    ("source_version", False), ("receipt", False), ("source_version", True),
], ids=["source", "receipt", "historical-replay"])
def test_e2_denied_source_ingest_leaves_capture_state_unchanged(monkeypatch, capsys, denied_kind, replay):
    service = ServiceConfiguration(WORKTREE)
    service.registered_roots = {(service.identity.namespace, ROOT_ID): WORKTREE}
    service.policy = Mock(spec=ServicePolicy)
    service.policy.authorize.side_effect = lambda actor, action, ref, epoch: (
        (actor, action, epoch) == (ACTOR, "capture", EPOCH) and (ref is None or ref["kind"] != denied_kind)
    )
    monkeypatch.setattr(evidence, "load_local_config", service.load)
    monkeypatch.setattr(evidence, "open_namespace", lambda *args, **kwargs: nullcontext())
    # Exercise the real ingest and SQLite capture transactions without NTFS qualification.
    monkeypatch.setattr(private_folders, "problem", lambda *args, **kwargs: None)
    monkeypatch.setattr(evidence.ingest, "_check_component", Mock())
    monkeypatch.setattr(evidence.ingest, "_check_source", Mock())
    reader = Mock()
    raw_reads = iter((RAW, REPAIR_RAW, RAW) if replay else (RAW,))
    reader.read.side_effect = lambda ctx, root_id, path, limit: (
        b"synthetic E2 import root\n" if path == ".cognia-root" else next(raw_reads)
    )
    monkeypatch.setattr(evidence.ingest, "RegisteredRoots", Mock(return_value=reader))

    with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
        # In-memory SQLite cannot use WAL. Install the same schema on this connection.
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(_SCHEMA)
        store = SQLiteCaptureStore(lambda: nullcontext(db))
        monkeypatch.setattr(evidence.ingest, "qualified_capture_store", lambda path: nullcontext(store))

        def counts():
            return tuple(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in (
                "raw_object", "source", "source_version", "capture_receipt", "outbox",
            ))

        replay_source = None
        if replay:
            for key in ("denied-source", "new-revision"):
                stored = evidence.ingest.capture_registered_file(
                    service.identity, registered_roots=service.registered_roots, root_id=ROOT_ID,
                    relative_path="review-notes.txt", idempotency_key=key,
                )
                if replay_source is None:
                    replay_source = stored.result["data"]["source_ref"]
                else:
                    assert stored.result["data"]["source_ref"]["revision"] == 2

        before = counts()
        statements = []
        db.set_trace_callback(statements.append)
        code = main(service.argv(ingest_args("review-notes.txt", "denied-source")))
        assert counts() == before == ((2, 1, 2, 2, 2) if replay else (0, 0, 0, 0, 0))
        output = capsys.readouterr()
        assert output.err == ""
        result = json.loads(output.out)
        cks.validate("envelope.result", result)
        failed_read((code, result), "DENIED")
        actor, action, denied, epoch = service.policy.authorize.call_args.args
        assert (actor, action, denied["kind"], epoch) == (ACTOR, "capture", denied_kind, EPOCH)
        if replay:
            assert denied == replay_source
        assert not any(statement.startswith("INSERT INTO raw_object") for statement in statements)


def restarted_kb(config, command):
    script = """
import sys
from pathlib import Path

from tests.application.test_evidence import ServiceConfiguration, evidence, main, namespace_storage

service = ServiceConfiguration(Path(sys.argv[1]))
namespace_storage._REGISTRY = service.registry
evidence.load_local_config = service.load
if not Path(evidence.__file__).resolve().is_relative_to(Path(sys.argv[2]).resolve()):
    sys.exit("NOT_RUN: child imported evidence outside the worktree")
sys.exit(main(sys.argv[3:]))
"""
    try:
        child = subprocess.run(
            [PYTHON, "-c", script, str(config.service_root.parent), str(WORKTREE / "src"), *config.argv(command)],
            cwd=WORKTREE,
            env={**os.environ, "PYTHONPATH": str(WORKTREE / "src")},
            capture_output=True, encoding="utf-8", timeout=120,
        )
    except PermissionError as exc:
        pytest.skip(f"NOT_RUN: fresh CLI process denied ({exc})")
    if child.stderr.startswith("NOT_RUN:"):
        pytest.skip(child.stderr.strip())
    assert child.stderr == ""
    result = json.loads(child.stdout)
    cks.validate("envelope.result", result)
    return child.returncode, result


def test_mfx01_restart(config, kb):
    first = import_notes(kb)
    second = import_notes(kb, "review-copy.txt", "review-copy")
    assert first["source_ref"] != second["source_ref"]
    expected = [(ROOT_ID, "review-copy.txt"), (ROOT_ID, "review-notes.txt")]
    query = "SELECT root_id, origin_key FROM source ORDER BY origin_key"
    assert config.rows(query) == expected

    replay = success(restarted_kb(config, ingest_args("review-notes.txt", "review-primary")), "ACCEPTED")
    assert replay["data"] == first
    assert config.rows(query) == expected
    assert config.rows("SELECT sha256, content FROM raw_object") == [(sha256(RAW).hexdigest(), RAW)]
    assert config.rows("SELECT COUNT(*) FROM source_version") == [(2,)]
    assert config.rows("SELECT DISTINCT actor FROM capture_receipt") == [(ACTOR,)]


class TraceVerifierSpy:
    def __init__(self, delegate):
        self.delegate = delegate
        self.attempts = []
        self.results = []

    def __call__(self, ctx, anchor, parser_fp, authority, raw_store):
        self.attempts.append((ctx, anchor))
        verified = self.delegate(ctx, anchor, parser_fp, authority, raw_store)
        self.results.append(verified)
        return verified


@pytest.fixture
def verifier_spy(monkeypatch):
    spy = TraceVerifierSpy(evidence.trace_anchor)
    monkeypatch.setattr(evidence, "trace_anchor", spy)
    return spy


def test_mfx02_records_failed_verifier_attempt(verifier_spy, monkeypatch):
    ctx, store = Mock(), Mock()
    anchor = {
        "source": {"namespace": "e2-control", "kind": "source_version", "id": "a" * 32, "revision": 1},
        "start_byte": 0,
        "end_byte": len(QUOTES[0]),
        "quote_hash": sha256(QUOTES[0]).hexdigest(),
        "parser_fp": PARSER_FP,
    }
    failure = InvalidAnchor("controlled verifier failure")
    delegate = Mock(spec=trace_anchor, side_effect=failure)
    with monkeypatch.context() as fault:
        fault.setattr(verifier_spy, "delegate", delegate)
        with pytest.raises(InvalidAnchor) as raised:
            evidence.trace_anchor(ctx, anchor, PARSER_FP, store, store)

    assert raised.value is failure
    delegate.assert_called_once_with(ctx, anchor, PARSER_FP, store, store)
    assert verifier_spy.results == []
    assert verifier_spy.attempts == [(ctx, anchor)]


def test_mfx02_roundtrip(verifier_spy, config, kb, monkeypatch):
    source = import_notes(kb)["source_ref"]
    (config.import_root / "review-notes.txt").write_bytes(b"changed after capture\n")
    pinned = []
    lookup = Publisher.lookup_pinned

    def record_lookup(publisher, ctx, token, query):
        found = lookup(publisher, ctx, token, query)
        pinned.extend((publisher, ctx, generation) for generation, _ in found)
        return found

    monkeypatch.setattr(Publisher, "lookup_pinned", record_lookup)
    store = SQLiteCaptureStore(config.import_root / "capture.sqlite")
    position = 0
    for unit_id, quote in zip(("0012", "12", "body"), QUOTES, strict=True):
        search = success(kb(("search", unit_id, "--mode", "exact")))
        hit = search["data"]["hits"][0]
        [anchor] = hit["anchors"]
        expected_anchor = {
            "source": source,
            "start_byte": position,
            "end_byte": position + len(quote),
        }
        assert (hit["unit_id"], anchor["source"], anchor["start_byte"], anchor["end_byte"]) == (
            unit_id, source, position, position + len(quote),
        )
        assert trace_anchor(config.identity, anchor, PARSER_FP, store, store) == quote
        attempts_before = len(verifier_spy.attempts)
        results_before = len(verifier_spy.results)
        trace = success(kb(trace_args(hit["target"])))
        attempts = verifier_spy.attempts[attempts_before:]
        results = verifier_spy.results[results_before:]
        assert len(attempts) == len(results) == 1, unit_id
        [(recorded_ctx, recorded_anchor)] = attempts
        [verified_bytes] = results
        assert {
            "source": recorded_anchor["source"],
            "start_byte": recorded_anchor["start_byte"],
            "end_byte": recorded_anchor["end_byte"],
        } == expected_anchor
        assert verified_bytes == quote
        assert recorded_ctx.snapshot == trace["snapshot"] == search["snapshot"]
        assert trace["data"]["root"] == hit["target"] and source in trace["data"]["nodes"]
        assert any(edge["to"] == source for edge in trace["data"]["edges"])
        position += len(quote)

    assert len(verifier_spy.attempts) == len(verifier_spy.results) == len(QUOTES)
    assert pinned
    reader, ctx, generation = pinned[-1]
    assert reader.current(ctx, view="evidence") == generation
    with reader.pin(ctx, generation, view="evidence") as token:
        assert reader.read_pinned(ctx, token, "wiki.md") == b"# Evidence\n" + RAW


def test_mfx17_cli(config, kb):
    import_notes(kb)
    exact = success(restarted_kb(config, EXACT))["data"]["hits"]
    control = success(restarted_kb(config, ("search", "12", "--mode", "exact")))["data"]["hits"]
    fts = success(restarted_kb(config, FTS))["data"]["hits"]
    assert (exact[0]["unit_id"], exact[0]["channel"]) == ("0012", "exact")
    assert (control[0]["unit_id"], control[0]["channel"]) == ("12", "exact")
    assert control[0]["anchors"] != exact[0]["anchors"]
    assert any(hit["unit_id"] == "body" and hit["channel"] == "lexical" for hit in fts)


def test_mfx19_walk(config, kb):
    initialized = success(kb(("init",)))
    assert initialized["data"] == {"initialized": True}
    source = import_notes(kb)["source_ref"]
    for command in (EXACT, FTS):
        search = success(kb(command))
        hit = search["data"]["hits"][0]
        trace = success(kb(trace_args(hit["target"])))
        assert source in trace["data"]["nodes"]
    config.model.assert_not_called()


def test_mfx19_status(config, kb):
    captured = import_notes(kb)
    doctor = success(kb(("doctor",)))["data"]
    dependencies = {dep["name"]: (dep["required"], dep["state"]) for dep in doctor["dependency_status"]}
    assert doctor["service_mode"] == "evidence_only"
    assert dependencies["model"] == (False, "MISSING")
    assert dependencies["sqlite-fts5"] == (True, "OK")
    status = success(kb(("job", "status", captured["job_id"])))
    assert status["data"]["job_id"] == captured["job_id"]
    assert status["data"]["counts"]["pending"] == 0  # the import is published
    assert "PROJECTION_PENDING" not in [warning["code"] for warning in status["warnings"]]
    config.model.assert_not_called()


def test_mfx23_cli(config, kb, monkeypatch):
    original = import_notes(kb)
    previous = success(kb(FTS))
    original_target = previous["data"]["hits"][0]["target"]
    staged = []
    stage = Publisher._stage
    generations = "SELECT generation FROM evidence_generation ORDER BY event_id"
    [(prior_generation,)] = config.rows(generations, database="publication.sqlite")

    def omit_repair_row(publisher, root, ctx, request, evidence_receipt, **kwargs):
        candidate = stage(publisher, root, ctx, request, evidence_receipt, **kwargs)
        if evidence_receipt.raw == REPAIR_RAW:
            uri = candidate.lexical_path.as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                deleted = db.execute("""
                    DELETE FROM lexical_fts WHERE rowid IN (
                        SELECT row_id FROM lexical_units WHERE generation = ? AND unit_id = ?
                    )
                """, (candidate.generation, "repair-body"))
                assert deleted.rowcount == 1
            staged.append((candidate.generation, evidence_receipt.batch.source))
        return candidate

    repair_ingest = ingest_args("repair-notes.txt", "review-repair")
    with monkeypatch.context() as fault:
        fault.setattr(Publisher, "_stage", omit_repair_row)
        code, failed = kb(repair_ingest)
        assert code == 1
        assert failed["status"] == "FAILED"
        assert failed["error"]["code"] == "UNAVAILABLE"
        assert config.rows(generations, database="publication.sqlite") == [(prior_generation,)]
        assert staged
        broken_generation, broken_source = staged[0]
        assert all(candidate == (broken_generation, broken_source) for candidate in staged)
        assert config.rows(generations, database="publication.sqlite") == [(prior_generation,)]
        for query, mode in (("repair-body", "exact"), ("sealant", "fts")):
            visible = success(kb(("search", query, "--mode", mode)))
            assert visible["data"]["hits"] == [] and visible["snapshot"] == previous["snapshot"]
        assert success(kb(FTS))["data"]["hits"] == previous["data"]["hits"]
        failed_read(kb(trace_args(broken_source)), "NOT_FOUND")
        prior_trace = success(kb(trace_args(original_target)))
        assert original["source_ref"] in prior_trace["data"]["nodes"]

    repaired = success(kb(repair_ingest), "ACCEPTED")["data"]
    assert repaired["source_ref"] == broken_source
    search = success(kb(("search", "sealant", "--mode", "fts")))
    [hit] = search["data"]["hits"]
    assert hit["unit_id"] == "repair-body" and search["snapshot"] != previous["snapshot"]
    assert broken_source in success(kb(trace_args(hit["target"])))["data"]["nodes"]
    assert config.rows(generations, database="publication.sqlite") == [(prior_generation,), (broken_generation,)]
    assert success(kb(FTS))["data"]["hits"] == previous["data"]["hits"]


GENERATIONS = "SELECT generation FROM evidence_generation ORDER BY event_id"


def watermark_sources(kb):
    nodes = []
    for hit in success(kb(FTS))["data"]["hits"]:
        nodes.extend(success(kb(trace_args(hit["target"])))["data"]["nodes"])
    return nodes


def capture_c(kb, key="review-repair"):
    return kb(ingest_args("repair-notes.txt", key))


def test_h1_recapture_after_pointer_moves(config, kb):
    first = import_notes(kb, "review-notes.txt", "k-a-0")
    import_notes(kb, "review-copy.txt", "k-b-0")
    baseline = config.rows(GENERATIONS, database="publication.sqlite")
    assert len(baseline) == 2
    for number, path in enumerate(["review-notes.txt", "review-copy.txt"] * 4 + ["review-notes.txt"], start=1):
        import_notes(kb, path, f"k-{number}")
    assert config.rows(GENERATIONS, database="publication.sqlite") == baseline
    assert first["source_ref"] in watermark_sources(kb)


def test_h1_recapture_needs_no_publish_claim(config, kb, monkeypatch):
    from cognia.runtime.leases import LeaseStore

    first = import_notes(kb, "review-notes.txt", "k-a-0")
    import_notes(kb, "review-copy.txt", "k-b-0")

    def refuse(self, task, deadline):
        raise ValueError("DEADLINE")

    monkeypatch.setattr(LeaseStore, "claim", refuse)
    again = import_notes(kb, "review-notes.txt", "k-a-1")
    assert again["source_ref"] == first["source_ref"]


@pytest.mark.parametrize("fault", ["carry", "cas"])
def test_m1_unpublished_capture_is_retryable(config, kb, monkeypatch, fault):
    import_notes(kb, "review-notes.txt", "k-a-0")
    import_notes(kb, "review-copy.txt", "k-b-0")
    before = config.rows(GENERATIONS, database="publication.sqlite")
    with monkeypatch.context() as patched:
        if fault == "carry":
            from cognia.storage.publish import PublishResult

            patched.setattr(Publisher, "_carry",
                            lambda self, root, ctx, request, expected, source: PublishResult(request.generation, reason="carry"))
        else:
            patched.setattr(Publisher, "_swap", lambda self, *args, **kwargs: False)
        code, failed = capture_c(kb)
        assert code == 1
        assert failed["status"] == "FAILED"
        assert failed["error"]["code"] == "UNAVAILABLE"
        assert failed["error"]["retryable"] is True
        assert config.rows(GENERATIONS, database="publication.sqlite") == before
        assert success(kb(("search", "sealant", "--mode", "fts")))["data"]["hits"] == []
    success(capture_c(kb), "ACCEPTED")
    assert len(config.rows(GENERATIONS, database="publication.sqlite")) == len(before) + 1
    assert success(kb(("search", "sealant", "--mode", "fts")))["data"]["hits"]


def test_m1_cas_loss_is_unavailable(config, kb, monkeypatch):
    import_notes(kb, "review-notes.txt", "k-a-0")
    before = config.rows(GENERATIONS, database="publication.sqlite")
    monkeypatch.setattr(Publisher, "_swap", lambda self, *args, **kwargs: False)
    code, failed = capture_c(kb)
    assert (code, failed["status"], failed["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
    assert config.rows(GENERATIONS, database="publication.sqlite") == before


def test_m4_crash_before_swap_needs_no_startup_repair(config, kb, monkeypatch, capsys):
    # A busy host can need more than the default 30 s between the crash and the retry.
    later = (datetime.now(UTC) + timedelta(minutes=10)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    monkeypatch.setattr(cli_evidence, "_deadline", lambda *_: later)
    import_notes(kb, "review-notes.txt", "k-a-0")
    previous = success(kb(FTS))["data"]["hits"]

    def crash(self, *args, **kwargs):
        raise RuntimeError("crash before swap")

    with monkeypatch.context() as patched:
        patched.setattr(Publisher, "_swap", crash)
        # The crash escapes dispatch, so the CLI reports it on stderr; `kb` requires an empty stderr.
        assert main(config.argv(ingest_args("repair-notes.txt", "review-repair"))) != 0
        output = capsys.readouterr()
    assert "PERMANENT_FAILURE" in output.err
    assert '"ACCEPTED"' not in output.out
    assert success(kb(FTS))["data"]["hits"] == previous
    assert success(kb(("search", "sealant", "--mode", "fts")))["data"]["hits"] == []
    success(restarted_kb(config, ingest_args("repair-notes.txt", "review-repair")), "ACCEPTED")
    assert success(kb(("search", "sealant", "--mode", "fts")))["data"]["hits"]
    uri = (config.service_root / "lease.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("SELECT state, attempts FROM tasks").fetchall()
    assert max(attempts for _, attempts in rows) == 1
    assert not {"deadline", "exhausted"} & {state for state, _ in rows}


def test_cli_read_denial_emits_no_protected_refs_or_bytes(config, kb):
    source = import_notes(kb)["source_ref"]
    [hit] = success(kb(FTS))["data"]["hits"]
    target = hit["target"]
    assert source in success(kb(trace_args(target)))["data"]["nodes"]
    config.policy.denied_ref = target
    with patch.object(SQLiteCaptureStore, "get", autospec=True, side_effect=AssertionError("Denied byte read")) as raw:
        denied = [
            failed_read(kb(FTS), "DENIED", "NOT_FOUND"),
            failed_read(kb(trace_args(target)), "DENIED", "NOT_FOUND"),
        ]
        raw.assert_not_called()
    wire = json.dumps(denied, ensure_ascii=False)
    assert all(value not in wire for value in (source["id"], target["id"], "검토 기록", "watermark evidence"))
    assert (ACTOR, "search", target, EPOCH) in config.policy.checks
    assert (ACTOR, "trace", target, EPOCH) in config.policy.checks


def test_cli_cannot_select_trusted_identity_or_register_a_root(config, kb):
    import_notes(kb)
    failed_read(kb(EXACT, namespace="unregistered-local"), "DENIED", "NOT_FOUND")
    failed_read(kb(EXACT, scope="foreign-scope"), "DENIED", "NOT_FOUND")
    failed_read(kb(ingest_args("review-notes.txt", "not-registered", root_id="service")), "DENIED", "NOT_FOUND")
    assert config.rows("SELECT COUNT(*) FROM source") == [(1,)]
    assert config.rows("SELECT DISTINCT actor FROM capture_receipt") == [(ACTOR,)]


def two_sources(kb):
    first = import_notes(kb, "review-notes.txt", "k-a-0")["source_ref"]
    second = import_notes(kb, "review-copy.txt", "k-b-0")["source_ref"]
    return first, second


def damage_carried_generation(config):
    old = config.rows(GENERATIONS, database="publication.sqlite")[0][0]
    with (config.import_root / "projections" / old / "lexical.sqlite").open("ab") as stream:
        stream.write(b"damage")


def warning_codes(result):
    return [(warning["code"], warning["ref"]) for warning in result["warnings"]]


def test_search_truncation_is_signalled(config, kb):
    two_sources(kb)
    full = success(kb(FTS))
    assert len(full["data"]["hits"]) == 2
    assert "RESULT_TRUNCATED" not in [code for code, _ in warning_codes(full)]
    cut = success(kb(("search", "watermark", "--mode", "fts", "--top-k", "1")))
    assert len(cut["data"]["hits"]) == 1
    assert ("RESULT_TRUNCATED", None) in warning_codes(cut)


def test_context_gets_partial_hits_and_underfill(config, kb, monkeypatch):
    def render(batch, pieces):
        raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
        ids = {start: f"line-{start}" for start, _ in parse_lines(raw)}
        return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}

    monkeypatch.setattr(config, "render", render)
    # Each word is in 3 of 12 lines, so the two lines with one word each come back as partial hits.
    text = "alpha beta\nalpha x1\nalpha x2\nbeta y1\nbeta y2\n" + "".join(f"filler f{n}\n" for n in range(7))
    (config.import_root / "partial.txt").write_bytes(text.encode())
    import_notes(kb, "partial.txt", "partial-key")
    result = success(kb(("context", "alpha beta")))
    cks.validate_result("context", result)
    assert len(result["data"]["groups"]) == 5
    underfill = {"code": "CANDIDATE_UNDERFILL", "ref": None, "safe_message": evidence._UNDERFILL_MESSAGE.format(2)}
    assert underfill in result["warnings"]


def test_search_damaged_generation_partial(config, kb):
    first, second = two_sources(kb)
    damage_carried_generation(config)
    result = success(kb(FTS), "PARTIAL")
    [hit] = result["data"]["hits"]
    assert hit["anchors"][0]["source"] == second
    missing = [f"evidence:source:{first['id']}"]
    coverage = result["data"]["coverage"]
    assert (coverage["missing"], coverage["completed"]) == (missing, ["evidence"])
    assert coverage["required"] == ["evidence", *missing]
    assert ("PARTITION_UNAVAILABLE", first["id"]) in warning_codes(result)


def test_search_damaged_generation_strict(config, kb):
    two_sources(kb)
    damage_carried_generation(config)
    code, result = kb(("search", "watermark", "--mode", "fts", "--strict"))
    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "INCOMPLETE_COVERAGE")


def test_search_stale_pin_unavailable(config, kb, monkeypatch):
    import_notes(kb)
    monkeypatch.setattr(Publisher, "_pinned", lambda self, ctx, token: None)
    code, result = kb(FTS)
    assert (code, result["status"], result["error"]["code"], result["error"]["retryable"]) == (
        1, "FAILED", "UNAVAILABLE", True,
    )


def test_search_missing_hidden_source_not_named(config, kb):
    first, second = two_sources(kb)
    damage_carried_generation(config)
    config.policy.denied_ref = first
    result = success(kb(FTS))
    assert [hit["anchors"][0]["source"] for hit in result["data"]["hits"]] == [second]
    assert result["data"]["coverage"]["missing"] == []
    assert first["id"] not in json.dumps(result)


LEGACY_MESSAGE = (
    "This source was indexed before Korean matching, so some Korean matches may be missing. "
    "Run `kb reindex` to update it."
)


def make_first_source_legacy(config, patch):
    old = config.rows(GENERATIONS, database="publication.sqlite")[0][0]

    def legacy(self):
        return any(old in (path or "") for _, _, path in self._db.execute("PRAGMA database_list"))

    patch.setattr(LexicalIndex, "legacy", property(legacy))


def legacy_warnings(result):
    return [w for w in result["warnings"] if w["code"] == "CHANNEL_UNAVAILABLE"]


def test_search_legacy_source_warns(config, kb, monkeypatch):
    first, second = two_sources(kb)
    make_first_source_legacy(config, monkeypatch)
    result = success(kb(("search", "검토", "--mode", "fts")))
    [warning] = legacy_warnings(result)
    assert (warning["ref"], warning["safe_message"]) == (first["id"], LEGACY_MESSAGE)
    assert second["id"] not in json.dumps(legacy_warnings(result))


def test_search_legacy_source_latin_query_warns(config, kb, monkeypatch):
    first, second = two_sources(kb)
    with monkeypatch.context() as patch:
        make_first_source_legacy(config, patch)
        result = success(kb(FTS))
    assert [w["ref"] for w in legacy_warnings(result)] == [first["id"]]
    assert legacy_warnings(success(kb(FTS))) == []


@contextmanager
def legacy_capture(monkeypatch):
    """Captures made inside this block get the pre-Korean two-column lexical table."""
    real = publish.LexicalIndex

    class LegacyIndex(real):
        def __init__(self, db, *, initialize_schema=True):
            if initialize_schema:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS lexical_fts USING fts5(body, compact)")
            super().__init__(db, initialize_schema=initialize_schema)

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_LEXICAL_INDEX_VERSION", 1)
        patch.setattr(publish, "LexicalIndex", LegacyIndex)
        yield


def evidence_pointer(config):
    return config.rows("SELECT generation FROM evidence_pointer", database="publication.sqlite")


def legacy_source_ids(config):
    """Source ids in the current evidence generation whose lexical file has no `grams` column."""
    [(current,)] = evidence_pointer(config)
    manifest = next(
        json.loads(row[-1]) for row in config.rows("SELECT * FROM evidence_generation", database="publication.sqlite")
        if row[1] == current
    )
    artifacts = {**manifest.pop("carried", {}), current: manifest}
    found = []
    for key, artifact in artifacts.items():
        uri = (config.import_root / "projections" / key / "lexical.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            columns = {name for (name,) in db.execute("SELECT name FROM pragma_table_info('lexical_fts')")}
        if "grams" not in columns:
            found.append(artifact["source"]["id"])
    return found


def test_fu17_recapture_unchanged_legacy_restages(config, kb, monkeypatch):
    with legacy_capture(monkeypatch):
        first = import_notes(kb, "review-notes.txt", "k-a-0")
    second = import_notes(kb, "repair-notes.txt", "k-b-0")
    assert legacy_source_ids(config) == [first["source_ref"]["id"]]
    before = evidence_pointer(config)
    import_notes(kb, "review-notes.txt", "k-a-1")
    assert evidence_pointer(config) != before
    assert legacy_source_ids(config) == []
    hits = success(kb(FTS))["data"]["hits"] + success(kb(("search", "sealant", "--mode", "fts")))["data"]["hits"]
    assert {hit["anchors"][0]["source"]["id"] for hit in hits} == {
        first["source_ref"]["id"], second["source_ref"]["id"],
    }


def test_fu17_reindex_interrupt_and_repeat(config, kb, monkeypatch):
    with legacy_capture(monkeypatch):
        a = import_notes(kb, "review-notes.txt", "k-a-0")["source_ref"]["id"]
        b = import_notes(kb, "repair-notes.txt", "k-b-0")["source_ref"]["id"]
    assert sorted(legacy_source_ids(config)) == sorted([a, b])
    (config.import_root / "repair-notes.txt").unlink()
    code, run = kb(("reindex",))
    assert (code, run["status"], run["error"]) == (1, "OK", None)
    assert run["data"] == {"reindexed": [a], "failed": [{"id": b, "code": "NOT_FOUND"}], "skipped": [], "remaining": 1}
    (config.import_root / "repair-notes.txt").write_bytes(REPAIR_RAW)
    code, run = kb(("reindex",))
    assert (code, run["status"], run["data"]) == (
        0, "OK", {"reindexed": [b], "failed": [], "skipped": [], "remaining": 0},
    )
    assert legacy_source_ids(config) == []
    code, run = kb(("reindex",))
    assert (code, run["status"], run["data"]) == (
        0, "OK", {"reindexed": [], "failed": [], "skipped": [], "remaining": 0},
    )


def denied(response):
    code, result = response
    assert (code, result["status"], result["error"]["code"], result["error"]["retryable"]) == (
        1, "FAILED", "DENIED", False,
    )


def test_fu17_reindex_non_owner_denied(config, kb):
    import_notes(kb)
    config.identity = replace(config.identity, role="reader")
    denied(kb(("reindex",)))


def test_fu17_reindex_other_namespace_denied_before_capture(config, kb, monkeypatch):
    import_notes(kb)
    capture = Mock()
    monkeypatch.setattr(evidence.LocalEvidence, "_capture", capture)
    denied(kb(("--namespace", "other", "reindex")))
    assert capture.call_count == 0


def test_fu17_reindex_unresolvable_source_is_skipped(config, kb, monkeypatch):
    with legacy_capture(monkeypatch):
        a = import_notes(kb)["source_ref"]["id"]

    def unresolved(self, ctx, ref):
        raise NotFound

    monkeypatch.setattr(SQLiteCaptureStore, "resolve_source", unresolved)
    code, run = kb(("reindex",))
    assert (code, run["status"], run["data"]) == (
        0, "OK", {"reindexed": [], "failed": [], "skipped": [a], "remaining": 0},
    )


def test_fu17_reindex_scope_outside_grant_denied(config, kb):
    import_notes(kb)
    assert "outside-grant" not in config.identity.effective_scope_ids
    denied(kb(("reindex",), scope="outside-grant"))
