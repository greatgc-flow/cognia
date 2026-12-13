"""Validate review preconditions before any repository mutation."""

from collections.abc import Callable, Mapping
from datetime import datetime
from hashlib import sha256


def _check_acyclic(parents: Mapping[str, str | None]) -> None:
    visited: set[str] = set()
    for node in parents:
        path: set[str] = set()
        current: str | None = node
        while current is not None and current not in visited:
            if current in path:
                raise ValueError("CYCLE")
            path.add(current)
            current = parents.get(current)
        visited.update(path)


def _review_digest(canonical_bytes: bytes) -> bytes:
    return sha256(b"cognia.review.v1\n" + canonical_bytes).digest()


def _check_expiry(expires_at: object, now: datetime) -> None:
    if not isinstance(expires_at, str) or not expires_at.endswith("Z"):
        raise ValueError("EXPIRED")
    try:
        expiry = datetime.fromisoformat(expires_at)
    except ValueError:
        raise ValueError("EXPIRED") from None
    if expiry.utcoffset() is None or now.utcoffset() is None or now >= expiry:
        raise ValueError("EXPIRED")


def validate_review(
    change: Mapping[str, object],
    approval: Mapping[str, object],
    parents: Mapping[str, str | None],
    *,
    now: datetime,
    canonicalize: Callable[[object], bytes],
    verify: Callable[[str, bytes, bytes], bool],
) -> str:
    """Return the hex digest after validating the graph and trusted review metadata."""
    _check_acyclic(parents)
    try:
        payload = {
            "namespace": change["namespace"],
            "changes": change["changes"],
            "expected_revisions": change["expected_revisions"],
        }
    except KeyError:
        raise ValueError("APPROVAL_MISMATCH") from None
    digest = _review_digest(canonicalize(payload))
    digest_hex = digest.hex()
    if approval.get("proposal_digest") != digest_hex:
        raise ValueError("APPROVAL_MISMATCH")

    author = change.get("author_id")
    signer = approval.get("reviewer_id")
    if (
        not isinstance(author, str)
        or not author
        or not isinstance(signer, str)
        or not signer
    ):
        raise ValueError("INVALID_SIGNATURE")
    if signer == author:
        raise ValueError("SELF_REVIEW")
    _check_expiry(approval.get("expires_at"), now)

    signature = approval.get("signature")
    if not isinstance(signature, bytes) or not verify(signer, digest, signature):
        raise ValueError("INVALID_SIGNATURE")
    return digest_hex
