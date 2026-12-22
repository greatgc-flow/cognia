"""Validate review preconditions before any repository mutation."""

import re
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from hashlib import sha256


_UTC_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):\d{2}:\d{2}(?:\.\d{1,6})?Z",
    re.ASCII,
)


def _check_acyclic(parents: Mapping[str, str | None]) -> None:
    visited: set[str] = set()
    for node in parents:
        path: set[str] = set()
        current: str | None = node
        while current is not None and current not in visited:
            if current in path:
                raise ValueError("CYCLE")
            path.add(current)
            try:
                current = parents[current]
            except KeyError:
                raise ValueError("UNKNOWN_PARENT") from None
        visited.update(path)


def _check_canonical(value: object) -> None:
    if value is None or type(value) in (bool, int):
        return
    if type(value) is str:
        value.encode("utf-8")
    elif type(value) is list:
        for item in value:
            _check_canonical(item)
    elif type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("NONCANONICAL")
            key.encode("utf-8")
            _check_canonical(item)
    else:
        raise ValueError("NONCANONICAL")


def _canonical_bytes(
    payload: dict[str, object], canonicalize: Callable[[object], bytes]
) -> bytes:
    try:
        _check_canonical(payload)
    except (RecursionError, UnicodeEncodeError):
        raise ValueError("NONCANONICAL") from None
    return canonicalize(payload)


def _review_digest(canonical_bytes: bytes) -> bytes:
    return sha256(b"cognia.review.v1\n" + canonical_bytes).digest()


def _check_expiry(expires_at: object, now: datetime, max_seconds: int | None) -> None:
    if (
        now.utcoffset() is None
        or type(expires_at) is not str
        or _UTC_TIMESTAMP.fullmatch(expires_at) is None
    ):
        raise ValueError("NONCANONICAL")
    try:
        expiry = datetime.fromisoformat(expires_at)
    except ValueError:
        raise ValueError("NONCANONICAL") from None
    if now >= expiry:
        raise ValueError("EXPIRED")
    if max_seconds is not None and expiry - now > timedelta(seconds=max_seconds):
        raise ValueError("APPROVAL_TTL_EXCEEDED")


def validate_review(
    change: Mapping[str, object],
    approval: Mapping[str, object],
    parents: Mapping[str, str | None],
    *,
    now: datetime,
    canonicalize: Callable[[object], bytes],
    verify: Callable[[str, bytes, bytes], bool],
    max_approval_ttl_seconds: int | None = None,
) -> str:
    """Return the hex proposal digest after review validation.

    The caller supplies the authoritative post-change parent graph and revocation
    state. At T3 (A4), the caller must verify that `change["author_id"]` equals
    the authenticated submitter and compare `approval["policy_epoch"]` with the
    current policy epoch. The verifier must resolve signer IDs by exact string
    match. Exceptions from `verify()` propagate uncoded.
    """
    if max_approval_ttl_seconds is not None and (
        type(max_approval_ttl_seconds) is not int or max_approval_ttl_seconds < 1
    ):
        raise ValueError("NONCANONICAL")
    _check_acyclic(parents)
    try:
        author = change["author_id"]
        namespace = change["namespace"]
        changes = change["changes"]
        expected_revisions = change["expected_revisions"]
    except KeyError:
        raise ValueError("APPROVAL_MISMATCH") from None
    if (
        type(namespace) is not str
        or not namespace
        or type(changes) is not list
        or type(expected_revisions) is not dict
        or any(
            type(key) is not str or type(revision) is not int or revision < 1
            for key, revision in expected_revisions.items()
        )
    ):
        raise ValueError("NONCANONICAL")
    payload = {
        "author_id": author,
        "namespace": namespace,
        "changes": changes,
        "expected_revisions": expected_revisions,
    }
    digest_hex = _review_digest(_canonical_bytes(payload, canonicalize)).hex()
    if approval.get("proposal_digest") != digest_hex:
        raise ValueError("APPROVAL_MISMATCH")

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
    decision = approval.get("decision")
    if decision != "APPROVE":
        raise ValueError("NOT_APPROVED")
    if approval.get("revoked_at") is not None:
        raise ValueError("REVOKED")
    expires_at = approval.get("expires_at")
    _check_expiry(expires_at, now, max_approval_ttl_seconds)
    if "policy_epoch" not in approval:
        raise ValueError("NONCANONICAL")

    approval_payload = {
        "proposal_digest": digest_hex,
        "reviewer_id": signer,
        "decision": decision,
        "expires_at": expires_at,
        "policy_epoch": approval["policy_epoch"],
    }
    approval_digest = sha256(
        b"cognia.approval.v1\n" + _canonical_bytes(approval_payload, canonicalize)
    ).digest()
    signature = approval.get("signature")
    if (
        not isinstance(signature, bytes)
        or verify(signer, approval_digest, signature) is not True
    ):
        raise ValueError("INVALID_SIGNATURE")
    return digest_hex
