"""FastAPI app factory for the local WebUI (Plan §4.2-4.4; UI13 subset).

Security model: loopback only, Host allowlist, random per-launch session token in an HttpOnly
SameSite=Strict cookie, CSRF header + Origin check on every non-GET request, no CORS, strict CSP,
explicit static allowlist, errors as ErrorInfo JSON without secrets or tracebacks.
"""
from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import logging
import re
from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Annotated, Iterator, ParamSpec, TypeVar

from fastapi import FastAPI, Query, Request
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cognia.application.compare_live import CompareLive, ReportFormat, Vote
from cognia.application.lab_service import DISK_RESERVE, LabService
from cognia.application.models import PlanSelection
from cognia.application.redact import redact_json
from cognia.contracts.lab import ERROR_CODES, ChatMessage, ErrorInfo, GenerateEvent, LabError, SamplingParams
from cognia.contracts.ports import AuthorityContext, NotFound
from cognia.web.knowledge import Knowledge, mount_knowledge
from cognia.web.compare import _PreviewBody, _compare_error, build_compare_router

log = logging.getLogger("cognia.web")
STATIC_DIR = Path(__file__).parent / "static"
_ASSETS = {"app.js": "text/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8"}
_COMPARE_ASSETS = {"compare.js": "text/javascript; charset=utf-8", "compare.css": "text/css; charset=utf-8"}
MAX_BODY = 1 << 20
COOKIE = "cognia_session"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
_STATUS = {
    "INVALID_REF": 400, "BAD_REQUEST": 400, "NOT_FOUND": 404, "GATED": 403, "ACCESS_DENIED": 403, "CSRF": 403,
    "UNAUTHORIZED": 401, "STALE_CONSENT": 409, "CONFLICT": 409, "BUSY": 409, "IN_USE": 409, "PINNED": 409,
    "INSUFFICIENT_DISK": 409, "INSUFFICIENT_MEMORY": 409, "INSUFFICIENT_VRAM": 409, "QUOTA_EXCEEDED": 409,
    "STALE_FENCE": 409, "INVALID_TRANSITION": 409, "UPSTREAM_ERROR": 502, "OFFLINE": 503,
    "UNSUPPORTED": 422, "ENGINE_MISSING": 422, "MISSING_ARTIFACT": 422, "INTEGRITY_FAILED": 422,
    "UNSAFE_PATH": 400, "INTERNAL": 500, "STORAGE_UNAVAILABLE": 503,
}
_COMPARE_STATUS = {
    "DUPLICATE_CASE": 400, "INVALID_MAPPING": 400, "SPLIT_MISSING": 404,
    "CANCELLED": 409, "SAMPLE_MISMATCH": 409, "UNPINNED": 422,
    "UNSUPPORTED_FORMAT": 422, "INTERRUPTED": 503,
}
_EXPORT_TYPES = {"jsonl": "application/x-ndjson", "csv": "text/csv", "html": "text/html"}
_RunPath = Annotated[str, ApiPath(min_length=1, max_length=200)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InspectBody(_Body):
    ref: str = Field(max_length=300)


class PlanBody(InspectBody):
    variant: str | None = Field(None, max_length=200)
    files: list[str] | None = Field(None, max_length=500)


class InstallBody(_Body):
    plan_digest: str = Field(max_length=64)
    consent_digest: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)


class LoadBody(_Body):
    artifact_id: str = Field(max_length=200)


class ChatBody(_Body):
    profile_id: str | None = Field(None, max_length=100)
    messages: list[ChatMessage] = Field(max_length=200)
    params: SamplingParams | None = None
    idempotency_key: str | None = Field(None, max_length=128)


class _FeedbackBody(_Body):
    run_id: Annotated[str, Field(min_length=1, max_length=200)]
    case_id: Annotated[str, Field(min_length=1, max_length=1024)]
    vote: Vote


def _error(code: str, stage: str, message: str, status: int | None = None, action: str | None = None,
           retryable: bool = False) -> JSONResponse:
    info = ErrorInfo(code=code, stage=stage, retryable=retryable, message=message, action=action)
    return JSONResponse({"error": redact_json(info.model_dump(mode="json"))}, status_code=status or _STATUS.get(code, 400))


