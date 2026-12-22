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


def _parse_timestamp(value: object) -> datetime:
    if type(value) is not str or _UTC_TIMESTAMP.fullmatch(value) is None:
        raise ValueError("NONCANONICAL")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("NONCANONICAL") from None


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
    if now.utcoffset() is None:
        raise ValueError("NONCANONICAL")
    expiry = _parse_timestamp(expires_at)
    if now >= expiry:
        raise ValueError("EXPIRED")
    if "policy_epoch" not in approval:
        raise ValueError("NONCANONICAL")

    approval_payload = {
        "proposal_digest": digest_hex,
        "reviewer_id": signer,
        "decision": decision,
        "expires_at": expires_at,
        "policy_epoch": approval["policy_epoch"],
    }
    issued_at = approval.get("issued_at")
    domain = b"cognia.approval.v1\n"
    if issued_at is not None:
        approval_payload["issued_at"] = issued_at
        domain = b"cognia.approval.v2\n"
    approval_digest = sha256(domain + _canonical_bytes(approval_payload, canonicalize)).digest()
    signature = approval.get("signature")
    if (
        not isinstance(signature, bytes)
        or verify(signer, approval_digest, signature) is not True
    ):
        raise ValueError("INVALID_SIGNATURE")

    # Authenticate issuance before interpreting it or requiring it under the cap.
    if issued_at is None:
        if max_approval_ttl_seconds is not None:
            raise ValueError("APPROVAL_ISSUANCE_REQUIRED")
    else:
        issuance = _parse_timestamp(issued_at)
        if issuance > now or issuance >= expiry:
            raise ValueError("NONCANONICAL")
        if max_approval_ttl_seconds is not None:
            # A cap beyond timedelta's range exceeds every possible timestamp span.
            limit = min(max_approval_ttl_seconds, timedelta.max.days * 86400)
            if expiry - issuance > timedelta(seconds=limit):
                raise ValueError("APPROVAL_TTL_EXCEEDED")
    return digest_hex
