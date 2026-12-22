"""T-D1: the llama.cpp engine reports the server's finish_reason on the final done event."""
import json
import threading

import pytest

from cognia.contracts.lab import (
    ChatMessage, GenerateEvent, HostCapabilities, InstalledArtifact, ModelProfile, PinnedRepo, PlannedFile,
)


def _host():
    return HostCapabilities(os="Windows", python="3.12", cpu_logical=4, ram_total_bytes=10**10,
                            ram_free_bytes=10**10, disk_free_bytes=10**10, gpus=())


class _Cancel:
    def cancelled(self):
        return False


class _Process:
    pid = 123

    def poll(self):
        return None


class _Http:
    def __init__(self, chunks):
        self.chunks = chunks
        self.requests = []

    def request(self, port, method, path, **kwargs):
        self.requests.append((port, method, path, kwargs))
        if path == "/health":
            return {"status": "ok"}
        raise AssertionError(path)

    def stream(self, port, path, body, register_close, *, api_key):
        register_close(threading.Event().set)
        for chunk in self.chunks:
            yield f"data: {json.dumps(chunk)}\n".encode()
            yield b"\n"
        yield b"data: [DONE]\n"
        yield b"\n"


def _events(tmp_path, chunks):
    from cognia.lab.engines.llamacpp import LlamaCppEngine

    root = tmp_path / "model"
    root.mkdir()
    (root / "model.gguf").write_bytes(b"\0" * 8)
    artifact = InstalledArtifact(
        artifact_id="artifact", plan_digest="fixture", verified="local", installed_at="now",
        repo=PinnedRepo(kind="model", repo_id="test/model", commit="0" * 40),
        files=(PlannedFile(path="model.gguf", size=8, digest_source="none"),), local_dir=str(root))
    profile = ModelProfile(profile_id="fixture", artifact_id="artifact", engine="llama.cpp", entry_file="model.gguf")
    binary = tmp_path / "llama-server.exe"
    binary.touch()
    engine = LlamaCppEngine(tmp_path, binary, "b7000", http=_Http(chunks), launcher=lambda argv, key: _Process(),
                            terminate=lambda process: None, rss=lambda pid: 1234, host=_host, port=lambda: 54321)
    loaded = engine.load(profile, artifact)
    try:
        return list(engine.generate(loaded, [ChatMessage(role="user", content="hi")], profile.params, _Cancel()))
    finally:
        engine.unload(loaded)


def _delta(text, finish=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}


def test_generate_event_finish_reason_is_optional_and_defaults_none():
    assert GenerateEvent(seq=0, type="done").finish_reason is None
    assert GenerateEvent(seq=0, type="done", finish_reason="length").finish_reason == "length"
    with pytest.raises(ValueError):
        GenerateEvent(seq=0, type="done", finish_reason="other")


@pytest.mark.parametrize("reason", ["length", "stop"])
def test_done_carries_last_finish_reason(tmp_path, reason):
    events = _events(tmp_path, [_delta("AC"), _delta("M", None), {"choices": [{"delta": {}, "finish_reason": reason}]}])
    assert events[-1].type == "done" and events[-1].finish_reason == reason
    assert all(event.finish_reason is None for event in events[:-1])


def test_done_without_finish_reason_is_none(tmp_path):
    events = _events(tmp_path, [_delta("ACME")])
    assert events[-1].type == "done" and events[-1].finish_reason is None


def test_unknown_finish_reason_maps_to_none(tmp_path):
    events = _events(tmp_path, [_delta("ACME", "tool_calls")])
    assert events[-1].type == "done" and events[-1].finish_reason is None
