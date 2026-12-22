import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import cast

import pytest


NOW = datetime(2026, 12, 13, 3, 0, tzinfo=UTC)
REVIEWER = "reviewer"
FAKE_SIGNATURE = b"fixture-signature"
PARENTS = {"A": None, "B": "A"}


class TimestampText(str):
    pass


BASE_VECTOR = (
    b'{"author_id":"author","changes":[{"op":"UPDATE","payload_digest":"'
    + b"a" * 64
    + b'","target":"K1"},{"op":"RENAME","target":"K1"}],'
    b'"expected_revisions":{"K1":7,"S1":1},"namespace":"fixture"}'
)
CHANGED_PAYLOAD = BASE_VECTOR.replace(b"a" * 64, b"b" * 64)
CHANGED_NAMESPACE = BASE_VECTOR.replace(b'"fixture"', b'"other"')
CHANGED_VERSION = BASE_VECTOR.replace(b'"S1":1', b'"S1":2')


def _change(vector: bytes = BASE_VECTOR) -> dict[str, object]:
    return json.loads(vector)


def _canonicalize(change: object) -> bytes:
    return json.dumps(
        change, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _proposal_digest(vector: bytes) -> str:
    return sha256(b"cognia.review.v1\n" + vector).hexdigest()


def _approval(
    vector: bytes = BASE_VECTOR,
    *,
    reviewer: str = REVIEWER,
    expires_at: str = "2026-12-13T03:01:00Z",
) -> dict[str, object]:
    return {
        "proposal_digest": _proposal_digest(vector),
        "reviewer_id": reviewer,
        "policy_epoch": 1,
        "decision": "APPROVE",
        "expires_at": expires_at,
        "signature": FAKE_SIGNATURE,
    }


def _verifier(approval: Mapping[str, object]) -> Callable[[str, bytes, bytes], bool]:
    signed = {
        "proposal_digest": approval["proposal_digest"],
        "reviewer_id": approval["reviewer_id"],
        "decision": approval["decision"],
        "expires_at": approval["expires_at"],
        "policy_epoch": approval["policy_epoch"],
    }
    tag = b"cognia.approval.v1\n"
    if "issued_at" in approval:
        signed["issued_at"] = approval["issued_at"]
        tag = b"cognia.approval.v2\n"
    digest = sha256(tag + _canonicalize(signed)).digest()
    expected = (approval["reviewer_id"], digest, approval["signature"])

    def verify(signer_id: str, digest_bytes: bytes, signature: bytes) -> bool:
        return (signer_id, digest_bytes, signature) == expected

    return verify


def _validate(
    change: Mapping[str, object],
    approval: Mapping[str, object],
    *,
    parents: Mapping[str, str | None] = PARENTS,
    now: datetime = NOW,
    verify: Callable[[str, bytes, bytes], bool] | None = None,
    max_approval_ttl_seconds: int | None = None,
) -> str:
    from cognia.domain.review import validate_review

    return validate_review(
        change,
        approval,
        parents,
        now=now,
        canonicalize=_canonicalize,
        verify=_verifier(approval) if verify is None else verify,
        max_approval_ttl_seconds=max_approval_ttl_seconds,
    )


def test_ttl_measured_from_issuance():
    expires_at = "2026-12-19T03:00:00Z"
    approval = {**_approval(expires_at=expires_at), "issued_at": "2026-11-19T03:00:00Z"}
    options = {"max_approval_ttl_seconds": 7 * 86400}
    with pytest.raises(ValueError, match="^APPROVAL_TTL_EXCEEDED$"):
        _validate(_change(), approval, **options)

    exact = {**approval, "issued_at": "2026-12-12T03:00:00Z"}
    expiry = NOW + timedelta(days=6)
    for now in (NOW - timedelta(days=1), NOW, expiry - timedelta(microseconds=1)):
        assert _validate(_change(), exact, now=now, **options) == exact["proposal_digest"]
    with pytest.raises(ValueError, match="^EXPIRED$"):
        _validate(_change(), exact, now=expiry, **options)


def test_ttl_cap_requires_signed_issuance():
    legacy = _approval()
    issued = {**legacy, "issued_at": "2026-12-13T02:59:00Z"}
    assert _validate(_change(), legacy) == legacy["proposal_digest"]
    with pytest.raises(ValueError, match="^APPROVAL_ISSUANCE_REQUIRED$"):
        _validate(_change(), legacy, max_approval_ttl_seconds=120)

    for original, tampered in (
        (issued, {**issued, "issued_at": "2026-12-13T02:59:30Z"}),
        (issued, legacy),
        (legacy, issued),
    ):
        with pytest.raises(ValueError, match="^INVALID_SIGNATURE$"):
            _validate(_change(), tampered, verify=_verifier(original), max_approval_ttl_seconds=120)

    for invalid in ("2026-12-13T03:00:30Z", legacy["expires_at"]):
        for limit in (None, 120):
            with pytest.raises(ValueError, match="^NONCANONICAL$"):
                _validate(_change(), {**issued, "issued_at": invalid}, max_approval_ttl_seconds=limit)


def test_approval_v1_digest_unchanged():
    proposal_digest = _proposal_digest(BASE_VECTOR)
    literal = (
        b'cognia.approval.v1\n{"decision":"APPROVE","expires_at":"2026-12-13T03:01:00Z",'
        b'"policy_epoch":1,"proposal_digest":"' + proposal_digest.encode("ascii") + b'","reviewer_id":"reviewer"}'
    )
    signature = sha256(b"fixture signer\n" + sha256(literal).digest()).digest()
    approval = {**_approval(), "signature": signature}

    def verify(signer, digest, signed):
        return signer == REVIEWER and signed == sha256(b"fixture signer\n" + digest).digest()

    assert _validate(_change(), approval, verify=verify) == proposal_digest


class FakeRepository:
    def __init__(self) -> None:
        self.commits: list[str] = []

    def commit(self, digest: str) -> None:
        self.commits.append(digest)


def _apply(
    repo: FakeRepository,
    change: Mapping[str, object],
    approval: Mapping[str, object],
    parents: Mapping[str, str | None] = PARENTS,
) -> None:
    digest = _validate(change, approval, parents=parents)
    repo.commit(digest)


def test_mfx07_cycle():
    repo = FakeRepository()
    _apply(repo, _change(), _approval())
    with pytest.raises(ValueError) as exc:
        _apply(repo, _change(), _approval(), {"A": "B", "B": "A"})
    assert (exc.value.args[0], repo.commits) == ("CYCLE", [_proposal_digest(BASE_VECTOR)])


def test_mfx10_digest():
    repo = FakeRepository()
    _apply(repo, _change(), _approval())
    with pytest.raises(ValueError) as exc:
        _apply(repo, _change(CHANGED_PAYLOAD), _approval())
    assert (exc.value.args[0], repo.commits) == (
        "APPROVAL_MISMATCH", [_proposal_digest(BASE_VECTOR)]
    )


def test_at12_self():
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(reviewer="author"))
    assert exc.value.args[0] == "SELF_REVIEW"


