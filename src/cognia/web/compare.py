"""Private comparison transport for an app with the D1 request guard."""

from collections.abc import Callable
from typing import Literal, TypeVar

from fastapi import APIRouter
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from cognia.application.redact import redact_json
from cognia.contracts.lab import ERROR_CODES, ErrorInfo, LabError, RepoRef, RunSpec


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _PreviewBody(_Body):
    repo: RepoRef
    config: str | None = Field(default=None, min_length=1, max_length=200)
    split: str = Field(min_length=1, max_length=200)
    seed: int | None = None
    field_map: dict[str, str] | None = None


class _StartBody(_Body):
    mode: Literal["basic", "advanced"]
    spec: RunSpec


class _CancelBody(_Body):
    job_id: str = Field(min_length=1, max_length=200)


_Argument = TypeVar("_Argument")
_ERROR_MESSAGES = {
    "BAD_REQUEST": "Invalid comparison request.",
    "NOT_FOUND": "Comparison resource not found.",
    "INVALID_MAPPING": "The column mapping is invalid.",
    "SPLIT_MISSING": "The requested split is unavailable.",
}


def _compare_error(stage: str, code: str) -> LabError:
    return LabError(ErrorInfo(
        code=code, stage=stage, retryable=False,
        message=_ERROR_MESSAGES.get(code, "The comparison request could not be completed."),
    ))


def _reply(stage: str, callback: Callable[[_Argument], dict], argument: _Argument) -> JSONResponse:
    try:
        result = callback(argument)
    except ValueError as exc:
        code = exc.args[0] if exc.args else None
        if isinstance(code, str) and code in ERROR_CODES:
            raise _compare_error(stage, code) from None
        raise
    return JSONResponse(redact_json(jsonable_encoder(result, sqlalchemy_safe=False)))


def build_compare_router(
    preview: Callable[[dict], dict],
    start: Callable[[dict], dict],
    status: Callable[[str], dict],
    cancel: Callable[[str], dict],
) -> APIRouter:
    """Adapt comparison callbacks without mounting routes or owning run state.

    Preview returns columns and rows. A preview with a seed and field map also
    returns the pinned SampleManifest under "sample". Start receives the same
    normalized RunSpec in either presentation mode.
    """
    router = APIRouter(prefix="/api/compare")

    @router.post("/preview")
    def preview_run(body: _PreviewBody) -> JSONResponse:
        if body.repo.kind != "dataset" or (body.seed is None) != (body.field_map is None):
            raise _compare_error("preview", "BAD_REQUEST")
        return _reply("preview", preview, body.model_dump(mode="json", exclude_unset=True))

    @router.post("/start")
    def start_run(body: _StartBody) -> JSONResponse:
        return _reply("start", start, body.spec.model_dump(mode="json"))

    @router.get("/status/{id}")
    def run_status(id: str) -> JSONResponse:
        return _reply("status", status, id)

    @router.post("/cancel")
    def cancel_run(body: _CancelBody) -> JSONResponse:
        return _reply("cancel", cancel, body.job_id)

    return router
