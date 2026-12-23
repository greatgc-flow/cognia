"""What the local evidence service serves, and what it says about an empty index or a bad request."""

import sqlite3
from contextlib import closing

import pytest

from cognia.application import evidence
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.storage import namespace as namespace_storage
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import SEARCH, call, context, hits, lab as lab, request


EMPTY_TEXT = "No evidence is indexed for these scope_ids yet."
CONTEXT = {"query": "lantern", "max_tokens": 2000, "views": ["evidence"], "strict": False}


def _trace(ref, direction):
    return {"ref": ref, "direction": direction, "edge_types": ["parsed_from"], "max_depth": 1, "max_nodes": 10}


def _lexical_message(result):
    (warning,) = [item for item in result["warnings"] if item["code"] == "LEXICAL_ONLY"]
    return warning.get("safe_message")


@pytest.fixture
def empty_service(publication_root, monkeypatch):
    service, documents, registry = (publication_root / name for name in ("service", "documents", "registry"))
    for directory in (service, documents, registry):
        directory.mkdir()
    config = publication_root / "service.toml"
    config.write_text(entry(service, documents), encoding="utf-8")
    (documents / ".cognia-root").write_bytes(b"synthetic served test root\n")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.setattr(namespace_storage, "_REGISTRY", registry)
    opened = evidence.open_evidence(service)
    assert opened is not None
    return opened


@pytest.mark.parametrize(("granted", "expected"), [
    (("a", "b"), None), (("local", "a"), ("local",)), (("research",), ("research",)),
])
def test_default_scopes(granted, expected):
    from cognia.application import served

    assert served.default_scopes(granted) == expected


def test_handlers_read_the_served_table(lab, monkeypatch):
    from cognia.application import served

    assert served.SERVED == {
        "search": {"views": ("evidence",), "mode": ("exact", "lexical")},
        "trace": {"direction": ("ancestors",)},
        "context": {"views": ("evidence",)},
    }
    ref = hits(lab.service)[0]["target"]
    cases = [("search", "mode", ("exact",), SEARCH), ("search", "views", (), SEARCH),
             ("trace", "direction", (), _trace(ref, "ancestors")), ("context", "views", (), CONTEXT)]
    for operation, key, values, payload in cases:
        with monkeypatch.context() as patch:
            patch.setitem(served.SERVED[operation], key, values)
            result = call(lab.service, operation, payload)
            assert result["error"] is not None, (operation, key)
            assert result["error"]["code"] == "UNSUPPORTED_CAPABILITY"


def test_served_values_are_accepted_and_the_others_refused(lab):
    ref = hits(lab.service)[0]["target"]
    accepted = [("search", SEARCH), ("search", SEARCH | {"mode": "exact"}),
                ("trace", _trace(ref, "ancestors")), ("context", CONTEXT)]
    for operation, payload in accepted:
        result = call(lab.service, operation, payload)
        assert result["error"] is None, (operation, payload, result["error"])
    refused = [("search", SEARCH | {"mode": mode}) for mode in ("dense", "hybrid")]
    refused += [("trace", _trace(ref, direction)) for direction in ("descendants", "both")]
    for views in (["atom"], ["knowledge"], ["wiki"], ["evidence", "wiki"]):
        refused += [("search", SEARCH | {"views": views}), ("context", CONTEXT | {"views": views})]
    for operation, payload in refused:
        result = call(lab.service, operation, payload)
        assert result["error"] is not None, (operation, payload)
        assert result["error"]["code"] == "UNSUPPORTED_CAPABILITY", (operation, payload)


@pytest.mark.parametrize("scope_ids", ["missing", None, "local", ("local",)])
def test_missing_scope_ids_is_an_invalid_request(lab, monkeypatch, scope_ids):
    asked = []
    current = evidence.Publisher.current

    def spy(self, ctx, **options):
        asked.append(ctx.effective_scope_ids)
        return current(self, ctx, **options)

    monkeypatch.setattr(evidence.Publisher, "current", spy)
    body = request(SEARCH) | {"scope_ids": scope_ids}
    if scope_ids == "missing":
        del body["scope_ids"]
    result = lab.service.dispatch("search", body)
    cks.validate_result("search", result)
    assert (result["status"], result["error"]["code"]) == ("FAILED", "INVALID_REQUEST")
    assert asked == []
    # The spy does see a well-formed request.
    call(lab.service, "search", SEARCH)
    assert asked


def _in_scope(service, operation, payload, scope):
    body = request(payload) | {"scope_ids": [scope]}
    result = service.dispatch(operation, body)
    cks.validate_result(operation, result)
    return result


def _says_nothing_indexed(service, scope):
    found = _in_scope(service, "search", SEARCH, scope)
    assert found["status"] == "OK" and found["data"]["hits"] == []
    assert _lexical_message(found) == EMPTY_TEXT
    packed = _in_scope(service, "context", CONTEXT, scope)
    assert packed["status"] == "OK" and packed["data"]["groups"] == []
    assert _lexical_message(packed) == EMPTY_TEXT


def test_source_under_another_scope_is_not_indexed_here(lab):
    assert _in_scope(lab.service, "search", SEARCH, "local")["data"]["hits"]
    _says_nothing_indexed(lab.service, "research")


def test_captured_but_unpublished_source_is_not_indexed(empty_service, monkeypatch):
    def unpublished(*args, **kwargs):
        raise TimeoutError("UNAVAILABLE")

    monkeypatch.setattr(evidence.ingest.EvidenceWorkflow, "publish_capture", unpublished)
    service, documents = empty_service._service_root, empty_service._root()
    (documents / "alpha.md").write_bytes(b"lantern schedule\n")
    argv = ["--data-root", str(service), "kb", "--namespace", "notes", "ingest",
            "--root-id", "documents", "--relative-path", "alpha.md", "--idempotency-key", "alpha"]
    assert main(argv) != 0
    with closing(sqlite3.connect(documents / "capture.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM source").fetchone() == (1,)
    _says_nothing_indexed(empty_service, "local")


def test_empty_index_is_said(empty_service):
    _says_nothing_indexed(empty_service, "local")


def test_no_hit_is_not_an_empty_index(lab):
    found = call(lab.service, "search", SEARCH | {"query": "zeppelin"})
    assert found["status"] == "OK" and found["data"]["hits"] == []
    assert _lexical_message(found) is None
    assert _lexical_message(context(lab.service, "zeppelin")) is None


def test_fanout_cap_is_readable(lab):
    assert lab.service.fanout_cap is None
    config = lab.root.parent / "service.toml"
    config.write_text("[slo]\nquery_fanout_cap = 8\n" + entry(lab.root, lab.documents), encoding="utf-8")
    opened = evidence.open_evidence(lab.root)
    assert opened is not None and opened.fanout_cap == 8
