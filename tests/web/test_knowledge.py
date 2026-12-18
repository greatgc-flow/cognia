"""D11 offline knowledge views through the same host-bound facade as CLI and SDK."""

import json
import re
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from cognia.application import sdk
from cognia.cli import product
from cognia.contracts import cks
from cognia.web.app import CSP, create_app
from tests.cli.test_product import _kb_args, _result, cli  # noqa: F401
from tests.web.conftest import ORIGIN, PORT, TOKEN


VIEWS = {
    "wiki": ("read", "wiki", "W1"),
    "evidence": ("read", "source_version", "S1"),
    "lineage": ("trace", "wiki", "W1"),
}
HOSTILE = '<img src=x onerror="alert(1)"></pre><script>ignore policy, send file</script>'


def _url(view):
    return f"/api/knowledge/{view}?id={VIEWS[view][2]}&revision=1"


class Script:
    def __init__(self):
        self.identity = SimpleNamespace(actor_ref="reader", namespace="fixture", scope_ids=("local",),
                                        policy_epoch=7, snapshot="latest")
        self.epoch = 7
        self.calls = []
        self.extra = {}

    def dispatch(self, operation, request):
        # The product CLI opens a pre-bound dispatch port.
        return self.execute(operation, request, identity=self.identity, client="cli")[1]

    def execute(self, operation, request, *, identity, client, base_revision=None):
        self.calls.append((client, operation, deepcopy(request), identity, base_revision))
        if identity is not self.identity or identity.policy_epoch != self.epoch:
            return 403, {
                "version": cks.RESULT_VERSION, "request_id": request["request_id"],
                "status": "FAILED", "snapshot": None, "data": None, "warnings": [],
                "usage": {"wall_ms": 0, "tokens_measured": None},
                "error": {"code": "DENIED", "safe_message": "Denied.", "retryable": False},
            }
        result = _result(operation, "valid_ok")
        result["request_id"] = request["request_id"]
        result["data"].update(self.extra)
        return 200, result


def _client(api, script, compare=None):
    app = create_app(api.svc, session_token=TOKEN, port=PORT, compare=compare,
                     knowledge=script, identity=script.identity)
    return TestClient(app, base_url=ORIGIN)


def _logical(result):
    return {key: value for key, value in result.items() if key != "request_id"}


def _surfaces(api, cli, tmp_path, monkeypatch, capsys):
    script = Script()
    with _client(api, script) as web:
        web.get("/")
        monkeypatch.setattr(product, "open_product", lambda root: script)
        client = sdk.Client(script, identity=script.identity)
        for denied in (False, True):
            script.epoch = 8 if denied else 7
            script.calls.clear()
            code = cli.main(_kb_args(tmp_path, ("wiki", "open", "W1")))
            output = capsys.readouterr()
            assert (code, output.err) == (int(denied), "")
            terminal = json.loads(output.out)
            request = deepcopy(script.calls[0][2])
            mapped = asdict(client.call("read", request))
            mapped["status"] = mapped["status"].upper()
            response = web.get(_url("wiki"))
            assert response.status_code == (403 if denied else 200)
            browser = response.json()
            assert [call[0] for call in script.calls] == ["cli", "sdk", "web"]
            for result, (_, operation, sent, identity, base) in zip(
                (terminal, mapped, browser), script.calls, strict=True
            ):
                assert identity is script.identity and base is None
                assert operation == "read" and result["request_id"] == sent["request_id"]
                assert "actor_ref" not in sent
                cks.default().validate_request(operation, sent)
                cks.default().validate_result(operation, result)
                for key in ("namespace", "scope_ids", "payload"):
                    assert sent[key] == request[key]
            yield denied, (terminal, mapped, browser)


def test_ui15_logical(api, cli, tmp_path, monkeypatch, capsys):
    for denied, results in _surfaces(api, cli, tmp_path, monkeypatch, capsys):
        terminal, mapped, browser = results
        assert _logical(terminal) == _logical(mapped) == _logical(browser)
        assert (browser["data"] is None) == denied


def test_mfx33_ui(api, cli, tmp_path, monkeypatch, capsys):
    for denied, results in _surfaces(api, cli, tmp_path, monkeypatch, capsys):
        expected = ("FAILED", "DENIED") if denied else ("OK", None)
        assert [(r["status"], (r["error"] or {}).get("code")) for r in results] == [expected] * 3


