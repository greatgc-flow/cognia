"""Hugging Face catalog metadata using the local Hugging Face credential."""

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
import re
from threading import Lock
from urllib.parse import urljoin, urlsplit

from huggingface_hub import HfApi, constants
from huggingface_hub.utils import get_session

from cognia.contracts.lab import LabError, PinnedRepo, PlannedFile, RepoRef

from ._safety import ORIGIN, error, relative_path
from .refs import validate_hub_ref

_CATALOG_REQUEST = ContextVar("cognia_catalog_request", default=False)
_HOOK_LOCK = Lock()


def _check_catalog_response(response, **kwargs) -> None:
    if not _CATALOG_REQUEST.get():
        return
    targets = [response.links.get("next", {}).get("url")]
    if response.status_code in (301, 302, 303, 307, 308):
        targets.append(response.headers.get("Location"))
    for target in filter(None, targets):
        url = urlsplit(urljoin(str(response.url), target))
        if url.scheme != "https" or url.netloc.lower() != "huggingface.co" or url.fragment:
            raise error("UPSTREAM_ERROR", "inspect", "The Hub catalog returned an unapproved destination.")


@contextmanager
def _guard_catalog(enabled: bool):
    if not enabled:
        yield
        return
    # The SDK uses a shared session. The hook is inert outside this catalog's
    # current request context and checks redirects and pagination before egress.
    client = get_session()
    with _HOOK_LOCK:
        if hasattr(client, "event_hooks"):
            hooks = client.event_hooks.setdefault("response", [])
        else:  # huggingface_hub 0.x uses a requests Session
            hooks = client.hooks["response"]
        if _check_catalog_response not in hooks:
            hooks.append(_check_catalog_response)
    token = _CATALOG_REQUEST.set(True)
    try:
        yield
    finally:
        _CATALOG_REQUEST.reset(token)


def _field(value, name):
    return value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)


def _hub_error(exc: Exception, stage: str):
    if isinstance(exc, LabError):
        return exc
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) or getattr(exc, "code", None)
    headers = getattr(response, "headers", None) or getattr(exc, "headers", None) or {}
    if headers.get("X-Error-Code") == "GatedRepo":
        return error("GATED", stage, "The Hub repository requires approved access.",
                     action="Request access on Hugging Face and configure the local Hugging Face credential.")
    if status in (401, 403):
        return error("ACCESS_DENIED", stage, "The Hub denied access.",
                     action="Check repository access and the local Hugging Face credential.")
    if status == 404:
        return error("NOT_FOUND", stage, "The Hub repository, revision, or file was not found.")
    return error("UPSTREAM_ERROR", stage, "The Hub request did not complete.", retryable=True)


class HfHubCatalog:
    def __init__(self, api=None):
        # A fixed endpoint prevents HF_ENDPOINT from rerouting a local credential.
        self._api = api if api is not None else HfApi(endpoint=ORIGIN)
        self._guard_transport = api is None

    def _info(self, repo_type, repo_id, revision):
        if constants.HF_HUB_OFFLINE:
            raise error("OFFLINE", "inspect", "Hub access is disabled in offline mode.")
        try:
            with _guard_catalog(self._guard_transport):
                return self._api.repo_info(repo_id, repo_type=repo_type, revision=revision)
        except Exception as exc:
            failure = _hub_error(exc, "inspect")
        raise failure

    def resolve(self, ref: RepoRef) -> PinnedRepo:
        validate_hub_ref(ref)
        info = self._info(ref.kind, ref.repo_id, ref.revision)
        commit = _field(info, "sha")
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
            raise error("UPSTREAM_ERROR", "inspect", "The Hub did not return a valid immutable commit.")
        return PinnedRepo(kind=ref.kind, repo_id=ref.repo_id, commit=commit.lower())

    def list_files(self, repo: PinnedRepo) -> list[PlannedFile]:
        validate_hub_ref(repo)
        if constants.HF_HUB_OFFLINE:
            raise error("OFFLINE", "inspect", "Hub access is disabled in offline mode.")
        try:
            with _guard_catalog(self._guard_transport):
                entries = list(self._api.list_repo_tree(
                    repo.repo_id, repo_type=repo.kind, revision=repo.commit, recursive=True,
                ))
        except Exception as exc:
            failure = _hub_error(exc, "inspect")
        else:
            files = []
            for entry in entries:
                size = _field(entry, "size")
                if size is None:  # RepoFolder
                    continue
                path = _field(entry, "path")
                try:
                    relative_path(path)
                except (TypeError, ValueError):
                    continue
                sha = _field(_field(entry, "lfs"), "sha256")
                if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
                    sha = None
                if not isinstance(size, int) or size < 0:
                    raise error("UPSTREAM_ERROR", "inspect", "The Hub returned an invalid file size.")
                files.append(PlannedFile(path=path, size=size, sha256=sha.lower() if sha else None,
                                         digest_source="upstream" if sha else "none"))
            return sorted(files, key=lambda file: file.path)
        raise failure

    def card(self, repo: PinnedRepo) -> dict:
        validate_hub_ref(repo)
        info = self._info(repo.kind, repo.repo_id, repo.commit)
        card = _field(info, "card_data")
        tags = _field(info, "tags")
        fields = {
            "license": _field(card, "license"),
            "pipeline_tag": _field(info, "pipeline_tag") or _field(card, "pipeline_tag"),
            "library": _field(info, "library_name") or _field(card, "library_name"),
        }
        return {
            **{key: value if isinstance(value, str) else None for key, value in fields.items()},
            "gated": bool(_field(info, "gated")),
            "tags": [tag for tag in tags if isinstance(tag, str)] if isinstance(tags, (list, tuple)) else [],
        }
