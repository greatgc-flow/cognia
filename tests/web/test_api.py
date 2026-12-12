"""WebUI JSON/SSE API: UI01, UI03, UI06, UI07, UI08, UI20."""
import json
import time

from tests.web.conftest import ORIGIN


def _wait_done(api, job_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        j = api.get(f"/api/jobs/{job_id}").json()
        if j["state"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return j
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def _sse(text):
    out = []
    for block in text.strip().split("\n\n"):
        ev = {}
        for line in block.splitlines():
            k, _, v = line.partition(": ")
            ev[k] = v
        out.append(ev)
    return out


def test_ui01_doctor_endpoint(api):
    d = api.get("/api/doctor").json()
    assert d["ready"] is True and d["host"]["disk_free_bytes"] > 0 and d["checks"]


def test_inspect_endpoint_returns_variants(api):
    d = api.post("/api/inspect", {"ref": "https://huggingface.co/acme/tiny-gguf"}).json()
    assert [v["variant_id"] for v in d["variants"]] == ["Q4_K_M", "Q8_0"]
    assert d["variants"][0]["recommended"] is True


def test_ui03_plan_preview_has_bytes_disk_license_and_starts_nothing(api):
    d = api.post("/api/plan", {"ref": "acme/tiny-gguf", "variant": "Q4_K_M"}).json()
    plan = d["plan"]
    assert plan["license"] == "apache-2.0" and plan["new_bytes"] == plan["total_bytes"] == 4_001_000
    assert [f["path"] for f in plan["files"]] == ["README.md", "tiny-Q4_K_M.gguf"]
    assert d["disk_free_bytes"] > plan["new_bytes"] and d["fits"] is True
    assert api.get("/api/jobs").json()["jobs"] == [] and api.svc.installer.calls == []


def test_ui08_simple_flow_without_advanced_params(api):
    """Hub URL -> chat using only: ref, confirm, load model, message. No variant/params/revision supplied."""
    plan = api.post("/api/plan", {"ref": "https://huggingface.co/acme/tiny-gguf"}).json()["plan"]
    r = api.post("/api/install", {"plan_digest": plan["plan_digest"], "consent_digest": plan["plan_digest"],
                                  "idempotency_key": "ui08"}).json()
    done = _wait_done(api, r["job_id"])
    assert done["state"] == "SUCCEEDED"
    models = api.get("/api/models").json()["models"]
    assert len(models) == 1
    prof = api.post("/api/models/load", {"artifact_id": done["result_ref"]}).json()
    chat = api.post("/api/chat", {"profile_id": prof["profile_id"],
                                  "messages": [{"role": "user", "content": "hi there"}]})
    assert chat.status_code == 200
    ev = api.get(f"/api/chat/{chat.json()['job_id']}/events")
    assert ev.headers["content-type"].startswith("text/event-stream")
    events = _sse(ev.text)
    assert [int(e["id"]) for e in events] == list(range(len(events)))
    assert events[-1]["event"] == "done"
    text = "".join(json.loads(e["data"])["text"] for e in events if e["event"] == "delta")
    assert "hi there" in text


def test_ui20_double_click_install_same_receipt(api):
    plan = api.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    body = {"plan_digest": plan["plan_digest"], "consent_digest": plan["plan_digest"], "idempotency_key": "dbl"}
    a, b = api.post("/api/install", body).json(), api.post("/api/install", body).json()
    assert a["job_id"] == b["job_id"]
    _wait_done(api, a["job_id"])
    assert len(api.svc.installer.calls) == 1 and len(api.get("/api/jobs").json()["jobs"]) == 1


def test_ui17_stale_consent_via_api(api):
    plan = api.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    r = api.post("/api/install", {"plan_digest": plan["plan_digest"], "consent_digest": "0" * 64, "idempotency_key": "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_CONSENT"
    r = api.post("/api/install", {"plan_digest": "f" * 64, "consent_digest": "f" * 64, "idempotency_key": "x"})
    assert r.json()["error"]["code"] == "STALE_CONSENT"
    assert api.svc.installer.calls == []


def test_ui06_refresh_resumes_job_and_cancel(api):
    import threading
    from cognia.testing.fakes import FakeInstaller, build_fake_service
    from tests.web.conftest import Api
    gate = threading.Event()
    a = Api(build_fake_service(api.svc.data_root, installer=FakeInstaller(api.svc.data_root, gate=gate))).boot()
    plan = a.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    job = a.post("/api/install", {"plan_digest": plan["plan_digest"], "consent_digest": plan["plan_digest"],
                                  "idempotency_key": "r"}).json()
    assert a.svc.installer.progress_reported.wait(5)
    listed = a.get("/api/jobs").json()["jobs"]  # what a refreshed page reads
    assert [j["job_id"] for j in listed] == [job["job_id"]] and listed[0]["state"] == "RUNNING"
    assert listed[0]["total_bytes"] == plan["total_bytes"]
    c = a.post(f"/api/jobs/{job['job_id']}/cancel").json()
    assert c["state"] == "CANCEL_REQUESTED"
    gate.set()
    assert _wait_done(a, job["job_id"])["state"] == "CANCELLED"


def test_ui07_errors_are_errorinfo_json_without_secrets(api):
    r = api.post("/api/inspect", {"ref": "acme/gated-model"})
    e = r.json()["error"]
    assert r.status_code == 403 and e["code"] == "GATED" and e["action"] and set(e) == {"code", "stage", "retryable", "message", "action"}
    r = api.post("/api/inspect", {"ref": "https://evil.example/a/b"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_REF"
    assert api.get("/api/jobs/nope").status_code == 404


def test_ui07_unexpected_exception_returns_generic_internal(api, monkeypatch):
    secret = "hf_" + "L0k9J8h7G6" * 3

    def boom(*a, **k):
        raise RuntimeError(f"db password=hunter2 {secret}")
    monkeypatch.setattr(api.svc, "doctor", boom)
    from fastapi.testclient import TestClient
    api.client = TestClient(api.client.app, base_url=ORIGIN, raise_server_exceptions=False)
    api.boot()
    r = api.get("/api/doctor")
    assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL"
    assert secret not in r.text and "hunter2" not in r.text and "Traceback" not in r.text


def test_ui07_secret_in_error_message_redacted_in_response(api):
    from cognia.contracts import lab as c
    from cognia.testing.fakes import FakeCatalog
    secret = "hf_" + "P0o9I8u7Y6" * 3
    api.svc.catalog.resolve = lambda ref: (_ for _ in ()).throw(c.LabError(c.ErrorInfo(
        code="UPSTREAM_ERROR", stage="x", retryable=True, message=f"Authorization: Bearer {secret}")))
    r = api.post("/api/inspect", {"ref": "acme/tiny-gguf"})
    assert secret not in r.text and r.status_code == 502


def test_chat_reconnect_resumes_after_last_event_id(api):
    plan = api.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    j = api.post("/api/install", {"plan_digest": plan["plan_digest"], "consent_digest": plan["plan_digest"], "idempotency_key": "c"}).json()
    done = _wait_done(api, j["job_id"])
    prof = api.post("/api/models/load", {"artifact_id": done["result_ref"]}).json()
    chat = api.post("/api/chat", {"profile_id": prof["profile_id"], "messages": [{"role": "user", "content": "a b c d"}]}).json()
    full = _sse(api.get(f"/api/chat/{chat['job_id']}/events").text)
    resumed = _sse(api.get(f"/api/chat/{chat['job_id']}/events", headers={"Last-Event-ID": "2"}).text)
    assert [e["id"] for e in resumed] == [e["id"] for e in full][3:]
    assert api.get("/api/chat/unknown/events").status_code == 404


def test_models_unload_and_remove_endpoints(api):
    plan = api.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    j = api.post("/api/install", {"plan_digest": plan["plan_digest"], "consent_digest": plan["plan_digest"], "idempotency_key": "m"}).json()
    aid = _wait_done(api, j["job_id"])["result_ref"]
    api.post("/api/models/load", {"artifact_id": aid})
    r = api.client.delete(f"/api/models/{aid}", headers=api.h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IN_USE"
    assert api.post("/api/models/unload").status_code == 200
    assert api.client.delete(f"/api/models/{aid}", headers=api.h).status_code == 200
    assert api.get("/api/models").json()["models"] == []


def test_ui07_finding_07_exception_log_uses_route_template(api, monkeypatch, caplog):
    secret = "hf_" + "A1b2C3d4E5" * 3

    def fail(job_id):
        raise RuntimeError(f"token={secret}")

    monkeypatch.setattr(api.svc, "job", fail)
    assert api.get(f"/api/jobs/{secret}").status_code == 500
    assert secret not in caplog.text and "/api/jobs/{job_id}" in caplog.text


def test_ui07_finding_08_split_token_is_redacted_before_stream_and_replay(api, monkeypatch):
    from cognia.contracts.lab import GenerateEvent

    parts = ["h", "f_", "A1b2C3d4E5", "Z9y8X7w6V5"]

    def generate(*args):
        for seq, text in enumerate(["before ", *parts, " after"]):
            yield GenerateEvent(seq=seq, type="delta", text=text)

    monkeypatch.setattr(api.svc.engines.all()[0], "generate", generate)
    plan = api.post("/api/plan", {"ref": "acme/tiny-gguf"}).json()["plan"]
    receipt = api.post("/api/install", {"plan_digest": plan["plan_digest"],
                                       "consent_digest": plan["plan_digest"], "idempotency_key": "split"}).json()
    artifact_id = _wait_done(api, receipt["job_id"])["result_ref"]
    api.post("/api/models/load", {"artifact_id": artifact_id})
    chat = api.post("/api/chat", {"messages": [{"role": "user", "content": "hello"}]}).json()
    job_id = chat["job_id"]
    path = f"/api/chat/{job_id}/events"
    full = api.get(path).text
    replay = api.get(path, headers={"Last-Event-ID": "0"}).text
    retained = "".join(ev.text for ev in api.svc.chat_events(job_id))
    assert retained == "before [REDACTED] after"
    for response in (full, replay):
        assert all(part not in response for part in parts[2:])
        assert "[REDACTED]" in response
