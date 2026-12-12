"""Hub reference parsing; rejects anything but huggingface.co https URLs or repo ids (UI02)."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from pydantic import ValidationError

from cognia.contracts.lab import ErrorInfo, LabError, RepoRef

_HOSTS = frozenset({"huggingface.co", "www.huggingface.co"})
_ACTIONS = frozenset({"tree", "blob", "resolve"})


def _invalid(msg: str) -> LabError:
    return LabError(ErrorInfo(code="INVALID_REF", stage="parse", retryable=False, message=msg,
                              action="Paste a https://huggingface.co/<owner>/<name> URL or an <owner>/<name> id."))


def parse_ref(text: str) -> RepoRef:
    s = (text or "").strip()
    if not s or len(s) > 300 or re.search(r"[\s\x00-\x1f\\%]", s):
        raise _invalid("Reference is empty, too long or contains unsafe characters.")
    revision = "main"
    if "://" in s:
        u = urlparse(s)
        if u.scheme != "https" or (u.hostname or "") not in _HOSTS or u.username or u.password \
                or u.port or u.query or u.fragment:
            raise _invalid("Only plain https://huggingface.co URLs are accepted.")
        parts = [p for p in u.path.split("/") if p]
    else:
        parts = s.split("/")
    kind = "model"
    if parts and parts[0] == "datasets" and len(parts) >= 3:
        kind, parts = "dataset", parts[1:]
    if len(parts) >= 4 and parts[2] in _ACTIONS:
        revision = parts[3]
        parts = parts[:2]
    elif len(parts) > 2 and "://" in s:
        parts = parts[:2]
    if len(parts) not in (1, 2):
        raise _invalid("Not a valid Hugging Face repo reference.")
    try:
        return RepoRef(kind=kind, repo_id="/".join(parts), revision=revision)
    except ValidationError:
        raise _invalid("Not a valid Hugging Face repo id or revision.") from None
