"""UI13 subset (Plan §4.4): localhost-only, Host/Origin/CSRF, session cookie, headers, no static escape."""
import pytest
from fastapi.testclient import TestClient

from cognia.testing.fakes import build_fake_service
from cognia.web.app import create_app
from cognia.web.server import validate_bind_host
from tests.web.conftest import ORIGIN, PORT, TOKEN, Api


def test_ui13_index_sets_httponly_samesite_strict_cookie_and_security_headers(tmp_path):
    a = Api(build_fake_service(tmp_path))
    r = a.client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict") and TOKEN in cookie
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "access-control-allow-origin" not in r.headers
    assert "<script>" not in r.text.replace('<script src="/static/app.js"></script>', "")
    assert "http://" not in r.text and "https://" not in r.text  # no CDN


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1:9999", "localhost.evil.com:8765", "0.0.0.0:8765"])
def test_ui13_host_header_allowlist(tmp_path, host):
    c = TestClient(create_app(build_fake_service(tmp_path), session_token=TOKEN, port=PORT), base_url=ORIGIN)
    r = c.get("/", headers={"Host": host})
    assert r.status_code == 403 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_ui13_localhost_host_allowed(tmp_path):
    c = TestClient(create_app(build_fake_service(tmp_path), session_token=TOKEN, port=PORT), base_url=f"http://localhost:{PORT}")
    assert c.get("/").status_code == 200


def test_ui13_api_requires_session_cookie(tmp_path):
    c = TestClient(create_app(build_fake_service(tmp_path), session_token=TOKEN, port=PORT), base_url=ORIGIN)
    r = c.get("/api/doctor")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    c.cookies.set("cognia_session", "wrong")
    assert c.get("/api/doctor").status_code == 401


def test_ui13_mutation_needs_csrf_header_and_same_origin(api):
    body = {"ref": "acme/tiny-gguf"}
    no_csrf = api.client.post("/api/inspect", json=body, headers={"Origin": ORIGIN})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF"
    bad_csrf = api.client.post("/api/inspect", json=body, headers={"Origin": ORIGIN, "X-CSRF-Token": "x"})
    assert bad_csrf.status_code == 403
    for origin in ("http://evil.example", "http://127.0.0.1:1", "null"):
        r = api.client.post("/api/inspect", json=body, headers={"Origin": origin, "X-CSRF-Token": api.csrf})
        assert r.status_code == 403 and r.json()["error"]["code"] == "UNAUTHORIZED", origin
    missing_origin = api.client.post("/api/inspect", json=body, headers={"X-CSRF-Token": api.csrf})
    assert missing_origin.status_code == 403
    assert api.post("/api/inspect", body).status_code == 200


def test_ui13_all_mutating_routes_are_protected(api):
    routes = [(method, route.path) for route in api.client.app.routes
              for method in getattr(route, "methods", set()) - {"GET", "HEAD"}]
    assert routes
    for method, template in routes:
        path = template.replace("{job_id}", "job-1").replace("{artifact_id}", "x")
        missing = api.client.request(method, path, json={}, headers={"Origin": ORIGIN})
        assert missing.status_code == 403 and missing.json()["error"]["code"] == "CSRF", (method, path)
        invalid = api.client.request(method, path, json={}, headers={
            "Origin": "http://evil.example", "X-CSRF-Token": api.csrf,
        })
        assert invalid.status_code == 403 and invalid.json()["error"]["code"] == "UNAUTHORIZED", (method, path)


def test_ui13_finding_09_origin_must_match_request_host(api):
    r = api.client.post("/api/inspect", json={"ref": "acme/tiny-gguf"}, headers={
        "Origin": f"http://localhost:{PORT}", "X-CSRF-Token": api.csrf,
    })
    assert r.status_code == 403 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_ui13_no_cors_preflight(api):
    r = api.client.options("/api/inspect", headers={"Origin": "http://evil.example",
                                                    "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers and r.status_code in (403, 405)


@pytest.mark.parametrize("path", ["/static/../app.py", "/static/%2e%2e/app.py", "/static/..%5capp.py",
                                  "/static/secret.txt", "/static//etc/passwd", "/app.py", "/static/__init__.py"])
def test_ui13_no_static_serving_outside_allowlist(api, path):
    assert api.client.get(path).status_code in (400, 403, 404)


def test_ui13_static_assets_served_with_types(api):
    assert api.get("/static/app.js").headers["content-type"].startswith("text/javascript")
    assert api.get("/static/app.css").headers["content-type"].startswith("text/css")


def test_ui13_launcher_refuses_non_loopback_host():
    for bad in ("0.0.0.0", "192.168.1.5", "::", "example.com", ""):
        with pytest.raises(ValueError):
            validate_bind_host(bad)
    assert validate_bind_host("127.0.0.1") == "127.0.0.1"


def test_ui13_validation_errors_do_not_echo_input_or_traceback(api):
    secret = "hf_" + "Q1w2E3r4T5" * 3
    r = api.post("/api/inspect", {"ref": 5, "token": secret})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_REQUEST"
    assert secret not in r.text and "Traceback" not in r.text


def test_ui13_oversized_body_rejected(api):
    r = api.client.post("/api/inspect", content=b"{" + b" " * (2 << 20) + b"}", headers={**api.h, "Content-Type": "application/json"})
    assert r.status_code == 413
    assert r.headers["Content-Security-Policy"] and r.headers["X-Frame-Options"] == "DENY"


def test_ui13_finding_10_oversized_body_rejected_without_content_length(api, monkeypatch):
    from cognia.web import app

    monkeypatch.setattr(app, "MAX_BODY", 128)
    content = iter([b'{"ref":"acme/tiny-gguf"}', b" " * 80, b" " * 80])
    r = api.client.post("/api/inspect", content=content, headers={**api.h, "Content-Type": "application/json"})
    assert "content-length" not in r.request.headers
    assert r.status_code == 413 and api.svc.catalog.calls == []
