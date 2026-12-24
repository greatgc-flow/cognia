"""Search by meaning through the local evidence service, with a fake embedder."""

import json
import logging
import sqlite3
from argparse import ArgumentParser
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.application import evidence
from cognia.cli import evidence as cli_evidence
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.lab import ErrorInfo, LabError
from cognia.contracts.ports import NotFound, RefV1
from cognia.retrieval.semantic import SemanticSettings, routing_label
from cognia.storage import namespace as namespace_storage
from cognia.storage import semantic_store
from cognia.storage.publish import _PIN_TTL, Publisher
from cognia.testing.semantic import (
    CONCEPT_DIMS,
    FAKE_RECORD,
    LEXICON,
    FakeEmbedder,
    fake_opener,
    raising_opener,
)
from tests.application.test_evidence import (
    EXACT,
    FTS,
    RAW,
    REPAIR_RAW,
    ServiceConfiguration,
    ingest_args,
    parse_lines,
    success,
    trace_args,
)
from tests.application.test_evidence_read import context
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


FLOOR = 0.5
SETTINGS = SemanticSettings("e5-small", FLOOR)
NOTES = (
    "냉장고 문을 열어 두면 음식이 빨리 상한다.",
    "Store the receipts in the blue folder.",
    "회의는 매주 화요일 오전 10시에 시작한다.",
    "Leaving the oven on overnight wastes power.",
)
FOOD = ("Food left outside spoils quickly.", "상한 음식은 버린다.")
PARAPHRASE = "How do I keep food from going bad?"
UNAVAILABLE = {
    "code": "CHANNEL_UNAVAILABLE", "ref": None,
    "safe_message": "Search by meaning is unavailable: the model is not installed or failed verification, "
                    "or its vectors cannot be read. Literal results only.",
}
SKIPPED_MESSAGE = "Search by meaning skipped this source: run `kb embed`."


class SemanticConfiguration(ServiceConfiguration):
    semantic = SETTINGS
    semantic_capture_hook = True

    def __init__(self, layout: Path):
        super().__init__(layout)
        self.use(FakeEmbedder(LEXICON))

    def use(self, embedder):
        self.embedder = embedder
        self.semantic_opener = fake_opener(embedder)

    def render(self, batch, pieces):
        raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
        ids = {span.start_byte: f"u{span.start_byte}" for span in batch.primary}
        return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}


def _provision(service, monkeypatch):
    for directory in (service.service_root, service.import_root, service.registry):
        directory.mkdir()
    (service.import_root / ".cognia-root").write_bytes(b"synthetic E2 import root\n")
    monkeypatch.setattr(namespace_storage, "_REGISTRY", service.registry)
    monkeypatch.setattr(evidence, "load_local_config", service.load, raising=False)
    return service


def _invoker(service, capsys):
    def invoke(command, **scope):
        code = main(service.argv(command, **scope))
        output = capsys.readouterr()
        assert output.err == ""
        result = json.loads(output.out)
        cks.validate("envelope.result", result)
        return code, result

    return invoke


@pytest.fixture
def config(publication_root, monkeypatch):
    return _provision(SemanticConfiguration(publication_root), monkeypatch)


@pytest.fixture
def kb(config, capsys):
    return _invoker(config, capsys)


def text(lines):
    return "".join(line + "\n" for line in lines)


def unit_ids(lines):
    return [f"u{start}" for start, _ in parse_lines(text(lines).encode("utf-8"))]


def capture(kb, config, name, lines):
    (config.import_root / name).write_bytes(text(lines).encode("utf-8"))
    return success(kb(ingest_args(name, name)), "ACCEPTED")["data"]["source_ref"]


def open_service(config):
    return evidence.open_evidence(config.service_root)


def embed(config):
    return open_service(config).embed(["local"], config.identity.namespace)


def report(*, embedded=(), skipped=()):
    return {"embedded": list(embedded), "skipped": list(skipped), "failed": [], "remaining": 0}


def search(config, query, mode="hybrid", *, top_k=20, service=None):
    parser = ArgumentParser()
    cli_evidence.register(parser)
    args = parser.parse_args(config.argv(("search", query, "--top-k", str(top_k)))[3:])
    request = cli_evidence._request(args, "semantic-search", cli_evidence._payload(args) | {"mode": mode})
    result = (service or open_service(config)).dispatch("search", request)
    cks.validate_result("search", result)
    return result


