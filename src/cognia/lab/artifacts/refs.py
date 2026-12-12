"""Parse Hub references without performing I/O."""

import re
from urllib.parse import unquote, urlsplit

from cognia.contracts.lab import PinnedRepo, RepoKind, RepoRef

from ._safety import HUB_HOSTS, error, relative_path


def validate_hub_ref(ref: RepoRef | PinnedRepo) -> None:
    """Defend adapter entry points that also accept directly constructed DTOs."""
    try:
        relative_path(ref.repo_id)
        if not re.fullmatch(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?", ref.repo_id):
            raise ValueError("invalid repo id")
        if isinstance(ref, PinnedRepo):
            if not re.fullmatch(r"[a-f0-9]{40}", ref.commit):
                raise ValueError("invalid commit")
        else:
            relative_path(ref.revision)
        type(ref).model_validate(ref.model_dump())
    except ValueError:
        raise error("INVALID_REF", "inspect", "Enter a valid Hugging Face repository and revision.") from None


def _decode(segment: str) -> str:
    if re.search(r"%(?![0-9a-fA-F]{2})", segment):
        raise ValueError("invalid URL encoding")
    return unquote(segment, errors="strict")


def parse_repo_ref(value: str, *, kind: RepoKind = "model") -> RepoRef:
    """Accept an ID or a Hub HTTPS page; encode slashes within URL revisions as %2F."""
    try:
        if not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "\\?#" for c in value):
            raise ValueError("unsafe reference")
        if "://" not in value:
            ref = RepoRef(kind=kind, repo_id=value)
            validate_hub_ref(ref)
            return ref
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc.lower() not in HUB_HOSTS:
            raise ValueError("not an approved Hub origin")
        path = url.path.removeprefix("/").removesuffix("/").split("/")
        is_dataset = path[0] == "datasets"
        kind = "dataset" if is_dataset else "model"
        if is_dataset:
            path = path[1:]
        if not path or path[0] in ("datasets", "spaces"):
            raise ValueError("unsupported Hub page")
        boundary = 2
        if len(path) > 2 and path[1] in ("tree", "blob") and (
            len(path) == 3 or path[2] not in ("tree", "blob") or (path[2] == "blob" and len(path) == 4)
        ):
            boundary = 1
        parts = path[:boundary]
        if any("%" in part for part in parts):
            raise ValueError("encoded repository ID")
        revision = "main"
        route = path[boundary:]
        if route:
            if len(route) < 2 or route[0] not in ("blob", "tree"):
                raise ValueError("unsupported Hub route")
            revision = _decode(route[1])
            if not all(piece and piece not in (".", "..") for piece in revision.split("/")):
                raise ValueError("invalid revision")
            if route[0] == "blob" and len(route) < 3:
                raise ValueError("missing blob path")
            for part in route[2:]:
                decoded = _decode(part)
                if "/" in decoded:
                    raise ValueError("encoded file separator")
                relative_path(decoded)
        ref = RepoRef(kind=kind, repo_id="/".join(parts), revision=revision)
        validate_hub_ref(ref)
        return ref
    except (ValueError, IndexError, UnicodeError):
        raise error("INVALID_REF", "inspect", "Enter a Hub repo ID or an approved HTTPS Hub URL.") from None
