"""Named snapshots, recovery and bounded warnings through the answer facade."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from cognia.application import evidence
from cognia.application.dispatch import Dispatcher
from cognia.application.facade import Facade
from cognia.application.policy_config import SloConfig
from cognia.application.redact import redact
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, Lease, RefV1
from cognia.storage.publish import PinnedLookup, Publisher
from cognia.testing.semantic import raising_opener
from tests.application.test_evidence_config import entry
from tests.application.test_evidence_read import (
    GAMMA, SEARCH, context, hits, lab as lab, read, request as evidence_request,
)
from tests.application.test_facade import (
    POSITION_ONE, PROTECTED_ID, _first_cursor, _request, _Service, _vector,
)
from tests.application.test_semantic_search import (
    FOOD, SKIPPED_MESSAGE, UNAVAILABLE, SemanticConfiguration, _invoker, _provision,
    capture, citation, search,
)
from tests.storage.conftest import _publication_run as _publication_run, publication_root as publication_root


DENIAL = "Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server."
LATEST_EXPIRY = 'This snapshot is unavailable. Send snapshot "latest" and search again.'
PINNED_EXPIRY = "The server's pinned snapshot is unavailable. Ask the operator to restore or update the pin."
CAPABILITIES_SELECTOR = 'Invalid request. Check: snapshot (capabilities takes "latest" only).'
HANDLER_BUDGET = "Over a limit. Check budget.max_bytes, budget.max_tokens and budget.max_fanout."
READ_BUDGET = "The read exceeded a budget limit. If the passage exceeds budget.max_bytes, increase it within the allowed range and retry."
CONTEXT_BUDGET = (
    "The context does not fit. Increase the limiting value among payload.max_tokens, budget.max_tokens "
    "and budget.max_bytes within its allowed range, or narrow the query. If the service supports "
    "partial context, set payload.strict to false."
)
CAPTURE_ROUTE = "Otherwise use the capture route this service offers, or ask the operator to enable content capture."
REDACTED = {"code": "REDACTED", "ref": None, "safe_message": "Secret-like values replaced with [REDACTED]: 1."}
MARKER = "private-marker"


def _dispatch(service, operation, payload, *, snapshot="latest", scope="local"):
    body = evidence_request(payload) | {"snapshot": snapshot, "scope_ids": [scope]}
    result = service.dispatch(operation, body)
    cks.validate_result(operation, result)
    return result


def _run_kb(lab, capsys, *args):
    assert main(["--data-root", str(lab.root), "kb", "--namespace", "notes", *args]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    return json.loads(output.out)


def _ingest(lab, capsys, name, raw, key, *options):
    (lab.documents / name).write_bytes(raw)
    result = _run_kb(lab, capsys, *options, "ingest", "--root-id", "documents",
                     "--relative-path", name, "--idempotency-key", key)
    assert result["status"] == "ACCEPTED"


def _error(result, code, message, *, retryable=False, delay=None):
    expected = {"code": code, "safe_message": message, "retryable": retryable}
    if delay is not None:
        expected["retry_after_ms"] = delay
    assert (result["status"], result["data"], result["error"]) == ("FAILED", None, expected)


@pytest.mark.parametrize("change", ["add", "replace", "remove", "revoke-scope"])
def test_publication_changes_generation(lab, capsys, change):
    """P2, P5, P6: publication expires old pins and a reopened service uses its new grants."""
    service = lab.service
    if change == "revoke-scope":
        _ingest(lab, capsys, "gamma.md", b"cedar storage instructions\n", "research-cedar", "--scope-id", "research")
        local = _dispatch(service, "search", SEARCH)
        research = _dispatch(service, "search", SEARCH | {"query": "cedar"}, scope="research")
        generation = local["snapshot"]
        assert local["status"] == research["status"] == "OK"
        assert generation not in {None, "latest"} and research["snapshot"] == generation
        local_ref = local["data"]["hits"][0]["target"]
        research_ref = research["data"]["hits"][0]["target"]

        (lab.root.parent / "service.toml").write_text(
            entry(lab.root, lab.documents, scopes=["research"], policy_epoch=8), encoding="utf-8",
        )
        reopened = evidence.open_evidence(lab.root)
        assert reopened is not None and reopened.identity.policy_epoch == 8
        results = [
            _dispatch(reopened, "read", {"ref": ref}, snapshot=generation, scope=scope)
            for ref, scope in [(research_ref, "research"), (local_ref, "research"), (local_ref, "local")]
        ]
        assert [(result["status"], (result["error"] or {}).get("code")) for result in results] == [
            ("OK", None), ("FAILED", "NOT_FOUND"), ("FAILED", "DENIED"),
        ]
        assert results[0]["snapshot"] == generation and results[0]["data"]["ref"] == research_ref
        assert all(result["warnings"] == [] for result in results[1:])
        return

    orchard = SEARCH | {"query": "orchard"}
    previous = _dispatch(service, "search", orchard)
    assert previous["status"] == "OK"
    ref = previous["data"]["hits"][0]["target"]
    generation = previous["snapshot"]
    assert generation not in {None, "latest"}
    if change == "add":
        lab.ingest("gamma.md", b"cedar shelves in the workshop\n")
    elif change == "replace":
        _ingest(lab, capsys, "beta.md", b"cedar shelves in the workshop\n", "beta-replacement")
    else:
        trace = {"ref": ref, "direction": "ancestors", "edge_types": ["parsed_from"],
                 "max_depth": 1, "max_nodes": 10}
        before = _dispatch(service, "trace", trace)
        assert before["status"] == "OK" and before["data"]["edges"]
        removed = _run_kb(lab, capsys, "remove", "--root-id", "documents", "--relative-path", "beta.md")
        assert removed["status"] == "OK"

    current = _dispatch(service, "search", orchard)
    assert current["status"] == "OK"
    assert current["snapshot"] not in {None, "latest", generation}
    latest = _dispatch(service, "read", {"ref": ref})
    if change == "add":
        assert latest["status"] == "OK" and latest["data"]["ref"] == ref
    else:
        _error(latest, "NOT_FOUND", "Not found.")
        assert latest["warnings"] == [] and current["data"]["hits"] == []
    if change == "remove":
        after = _dispatch(service, "trace", trace)
        assert (after["status"], after["snapshot"], after["data"]) == ("OK", current["snapshot"], before["data"])
    expired = _dispatch(service, "read", {"ref": ref}, snapshot=generation)
    _error(expired, "SNAPSHOT_EXPIRED", LATEST_EXPIRY)


def _identity(service, snapshot="latest", *, actor="alice", scope="engineering"):
    return AuthorityContext(actor, "fixture", (scope,), snapshot, "owner", service.policy.epoch)


def _utc(when):
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _body(service, operation, *, snapshot="latest", seconds=1, cursor=None):
    return _request(operation, snapshot=snapshot, cursor=cursor) | {"deadline_at": _utc(
        service.now + timedelta(seconds=seconds),
    )}


def _execute(gateway, identity, operation, body, **options):
    return gateway.execute(operation, body, identity=identity, client="sdk",
                           base_revision=1 if "idempotency_key" in body else None, **options)


def _clear(service):
    service.pin_lookups.clear()
    service.calls.clear()
    service.policy.checked_ids.clear()


def _undispatched(service):
    assert service.pin_lookups == [] and service.calls == []


@pytest.mark.parametrize("case", ["named-pages", "continuation", "wrong-manifest", "new-epoch", "revoked", "ungranted"])
def test_named_cursor_admission(case):
    """P3: named pagination binds the manifest and epoch after authorization."""
    service = _Service()
    gateway = service.new_facade()
    identity = _identity(service)

    def page(body, position):
        cks.validate_request("search", body)
        http, result = _execute(gateway, identity, "search", body)
        assert (http, result["status"], result["snapshot"]) == (200, "OK", "M1")
        cks.validate_result("search", result)
        assert service.pin_lookups == ["M1", "M1"] and len(service.calls) == 1
        ctx, payload = service.calls[0]
        assert ctx["snapshot"] == "M1" and payload.get("cursor") == position
        return result["data"]["next_cursor"]

    if case == "named-pages":
        token = page(_body(service, "search", snapshot="M1"), None)
        assert token
        _clear(service)
        page(_body(service, "search", snapshot="M1", cursor=token), POSITION_ONE)
        return

    token = _first_cursor(service, gateway, "search")
    _clear(service)
    body = _body(service, "search", snapshot="M1", cursor=token)
    if case == "continuation":
        page(body, POSITION_ONE)
        return
    if case == "wrong-manifest":
        body["snapshot"] = "M2"
        expected = (400, "CURSOR_INVALID")
    elif case == "new-epoch":
        service.policy.epoch += 1
        identity = replace(identity, policy_epoch=service.policy.epoch)
        expected = (410, "CURSOR_EXPIRED")
    else:
        if case == "revoked":
            service.policy.revoked_actors.add("alice")
        else:
            body["scope_ids"] = ["operations"]
        expected = (403, "DENIED")
    cks.validate_request("search", body)
    http, result = _execute(gateway, identity, "search", body)
    _undispatched(service)
    cks.validate_result("search", result)
    assert (http, result["error"]["code"]) == expected


GRANT_DENIALS = (("fixture", "operations"), ("fixture", "ungranted"), ("foreign", "engineering"))


def _grant_denials(service, gateway, operation):
    identity = _identity(service)
    errors = []
    for namespace, scope in GRANT_DENIALS:
        _clear(service)
        body = _body(service, operation, snapshot="M1") | {
            "namespace": namespace, "scope_ids": [scope], "request_id": "req-denial",
        }
        cks.validate_request(operation, body)
        http, result = _execute(gateway, identity, operation, body)
        _undispatched(service)
        cks.validate_result(operation, result)
        assert http == 403 and result["warnings"] == []
        errors.append(result["error"])
    assert len({json.dumps(error) for error in errors}) == 1
    return errors[0]


@pytest.mark.parametrize(("operation", "identity_selector", "selector", "case"), [
    ("search", "M1", "M2", "denied"),
    ("search", "M1", "latest", "denied"),
    ("search", "M1", "M1", "ok"),
    ("capture", "latest", "M1", "denied"),
    ("status", "latest", "M1", "denied"),
    ("capabilities", "latest", "latest", "alice"),
    ("capabilities", "latest", "latest", "bob"),
    ("capabilities", "latest", "M1", "selector"),
    ("capabilities", "latest", "M1", "grant"),
    ("capabilities", "latest", "M1", "malformed"),
])
def test_selectors_and_grants(operation, identity_selector, selector, case):
    """P4, P7: pinned and mutation rules hold and capability guidance requires a grant."""
    service = _Service()
    gateway = service.new_facade()
    if case == "grant":
        assert _grant_denials(service, gateway, operation)["code"] == "DENIED"
        return
    identity = _identity(service, identity_selector)
    body = _body(service, operation, snapshot=selector)
    if case == "bob":
        identity = _identity(service, actor="bob", scope="operations")
        body["scope_ids"] = ["operations"]
    if operation == "capabilities":
        service.result = _vector(operation, "result.valid_ok")
    cks.validate_request(operation, body)
    if case == "malformed":
        body.pop("budget")

    http, result = _execute(gateway, identity, operation, body)
    cks.validate_result(operation, result)
    if case in {"ok", "alice", "bob"}:
        assert (http, result["status"], result["snapshot"]) == (200, "OK", "M1")
        assert len(service.calls) == 1
    else:
        _undispatched(service)
        if case == "denied":
            assert (http, result["error"]["code"]) == (403, "DENIED")
        else:
            assert http == 400
            _error(result, "INVALID_REQUEST", CAPABILITIES_SELECTOR if case == "selector"
                   else "Invalid request. Check: budget.")


@pytest.mark.parametrize(("operation", "case", "paths"), [
    ("search", "missing-budget", "budget"),
    ("search", "mode", "payload.mode"),
    ("search", "views", "payload.views[0]"),
    ("capture", "root-only", "payload.relative_path"),
    ("capture", "origin-only", "payload.content_utf8"),
    ("capture", "neither", "payload"),
    ("search", "unknown", "request (unknown field)"),
    ("patch", "nested", "payload.changes[0].value"),
    ("search", "nearly-empty", "budget, deadline_at, namespace, scope_ids, snapshot"),
    ("search", "grant", None),
    ("search", "handler", None),
])
def test_request_errors(operation, case, paths):
    """A2, A4: safe field paths and a single denial message across admission and dispatch."""
    service = _Service()
    gateway = service.new_facade()
    if case == "grant":
        assert _grant_denials(service, gateway, operation) == {
            "code": "DENIED", "retryable": False, "safe_message": DENIAL,
        }
        return

    body = _body(service, operation)
    if case == "handler":
        service.result = _failed_search("DENIED", MARKER)
        service.result["warnings"] = [_warning("RESULT_TRUNCATED", MARKER)]
        http, result = _execute(gateway, _identity(service), operation, body)
        assert http == 403 and len(service.calls) == 1 and result["warnings"] == []
        cks.validate_result(operation, result)
        _error(result, "DENIED", DENIAL)
        return

    cks.validate_request(operation, body)
    if case == "missing-budget":
        body.pop("budget")
    elif case in {"mode", "views"}:
        body["payload"][case] = MARKER if case == "mode" else [MARKER]
    elif case in {"root-only", "origin-only", "neither"}:
        body["payload"] = {"root_id": MARKER} if case == "root-only" else (
            {"origin_key": MARKER} if case == "origin-only" else {}
        )
    elif case == "unknown":
        body[MARKER + "-key"] = MARKER
    elif case == "nested":
        body["payload"]["changes"] = [{"op": "set_title"}]
    else:
        body = {key: body[key] for key in ("request_id", "payload")}
    with pytest.raises(cks.ContractViolation):
        cks.validate_request(operation, body)

    http, result = _execute(gateway, _identity(service), operation, body)
    _undispatched(service)
    assert http == 400 and MARKER not in json.dumps(result)
    cks.validate_result(operation, result)
    _error(result, "INVALID_REQUEST", f"Invalid request. Check: {paths}.")


def _deadline_advice(when, cap=None):
    text = f"Server time is {_utc(when)}. Send a deadline_at later than that"
    return text + ("." if cap is None else f" and at most {cap} ms after it.")


@pytest.mark.parametrize("case", [
    "past", "over-deadline", "over-fanout", "over-content-budget", "over-content-ceiling",
    "lease-expired", "lease-deadline", "policy-timeout", "policy-timeout-text",
])
def test_admission_recovery(case, monkeypatch):
    """A5: admission preserves status and explains the actual limit or expiry."""
    service = _Service()
    service.now += timedelta(microseconds=123789)
    gateway = Facade(
        Dispatcher({name: service.dispatch for name in cks.operations()}),
        policy=service.policy, current_epoch=service.policy.current_epoch, resolve_pin=service.resolve_pin,
        clock=lambda: service.now, slo=SloConfig(query_fanout_cap=8, query_hard_deadline_ms=5000),
    )
    identity = _identity(service)
    operation = "capture" if case.startswith("over-content-") else "search"
    body = _body(service, operation, seconds={"past": -1, "over-deadline": 6}.get(case, 1))
    lease = None
    recovery = None
    advice = _deadline_advice(service.now, 5000)
    http, code, retry = 400, "BUDGET_EXHAUSTED", False
    if case == "past" or case.startswith("policy-timeout"):
        http, code, retry = 504, "TIMEOUT", True
        message = f"The request ran out of time. {advice}"
    elif case in {"over-deadline", "over-fanout"}:
        message = f"Over a service limit. {advice} Set budget.max_fanout to at most 8."
        if case == "over-fanout":
            body["budget"]["max_fanout"] = 9
            recovery = ("max_fanout", 8, 200, "OK")
    elif case == "over-content-budget":
        body["payload"] = {"content_utf8": "éé", "origin_key": "sample"}
        body["budget"]["max_bytes"] = 3
        service.result = _vector("capture", "result.valid_accepted")
        recovery = ("max_bytes", 4, 202, "ACCEPTED")
        message = (
            "content_utf8 uses 4 UTF-8 bytes. If this service accepts content capture, shorten it to at most "
            f"3 bytes or set budget.max_bytes to at least 4. {CAPTURE_ROUTE}"
        )
    elif case == "over-content-ceiling":
        body["payload"] = {"content_utf8": "é" * 524289, "origin_key": "sample"}
        body["budget"]["max_bytes"] = 1048575
        message = (
            "content_utf8 uses 1048578 UTF-8 bytes and exceeds the 1048576-byte capture limit. If this service "
            f"accepts content capture, use at most 1048575 bytes in each request. {CAPTURE_ROUTE}"
        )
    else:
        now, later = service.now, service.now + timedelta(seconds=8)
        if case == "lease-expired":
            lease = Lease("task1", 1, 2, now, later)
            http, code = 410, "SNAPSHOT_EXPIRED"
            message = "The service lease expired. Ask the operator for a fresh lease."
        else:
            lease = Lease("task1", 1, 2, later, now)
            http, code, retry = 504, "TIMEOUT", True
            message = f"The request ran out of time. {advice} Ask the operator for a fresh lease."

    cks.validate_request(operation, body)
    _clear(service)
    if case.startswith("policy-timeout"):
        failure = TimeoutError(*(["policy lookup timed out"] if case.endswith("-text") else []))

        def authorize(*_):
            raise failure

        monkeypatch.setattr(service.policy, "authorize", authorize)
    status, result = _execute(gateway, identity, operation, body, lease=lease)
    _undispatched(service)
    cks.validate_result(operation, result)
    assert status == http and result["warnings"] == [] and result["snapshot"] is None
    assert result["request_id"] == body["request_id"]
    if recovery is not None:
        field, value, recovered_http, recovered_status = recovery
        retry_body = body | {"budget": body["budget"] | {field: value}}
        _clear(service)
        status, recovered = _execute(gateway, identity, operation, retry_body)
        cks.validate_result(operation, recovered)
        assert (status, recovered["status"]) == (recovered_http, recovered_status)
        assert len(service.calls) == 1
    _error(result, code, message, retryable=retry)


def _failed_search(code, message, *, retryable=False, delay=None):
    outcome = _vector("search", "result.valid_failed")
    outcome["error"] = {"code": code, "safe_message": message, "retryable": retryable}
    if delay is not None:
        outcome["error"]["retry_after_ms"] = delay
    return outcome


def _warning(code, message=None, *, ref=None):
    warning = {"code": code, "ref": ref}
    if message is not None:
        warning["safe_message"] = message
    return warning


def _execute_vector(service, gateway, operation, body, identity=None):
    cks.validate_request(operation, body)
    if service.result is not None:
        cks.validate_result(operation, service.result)
    http, result = _execute(gateway, identity or _identity(service), operation, body)
    cks.validate_result(operation, result)
    return http, result


@pytest.mark.parametrize("case", [
    "read", "context", "real-content-refusal", "returned-budget", "returned-timeout",
    "long-returned-timeout", "raised-timeout", "pinned-expiry",
])
def test_handler_recovery(case, request):
    """A5: dispatch and pin failures explain recovery while retaining their wire metadata."""
    if case in {"read", "context", "real-content-refusal"}:
        lab = request.getfixturevalue("lab")
        if case == "read":
            ref = hits(lab.service)[0]["target"]
            limited = read(lab.service, ref, budget={"max_bytes": 1})
            assert read(lab.service, ref)["status"] == "OK"
            _error(limited, "BUDGET_EXHAUSTED", READ_BUDGET)
        elif case == "context":
            budget = {"max_tokens": 4096, "max_bytes": 1048576}
            limited = context(lab.service, max_tokens=8, strict=True, budget=budget)
            assert context(lab.service, max_tokens=4096, strict=True, budget=budget)["status"] == "OK"
            _error(limited, "BUDGET_EXHAUSTED", CONTEXT_BUDGET)
        else:
            body = evidence_request({"content_utf8": "éé", "origin_key": "sample"}, budget={"max_bytes": 4})
            body |= {"idempotency_key": "content-sample", "snapshot": "latest", "scope_ids": ["local"]}
            cks.validate_request("capture", body)
            refused = lab.service.dispatch("capture", body)
            cks.validate_result("capture", refused)
            _error(refused, "NOT_FOUND", "Not found.")
        return

    service = _Service()
    gateway = service.new_facade()
    identity = _identity(service)
    body = _body(service, "search")
    if case == "pinned-expiry":
        del service.pins["M1"]
        identity = _identity(service, "M1")
        body["snapshot"] = "M1"
        expected = (410, "SNAPSHOT_EXPIRED", PINNED_EXPIRY, False, None)
    elif case == "returned-budget":
        service.result = _failed_search("BUDGET_EXHAUSTED", "Fixture limit.")
        expected = (400, "BUDGET_EXHAUSTED", HANDLER_BUDGET, False, None)
    else:
        later = service.now + timedelta(milliseconds=100)

        def after_retrieval():
            service.now = later
            if case == "raised-timeout":
                raise TimeoutError()

        service.after_retrieval = after_retrieval
        delay = None
        if case != "raised-timeout":
            message = "secret=x " + "q" * 2039 if case == "long-returned-timeout" else "Fixture limit."
            delay = 12
            service.result = _failed_search("TIMEOUT", message, retryable=True, delay=delay)
        expected = (504, "TIMEOUT", f"The request ran out of time. {_deadline_advice(later)}", True, delay)

    http, result = _execute_vector(service, gateway, "search", body, identity)
    expected_http, code, message, retry, delay = expected
    assert http == expected_http
    assert service.pin_lookups == (["M1"] if case == "pinned-expiry" else ["latest"])
    assert len(service.calls) == int(case != "pinned-expiry")
    _error(result, code, message, retryable=retry, delay=delay)


def _long_warning(label, suffix, *, secret=False):
    prefix = "secret=x " if secret else ""
    padding = 512 - len(prefix + label + suffix)
    message = prefix + "q" * padding + label + suffix
    assert len(message) == 512
    if secret:
        assert "secret=x " in message and len(redact(message)) == 521
    return message


def _warnings_with_notice(warnings, original):
    cks.validate("common#Warnings", warnings)
    assert warnings[:1] == [REDACTED]
    assert [warning for warning in warnings if warning["code"] == "REDACTED"] == [REDACTED]
    assert {warning["code"] for warning in warnings[1:]} == {warning["code"] for warning in original}
    assert "secret=x" not in json.dumps(warnings)


def _missing_refs(namespace, count):
    return tuple(RefV1(namespace=namespace, kind="source_version", id=f"{n + 1:064x}", revision=1)
                 for n in range(count))


def _context_warning_bound(lab, monkeypatch):
    service = lab.service
    missing = _missing_refs(service.identity.namespace, 99)
    for ref in missing:
        cks.validate("common#RefV1", ref)
    monkeypatch.setattr(Publisher, "search_pinned", lambda *args, **kwargs: PinnedLookup(
        (), missing, False, searched=1,
    ))
    raw = []
    pack = service._pack

    def record_pack(*args, **kwargs):
        result = pack(*args, **kwargs)
        raw.append(deepcopy(result))
        return result

    monkeypatch.setattr(service, "_pack", record_pack)
    public = context(service, strict=False)
    [before_redaction] = raw
    assert len(before_redaction["warnings"]) <= 100
    cks.validate_result("context", before_redaction)
    assert public["status"] == "PARTIAL" and public["error"] is None
    assert public["warnings"] == before_redaction["warnings"] == [
        _warning("LEXICAL_ONLY"), _warning("PARTITION_UNAVAILABLE"),
        _warning("EVIDENCE_ONLY"), _warning("TOKEN_COUNT_ESTIMATED"),
    ]


def _hybrid_warning_bound(publication_root, monkeypatch, capsys):
    config = _provision(SemanticConfiguration(publication_root), monkeypatch)
    kb = _invoker(config, capsys)
    capture(kb, config, "food.txt", FOOD)
    [literal] = search(config, "Food", "lexical")["data"]["hits"]
    (config.import_root / "food.txt").unlink()
    config.semantic_opener = raising_opener("SEMANTIC_UNPINNED")
    lookup = Publisher.search_pinned
    missing = _missing_refs(config.identity.namespace, 98)

    def with_missing(self, *args, **kwargs):
        return replace(lookup(self, *args, **kwargs), missing=missing, legacy=(), partial=0)

    monkeypatch.setattr(Publisher, "search_pinned", with_missing)
    monkeypatch.setattr(evidence, "_MODEL_MESSAGE", "secret=x " + UNAVAILABLE["safe_message"])
    outcome = search(config, "Food")
    assert outcome["status"] == "PARTIAL" and outcome["error"] is None
    assert [citation(hit) for hit in outcome["data"]["hits"]] == [citation(literal)]
    warnings = outcome["warnings"]
    expected_codes = [
        _warning("LEXICAL_ONLY"), _warning("PARTITION_UNAVAILABLE"), UNAVAILABLE, _warning("SOURCE_FILE_MISSING"),
    ]
    _warnings_with_notice(warnings, expected_codes)
    assert {"code": "CHANNEL_UNAVAILABLE", "ref": None,
            "safe_message": "secret=[REDACTED] " + UNAVAILABLE["safe_message"]} in warnings
    assert warnings[-1] == _warning(
        "SOURCE_FILE_MISSING", f"1 files are no longer in import root {config.root_id}; run kb remove to drop them.",
    )


@pytest.mark.parametrize("case", ["length", "join-channels", "group-partitions", "missing-file", "context", "hybrid"])
def test_warning_bounds(case, request, monkeypatch, capsys):
    """T9/L5: a public notice fits without losing codes or the recovery actions."""
    if case == "context":
        _context_warning_bound(request.getfixturevalue("lab"), monkeypatch)
        return
    if case == "hybrid":
        _hybrid_warning_bound(request.getfixturevalue("publication_root"), monkeypatch, capsys)
        return

    service = _Service()
    gateway = service.new_facade()
    service.result = _vector("search", "result.valid_ok")
    suffix = " Retry with the same query."
    if case == "length":
        original = [_warning("RESULT_TRUNCATED", _long_warning("notice", suffix, secret=True))]
    elif case == "join-channels":
        truncated = [
            _warning("RESULT_TRUNCATED", _long_warning(f"notice {n}", suffix, secret=n == 0))
            for n in range(98)
        ]
        original = [*truncated, UNAVAILABLE, _warning("CHANNEL_UNAVAILABLE", SKIPPED_MESSAGE)]
    elif case == "group-partitions":
        original = [
            _warning("PARTITION_UNAVAILABLE", ref="source-1"),
            _warning("PARTITION_UNAVAILABLE", ref="source-2"),
            *[_warning("RESULT_TRUNCATED", "secret=x" if n == 0 else f"notice {n}") for n in range(98)],
        ]
    else:
        action = " is no longer in import root documents; run kb remove to drop it."
        missing = [
            _warning("SOURCE_FILE_MISSING", _long_warning(f"file-{n:02d}.md", action, secret=n == 0),
                     ref=f"source-{n}")
            for n in range(99)
        ]
        original = [*missing, UNAVAILABLE]
    service.result["warnings"] = original
    http, result = _execute_vector(service, gateway, "search", _body(service, "search"))
    assert (http, result["status"]) == (200, "OK")
    warnings = result["warnings"]
    _warnings_with_notice(warnings, original)

    if case == "length":
        assert warnings == [REDACTED, _warning("RESULT_TRUNCATED", "…" + redact(original[0]["safe_message"])[-511:])]
        assert len(warnings[1]["safe_message"]) == 512 and warnings[1]["safe_message"].endswith(suffix)
    elif case == "join-channels":
        assert len(warnings) == 100
        bounded = "…" + redact(truncated[0]["safe_message"])[-511:]
        assert warnings[1:-1] == [_warning("RESULT_TRUNCATED", bounded), *truncated[1:]]
        assert len({warning["safe_message"] for warning in warnings[1:-1]}) == 98
        assert warnings[-1] == _warning("CHANNEL_UNAVAILABLE", UNAVAILABLE["safe_message"] + " " + SKIPPED_MESSAGE)
    elif case == "group-partitions":
        assert len(warnings) == 100
        assert warnings[1:] == [
            _warning("PARTITION_UNAVAILABLE"), _warning("RESULT_TRUNCATED", "secret=[REDACTED]"), *original[3:],
        ]
    else:
        assert len(warnings) == 100 and warnings[-1] == UNAVAILABLE
        assert warnings[1]["code"] == "SOURCE_FILE_MISSING" and warnings[1]["ref"] is None
        joined = warnings[1]["safe_message"]
        assert f"file-00.md{action} " in joined and joined.endswith(f"file-01.md{action}")
        assert joined.count("run kb remove to drop it.") == 2
        assert warnings[2:-1] == missing[2:]
        assert len({warning["safe_message"] for warning in warnings[1:-1]}) == 98


@pytest.mark.parametrize("case", [
    "passage", "already-redacted", "revoked-raw-ref", "authorized-raw-ref", "counted-json",
    "failed-secret", "failed-clean", "capture", "status", "long-error",
])
def test_redaction_and_authorization(case, request, monkeypatch):
    """T9/L5: count changes in the public copy while authorizing unchanged raw refs."""
    if case == "passage":
        lab = request.getfixturevalue("lab")
        lab.ingest("gamma.md", GAMMA)
        hit = hits(lab.service, "quartzlamp")[0]
        result = read(lab.service, hit["target"])
        assert result["status"] == "OK" and "quartzlamp" in result["data"]["text"]
        assert "hunter2invented" not in json.dumps(result)
        assert result["warnings"] == [REDACTED, _warning("EVIDENCE_ONLY")]
        return
    if case == "counted-json":
        from cognia.application import redact as redaction

        original = {"items": [{"token=abc": "secret=Bearer abcdefghi"}, "password=[REDACTED]"]}
        before = deepcopy(original)
        public, count = redaction.redact_json_counted(original)
        assert original == before and count == 3
        assert public == {"items": [{"token=[REDACTED]": "secret=[REDACTED] [REDACTED]"}, "password=[REDACTED]"]}
        return

    service = _Service()
    gateway = service.new_facade()
    if case in {"revoked-raw-ref", "authorized-raw-ref"}:
        body = _body(service, "trace")
        service.result = _vector("trace", "result.valid_ok")
        data = service.result["data"]
        root = data["root"]
        source = data["nodes"][1] | {"id": PROTECTED_ID}
        body["payload"]["ref"] = root
        data.update(nodes=[root, source],
                    edges=[data["edges"][0] | {"edge_id": "protected-edge-id", "to": source}],
                    next_cursor=POSITION_ONE)
        raw_warning = _warning("RESULT_TRUNCATED", "secret=x", ref=PROTECTED_ID)
        service.result["warnings"] = [raw_warning]
        authorize = gateway._authorize_result
        seen = []

        def observe(operation, request, result, identity, **kwargs):
            seen.append(deepcopy(result))
            assert result["warnings"] == [raw_warning] and result["data"]["nodes"][1] == source
            return authorize(operation, request, result, identity, **kwargs)

        monkeypatch.setattr(gateway, "_authorize_result", observe)
        if case == "revoked-raw-ref":
            service.after_retrieval = lambda: service.policy.denied_refs.add(PROTECTED_ID)
        http, result = _execute_vector(service, gateway, "trace", body)
        assert len(seen) == 1 and PROTECTED_ID in service.policy.checked_ids
        assert service.policy.epoch == 1 and "secret=x" not in json.dumps(result)
        if case == "revoked-raw-ref":
            assert http == 403 and result["warnings"] == [] and PROTECTED_ID not in json.dumps(result)
            _error(result, "DENIED", DENIAL)
        else:
            assert http == 200 and result["data"]["nodes"][1] == source
            assert result["warnings"] == [REDACTED, raw_warning | {"safe_message": "secret=[REDACTED]"}]
        return

    operation = case if case in {"capture", "status"} else "search"
    body = _body(service, operation)
    if case.startswith("failed-") or case == "long-error":
        message = "secret=x " + "q" * 2039 if case == "long-error" else "Fixture limit."
        service.result = _failed_search("UNAVAILABLE", message, retryable=True, delay=12)
    else:
        vector = "result.valid_accepted" if case == "capture" else "result.valid_ok"
        service.result = _vector(operation, vector)

    ordinary = [_warning("RESULT_TRUNCATED", "first notice"), _warning("CHANNEL_UNAVAILABLE", "second notice")]
    if case == "already-redacted":
        original = [ordinary[0], _warning("RESULT_TRUNCATED", "password=[REDACTED]"), ordinary[1]]
    elif case.startswith("failed-"):
        original = [
            _warning("REDACTED", "prior one"), ordinary[0], _warning("REDACTED", "prior two"),
            ordinary[1] | {"safe_message": "secret=x"} if case == "failed-secret" else ordinary[1],
        ]
    else:
        original = ordinary[:1] if case == "long-error" else ordinary
    service.result["warnings"] = original

    http, result = _execute_vector(service, gateway, operation, body)
    if case == "long-error":
        assert http == 503
        assert len(message) == 2048 and len(redact(message)) == 2057
        _error(result, "UNAVAILABLE", "…" + redact(message)[-2047:], retryable=True, delay=12)
        assert len(result["error"]["safe_message"]) == 2048
        assert result["warnings"] == [REDACTED, *original]
    elif case == "failed-secret":
        assert http == 503
        _error(result, "UNAVAILABLE", message, retryable=True, delay=12)
        assert result["warnings"] == [REDACTED, ordinary[0], ordinary[1] | {"safe_message": "secret=[REDACTED]"}]
    else:
        assert http == {"failed-clean": 503, "capture": 202}.get(case, 200)
        assert result["warnings"] == original

