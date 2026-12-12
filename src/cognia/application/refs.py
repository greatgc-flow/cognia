"""Hub reference parsing; rejects anything but huggingface.co https URLs or repo ids (UI02)."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import ValidationError

from cognia.contracts.lab import ErrorInfo, LabError, RepoRef

_HOSTS = frozenset({"huggingface.co", "www.huggingface.co"})
_ACTIONS = frozenset({"tree", "blob", "resolve"})
_REVISION_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _invalid(msg: str) -> LabError:
    return LabError(ErrorInfo(code="INVALID_REF", stage="parse", retryable=False, message=msg,
                              action="Paste a https://huggingface.co/<owner>/<name> URL or an <owner>/<name> id."))


def parse_ref(text: str) -> RepoRef:
    s = (text or "").strip()
    if not s or len(s) > 300 or re.search(r"[\s\x00-\x1f\\%]", s):
        raise _invalid("Reference is empty, too long or contains unsafe characters.")
    revision = "main"
    is_url = "://" in s
    if is_url:
        try:
            u = urlsplit(s)
        except ValueError:
            raise _invalid("Malformed Hugging Face URL.") from None
        if u.scheme != "https" or u.netloc.lower() not in _HOSTS or "?" in s or "#" in s:
            raise _invalid("Only plain https://huggingface.co URLs are accepted.")
        parts = u.path.removeprefix("/").removesuffix("/").split("/")
    else:
        parts = s.split("/")
    kind = "model"
    if parts and parts[0] == "datasets" and len(parts) >= 3:
        kind, parts = "dataset", parts[1:]
    if is_url and len(parts) == 4 and parts[2] in _ACTIONS and _REVISION_SEGMENT.fullmatch(parts[3]):
        revision = parts[3]
        parts = parts[:2]
    if len(parts) not in (1, 2):
        raise _invalid("Not a valid Hugging Face repo reference.")
    try:
        return RepoRef(kind=kind, repo_id="/".join(parts), revision=revision)
    except ValidationError:
        raise _invalid("Not a valid Hugging Face repo id or revision.") from None