def _ok(data) -> JSONResponse:
    return JSONResponse(redact_json(data))


def _secure(resp: Response) -> Response:
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = "no-store"
    return resp


class _LimitBody:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                await _secure(_error("BAD_REQUEST", "request", "Incomplete request body."))(scope, receive, send)
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > MAX_BODY:
                await _secure(_error("BAD_REQUEST", "request", "Request body too large.", 413))(scope, receive, send)
                return
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body: bytes | None = b"".join(chunks)

        async def replay() -> Message:
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": body, "more_body": False}
            body = None
            return message

        await self.app(scope, replay, send)


def create_app(
    service: LabService, *, session_token: str, port: int | None = None, compare: CompareLive | None = None,
    knowledge: Knowledge | None = None, identity: AuthorityContext | None = None,
) -> FastAPI:
    app = FastAPI(title="Cognia", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(_LimitBody)
    csrf_token = hmac.new(session_token.encode(), b"cognia-csrf-v1", hashlib.sha256).hexdigest()

    def host_ok(host: str) -> bool:
        name, sep, p = host.rpartition(":")
        if not sep or name not in ("127.0.0.1", "localhost") or not re.fullmatch(r"[0-9]{1,5}", p):
            return False
        return 0 < int(p) <= 65535 and (port is None or int(p) == port)

    headers = _secure

    @app.middleware("http")
    async def guard(request: Request, call_next):
        try:
            host = request.headers.get("host", "")
            if not host_ok(host):
                return headers(_error("UNAUTHORIZED", "request", "Host not allowed.", 403))
            if request.url.path.startswith("/api"):
                supplied = request.cookies.get(COOKIE, "")
                if not hmac.compare_digest(supplied.encode(), session_token.encode()):
                    return headers(_error("UNAUTHORIZED", "request", "Missing or invalid session.", 401,
                                          "Reload the page from the Cognia launcher."))
            if request.method not in ("GET", "HEAD"):
                origin = request.headers.get("origin", "")
                if origin != f"http://{host}":
                    return headers(_error("UNAUTHORIZED", "request", "Cross-origin request refused.", 403))
                if not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), csrf_token.encode()):
                    return headers(_error("CSRF", "request", "Missing or invalid CSRF token.", 403,
                                          "Reload the page and try again."))
                try:
                    too_big = not 0 <= int(request.headers.get("content-length", "0")) <= MAX_BODY
                except ValueError:
                    too_big = True
                if too_big:
                    return headers(_error("BAD_REQUEST", "request", "Request body too large.", 413))
            return headers(await call_next(request))
        except Exception:  # noqa: BLE001 - never leak details
            route = request.scope.get("route")
            log.error("unhandled request on %s", getattr(route, "path", "<unmatched>"))
            return headers(_error("INTERNAL", "request", "Unexpected internal error."))

    @app.exception_handler(NotFound)
    async def _storage(request: Request, exc: NotFound):
        from cognia.application.wiring import storage_error

        return await _lab(request, storage_error(exc))

    @app.exception_handler(LabError)
    async def _lab(request: Request, exc: LabError):
        info = exc.info
        in_compare = request.url.path.startswith("/api/compare/")
        status = _COMPARE_STATUS.get(info.code) if in_compare else None
        retryable = info.retryable and not (in_compare and info.code == "CANCELLED")
        return _error(info.code, info.stage, info.message, status, info.action, retryable)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return _error("BAD_REQUEST", "request", "Invalid request.", 400)  # never echo input values

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = "NOT_FOUND" if exc.status_code == 404 else "BAD_REQUEST"
        return _error(code, "request", "Not found." if exc.status_code == 404 else "Request refused.", exc.status_code)

    # ---- static (explicit allowlist; no directory serving) ----------------------------
    assets = _ASSETS if compare is None else {**_ASSETS, **_COMPARE_ASSETS}
    enabled = knowledge is not None and identity is not None
    if enabled:
        assets = {**assets, "knowledge.js": _ASSETS["app.js"], "knowledge.css": _ASSETS["app.css"]}

    def asset(name: str) -> Response:
        content = (STATIC_DIR / name).read_bytes()
        if name == "index.html" and enabled:
            content = content.replace(b"<!-- knowledge -->", b'<a href="/knowledge">Knowledge</a>')
        if name == "index.html" and compare is not None:
            content = content.replace(b" hidden data-compare-link", b"")
        return Response(content, media_type=assets.get(name, "text/html; charset=utf-8"))

    def page(name: str) -> Response:
        resp = asset(name)
        resp.set_cookie(COOKIE, session_token, httponly=True, samesite="strict", path="/")
        return resp

    @app.get("/")
    def index() -> Response:
        return page("index.html")

    @app.get("/static/{name}")
    def static(name: str) -> Response:
        if name not in assets:
            raise StarletteHTTPException(404)
        return asset(name)

    # ---- API ----------------------------------------------------------------------------
    @app.get("/api/session")
    def session():
        return _ok({"csrf": csrf_token})

    if compare is not None:
        _mount_compare(app, compare, page)
    if knowledge is not None and identity is not None:
        mount_knowledge(app, knowledge, identity, page)

    @app.get("/api/doctor")
    def doctor():
        return _ok(service.doctor().model_dump(mode="json"))

    @app.post("/api/inspect")
    def inspect(body: InspectBody):
        return _ok(service.inspect(body.ref).model_dump(mode="json"))

    @app.post("/api/plan")
    def plan(body: PlanBody):
        p = service.plan(body.ref, PlanSelection(variant=body.variant, files=tuple(body.files) if body.files else None))
        free = service.disk_free_bytes()
        return _ok({"plan": p.model_dump(mode="json"), "disk_free_bytes": free,
                    "fits": p.new_bytes + DISK_RESERVE <= free})

    @app.post("/api/install")
    def install(body: InstallBody):
        receipt = service.install_confirmed(body.plan_digest, body.consent_digest, body.idempotency_key)
        return _ok(receipt.model_dump(mode="json"))

    @app.get("/api/jobs")
    def jobs():
        return _ok({"jobs": [j.model_dump(mode="json") for j in service.jobs()]})

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        return _ok(service.job(job_id).model_dump(mode="json"))

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        return _ok(service.cancel(job_id).model_dump(mode="json"))

    @app.get("/api/models")
    def models():
        return _ok({"models": [m.model_dump(mode="json", exclude={"artifact": {"local_dir"}})
                               for m in service.list_models()]})

    @app.post("/api/models/load")
    def load(body: LoadBody):
        profile = service.load_default(body.artifact_id)
        return _ok(profile.model_dump(mode="json"))

    @app.post("/api/models/unload")
    def unload():
        service.unload()
        return _ok({"ok": True})

    @app.delete("/api/models/{artifact_id}")
    def remove(artifact_id: str):
        service.remove(artifact_id)
        return _ok({"ok": True})

    @app.post("/api/chat")
    def chat(body: ChatBody):
        r = service.start_chat(body.profile_id, list(body.messages), body.params, body.idempotency_key)
        return _ok(r.model_dump(mode="json"))

    def sse(ev: GenerateEvent) -> str:
        data = json.dumps(redact_json(ev.model_dump(mode="json")), separators=(",", ":"))
        return f"id: {ev.seq}\nevent: {ev.type}\ndata: {data}\n\n"

    @app.get("/api/chat/{job_id}/events")
    def chat_events(job_id: str, request: Request, after: int = -1):
        last = request.headers.get("last-event-id", "")
        if last.isdigit():
            after = int(last)
        it = service.chat_events(job_id, after=after)
        first = next(it, None)  # raises NOT_FOUND for unknown jobs before streaming starts

        def gen() -> Iterator[str]:
            for ev in itertools.chain([first] if first else [], it):
                yield sse(ev)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    return app