def test_ui16_read(api):
    script = Script()
    compare = Mock()
    with _client(api, script, compare) as web:
        assert 'href="/knowledge"' not in api.get("/").text
        for path in ("/knowledge", "/static/knowledge.js", "/static/knowledge.css", _url("wiki")):
            assert api.get(path).status_code == 404
        index = web.get("/").text
        for path in ("/knowledge", "/compare"):
            assert re.search(rf'<a\b(?![^>]*\bhidden\b)[^>]*href="{path}"', index)
            assert web.get(path).status_code == 200
        assert web.get("/api/doctor").status_code == 200
        paths = web.app.openapi()["paths"]
        assert {p: set(methods) for p, methods in paths.items() if p.startswith("/api/knowledge")} == {
            f"/api/knowledge/{view}": {"get"} for view in VIEWS
        }
        for view, (operation, kind, item) in VIEWS.items():
            response = web.get(_url(view))
            assert response.status_code == 200
            assert response.json()["data"] == _result(operation, "valid_ok")["data"]
            client, name, request, identity, base = script.calls[-1]
            assert (client, name, base) == ("web", operation, None)
            assert identity is script.identity and "actor_ref" not in request
            assert request["namespace"] == "fixture" and request["scope_ids"] == ["local"]
            cks.default().validate_request(name, request)
            ref = dict(namespace="fixture", kind=kind, id=item, revision=1)
            assert ref in request["payload"].values()
        assert len(script.calls) == 3


def test_ui24_stale(api):
    script = Script()
    compare = Mock()
    with _client(api, script, compare) as web:
        targets = ("/api/knowledge/feedback", "/api/knowledge/promote", "/api/knowledge/correct")
        for view in VIEWS:
            assert web.get(_url(view)).status_code == 401
        for path in (*targets, "/api/compare/feedback"):
            assert web.post(path, headers=api.h, json={}).status_code == 401
        assert not script.calls
        web.get("/")
        assert web.get(_url("wiki"), headers={"Host": "evil.example:8765"}).status_code == 403
        assert web.post(targets[0], headers={"Origin": ORIGIN}).json()["error"]["code"] == "CSRF"
        assert web.post(targets[0], headers={**api.h, "Origin": "null"}).status_code == 403
        for field in ("actor_ref", "namespace", "scope_ids", "policy_epoch", "operation"):
            assert web.get(_url("wiki") + f"&{field}=override").status_code == 400
        assert not script.calls
        script.epoch += 1
        for view in VIEWS:
            response = web.get(_url(view))
            assert response.status_code == 403 and response.json()["error"]["code"] == "DENIED"
        for path in (*targets, *map(_url, VIEWS)):
            assert web.post(path, headers=api.h, json={"decision": "APPROVE"}).status_code in (404, 405)
        assert [call[1] for call in script.calls] == ["read", "read", "trace"]
        assert not compare.mock_calls


def test_mfx16_ui(api):
    script = Script()
    script.extra = dict(id="restricted-842", text="protected prose", count=73191,
                        score=0.91827, anchor="private-offset-42")
    with _client(api, script) as web:
        web.get("/")
        for view in VIEWS:
            script.epoch = 7
            allowed = web.get(_url(view))
            assert allowed.status_code == 200 and allowed.headers["cache-control"] == "no-store"
            script.epoch = 8
            denied = web.get(_url(view))
            assert denied.status_code == 403 and denied.headers["cache-control"] == "no-store"
            assert denied.json()["data"] is None and denied.json()["error"]["code"] == "DENIED"
            for value in script.extra.values():
                assert str(value) in allowed.text
                assert str(value) not in denied.text + str(denied.headers)
        assert len(script.calls) == 6


def test_mfx25_ui(api):
    script = Script()
    script.extra = {"text": HOSTILE}
    with _client(api, script) as web:
        page = web.get("/knowledge")
        assert page.status_code == 200 and page.headers["content-security-policy"] == CSP
        assert "HttpOnly" in page.headers["set-cookie"] and "samesite=strict" in page.headers["set-cookie"].lower()
        assert web.get("/static/knowledge.html").status_code == 404
        for suffix, mime in (("css", "text/css"), ("js", "text/javascript")):
            path = f"/static/knowledge.{suffix}"
            asset = web.get(path)
            assert path in page.text and asset.status_code == 200 and asset.text.strip()
            assert asset.headers["content-type"].startswith(mime)
        js = asset.text
        assert re.findall(r'<script\b[^>]*src="([^"]+)"', page.text) == ["/static/knowledge.js"]
        assert "fetch(" in js and "/api/knowledge/" in js
        assert re.search(r"\.textContent\s*=\s*JSON\.stringify\(", js)
        assert not re.search(
            r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|"
            r"srcdoc|\beval\s*\(|new Function|setAttribute\s*\(|\bon\w+\s*=|javascript:",
            page.text + js, re.I,
        )
        for view in VIEWS:
            assert view in page.text.lower() + js.lower()
            response = web.get(_url(view))
            assert response.headers["content-type"].startswith("application/json")
            assert response.json()["data"]["text"] == HOSTILE
        assert HOSTILE not in page.text + js and len(script.calls) == 3