def test_review_expiry():
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(expires_at="2026-12-13T03:00:00Z"))
    assert exc.value.args[0] == "EXPIRED"


def test_review_namespace():
    verify = _verifier(_approval())
    _validate(_change(), _approval(), verify=verify)

    # Update the claimed digest while replaying the original signature.
    with pytest.raises(ValueError) as exc:
        _validate(
            _change(CHANGED_NAMESPACE), _approval(CHANGED_NAMESPACE), verify=verify
        )
    assert exc.value.args[0] == "INVALID_SIGNATURE"


def test_review_order():
    change = _change()
    reordered = json.loads(
        BASE_VECTOR, object_pairs_hook=lambda pairs: dict(reversed(pairs))
    )
    approval = _approval()
    assert (
        _validate(change, approval)
        == _validate(reordered, approval)
        == _proposal_digest(BASE_VECTOR)
    )


def test_review_version():
    original = _validate(_change(), _approval())
    updated = _validate(_change(CHANGED_VERSION), _approval(CHANGED_VERSION))
    assert original != updated


def test_review_signature():
    approval = _approval()
    verify = _verifier(approval)
    approval["signature"] = b"forged-signature"
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval, verify=verify)
    assert exc.value.args[0] == "INVALID_SIGNATURE"


def test_review_vectors():
    from cognia.domain.review import _review_digest

    v1 = {"b": 2, "a": "x"}
    v2 = {"é": "ü", "a": [3, 1], "n": None, "t": True}
    assert (
        _review_digest(_canonicalize(v1)).hex(),
        _review_digest(_canonicalize(v2)).hex(),
    ) == (
        "d5bcc47cdcb02d34346c1ed6a9824b866e6f7c38467b2a379c07f4f276f54bcb",
        "5ff88f026997e2013c186e0928768ea041832d4d1bd30f5b45aa0c1f9f1260f9",
    )


def test_review_changes_order():
    reordered = _change()
    changes = cast(list[object], reordered["changes"])
    reordered["changes"] = list(reversed(changes))
    assert _validate(_change(), _approval()) != _validate(
        reordered, _approval(_canonicalize(reordered))
    )


def test_review_expiry_one_microsecond_remaining():
    approval = _approval(expires_at="2026-12-13T03:00:00.000001Z")
    assert _validate(_change(), approval) == _proposal_digest(BASE_VECTOR)


def test_review_naive_now():
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(), now=NOW.replace(tzinfo=None))
    assert exc.value.args[0] == "NONCANONICAL"