def ok(result):
    assert (result["status"], result["error"]) == ("OK", None), result
    return result


def hits(result):
    return ok(result)["data"]["hits"]


def codes(result):
    return [warning["code"] for warning in result["warnings"]]


def citation(hit):
    return hit["unit_id"], hit["target"], hit["anchors"]


def answer(result):
    """The parts of a result that do not depend on the request or its timing."""
    return {key: value for key, value in result.items() if key not in {"request_id", "usage"}}


def sidecars(config):
    return sorted(config.service_root.parent.rglob("semantic-*.sqlite"))


def test_hybrid_unconfigured_is_unsupported_and_never_opens_model(publication_root, monkeypatch, capsys):
    service = _provision(ServiceConfiguration(publication_root), monkeypatch)
    kb = _invoker(service, capsys)
    (service.import_root / "notes.txt").write_bytes(RAW)
    source = success(kb(ingest_args("notes.txt", "notes")), "ACCEPTED")["data"]["source_ref"]
    commands = (EXACT, FTS, ("doctor",), trace_args(source))

    def answers():
        return [answer(success(kb(command))) for command in commands]

    before = answers()
    service.semantic_opener = Mock(side_effect=AssertionError("Unconfigured evidence opened a model"))

    for modes in (("exact", "lexical"), ("exact", "lexical", "hybrid")):  # offering it does not configure it
        monkeypatch.setitem(evidence.SERVED, "search", {**evidence.SERVED["search"], "mode": modes})
        refused = search(service, "watermark")
        assert (refused["status"], refused["error"]["code"]) == ("FAILED", "UNSUPPORTED_CAPABILITY")
    assert answers() == before
    (service.import_root / "more.txt").write_bytes(REPAIR_RAW)
    success(kb(ingest_args("more.txt", "more")), "ACCEPTED")
    service.semantic_opener.assert_not_called()


def test_embed_then_hybrid_finds_paraphrase_as_dense(config, kb):
    config.semantic_capture_hook = False
    source = capture(kb, config, "notes.txt", NOTES[:1])
    assert sidecars(config) == []

    assert embed(config) == report(embedded=[source["id"]])

    [literal] = success(kb(("search", "냉장고", "--mode", "fts")))["data"]["hits"]
    assert literal["unit_id"] == "u0"
    assert hits(search(config, PARAPHRASE, "lexical")) == []
    result = search(config, PARAPHRASE)
    [hit] = hits(result)
    assert (hit["unit_id"], hit["channel"], hit["rank"]) == ("u0", "dense", 1)
    assert citation(hit) == citation(literal)
    assert "LEXICAL_ONLY" not in codes(result)
    assert result["data"]["coverage"]["routing"] == routing_label(config.embedder.fingerprint, FLOOR)


@pytest.mark.parametrize("model", [True, False])
def test_empty_index_says_so_in_hybrid(config, kb, model):
    if not model:
        config.semantic_opener = raising_opener("SEMANTIC_INTEGRITY")
    lexical, hybrid = search(config, PARAPHRASE, "lexical"), search(config, PARAPHRASE)
    assert hits(hybrid) == []
    assert hybrid["warnings"] == lexical["warnings"] + ([] if model else [UNAVAILABLE])
    assert lexical["warnings"][0]["safe_message"] == "No evidence is indexed for these scope_ids yet."


def test_literal_hits_keep_citations_in_hybrid(config, kb):
    lines = NOTES[1:2]
    capture(kb, config, "notes.txt", lines)
    embed(config)
    [literal] = hits(search(config, "receipts", "lexical"))
    assert literal["unit_id"] == unit_ids(lines)[0]

    result = search(config, "receipts", top_k=10)

    [hit] = hits(result)
    assert citation(hit) == citation(literal)
    assert hit["channel"] == "lexical"
    assert "RESULT_TRUNCATED" not in codes(result)


