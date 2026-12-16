"""Compare S1 policy atoms against preauthorized authority candidates."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NotRequired, TypedDict

from cognia.compiler.atoms import Atom, Condition

Direction = Literal["forward", "reverse"]
Relation = Literal["equivalent", "contradicts", "unrelated"]
_CANDIDATE_LIMIT = 32


class Candidate(TypedDict):
    id: str
    atom: Atom
    effective_interval: tuple[str, str]
    origin_id: str
    mandatory: bool
    entity_label: NotRequired[str]
    turn_id: NotRequired[str]


class Overlay(TypedDict):
    candidates: tuple[Candidate, ...]
    entity_ids_by_label: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class ComparisonResult:
    relations: dict[tuple[str, str], Relation]
    corroborating_origin_ids: tuple[str, ...]
    pending_entity_ids: dict[str, tuple[str, ...]]
    uncompared_reasons: dict[str, str]
    status: Literal["complete", "pending"]
    pending_reason: Literal["mandatory_overflow", "ambiguous_entity"] | None
    transitive_merges: tuple[()] = field(default=(), init=False)
    irreversible_merges: tuple[()] = field(default=(), init=False)


def _modality(atom: Atom) -> str:
    if (
        atom.polarity == "positive"
        and atom.modality in {"requirement", "permission"}
        and any(entry.relation == "necessary" for entry in (*atom.conditions, *atom.groups))
    ):
        return "necessary_condition"
    return atom.modality


def _groups(atom: Atom) -> set[tuple[str, frozenset[str], str]]:
    return {(group.operator, frozenset(group.terms), group.relation) for group in atom.groups}


def _opposed_conditions(left: set[Condition], right: set[Condition]) -> bool:
    left_only, right_only = left - right, right - left
    if len(left_only) != 1 or len(right_only) != 1:
        return False
    a, b = next(iter(left_only)), next(iter(right_only))
    return a.relation == b.relation == "necessary" and (
        a.term == f"no {b.term}" or b.term == f"no {a.term}"
    )


class Comparator:
    def compare(self, pair: tuple[Candidate, Candidate], direction: Direction) -> Relation:
        """Classify the selected direction using only the two supplied atoms."""
        source, target = pair if direction == "forward" else pair[::-1]
        a, b = source["atom"], target["atom"]
        if (a.action, a.scope, source.get("entity_label")) != (b.action, b.scope, target.get("entity_label")):
            return "unrelated"

        start_a, end_a = map(datetime.fromisoformat, source["effective_interval"])
        start_b, end_b = map(datetime.fromisoformat, target["effective_interval"])
        if max(start_a, start_b) >= min(end_a, end_b):
            return "unrelated"
        if (
            _groups(a) != _groups(b)
            or set(a.quantities) != set(b.quantities)
            or set(a.exceptions) != set(b.exceptions)
        ):
            return "unrelated"

        conditions_a, conditions_b = set(a.conditions), set(b.conditions)
        modality_a, modality_b = _modality(a), _modality(b)
        if conditions_a == conditions_b:
            if a.polarity != b.polarity:
                return "contradicts"
            if (start_a, end_a) == (start_b, end_b) and modality_a == modality_b:
                return "equivalent"
        elif modality_a == modality_b == "necessary_condition" and _opposed_conditions(conditions_a, conditions_b):
            return "contradicts"
        return "unrelated"

    def compare_overlay(self, candidate: Candidate, overlay: Overlay) -> ComparisonResult:
        """Compare bounded subsets with one independent origin per corroboration."""
        mandatory: list[Candidate] = []
        optional: list[Candidate] = []
        for rival in sorted(overlay["candidates"], key=lambda rival: rival["id"]):
            (mandatory if rival["mandatory"] else optional).append(rival)

        selected = mandatory[:_CANDIDATE_LIMIT] + optional[:_CANDIDATE_LIMIT]
        uncompared_reasons = {rival["id"]: "mandatory_overflow" for rival in mandatory[_CANDIDATE_LIMIT:]}
        labels = {item["entity_label"] for item in (candidate, *selected) if "entity_label" in item}
        bindings = overlay["entity_ids_by_label"]
        resolved_options = {label: set(bindings.get(label, ())) for label in labels}
        pending_entity_ids = {
            label: tuple(sorted(ids)) for label, ids in resolved_options.items() if len(ids) > 1
        }

        relations: dict[tuple[str, str], Relation] = {}
        origins: set[str] = set()
        seen_origins = {candidate["origin_id"]}
        seen_turns = {candidate["turn_id"]} if "turn_id" in candidate else set()
        for rival in selected:
            pair = (candidate, rival)
            forward, reverse = self.compare(pair, "forward"), self.compare(pair, "reverse")
            relations[candidate["id"], rival["id"]] = forward
            relations[rival["id"], candidate["id"]] = reverse
            if forward != "equivalent" or reverse != "equivalent":
                continue
            if candidate.get("entity_label") in pending_entity_ids or rival.get("entity_label") in pending_entity_ids:
                continue
            origin, turn = rival["origin_id"], rival.get("turn_id")
            if origin not in seen_origins and (turn is None or turn not in seen_turns):
                origins.add(origin)
            seen_origins.add(origin)
            if turn is not None:
                seen_turns.add(turn)

        pending_reason: Literal["mandatory_overflow", "ambiguous_entity"] | None = None
        if uncompared_reasons:
            pending_reason = "mandatory_overflow"
        elif pending_entity_ids:
            pending_reason = "ambiguous_entity"
        return ComparisonResult(
            relations=relations,
            corroborating_origin_ids=tuple(sorted(origins)),
            pending_entity_ids=pending_entity_ids,
            uncompared_reasons=uncompared_reasons,
            status="pending" if pending_reason else "complete",
            pending_reason=pending_reason,
        )
