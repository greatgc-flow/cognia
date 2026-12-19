"""UI13 offline manifest transport through the mounted comparison guard."""

import re
from asyncio import Event
from collections.abc import Iterator
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from cognia.application.compare_live import CompareLive, CompareRunner, LocalPreviewCache
from cognia.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
API = "/api/compare"
DOWNLOAD = f"{API}/manifest"
REPLAY = f"{API}/replay"
JSON = {"Content-Type": "application/json"}
ARMS = ["lexical", "e5-small", "e5-large", "llm-extract"]
RAW = '{"complete":true,"sample":"한글","version":1}'.encode()
SECRET = "private-manifest-marker"
LIMIT = 1_048_576


class _ManifestRunner(CompareRunner):
    def download_manifest(self, job_id: str) -> bytes: ...
    def replay_manifest(self, raw: bytes) -> dict: ...


def _app(root, runner):
    compare = None if runner is None else CompareLive(runner, LocalPreviewCache([]), root)
    return create_app(Mock(), session_token="test-session", port=8765, compare=compare)


def _client(root, runner):
    return TestClient(_app(root, runner), base_url=ORIGIN)


def _session(client):
    client.get("/").raise_for_status()
    csrf = client.get("/api/session").raise_for_status().json()["csrf"]
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})


def _error(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text and SECRET not in str(response.headers)
    assert response.json()["error"]["code"] == code


def test_ui13_manifest_routes(tmp_path):
    runner = Mock(spec=_ManifestRunner)
    runner.download_manifest.return_value = RAW
    receipt = {"job_id": "new-parent", "state": "QUEUED", "arm_ids": ARMS}
    runner.replay_manifest.return_value = receipt
    slots = [
        {"arm_id": arm, "job_id": f"child-{i}" if state else None, "state": state, "error": None}
        for i, (arm, state) in enumerate(zip(ARMS, ["RUNNING", "QUEUED", "PLANNED", None], strict=True))
    ]
    runner.status.return_value = {"job_id": "new-parent", "state": "RUNNING", "arms": slots}
    runner.cancel.return_value = {"job_id": "child-0", "state": "CANCEL_REQUESTED"}
    runner.export.return_value = "case_id\ncase-1\n"

    with _client(tmp_path, runner) as client:
        _session(client)
        download = client.get(f"{DOWNLOAD}/complete-parent")
        assert download.status_code == 200
        assert download.content == RAW
        assert download.headers["content-type"].split(";")[0] == "application/json"
        assert download.headers["cache-control"] == "no-store"
        disposition = download.headers["content-disposition"]
        assert re.fullmatch(r'attachment; filename="[A-Za-z0-9_-]+\.json"', disposition)
        other = client.get(f"{DOWNLOAD}/another-parent").raise_for_status()
        assert other.headers["content-disposition"] == disposition
        assert runner.download_manifest.call_args_list == [call("complete-parent"), call("another-parent")]

        replay = client.post(REPLAY, content=download.content, headers=JSON)
        assert replay.status_code == 200 and replay.json() == receipt
        runner.replay_manifest.assert_called_once_with(RAW)
        runner.start.assert_not_called()
        status = client.get(f"{API}/status/new-parent").raise_for_status().json()
        assert status["arms"] == slots
        child = status["arms"][0]["job_id"]
        cancelled = client.post(f"{API}/cancel", json={"job_id": child})
        assert cancelled.status_code == 200 and cancelled.json() == runner.cancel.return_value
        runner.cancel.assert_called_once_with("child-0")
        report = client.get(f"{API}/export/complete-parent?format=csv").raise_for_status()
        assert report.text == "case_id\ncase-1\n"
        runner.export.assert_called_once_with("complete-parent", "csv")


@pytest.mark.parametrize("constant", [b"NaN", b"Infinity", b"-Infinity"])
def test_ui13_manifest_rejects_nonfinite_json_without_replay(tmp_path, constant):
    runner = Mock(spec=_ManifestRunner)
    runner.replay_manifest.return_value = {"job_id": "new-parent", "state": "QUEUED", "arm_ids": ARMS}
    with _client(tmp_path, runner) as client:
        _session(client)
        response = client.post(REPLAY, content=b'{"score":' + constant + b"}", headers=JSON)
        _error(response, 400, "BAD_REQUEST")
        runner.replay_manifest.assert_not_called()


@pytest.mark.parametrize("over_limit", [True, False], ids=["over-limit", "at-limit"])
def test_ui13_replay_second_chunk(tmp_path, over_limit):
    runner = Mock(spec=_ManifestRunner)
    runner.replay_manifest.return_value = {"job_id": "at-limit", "state": "QUEUED", "arm_ids": ARMS}
    app = _app(tmp_path, runner)
    boundary = RAW.ljust(LIMIT, b" ")
    first, second = (boundary, b" ") if over_limit else (boundary[:LIMIT // 2], boundary[LIMIT // 2:])
    delivered: list[tuple[int, bool]] = []

    async def asgi(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != REPLAY:
            await app(scope, receive, send)
            return

        assert not any(name == b"content-length" for name, _ in scope["headers"])
        request_messages: Iterator[Message] = iter((
            {"type": "http.request", "body": first, "more_body": True},
            {"type": "http.request", "body": second, "more_body": False},
        ))
        response_complete = Event()

        async def read_body() -> Message:
            message = next(request_messages, None)
            if message is None:
                await response_complete.wait()
                return {"type": "http.disconnect"}
            delivered.append((len(message["body"]), message["more_body"]))
            return message

        async def send_response(message: Message) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                response_complete.set()

        await app(scope, read_body, send_response)

    with TestClient(asgi, base_url=ORIGIN) as client:
        _session(client)
        # The empty stream omits Content-Length. The ASGI receiver supplies both payload chunks.
        response = client.post(REPLAY, content=iter(()), headers=JSON)
        assert delivered == [(len(first), True), (len(second), False)]
        if over_limit:
            _error(response, 413, "BAD_REQUEST")
            runner.replay_manifest.assert_not_called()
        else:
            assert response.status_code == 200
            runner.replay_manifest.assert_called_once_with(boundary)


def test_ui13_manifest_guards(tmp_path):
    runner = Mock(spec=_ManifestRunner)
    with _client(tmp_path, runner) as client:
        _error(client.get(f"{DOWNLOAD}/parent"), 401, "UNAUTHORIZED")
        _error(client.post(REPLAY, content=RAW, headers=JSON), 401, "UNAUTHORIZED")
        _session(client)
        _error(client.get(f"{DOWNLOAD}/parent", headers={"Host": "invalid.test:8765"}), 403, "UNAUTHORIZED")
        for header, value, code in (
            ("Origin", "http://invalid.test", "UNAUTHORIZED"),
            ("X-CSRF-Token", SECRET, "CSRF"),
        ):
            _error(client.post(REPLAY, content=RAW, headers={**JSON, header: value}), 403, code)

        boundary = b'{"data":"' + b"x" * (LIMIT - 11) + b'"}'
        assert len(boundary) == LIMIT
        _error(client.post(REPLAY, content=boundary + b" ", headers=JSON), 413, "BAD_REQUEST")
        chunked = client.post(REPLAY, content=iter((boundary, b" ")), headers=JSON)
        assert "content-length" not in chunked.request.headers
        assert chunked.request.headers["transfer-encoding"] == "chunked"
        _error(chunked, 413, "BAD_REQUEST")
        assert runner.mock_calls == []

        runner.download_manifest.side_effect = LookupError(SECRET)
        _error(client.get(f"{DOWNLOAD}/unknown"), 404, "NOT_FOUND")
        runner.download_manifest.assert_called_once_with("unknown")
        runner.download_manifest.side_effect = ValueError("CONFLICT", SECRET)
        _error(client.get(f"{DOWNLOAD}/partial"), 409, "CONFLICT")
        assert runner.download_manifest.call_args_list == [call("unknown"), call("partial")]
        _error(client.get(f"{DOWNLOAD}/..%5C{SECRET}.json"), 400, "BAD_REQUEST")
        assert runner.download_manifest.call_count == 2

        for headers in (
            {"Content-Type": "text/plain"},
            {**JSON, "Content-Disposition": f'attachment; filename="../{SECRET}.json"'},
        ):
            response = client.post(REPLAY, content=RAW, headers=headers)
            assert response.status_code in (400, 415)
            _error(response, response.status_code, "BAD_REQUEST")
        for body in (b"", b'{"broken":', f'"../{SECRET}.json"'.encode()):
            _error(client.post(REPLAY, content=body, headers=JSON), 400, "BAD_REQUEST")
        runner.replay_manifest.assert_not_called()

        invalid = f'{{"sample":"{SECRET}"}}'.encode()
        runner.replay_manifest.side_effect = ValueError("INTEGRITY_FAILED", SECRET)
        _error(client.post(REPLAY, content=invalid, headers=JSON), 422, "INTEGRITY_FAILED")
        runner.replay_manifest.assert_called_once_with(invalid)
        runner.replay_manifest.side_effect = None
        runner.replay_manifest.return_value = {"job_id": "at-limit", "state": "QUEUED", "arm_ids": ARMS}
        assert client.post(REPLAY, content=boundary, headers=JSON).status_code == 200
        runner.replay_manifest.assert_called_with(boundary)

    generic = Mock(spec=CompareRunner)
    generic.history.return_value = {"runs": []}
    for comparison in (None, generic):
        with _client(tmp_path, comparison) as client:
            _session(client)
            _error(client.get(f"{DOWNLOAD}/parent"), 404, "NOT_FOUND")
            _error(client.post(REPLAY, content=RAW, headers=JSON), 404, "NOT_FOUND")
            if comparison is generic:
                assert client.get(f"{API}/history").raise_for_status().json() == {"runs": []}
