"""Compile generated policy atoms against original primary-span evidence."""

import re
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.domain.anchors import Anchor, resolve_anchor

_ConditionRelation = Literal["necessary", "sufficient"]


@dataclass(frozen=True)
class Condition:
    term: str
    relation: _ConditionRelation


@dataclass(frozen=True)
class ConditionGroup:
    operator: Literal["AND", "OR"]
    terms: tuple[str, ...]
    relation: _ConditionRelation = "necessary"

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
    kind: Literal["omitted_rule", "omitted_exception", "unsupported_claim"]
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
    relation: _ConditionRelation


class _GeneratedGroup(TypedDict):
    operator: Literal["AND", "OR"]
    terms: list[str]
    relation: NotRequired[_ConditionRelation]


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


_CLAUSE = re.compile(r"(\.(?=\s|$)|[;!?]|\r\n?|\n)")
_MODAL = re.compile(r"\b(do not|must not|shall not|may not|must|shall|may|can|requires?)\b")
_SUBORDINATOR = re.compile(r"\b(?:when|if|unless|until|before|after|while|once|because|that|which|who)\b")
_MODALITY = {
    "do not": "prohibition", "must not": "prohibition", "shall not": "prohibition",
    "may not": "prohibition",
    "must": "requirement", "shall": "requirement", "may": "permission", "can": "permission",
    "require": "requirement", "requires": "requirement",
}
_QUALIFIER = re.compile(r"\b(without|unless|except|only if|if|provided(?: that)?)\s+")
_WITHIN = re.compile(r"\b(within)\s+")
_QUOTED = re.compile(r"""“[^”]*”|"[^"]*"|(?<!\w)(?:‘.*?’(?!\w)|'.*?'(?!\w))""")
_ACTION_WORD = re.compile(r"\s*\S+")
_LEADING_CONDITION = re.compile(r"^(only if|if)\s+([^,]+),\s*(.+)$")
_CONNECTIVE = re.compile(r"\s+(and|or)\s+")
_QUANTITY = re.compile(r"(?<![\w.+-])([+-]?\d+(?:\.\d+)?)\s*([^\W\d_]+)(?!\w)")


_UNITS = (
    r"weeks?|w", r"days?|d", r"hours?|hrs?|h", r"minutes?|mins?|m", r"seconds?|secs?|s",
)
_PART = rf"\d+(?:\.\d+)? ?({'|'.join(_UNITS)})\b"
_DAY = r"(?:the )?next (?:business )?day(?: at (?:noon|midnight))?"
_CALENDAR = rf"by (?:close of business|noon|midnight|{_DAY})\b"
_START = re.compile(rf"\b(?:within (?:the first )?{_PART}|{_CALENDAR})")
_NOUN = (
    r"(?:(?:the|a|an) )?(?:(?:initial|final|ticket|request) )?"
    r"(?:receipt|dispatch|request|submission|publication|approval|delivery|notification|completion)"
)
_PASSIVE = (
    r"(?:(?:the|a|an) )?(?:request|ticket|notice) (?:is|was) "
    r"(?:received|submitted|dispatched|published|approved|delivered)"
)
_ANCHOR = rf"(?:(?:of|after|from|before) {_NOUN}|(?:after|before) {_PASSIVE})"
_BOUNDARY = r"(?=$|,? (?:and|or) )"
_SINGLE = rf"(?:the first )?{_PART}"
_PAIR = rf"{_SINGLE} (?:and )?{_PART}"
_RELATIVES = tuple(
    re.compile(rf"{duration}(?: {_ANCHOR})?{_BOUNDARY}") for duration in (_PAIR, _SINGLE)
)
_CALENDAR_ARM = re.compile(rf"{_CALENDAR}{_BOUNDARY}")
_DAY_ARM = re.compile(rf"{_DAY}{_BOUNDARY}")
_SEPARATOR = re.compile(r",? (and|or) ")
_PREDICATE = re.compile(
    rf"{_PART} of (?:(?!(?:and|or) )[a-z]+ )+(?:is|are|remains?|must remain) available"
)


def _rank(unit: str) -> int:
    return next(i for i, pattern in enumerate(_UNITS) if re.fullmatch(pattern, unit))


