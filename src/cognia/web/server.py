"""Launcher: loopback only, random per-launch session token (never in the URL)."""
from __future__ import annotations

import errno
import secrets
import socket
import sys
import threading
import webbrowser

from cognia.application.compare_live import CompareLive
from cognia.application.lab_service import LabService
from cognia.application.next_command import labelled

LOOPBACK = "127.0.0.1"


def validate_bind_host(host: str) -> str:
    if host != LOOPBACK:
        raise ValueError("Cognia binds to 127.0.0.1 only; LAN/public exposure needs a separate security approval.")
    return host


def pick_port(port: int) -> int:
    if port:
        return port
    with socket.socket() as s:
        s.bind((LOOPBACK, 0))
        return s.getsockname()[1]


def _advise_port(port: int) -> None:
    try:
        with socket.socket() as sock:
            sock.bind((LOOPBACK, port))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) != 10048:
            return
    else:
        return
    try:
        alternative = pick_port(0)
    except OSError:
        return
    print(f"Port {port} on {LOOPBACK} is already in use. Run the same command with another port.", file=sys.stderr)
    print(labelled(
        "Short form, which opens the browser (if you used --data-root, add it after cognia):",
        f"cognia serve --port {alternative}",
    ), file=sys.stderr)


def serve(
    service: LabService, *, port: int = 8765, open_browser: bool = True, host: str = LOOPBACK,
    compare: CompareLive | None = None, knowledge=None, identity=None,
) -> None:
    import uvicorn

    from cognia.web.app import create_app

    validate_bind_host(host)
    port = pick_port(port)
    app = create_app(service, session_token=secrets.token_urlsafe(32), port=port, compare=compare,
                      knowledge=knowledge, identity=identity)
    url = f"http://{LOOPBACK}:{port}/"
    print(f"Cognia WebUI: {url}", flush=True)
    timer = None
    if open_browser:
        timer = threading.Timer(0.8, webbrowser.open, args=(url,))
        timer.start()
    try:
        uvicorn.run(app, host=LOOPBACK, port=port, log_level="warning", access_log=False, server_header=False)
    except SystemExit:
        _advise_port(port)
        raise
    finally:
        # if uvicorn exits early (e.g. port taken) this process never served the URL: do not open it
        if timer is not None:
            timer.cancel()
