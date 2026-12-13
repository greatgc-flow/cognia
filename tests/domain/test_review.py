import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from hashlib import sha256

import pytest


NOW = datetime(2026, 12, 13, 3, 0, tzinfo=UTC)
REVIEWER = "reviewer"
FAKE_SIGNATURE = b"fixture-signature"
PARENTS = {"A": None, "B": "A"}

# The author is review metadata and is excluded from the proposal digest.
BASE_VECTOR = (
    b'{"changes":[{"op":"UPDATE","payload_digest":"'
    + b"a" * 64
    + b'","target":"K1"}],"expected_revisions":{"K1":7,"S1":1},"namespace":"fixture"}'
)
CHANGED_PAYLOAD = BASE_VECTOR.replace(b"a" * 64, b"b" * 64)
CHANGED_NAMESPACE = BASE_VECTOR.replace(b'"fixture"', b'"other"')
CHANGED_VERSION = BASE_VECTOR.replace(b'"S1":1', b'"S1":2')


def _change(vector: bytes = BASE_VECTOR) -> dict[str, object]:
    return {"author_id": "author", **json.loads(vector)}


def _canonicalize(change: object) -> bytes:
    return json.dumps(
        change, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _proposal_digest(vector: bytes) -> str:
    return sha256(b"cognia.review.v1\n" + vector).hexdigest()


def _approval(
    vector: bytes = BASE_VECTOR, *, reviewer: str = REVIEWER
) -> dict[str, object]:
    return {
        "proposal_digest": _proposal_digest(vector),
        "reviewer_id": reviewer,
        "policy_epoch": 1,
        "decision": "APPROVE",
        "expires_at": "2026-12-13T03:01:00Z",
        "signature": FAKE_SIGNATURE,
    }


def _verifier(
    vector: bytes, *, reviewer: str = REVIEWER
) -> Callable[[str, bytes, bytes], bool]:
    expected = bytes.fromhex(_proposal_digest(vector))

    def verify(signer_id: str, digest: bytes, signature: bytes) -> bool:
        return (signer_id, digest, signature) == (reviewer, expected, FAKE_SIGNATURE)

    return verify


def _validate(
    change: Mapping[str, object],
    approval: Mapping[str, object],
    *,
    parents: Mapping[str, str | None] = PARENTS,
    verify: Callable[[str, bytes, bytes], bool],
) -> str:
    from cognia.domain.review import validate_review

    return validate_review(
        change, approval, parents, now=NOW, canonicalize=_canonicalize, verify=verify
    )


class FakeRepository:
    def __init__(self) -> None:
        self.revision_attempts = 0
        self.outbox_attempts = 0

    def commit(self, digest: str) -> None:
        self.revision_attempts += 1
        self.outbox_attempts += 1


def test_mfx07_cycle():
    repo = FakeRepository()
    with pytest.raises(ValueError) as exc:
        repo.commit(
            _validate(
                _change(),
                _approval(),
                parents={"A": "B", "B": "A"},
                verify=_verifier(BASE_VECTOR),
            )
        )
    assert (exc.value.args[0], repo.revision_attempts, repo.outbox_attempts) == (
        "CYCLE", 0, 0
    )


def test_mfx10_digest():
    repo = FakeRepository()
    with pytest.raises(ValueError) as exc:
        repo.commit(
            _validate(
                _change(CHANGED_PAYLOAD), _approval(), verify=_verifier(BASE_VECTOR)
            )
        )
    assert (exc.value.args[0], repo.revision_attempts, repo.outbox_attempts) == (
        "APPROVAL_MISMATCH", 0, 0
    )


def test_at12_self():
    with pytest.raises(ValueError) as exc:
        _validate(
            _change(),
            _approval(reviewer="author"),
            verify=_verifier(BASE_VECTOR, reviewer="author"),
        )
    assert exc.value.args[0] == "SELF_REVIEW"


def test_review_expiry():
    approval = _approval()
    approval["expires_at"] = "2026-12-13T03:00:00Z"
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval, verify=_verifier(BASE_VECTOR))
    assert exc.value.args[0] == "EXPIRED"


def test_review_namespace():
    verify = _verifier(BASE_VECTOR)
    _validate(_change(), _approval(), verify=verify)

    # Update the claimed digest while replaying the original signature.
    with pytest.raises(ValueError) as exc:
        _validate(
            _change(CHANGED_NAMESPACE), _approval(CHANGED_NAMESPACE), verify=verify
        )
    assert exc.value.args[0] == "INVALID_SIGNATURE"


def test_review_order():
    change = _change()
    reordered = dict(reversed(change.items()))
    approval = _approval()
    verify = _verifier(BASE_VECTOR)
    assert (
        _validate(change, approval, verify=verify)
        == _validate(reordered, approval, verify=verify)
        == _proposal_digest(BASE_VECTOR)
    )


def test_review_version():
    original = _validate(
        _change(), _approval(), verify=_verifier(BASE_VECTOR)
    )
    updated = _validate(
        _change(CHANGED_VERSION),
        _approval(CHANGED_VERSION),
        verify=_verifier(CHANGED_VERSION),
    )
    assert original != updated


def test_review_signature():
    approval = _approval()
    approval["signature"] = b"forged-signature"
    with pytest.raises(ValueError) as exc:
        _validate(_change(), approval, verify=_verifier(BASE_VECTOR))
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