def _arm_ends(text: str, pos: int) -> Iterator[int]:
    """Only alternatives may omit the cue or start with a bare day."""
    if calendar := _CALENDAR_ARM.match(text, pos):
        yield calendar.end()
    if pos and (day := _DAY_ARM.match(text, pos)):
        yield day.end()
    if text.startswith("within ", pos):
        pos += len("within ")
    elif not pos:
        return
    for pattern in _RELATIVES:
        if arm := pattern.match(text, pos):
            units = arm.groups()
            if len(units) == 1 or _rank(units[0]) < _rank(units[1]):
                yield arm.end()


def _deadline(text: str) -> tuple[str, tuple[str, ...]] | None:
    """Keep exactly one complete reading, including any independent predicate."""
    readings = set()
    terms: list[str] = []
    pos = 0
    while True:
        next_arm = None
        for end in _arm_ends(text, pos):
            term = text[pos:end]
            if end == len(text):
                readings.add(("OR" if terms else "", (*terms, term)))
                continue
            separator = _SEPARATOR.match(text, end)
            if not separator:
                continue
            if not terms and _PREDICATE.fullmatch(text, separator.end()):
                readings.add((separator[1].upper(), (term, text[separator.end():])))
            # The only shorter duration boundary is an internal "and".
            # At most one complete arm can therefore precede an "or".
            if separator[1] == "or":
                next_arm = (term, separator.end())
        if next_arm is None:
            return readings.pop() if len(readings) == 1 else None
        term, pos = next_arm
        terms.append(term)


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _action_modal(clause: str) -> re.Match[str] | None:
    modal = _MODAL.search(clause)
    if modal is None or _SUBORDINATOR.search(clause, 0, modal.start()):
        return None
    for within in _WITHIN.finditer(clause, 0, modal.start()):
        if not _START.match(clause, within.start()):
            return None
    if cue := _START.search(clause, 0, modal.start()):
        # The modal in an independent availability predicate belongs to the deadline suffix.
        for separator in _SEPARATOR.finditer(clause, cue.end(), modal.start()):
            if _PREDICATE.fullmatch(clause, separator.end()):
                return None
    return modal


@dataclass(frozen=True)
class _SourceRule:
    text: str
    action: str
    scope: str
    modality: str
    conditions: frozenset[Condition]
    groups: frozenset[tuple[str, frozenset[str], _ConditionRelation]]
    quantities: frozenset[Quantity]
    exceptions: tuple[str, ...]
    matchable: bool

    def matches(self, atom: Atom) -> bool:
        polarity = "negative" if self.modality == "prohibition" else "positive"
        return (
            self.matchable and bool(self.action)
            and self.action == _normalize(atom.action)
            and self.scope == _normalize(atom.scope)
            and self.modality == atom.modality
            and polarity == atom.polarity
            and self.conditions == {
                Condition(_normalize(condition.term), condition.relation)
                for condition in atom.conditions
            }
            and self.groups == {
                (group.operator, frozenset(_normalize(term) for term in group.terms), group.relation)
                for group in atom.groups
            }
        )