def test_truncation_is_the_only_way_a_literal_hit_disappears(config, kb):
    lines = ("Check the ledger.", "The ledger is on the top shelf.", "장부는 금고 안에 있다.")
    embedder = FakeEmbedder({**LEXICON, "금고": 5}, overrides={"ledger": 5})
    query = embedder.embed_query("ledger")
    first, second, meaning = embedder.embed_passages(lines)
    assert query[5] == meaning[5] == 1.0
    assert not any(first[:CONCEPT_DIMS]) and not any(second[:CONCEPT_DIMS])
    config.use(embedder)
    # Keep the dense concept out of the literal lines' windows.
    literal_source = capture(kb, config, "ledger.txt", lines[:2])
    meaning_source = capture(kb, config, "safe.txt", lines[2:])
    embed(config)

    def hit_keys(result):
        return [(hit["anchors"][0]["source"]["id"], hit["unit_id"]) for hit in hits(result)]

    first_id, second_id = unit_ids(lines[:2])
    a = (literal_source["id"], first_id)
    b = (literal_source["id"], second_id)
    d = (meaning_source["id"], unit_ids(lines[2:])[0])
    assert hit_keys(search(config, "ledger", "lexical")) == [a, b]

    cut = search(config, "ledger", top_k=2)
    assert hit_keys(cut) == [a, d]
    assert "RESULT_TRUNCATED" in codes(cut)

    whole = search(config, "ledger", top_k=3)
    assert hit_keys(whole) == [a, d, b]
    assert "RESULT_TRUNCATED" not in codes(whole)


def test_context_output_unchanged_with_semantic_on(config, kb):
    config.semantic_capture_hook = False
    capture(kb, config, "notes.txt", NOTES)
    capture(kb, config, "food.txt", FOOD)
    config.semantic_opener = Mock(wraps=config.semantic_opener)

    def packed():
        opened = config.semantic_opener.call_count
        result = context(open_service(config), "음식", 400, namespace=config.identity.namespace)
        assert config.semantic_opener.call_count == opened
        return result

    before = packed()
    embed(config)
    after = packed()

    assert before["data"]["groups"]
    assert answer(after) == answer(before)
    assert "LEXICAL_ONLY" in codes(before) and "LEXICAL_ONLY" in codes(after)


def test_embed_longer_than_pin_ttl_finishes(config, kb, monkeypatch):
    config.semantic_capture_hook = False
    source = capture(kb, config, "shelves.txt", [f"Shelf {n} holds a labelled box." for n in range(40)])
    start = datetime.now(UTC)
    clock = [start]
    monkeypatch.setattr(evidence, "_now", lambda: clock[0])

    def slow(_batch):
        clock[0] += timedelta(minutes=2)

    config.use(FakeEmbedder(LEXICON, on_batch=slow))

    assert embed(config) == report(embedded=[source["id"]])

    assert clock[0] - start > _PIN_TTL
    assert len(sidecars(config)) == 1
    assert embed(config) == report(skipped=[source["id"]])


def moving_clock(monkeypatch):
    """The evidence clock: real time plus an offset the test moves."""
    offset = [timedelta()]
    monkeypatch.setattr(evidence, "_now", lambda: datetime.now(UTC) + offset[0])
    return offset


def three_sources(kb, config):
    config.semantic_capture_hook = False
    return [capture(kb, config, f"{n}.txt", [f"Box {n} is on the shelf."])["id"] for n in range(3)]


def embed_in_any_order(config):
    """The report of `embed`; sources come in manifest order, which is not capture order."""
    found = embed(config)
    found["embedded"].sort()
    return found


def fail_for(monkeypatch, method, source_id, error):
    real = getattr(Publisher, method)

    def patched(self, ctx, token, target, *args, **kwargs):
        if target.source_ref["id"] == source_id:
            raise error
        return real(self, ctx, token, target, *args, **kwargs)

    monkeypatch.setattr(Publisher, method, patched)


def test_every_read_has_its_own_pin(config, kb, monkeypatch):
    sources = three_sources(kb, config)
    offset = moving_clock(monkeypatch)
    real = Publisher.read_lines

    def slow(self, *args, **kwargs):
        offset[0] += timedelta(seconds=40)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Publisher, "read_lines", slow)

    assert embed_in_any_order(config) == report(embedded=sorted(sources))


@pytest.mark.parametrize("error", [TimeoutError, NotFound])
@pytest.mark.parametrize("method", ["read_lines", "write_semantic"])
def test_a_lapsed_or_gone_source_is_left_over(config, kb, monkeypatch, method, error):
    first, middle, last = three_sources(kb, config)
    fail_for(monkeypatch, method, middle, error("UNAVAILABLE"))

    assert embed_in_any_order(config) == report(embedded=sorted([first, last])) | {"remaining": 1}


