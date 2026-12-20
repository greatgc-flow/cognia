"""Assemble anchored compiler audits for independent review."""

from dataclasses import dataclass, field
from typing import Literal

from cognia.compiler.atoms import Atom, CoverageGap, Proposal
from cognia.compiler.compare import ComparisonResult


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