def _source_rules(quote: str) -> Iterator[_SourceRule]:
    """Read literal clauses, modal verbs, and qualifiers from anchored policy text."""
    parts = _CLAUSE.split(quote)
    for clause, terminator in zip(parts[::2], [*parts[1::2], ""], strict=True):
        text = clause.strip()
        if not text or (terminator in {"\r", "\n", "\r\n"} and text.isalpha() and text.istitle()):
            continue
        normalized = _normalize(text)
        leading = _LEADING_CONDITION.match(normalized)
        action_clause, *qualifiers = _QUALIFIER.split(leading[3] if leading else normalized)
        action_quantity_text = action_clause
        if leading:
            qualifiers[:0] = [leading[1], leading[2]]
        # Mask quoted text without shifting offsets into the original clause.
        unquoted = _QUOTED.sub(lambda match: "\0" * len(match[0]), action_clause)
        modal = _action_modal(unquoted)
        action_word = _ACTION_WORD.match(unquoted, modal.end() if modal else 0)
        action_end = action_word.end() if action_word else len(unquoted)
        start = _START.search(unquoted, action_end)
        subject_text = action_clause[:start.start()] if start else action_clause
        subject = subject_text
        subject_qualifiers = []
        if within := _WITHIN.search(unquoted, action_end, len(subject_text)):
            subject = subject_text[:within.start()]
            _, *subject_qualifiers = _WITHIN.split(subject_text[within.start():])
        modality = _MODALITY[modal[0]] if modal else "requirement"
        if modal and modal[0] in {"require", "requires"}:
            start = None
            # The entire predicate after "requires" is a necessary condition.
            subject = subject[:modal.start()].strip()
            action_quantity_text = subject
            scope, _, action = subject.rpartition(" ")
            subject_qualifiers = ["only if", action_clause[modal.end():]]
        elif modal:
            before, after = subject[:modal.start()].strip(), subject[modal.end():].strip()
            if before:
                scope, action = before, after
            else:
                action, _, scope = after.partition(" ")
        else:
            action, _, scope = subject.strip().partition(" ")
        qualifiers[:0] = subject_qualifiers

        conditions = set()
        groups = set()
        exceptions = []
        matchable = True
        if start:
            suffix = action_clause[start.start():].rstrip().removesuffix(",").rstrip()
            reading = _deadline(suffix)
            if reading is None:
                matchable = False
            else:
                operator, arms = reading
                if operator:
                    groups.add((operator, frozenset(arms), "necessary"))
                elif not _QUANTITY.fullmatch(suffix.removeprefix("within ")):
                    conditions.add(Condition(suffix, "necessary"))
        for qualifier, term in zip(qualifiers[::2], qualifiers[1::2], strict=True):
            term = term.strip(" ,")
            if qualifier in {"unless", "except"}:
                exceptions.append(term)
                continue
            if qualifier == "within":
                if _QUANTITY.fullmatch(term):
                    continue
                term = f"within {term}"
            terms = _CONNECTIVE.split(term)
            relation: _ConditionRelation = "sufficient" if qualifier == "if" else "necessary"
            if len(terms) == 1:
                conditions.add(Condition(term, relation))
            else:
                # A mixed connective cannot be represented by one flat group.
                operator = "/".join(sorted(set(terms[1::2]))).upper()
                groups.add((operator, frozenset(terms[::2]), relation))
        quantities = frozenset(
            Quantity(float(value) if "." in value else int(value), unit)
            for value, unit in _QUANTITY.findall(action_quantity_text)
        )
        yield _SourceRule(
            text, action, scope, modality, frozenset(conditions), frozenset(groups),
            quantities, tuple(exceptions), matchable,
        )


def _qualifier_gaps(rule: _SourceRule, atom: Atom, anchor: Anchor) -> Iterator[CoverageGap]:
    quantities = {Quantity(q.value, _normalize(q.unit)) for q in atom.quantities}
    exceptions = {_normalize(exception) for exception in atom.exceptions}
    for exception in rule.exceptions:
        if exception not in exceptions:
            yield CoverageGap("omitted_exception", exception, anchor)
    for exception in sorted(exceptions.difference(rule.exceptions)):
        yield CoverageGap("unsupported_claim", exception, anchor)
    for quantity in atom.quantities:
        if Quantity(quantity.value, _normalize(quantity.unit)) not in rule.quantities:
            yield CoverageGap("unsupported_claim", f"{quantity.value}{quantity.unit}", anchor)
    if not rule.quantities <= quantities:
        yield CoverageGap("omitted_rule", rule.text, anchor)


def _coverage_gaps(quote: str, anchor: Anchor, atoms: Sequence[Atom]) -> Iterator[CoverageGap]:
    rules = tuple(_source_rules(quote))
    matched = set()
    for atom in atoms:
        candidates = [
            (index, tuple(_qualifier_gaps(rule, atom, anchor)))
            for index, rule in enumerate(rules) if rule.matches(atom)
        ]
        if not candidates:
            yield CoverageGap("unsupported_claim", f"{atom.action} {atom.scope}".strip(), anchor)
            continue
        _, gaps = min(candidates, key=lambda candidate: len(candidate[1]))
        matched.update(index for index, issues in candidates if len(issues) == len(gaps))
        yield from gaps

    for index, rule in enumerate(rules):
        if index not in matched:
            yield CoverageGap("omitted_rule", rule.text, anchor)


def compile_proposal(
    raw: bytes,
    batch: SpanBatch,
    *,
    generate: Callable[[bytes, tuple[PrimarySpan, ...]], Iterable[_GeneratedAtom]],
) -> Proposal:
    """Build typed atoms and verify coverage and support for each cited rule."""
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
                ConditionGroup(
                    group["operator"], tuple(group["terms"]), group.get("relation", "necessary"),
                )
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