@pytest.mark.parametrize("error", [OSError, sqlite3.OperationalError])
@pytest.mark.parametrize("method", ["read_lines", "write_semantic"])
def test_a_storage_error_fails_only_its_source(config, kb, monkeypatch, method, error):
    first, middle, last = three_sources(kb, config)
    fail_for(monkeypatch, method, middle, error("broken"))

    assert embed_in_any_order(config) == report(embedded=sorted([first, last])) | {
        "failed": [{"id": middle, "code": "SEMANTIC_STORAGE"}], "remaining": 1,
    }


def test_capture_hook_embeds_only_the_captured_source(config, kb, monkeypatch):
    config.semantic_capture_hook = False
    old = capture(kb, config, "shelves.txt", [f"Shelf {n} holds a labelled box." for n in range(40)])
    config.semantic_capture_hook = True
    offset = moving_clock(monkeypatch)

    def slow(_batch):
        offset[0] += timedelta(seconds=20)

    config.use(FakeEmbedder(LEXICON, on_batch=slow))

    new = capture(kb, config, "new.txt", ["The spare key is under the mat."])

    assert len(sidecars(config)) == 1
    offset[0] = timedelta()
    assert embed(config) == report(embedded=[old["id"]], skipped=[new["id"]])


def test_a_last_batch_past_the_deadline_starts_no_write(config, kb, monkeypatch):
    offset = moving_clock(monkeypatch)

    def slow(_batch):
        offset[0] += timedelta(minutes=3)

    config.use(FakeEmbedder(LEXICON, on_batch=slow))
    with monkeypatch.context() as patch:
        write = Mock(side_effect=AssertionError("Wrote past the deadline"))
        patch.setattr(Publisher, "write_semantic", write)
        new = capture(kb, config, "notes.txt", NOTES)
        write.assert_not_called()

    offset[0] = timedelta()
    assert embed(config) == report(embedded=[new["id"]])


