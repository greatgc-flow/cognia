"""T-E2 (RQ-E2, Low 13): the browser is not opened when this process does not serve the port."""
from __future__ import annotations

import webbrowser

import pytest

from cognia.testing.fakes import build_fake_service
from cognia.web import server


class RecordingTimer:
    instances: list["RecordingTimer"] = []

    def __init__(self, interval, function, args=(), kwargs=None) -> None:
        self.interval, self.function, self.args = interval, function, args
        self.cancelled = False
        self.started = False
        RecordingTimer.instances.append(self)

    def start(self) -> None:
        self.started = True  # never runs the callback: the test checks it is cancelled instead

    def cancel(self) -> None:
        self.cancelled = True


def test_t_e2_port_taken_cancels_browser_timer_and_never_opens_browser(tmp_path, monkeypatch):
    import uvicorn

    RecordingTimer.instances.clear()
    opened: list[object] = []
    monkeypatch.setattr(server.threading, "Timer", RecordingTimer)
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: opened.append(a))

    def port_taken(app, **kwargs):
        raise SystemExit(1)  # uvicorn exits when the port is already bound

    monkeypatch.setattr(uvicorn, "run", port_taken)

    service = build_fake_service(tmp_path)
    with pytest.raises(SystemExit):
        server.serve(service, port=8765, open_browser=True)

    assert len(RecordingTimer.instances) == 1
    timer = RecordingTimer.instances[0]
    assert timer.started is True
    assert timer.cancelled is True  # red before: server.py never cancels the timer
    assert opened == []