@pytest.mark.parametrize("expires_at", [
    "20261213T030100Z",
    "2026-12-13 03:01:00Z",
    "2026-12-13T03:01Z",
    "2026-12-13T03:01:00",
    "2026-12-13T03:01:00+00:00",
    "2026-02-30T03:01:00Z",
    "2026-12-13T03:01:00Z\n",
    pytest.param("2026-12-13T24:00:00Z", id="hour-24"),
    pytest.param(TimestampText("2026-12-13T03:00:00Z"), id="str-subclass"),
])
def test_review_noncanonical_expiry(expires_at: str):
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(expires_at=expires_at))
    assert exc.value.args[0] == "NONCANONICAL"


@pytest.mark.parametrize("parents", [
    pytest.param({"A": "A"}, id="self-loop"),
    pytest.param({"tail": "A", "A": "B", "B": "C", "C": "A"}, id="three-cycle"),
])
def test_review_graph_cycles(parents: Mapping[str, str | None]):
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(), parents=parents)
    assert exc.value.args[0] == "CYCLE"


def test_review_unknown_parent():
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(), parents={"A": "missing"})
    assert exc.value.args[0] == "UNKNOWN_PARENT"


def test_review_not_approved():
    approval = {**_approval(), "decision": "REJECT"}
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval)
    assert exc.value.args[0] == "NOT_APPROVED"


def test_review_revoked():
    approval = {**_approval(), "revoked_at": "2026-12-13T02:59:00Z"}
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval)
    assert exc.value.args[0] == "REVOKED"


def test_review_author_swap():
    original = _approval(reviewer="author")
    tampered_vector = BASE_VECTOR.replace(b'"author_id":"author"', b'"author_id":"other"')
    with pytest.raises(ValueError) as exc:
        _validate(
            _change(tampered_vector),
            _approval(tampered_vector, reviewer="author"),
            verify=_verifier(original),
        )
    assert exc.value.args[0] == "INVALID_SIGNATURE"


def test_review_case_variant_id():
    assert _validate(_change(), _approval(reviewer="Author")) == _proposal_digest(
        BASE_VECTOR
    )


@pytest.mark.parametrize(("field", "value"), [
    ("expires_at", "2026-12-13T03:02:00Z"),
    ("policy_epoch", 2),
    ("reviewer_id", "other-reviewer"),
])
def test_review_approval_tampering(field: str, value: object):
    approval = _approval()
    original_verify = _verifier(approval)
    with pytest.raises(ValueError) as exc:
        _validate(_change(), {**approval, field: value}, verify=original_verify)
    assert exc.value.args[0] == "INVALID_SIGNATURE"


@pytest.mark.parametrize("invalid", [1.5, float("nan"), {1: 7}, (1, 2)])
def test_review_noncanonical_payload(invalid: object):
    change = {**_change(), "changes": [{"invalid": invalid}]}
    with pytest.raises(ValueError) as exc:
        _validate(change, _approval())
    assert exc.value.args[0] == "NONCANONICAL"


@pytest.mark.parametrize("invalid", [
    pytest.param({"text": "\ud800"}, id="value"),
    pytest.param({"\ud800": "text"}, id="key"),
])
def test_review_lone_surrogate(invalid: dict[str, str]):
    change = {**_change(), "changes": [invalid]}
    with pytest.raises(ValueError) as exc:
        _validate(change, _approval())
    assert exc.value.args[0] == "NONCANONICAL"


@pytest.mark.parametrize(("field", "value"), [
    pytest.param("changes", "x", id="changes-string"),
    pytest.param("expected_revisions", {"K1": -1}, id="negative-revision"),
    pytest.param("expected_revisions", {"K1": True}, id="boolean-revision"),
    pytest.param("namespace", "", id="empty-namespace"),
])
def test_review_noncanonical_change_shape(field: str, value: object):
    change = {**_change(), field: value}
    with pytest.raises(ValueError) as exc:
        _validate(change, _approval())
    assert exc.value.args[0] == "NONCANONICAL"


@pytest.mark.parametrize(("field", "code"), [
    ("policy_epoch", "NONCANONICAL"),
    ("decision", "NOT_APPROVED"),
])
def test_review_missing_approval_field(field: str, code: str):
    approval = _approval()
    verify = _verifier(approval)
    del approval[field]
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval, verify=verify)
    assert exc.value.args[0] == code


def test_review_text_signature():
    approval = {**_approval(), "signature": FAKE_SIGNATURE.decode("ascii")}
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval)
    assert exc.value.args[0] == "INVALID_SIGNATURE"


def test_review_missing_author():
    change = _change()
    del change["author_id"]
    with pytest.raises(ValueError) as exc:
        _validate(change, _approval())
    assert exc.value.args[0] == "APPROVAL_MISMATCH"


def test_review_truthy_verifier():
    verify = cast(Callable[[str, bytes, bytes], bool], lambda *_: "truthy")
    with pytest.raises(ValueError) as exc:
        _validate(_change(), _approval(), verify=verify)
    assert exc.value.args[0] == "INVALID_SIGNATURE"
