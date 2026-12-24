"""T-E2 (RQ-E2, Low 13): the browser is not opened when this process does not serve the port."""
from __future__ import annotations

import os
import re
import socket
import webbrowser
from contextlib import contextmanager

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


@contextmanager
def listening_port():
    with socket.socket() as holder:
        if os.name == "nt":
            holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        yield holder.getsockname()[1]


def assert_port_advice(stderr, occupied):
    lines = stderr.splitlines()
    assert (f"Port {occupied} on 127.0.0.1 is already in use. "
            "Run the same command with another port.") in lines
    assert "Short form, which opens the browser (if you used --data-root, add it after cognia):" in lines
    [alternate] = [match[1] for line in lines if (match := re.fullmatch(r"cognia serve --port ([0-9]+)", line))]
    assert 1 <= int(alternate) <= 65535
    assert int(alternate) != occupied


def test_port_in_use_names_another_port(tmp_path, monkeypatch, capsys):
    import sys

    import uvicorn

    def bind_failure(app, **kwargs):
        print("Original uvicorn bind failure.", file=sys.stderr)
        raise SystemExit(3)

    monkeypatch.setattr(uvicorn, "run", bind_failure)
    service = build_fake_service(tmp_path)
    with listening_port() as port:
        with pytest.raises(SystemExit) as stop:
            server.serve(service, port=port, open_browser=False)
        stderr = capsys.readouterr().err
        assert stop.value.code == 3
        assert stderr.splitlines()[0] == "Original uvicorn bind failure."
        assert_port_advice(stderr, port)


def test_free_port_exit_prints_no_advice(tmp_path, monkeypatch, capsys):
    import uvicorn

    def other_failure(app, **kwargs):
        raise SystemExit(7)

    monkeypatch.setattr(uvicorn, "run", other_failure)
    service = build_fake_service(tmp_path)
    with pytest.raises(SystemExit) as stop:
        server.serve(service, port=0, open_browser=False)
    assert stop.value.code == 7
    assert capsys.readouterr().err == ""
