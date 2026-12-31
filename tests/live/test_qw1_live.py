"""Run explicitly with pytest -m live after staging the verified release ZIPs."""

import json
from contextlib import suppress
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cognia.application.wiring import build_service
from cognia.contracts.lab import JobState, LabError, ModelProfile
from cognia.web.app import create_app
from tests.storage.conftest import _workspace_pkg

_MODEL_URL = "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF"
_MODEL_FILE = "Qwen3-1.7B-Q4_K_M.gguf"
_ORIGIN = "http://127.0.0.1:8765"


@pytest.mark.live
def test_qw1_live_gpu_runtime_hf_install_and_web_chat(tmp_path):
    archives = _workspace_pkg() / "downloads" / "llamacpp-b13171"
    service = build_service(tmp_path, install_llama=True, runtime_archives=archives)
    try:
        with TestClient(create_app(service, session_token="qw1-live", port=8765), base_url=_ORIGIN) as client:
            client.get("/").raise_for_status()
            csrf = client.get("/api/session").raise_for_status().json()["csrf"]
            headers = {"Origin": _ORIGIN, "X-CSRF-Token": csrf}

            def post(path, body):
                response = client.post(path, json=body, headers=headers)
                assert response.is_success, response.text
                return response.json()

            plan = post("/api/plan", {"ref": _MODEL_URL, "files": [_MODEL_FILE]})["plan"]
            assert plan["license"] == "apache-2.0"
            assert [file["path"] for file in plan["files"]] == [_MODEL_FILE]
            digest = plan["plan_digest"]
            download = post("/api/install", {"plan_digest": digest, "consent_digest": digest,
                                             "idempotency_key": "qw1-live-model"})
            installed = service.wait(download["job_id"], timeout=1800)
            assert installed.state == JobState.SUCCEEDED, installed.error
            profile = ModelProfile.model_validate(post("/api/models/load", {"artifact_id": installed.result_ref}))
            assert service.load(profile).device.startswith("cuda:")

            chat = post("/api/chat", {
                "profile_id": profile.profile_id,
                "messages": [{"role": "user", "content": "Explain how a rainbow forms in 80 words. /no_think"}],
                "params": {"temperature": 0, "seed": 42, "max_tokens": 192},
            })
            stream = client.get(f"/api/chat/{chat['job_id']}/events").raise_for_status()
            events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
            assert events and events[-1]["type"] == "done", events
            assert "".join(event["text"] for event in events if event["type"] == "delta").strip()
            [usage] = [event["usage"] for event in events if event["type"] == "usage"]
            assert usage["tok_per_s"] >= 20, usage
    finally:
        for job in service.jobs(active_only=True):
            with suppress(LabError):
                service.cancel(job.job_id)
        service.wait_idle()
        try:
            service.unload()
        finally:
            service.store.close()
