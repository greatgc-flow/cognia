"""Assemble anchored compiler audits and evaluate independent review."""

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal, TypedDict

from cognia.compiler.atoms import Atom, CoverageGap, Proposal
from cognia.compiler.compare import ComparisonResult
from cognia.domain.review import _canonical_bytes, _review_digest, validate_review


@dataclass(frozen=True)
class ReviewPacket:
    """The evidence and disposition of a proposal at the review stage."""

    atoms: tuple[Atom, ...]
    raw_to_ir: tuple[CoverageGap, ...]
    ir_to_raw: tuple[CoverageGap, ...]
    comparison: ComparisonResult
    status: Literal["blocked", "pending", "awaiting_independent_review"]
    eligible_changes: tuple[()] = field(default=(), init=False)
    approved_changes: tuple[()] = field(default=(), init=False)


def audit_proposal(proposal: Proposal, comparison: ComparisonResult) -> ReviewPacket:
    """Group the original coverage findings by direction and retain the comparison."""
    raw_to_ir = tuple(
        gap for gap in proposal.coverage_gaps if gap.kind in {"omitted_rule", "omitted_exception"}
    )
    ir_to_raw = tuple(gap for gap in proposal.coverage_gaps if gap.kind == "unsupported_claim")
    if proposal.coverage_gaps:
        status = "blocked"
    elif comparison.status == "pending":
        status = "pending"
    else:
        status = "awaiting_independent_review"
    return ReviewPacket(
        atoms=proposal.atoms,
        raw_to_ir=raw_to_ir,
        ir_to_raw=ir_to_raw,
        comparison=comparison,
        status=status,
    )


class _ReviewPayload(TypedDict):
    author_id: str
    namespace: str
    changes: list[dict[str, object]]
    expected_revisions: dict[str, int]


class Changeset(_ReviewPayload):
    comparison: ComparisonResult
    proposal_digest: str


@dataclass(frozen=True)
class ReviewDecision:
    committed: bool
    status: Literal["approved", "dissent"]
    proposal_digest: str
    approved_changes: tuple[object, ...]
    votes: tuple[Mapping[str, object], ...]
    dissent: tuple[Mapping[str, object], ...]


def _atom_value(value: object) -> object:
    if isinstance(value, tuple):
        return [_atom_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _atom_value(item) for key, item in value.items()}
    if isinstance(value, float):
        # A3 accepts integers and strings. Retain the decimal quantity as text.
        return repr(value)
    return value


def _proposal_digest(
    changeset: Mapping[str, object], canonicalize: Callable[[object], bytes],
) -> str:
    payload = {
        key: changeset[key] for key in ("author_id", "namespace", "changes", "expected_revisions")
    }
    return _review_digest(_canonical_bytes(payload, canonicalize)).hex()


def build_changeset(
    packet: ReviewPacket,
    *,
    author_id: str,
    namespace: str,
    expected_revisions: Mapping[str, int],
    canonicalize: Callable[[object], bytes],
) -> Changeset:
    """Build the signed payload and attach the comparison as reviewer context."""
    if (
        packet.status != "awaiting_independent_review"
        or packet.raw_to_ir
        or packet.ir_to_raw
        or packet.comparison.status != "complete"
    ):
        raise ValueError("NOT_ELIGIBLE")

    changes = [
        {"op": "propose_atom", "atom": _atom_value(asdict(atom))} for atom in packet.atoms
    ]
    changes.sort(key=lambda change: _canonical_bytes(change, canonicalize))
    payload = _ReviewPayload(
        author_id=author_id,
        namespace=namespace,
        changes=changes,
        expected_revisions=dict(sorted(expected_revisions.items())),
    )
    return Changeset(
        **payload,
        comparison=deepcopy(packet.comparison),
        proposal_digest=_proposal_digest(payload, canonicalize),
    )


def evaluate_review(
    changeset: Mapping[str, object],
    approvals: Sequence[Mapping[str, object]],
    parents: Mapping[str, str | None],
    *,
    now: datetime,
    canonicalize: Callable[[object], bytes],
    verify: Callable[[str, bytes, bytes], bool],
) -> ReviewDecision:
    """Return the review disposition for the caller's guarded commit step."""
    if not approvals:
        raise ValueError("NOT_APPROVED")

    votes = tuple(deepcopy(dict(vote)) for vote in approvals)
    change = deepcopy(dict(changeset))
    dissent = tuple(vote for vote in votes if vote.get("decision") != "APPROVE")
    digest = None
    for vote in votes:
        if vote.get("decision") == "APPROVE":
            digest = validate_review(
                change, vote, parents, now=now, canonicalize=canonicalize, verify=verify,
            )

    if dissent:
        return ReviewDecision(
            committed=False,
            status="dissent",
            proposal_digest=digest if digest is not None else _proposal_digest(change, canonicalize),
            approved_changes=(),
            votes=votes,
            dissent=dissent,
        )

    changes = change["changes"]
    assert digest is not None and isinstance(changes, list)  # Validated by A3.
    return ReviewDecision(
        committed=True,
        status="approved",
        proposal_digest=digest,
        approved_changes=tuple(changes),
        votes=votes,
        dissent=(),
    )