def test_a_write_pin_past_the_deadline_starts_no_write(config, kb, monkeypatch):
    offset = moving_clock(monkeypatch)
    embedded = []
    config.use(FakeEmbedder(LEXICON, on_batch=embedded.append))
    pin = Publisher.pin

    def slow_pin(self, *args, **kwargs):
        if embedded:  # the model is done, so this pin is the one for the write
            offset[0] += timedelta(minutes=3)
        return pin(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        write = Mock(side_effect=AssertionError("Wrote past the deadline"))
        patch.setattr(Publisher, "write_semantic", write)
        patch.setattr(Publisher, "pin", slow_pin)
        new = capture(kb, config, "notes.txt", NOTES)
        write.assert_not_called()

    assert embedded
    offset[0] = timedelta()
    assert embed(config) == report(embedded=[new["id"]])


def test_model_opening_past_the_deadline_embeds_nothing(config, kb, monkeypatch):
    offset = moving_clock(monkeypatch)
    embedder = FakeEmbedder(LEXICON, on_batch=Mock(side_effect=AssertionError("Embedded past the deadline")))

    def late(settings):
        offset[0] += timedelta(minutes=3)
        return embedder

    config.semantic_opener = late
    targets = Mock(side_effect=AssertionError("Read past the deadline"))
    monkeypatch.setattr(Publisher, "semantic_targets", targets)

    capture(kb, config, "notes.txt", NOTES)

    targets.assert_not_called()
    assert sidecars(config) == []


def test_embed_refuses_a_scope_outside_the_identity(config, kb):
    config.semantic_opener = Mock(side_effect=AssertionError("A refused call opened the model"))

    with pytest.raises(PermissionError):
        open_service(config).embed(["local", "other"], config.identity.namespace)


@pytest.mark.parametrize("change", ["namespace", "role"])
def test_embed_refuses_a_foreign_namespace_and_a_reader(config, kb, change):
    config.semantic_opener = Mock(side_effect=AssertionError("A refused call opened the model"))
    namespace = config.identity.namespace
    service = open_service(config)
    if change == "namespace":
        namespace = "elsewhere"
    else:
        service._identity = replace(service._identity, role="reader")

    with pytest.raises(PermissionError):
        service.embed(["local"], namespace)


def test_unreadable_vectors_leave_the_literal_hits(config, kb, monkeypatch):
    capture(kb, config, "notes.txt", NOTES)
    literal = hits(search(config, "receipts", "lexical"))
    monkeypatch.setattr(semantic_store, "read_batches", Mock(side_effect=sqlite3.OperationalError("locked")))

    found = search(config, "receipts")

    assert literal and [citation(hit) for hit in hits(found)] == [citation(hit) for hit in literal]
    assert UNAVAILABLE in found["warnings"]


def legacy_references(monkeypatch, count):
    real = Publisher.search_pinned

    def search_pinned(self, ctx, *args, **kwargs):
        refs = tuple(RefV1(namespace=ctx.namespace, kind="source_version", id=f"{n:032x}", revision=1)
                     for n in range(count))
        return replace(real(self, ctx, *args, **kwargs), legacy=refs)

    monkeypatch.setattr(Publisher, "search_pinned", search_pinned)


def test_model_warning_fits_after_legacy_warnings(config, kb, monkeypatch):
    config.semantic_opener = raising_opener("SEMANTIC_UNPINNED")
    capture(kb, config, "food.txt", FOOD)
    legacy_references(monkeypatch, 99)

    result = ok(search(config, "음식"))

    assert len(result["warnings"]) <= 100
    assert UNAVAILABLE in result["warnings"]


def test_skipped_source_warning_fits_after_legacy_warnings(config, kb, monkeypatch):
    capture(kb, config, "food.txt", FOOD)
    config.semantic_capture_hook = False
    skipped = capture(kb, config, "notes.txt", NOTES)
    legacy_references(monkeypatch, 100)

    result = ok(search(config, "음식"))

    assert len(result["warnings"]) <= 100
    assert {"code": "CHANNEL_UNAVAILABLE", "ref": skipped["id"],
            "safe_message": SKIPPED_MESSAGE} in result["warnings"]


def test_no_skipped_warning_when_no_source_is_absent(config, kb, monkeypatch):
    capture(kb, config, "food.txt", FOOD)
    legacy_references(monkeypatch, 100)

    result = ok(search(config, "음식"))

    assert len(result["warnings"]) == 100
    assert SKIPPED_MESSAGE not in json.dumps(result["warnings"])


def test_nonsense_returns_nothing(config, kb):
    assert all(any(vector[:CONCEPT_DIMS]) for vector in config.embedder.embed_passages(NOTES))
    capture(kb, config, "notes.txt", NOTES)
    embed(config)
    query = "quantum banana protocol"
    assert hits(search(config, query, "lexical")) == []

    result = search(config, query)

    assert hits(result) == []
    assert result["data"]["coverage"]["routing"] == routing_label(config.embedder.fingerprint, FLOOR)


def test_hidden_source_changes_nothing(config, kb, monkeypatch):
    capture(kb, config, "notes.txt", NOTES)
    embed(config)
    alone = ok(search(config, "음식"))
    assert alone["data"]["hits"]
    visible = sidecars(config)
    hidden = capture(kb, config, "food.txt", FOOD)
    embed(config)
    [hidden_sidecar] = set(sidecars(config)) - set(visible)
    config.policy.denied_ref = hidden
    read_batches, opened = semantic_store.read_batches, []

    def spy(connect, path, *args, **kwargs):
        opened.append(Path(path))
        return read_batches(connect, path, *args, **kwargs)

    monkeypatch.setattr(semantic_store, "read_batches", spy)

    result = ok(search(config, "음식"))

    assert result["data"]["hits"] == alone["data"]["hits"]
    assert result["data"]["coverage"] == alone["data"]["coverage"]
    assert result["warnings"] == alone["warnings"]
    assert opened and hidden_sidecar.parent.name not in {path.parent.name for path in opened}


def test_model_unavailable_gives_lexical_hits_and_warning(config, kb):
    config.semantic_opener = raising_opener("SEMANTIC_UNPINNED")
    capture(kb, config, "notes.txt", NOTES)
    literal = ok(search(config, "receipts", "lexical"))
    assert literal["data"]["hits"]

    result = ok(search(config, "receipts"))

    assert result["data"]["hits"] == literal["data"]["hits"]
    assert UNAVAILABLE in result["warnings"]
    assert [warning for warning in result["warnings"] if warning != UNAVAILABLE] == literal["warnings"]
    assert "LEXICAL_ONLY" in codes(result)
    assert "routing" not in result["data"]["coverage"]
    rendered = json.dumps(result)
    assert "SEMANTIC_UNPINNED" not in rendered
    assert config.service_root.parent.name not in rendered


def test_sources_without_vectors_are_reported_per_source(config, kb):
    config.semantic_capture_hook = False
    source = capture(kb, config, "notes.txt", NOTES)
    literal = hits(search(config, "receipts", "lexical"))
    assert literal

    result = ok(search(config, "receipts"))

    assert result["data"]["hits"] == literal
    assert {"code": "CHANNEL_UNAVAILABLE", "ref": source["id"], "safe_message": SKIPPED_MESSAGE} in result["warnings"]
    assert "LEXICAL_ONLY" in codes(result)
    assert "routing" not in result["data"]["coverage"]


def test_neighbour_passages_use_one_prefix_and_hit_cites_its_own_line(config, kb):
    from cognia.application import semantic_model

    lines = ("Before the note.", "The latch sticks.", "After the note.")
    query = "jammed"
    windows = ("\n".join(lines[:2]), "\n".join(lines), "\n".join(lines[1:]))
    fake = FakeEmbedder(concepts={}, overrides={query: 0, windows[1]: 0})
    engine = Mock()
    engine.embed.side_effect = lambda model, texts: fake.embed_passages(texts)
    config.use(semantic_model._TransformersEmbedder(
        engine, "profile", "artifact", fake.fingerprint, fake.dimension,
    ))
    config.semantic_capture_hook = False
    source = capture(kb, config, "latch.txt", lines)

    assert embed(config) == report(embedded=[source["id"]])
    engine.embed.assert_called_once_with(engine.load.return_value, ["passage: " + window for window in windows])

    assert hits(search(config, query, "lexical")) == []
    [literal] = hits(search(config, "latch", "lexical"))
    [hit] = hits(search(config, query))
    assert hit["channel"] == "dense"
    assert hit["unit_id"] == unit_ids(lines)[1]
    assert len(hit["anchors"]) == 1
    assert citation(hit) == citation(literal)


def test_line_v1_sidecar_is_reported_as_not_embedded(config, kb, monkeypatch):
    from cognia.retrieval import semantic

    config.semantic_capture_hook = False
    # A single-line source produces the same passage under either rule.
    source = capture(kb, config, "food.txt", ["Keep food cold."])
    with monkeypatch.context() as old_rule:
        old_rule.setattr(semantic, "TEXT_RULE", "line-v1")
        config.use(FakeEmbedder(LEXICON))
        assert embed(config) == report(embedded=[source["id"]])
        [old_sidecar] = sidecars(config)
        [old_hit] = hits(search(config, "음식"))
        assert old_hit["channel"] == "dense"

    config.use(FakeEmbedder(LEXICON))
    result = ok(search(config, "음식"))

    assert result["data"]["hits"] == []
    assert {"code": "CHANNEL_UNAVAILABLE", "ref": source["id"],
            "safe_message": SKIPPED_MESSAGE} in result["warnings"]
    assert "LEXICAL_ONLY" in codes(result)
    assert "routing" not in result["data"]["coverage"]
    assert sidecars(config) == [old_sidecar]


def test_capture_embeds_best_effort(config, kb):
    capture(kb, config, "notes.txt", NOTES)
    [written] = sidecars(config)
    assert written.name == f"semantic-{config.embedder.fingerprint[:16]}.sqlite"
    assert written.parent.parent.name == "projections"
    config.semantic_opener = raising_opener("SEMANTIC_INTEGRITY")

    capture(kb, config, "food.txt", FOOD)

    assert sidecars(config) == [written]


def test_backfill_needs_no_new_capture(config, kb):
    config.semantic = None
    source = capture(kb, config, "notes.txt", NOTES)
    assert sidecars(config) == []
    config.semantic = SETTINGS

    def generation():
        return open_service(config)._publisher("search").current(config.identity, view="evidence")

    before = generation()

    assert embed(config) == report(embedded=[source["id"]])

    assert before is not None and generation() == before
    assert len(sidecars(config)) == 1
    assert embed(config) == report(skipped=[source["id"]])


def test_equal_meaning_scores_follow_the_file_order_not_the_random_source_id(config, kb):
    names = [f"copy-{n}.txt" for n in range(6)]
    sources = {name: capture(kb, config, name, NOTES[:1])["id"] for name in reversed(names)}
    embed(config)

    found = hits(search(config, PARAPHRASE))

    assert {hit["channel"] for hit in found} == {"dense"}
    assert [hit["anchors"][0]["source"]["id"] for hit in found] == [sources[name] for name in names]


def test_more_equal_scores_than_the_depth_limit_keep_the_first_files(config, kb):
    names = [f"copy-{n:02}.txt" for n in range(12)]
    sources = {name: capture(kb, config, name, NOTES[:1])["id"] for name in reversed(names)}
    embed(config)

    found = hits(search(config, PARAPHRASE, top_k=2))

    assert [hit["anchors"][0]["source"]["id"] for hit in found] == [sources[name] for name in names[:2]]


def test_order_survives_restart_and_rebuild(config, kb):
    capture(kb, config, "notes.txt", NOTES)
    capture(kb, config, "food.txt", FOOD)
    embed(config)
    service = open_service(config)
    first = ok(search(config, "음식", service=service))
    assert {hit["channel"] for hit in first["data"]["hits"]} == {"lexical", "dense"}

    assert answer(search(config, "음식")) == answer(first)

    for path in sidecars(config):
        path.unlink()
    assert len(embed(config)["embedded"]) == 2
    assert answer(search(config, "음식")) == answer(first)


def test_doctor_reports_model_states(config, kb, monkeypatch):
    from cognia.application import wiring

    calls, failure = [], []

    def read_arm_pins(root, profile_id):
        calls.append((root, profile_id))
        if failure:
            raise LabError(ErrorInfo(code=failure[0], stage="pins", retryable=False, message="x"))
        return dict(FAKE_RECORD)

    monkeypatch.setattr(wiring, "read_arm_pins", read_arm_pins)
    config.semantic_opener = Mock(side_effect=AssertionError("Doctor loaded the model"))

    def doctor():
        data = success(kb(("doctor",)))["data"]
        [model] = [item for item in data["dependency_status"] if item["name"] == "model"]
        profile = [item for item in data["checks"] if item["check"] == "model_profile"]
        others = (
            [item for item in data["dependency_status"] if item["name"] != "model"],
            [item for item in data["checks"] if item["check"] != "model_profile"],
        )
        return model, profile, others

    config.semantic = None
    today = doctor()
    assert today[0] == {"name": "model", "required": False, "state": "MISSING", "detail_code": None}
    assert today[1] == [] and calls == []
    config.semantic = SETTINGS

    for code, state, detail, check in (
        (None, "OK", None, "PASS"),
        ("UNPINNED", "MISSING", "SEMANTIC_UNPINNED", "FAIL"),
        ("INTEGRITY_FAILED", "FAILED", "SEMANTIC_INTEGRITY", "FAIL"),
    ):
        failure[:] = [] if code is None else [code]
        model, profile, others = doctor()
        assert model == {"name": "model", "required": False, "state": state, "detail_code": detail}
        assert profile == [{"check": "model_profile", "required": False, "state": check}]
        assert others == today[2]
    assert calls == [(config.service_root, SETTINGS.profile_id)] * 3


def test_no_text_in_logs_or_stderr(config, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    (config.import_root / "notes.txt").write_bytes(text(NOTES).encode("utf-8"))
    assert main(config.argv(ingest_args("notes.txt", "notes"))) == 0
    embed(config)
    assert hits(search(config, PARAPHRASE))
    config.semantic_opener = raising_opener("SEMANTIC_INTEGRITY")
    ok(search(config, PARAPHRASE))
    (config.import_root / "food.txt").write_bytes(text(FOOD).encode("utf-8"))
    assert main(config.argv(ingest_args("food.txt", "food"))) == 0

    output = capsys.readouterr()
    seen = output.out + output.err + caplog.text

    assert output.err == ""
    for private in (PARAPHRASE, *NOTES, *FOOD):
        assert private not in seen
        assert json.dumps(private)[1:-1] not in seen
