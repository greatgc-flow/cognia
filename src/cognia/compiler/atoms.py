"""Compile generated policy atoms against original primary-span evidence."""

import re
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.domain.anchors import Anchor, resolve_anchor


@dataclass(frozen=True)
class Condition:
    term: str
    relation: Literal["necessary", "sufficient"]


@dataclass(frozen=True)
class ConditionGroup:
    operator: Literal["AND", "OR"]
    terms: tuple[str, ...]

    def is_satisfied(self, terms: Set[str]) -> bool:
        if self.operator == "AND":
            return all(term in terms for term in self.terms)
        return any(term in terms for term in self.terms)


@dataclass(frozen=True)
class Quantity:
    value: int | float
    unit: str


@dataclass(frozen=True)
class Atom:
    action: str
    scope: str
    polarity: Literal["positive", "negative"]
    modality: str
    evidence: Anchor
    conditions: tuple[Condition, ...] = ()
    groups: tuple[ConditionGroup, ...] = ()
    quantities: tuple[Quantity, ...] = ()
    exceptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class CoverageGap:
    kind: Literal["omitted_exception", "unsupported_claim"]
    detail: str
    evidence: Anchor


@dataclass(frozen=True)
class Proposal:
    atoms: tuple[Atom, ...]
    coverage_gaps: tuple[CoverageGap, ...]

    @property
    def eligible(self) -> bool:
        return not self.coverage_gaps


class _GeneratedCondition(TypedDict):
    term: str
    relation: Literal["necessary", "sufficient"]


class _GeneratedGroup(TypedDict):
    operator: Literal["AND", "OR"]
    terms: list[str]


class _GeneratedQuantity(TypedDict):
    value: int | float
    unit: str


class _GeneratedAtom(TypedDict):
    span_index: int
    action: str
    scope: str
    polarity: Literal["positive", "negative"]
    modality: str
    conditions: NotRequired[list[_GeneratedCondition]]
    groups: NotRequired[list[_GeneratedGroup]]
    quantities: NotRequired[list[_GeneratedQuantity]]
    exceptions: NotRequired[list[str]]


_EXCEPTION = re.compile(r"\bunless\s+([^.;!?\r\n]+)", re.IGNORECASE)


def _coverage_gaps(quote: str, anchor: Anchor, atoms: Sequence[Atom]) -> Iterator[CoverageGap]:
    generated_exceptions = {
        exception.casefold() for atom in atoms for exception in atom.exceptions
    }
    for match in _EXCEPTION.finditer(quote):
        exception = match[1].strip()
        if exception.casefold() not in generated_exceptions:
            yield CoverageGap("omitted_exception", exception, anchor)

    for atom in atoms:
        for quantity in atom.quantities:
            value = re.escape(str(quantity.value))
            unit = re.escape(quantity.unit)
            if not re.search(rf"(?<![\w.+-]){value}\s*{unit}(?!\w)", quote):
                yield CoverageGap("unsupported_claim", f"{quantity.value}{quantity.unit}", anchor)


def compile_proposal(
    raw: bytes,
    batch: SpanBatch,
    *,
    generate: Callable[[bytes, tuple[PrimarySpan, ...]], Iterable[_GeneratedAtom]],
) -> Proposal:
    """Build typed atoms and check explicit exceptions and quantity support."""
    atoms = []
    atoms_by_span: dict[int, list[Atom]] = {}
    for record in generate(raw, batch.primary):
        index = record["span_index"]
        if type(index) is not int or not 0 <= index < len(batch.primary):
            raise ValueError("Atom must reference a primary span index.")
        anchor = batch.primary[index].anchor
        if anchor is None:
            raise ValueError("Atom must reference an anchored primary span.")
        atom = Atom(
            action=record["action"],
            scope=record["scope"],
            polarity=record["polarity"],
            modality=record["modality"],
            evidence=anchor,
            conditions=tuple(Condition(**condition) for condition in record.get("conditions", [])),
            groups=tuple(
                ConditionGroup(group["operator"], tuple(group["terms"]))
                for group in record.get("groups", [])
            ),
            quantities=tuple(Quantity(**quantity) for quantity in record.get("quantities", [])),
            exceptions=tuple(record.get("exceptions", [])),
        )
        atoms.append(atom)
        atoms_by_span.setdefault(index, []).append(atom)

    gaps = []
    for index, span in enumerate(batch.primary):
        if span.anchor is None:
            continue
        quote = resolve_anchor(span.anchor, raw, batch.parser_fp).decode("utf-8")
        gaps.extend(_coverage_gaps(quote, span.anchor, atoms_by_span.get(index, [])))

    return Proposal(tuple(atoms), tuple(gaps))