_Params = ParamSpec("_Params")
_Result = TypeVar("_Result")


def _compare_call(
    stage: str, callback: Callable[_Params, _Result], *args: _Params.args, **kwargs: _Params.kwargs,
) -> _Result:
    try:
        return callback(*args, **kwargs)
    except LookupError:
        raise _compare_error(stage, "NOT_FOUND") from None
    except ValueError as exc:
        code = exc.args[0] if exc.args else None
        if not isinstance(code, str) or code not in ERROR_CODES:
            code = "BAD_REQUEST"
        raise _compare_error(stage, code) from None


def _reject_json_constant(_: str) -> None:
    raise ValueError("Non-finite JSON constant.")


def _mount_manifests(
    app: FastAPI, download: Callable[[str], bytes], replay: Callable[[bytes], dict],
) -> None:
    @app.get("/api/compare/manifest/{job_id}")
    def manifest(job_id: _RunPath, request: Request):
        if request.query_params or not re.fullmatch(r"[0-9A-Za-z_-]{1,100}", job_id):
            raise _compare_error("manifest", "BAD_REQUEST")
        raw = _compare_call("manifest", download, job_id)
        return Response(raw, media_type="application/json", headers={
            "Content-Disposition": 'attachment; filename="comparison-manifest.json"',
        })

    @app.post("/api/compare/replay")
    async def replay_run(request: Request):
        if (request.query_params or "content-disposition" in request.headers
                or "content-encoding" in request.headers
                or request.headers.getlist("content-type") != ["application/json"]):
            raise _compare_error("replay", "BAD_REQUEST")
        # _LimitBody caps the stream before dispatch, including chunked requests.
        raw = await request.body()
        try:
            value = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
        except (ValueError, RecursionError):
            raise _compare_error("replay", "BAD_REQUEST") from None
        if not isinstance(value, dict):
            raise _compare_error("replay", "BAD_REQUEST")
        return _ok(await run_in_threadpool(_compare_call, "replay", replay, raw))


def _mount_compare(app: FastAPI, compare: CompareLive, page: Callable[[str], Response]) -> None:
    runner = compare.runner
    app.include_router(build_compare_router(
        compare.previews.lookup,
        lambda spec: _compare_call("start", compare.start, spec),
        lambda job_id: _compare_call("status", runner.status, job_id),
        lambda job_id: _compare_call("cancel", runner.cancel, job_id),
    ))

    download = getattr(runner, "download_manifest", None)
    replay = getattr(runner, "replay_manifest", None)
    if callable(download) and callable(replay):
        _mount_manifests(app, download, replay)

    @app.get("/compare")
    def compare_page():
        return page("compare.html")

    @app.post("/api/compare/preview.html")
    def preview_html(body: _PreviewBody):
        if body.repo.kind != "dataset" or (body.seed is None) != (body.field_map is None):
            raise _compare_error("preview", "BAD_REQUEST")
        preview = _compare_call("preview", compare.previews.lookup, body.model_dump(mode="json"))
        rows = json.dumps(redact_json(preview)["rows"], indent=2, ensure_ascii=False)
        return HTMLResponse(f'<!doctype html><html lang="en"><meta charset="utf-8">'
                            f'<title>Dataset preview</title><pre>{escape(rows)}</pre></html>')

    @app.get("/api/compare/history")
    def history(job_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None):
        return _ok(_compare_call("history", runner.history, job_id))

    @app.get("/api/compare/rankings/{job_id}")
    def rankings(job_id: _RunPath):
        return _ok(_compare_call("rankings", runner.rankings, job_id))

    @app.get("/api/compare/evidence/{job_id}")
    def evidence(job_id: _RunPath, case_id: Annotated[str, Query(min_length=1, max_length=1024)]):
        raw = _compare_call("evidence", runner.evidence, job_id, case_id)
        original_text = raw.get("text")
        safe = redact_json(raw)
        if safe.get("text") != original_text:
            safe.update(byte_start=None, byte_end=None)
        return _ok(safe)

    @app.get("/api/compare/export/{job_id}")
    def export(job_id: _RunPath, format: ReportFormat = "jsonl"):
        report = _compare_call("export", runner.export, job_id, format)
        return Response(report, media_type=_EXPORT_TYPES[format], headers={
            "Content-Disposition": f'attachment; filename="comparison.{format}"',
        })

    @app.post("/api/compare/feedback")
    def feedback(body: _FeedbackBody):
        return _ok(_compare_call("feedback", compare.feedback, body.model_dump(mode="json")))
