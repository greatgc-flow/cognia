"""Compare S1 policy atoms against preauthorized authority candidates."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, NotRequired, TypedDict

from cognia.compiler.atoms import Atom, Condition

Direction = Literal["forward", "reverse"]
Relation = Literal["equivalent", "contradicts", "unrelated"]
PendingReason = Literal["mandatory_overflow", "optional_overflow", "invalid_interval", "ambiguous_entity"]
_Interval = tuple[datetime, datetime]
_CANDIDATE_LIMIT = 32


class Candidate(TypedDict):
    """A policy candidate with a half-open effective interval of ISO dates or datetimes.

    Dates begin at midnight UTC. Datetimes without an offset are interpreted as UTC.
    """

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
    pending_reason: PendingReason | None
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


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _effective_interval(endpoints: tuple[str, str]) -> _Interval | None:
    try:
        start, end = map(_utc_datetime, endpoints)
    except (TypeError, ValueError, OverflowError):
        return None
    return (start, end) if start < end else None


def _independent_origins(candidate: Candidate, equivalents: list[Candidate]) -> tuple[str, ...]:
    parents: dict[str, str] = {}
    origin_by_turn: dict[str, str] = {}

    def root(origin: str) -> str:
        while parents[origin] != origin:
            origin = parents[origin]
        return origin

    for item in (candidate, *equivalents):
        origin = item["origin_id"]
        parents.setdefault(origin, origin)
        turn = item.get("turn_id")
        if turn is not None:
            origin_root = root(origin)
            turn_root = root(origin_by_turn.setdefault(turn, origin))
            parents[max(origin_root, turn_root)] = min(origin_root, turn_root)

    # Each component uses its smallest origin ID. The candidate's component is self-corroboration.
    return tuple(sorted({root(origin) for origin in parents} - {root(candidate["origin_id"])}))


class Comparator:
    def compare(self, pair: tuple[Candidate, Candidate], direction: Direction) -> Relation:
        """Classify the selected direction, treating unusable intervals as unrelated."""
        source, target = pair if direction == "forward" else pair[::-1]
        source_interval = _effective_interval(source["effective_interval"])
        target_interval = _effective_interval(target["effective_interval"])
        if source_interval is None or target_interval is None:
            return "unrelated"
        return self._compare(source, target, source_interval, target_interval)

    def _compare(
        self, source: Candidate, target: Candidate, source_interval: _Interval, target_interval: _Interval,
    ) -> Relation:
        a, b = source["atom"], target["atom"]
        if (a.action, a.scope, source.get("entity_label")) != (b.action, b.scope, target.get("entity_label")):
            return "unrelated"

        start_a, end_a = source_interval
        start_b, end_b = target_interval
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
        """Compare at most 32 mandatory and 32 optional rivals; any dropped rival is recorded and pends.

        An unusable interval records a reason for each blocked rival and for the
        candidate itself when its interval is unusable.
        """

        def by_id(rival: Candidate) -> str:
            return rival["id"]

        mandatory = sorted((r for r in overlay["candidates"] if r["mandatory"]), key=by_id)
        optional = [r for r in overlay["candidates"] if not r["mandatory"]]  # caller (relevance) order

        selected = mandatory[:_CANDIDATE_LIMIT] + sorted(optional[:_CANDIDATE_LIMIT], key=by_id)
        uncompared_reasons = {rival["id"]: "mandatory_overflow" for rival in mandatory[_CANDIDATE_LIMIT:]}
        uncompared_reasons.update({rival["id"]: "optional_overflow" for rival in optional[_CANDIDATE_LIMIT:]})
        labels = {item["entity_label"] for item in (candidate, *selected) if "entity_label" in item}
        bindings = overlay["entity_ids_by_label"]
        resolved_options = {label: set(bindings.get(label, ())) for label in sorted(labels)}
        pending_entity_ids = {
            label: tuple(sorted(ids)) for label, ids in resolved_options.items() if len(ids) > 1
        }

        relations: dict[tuple[str, str], Relation] = {}
        equivalents: list[Candidate] = []
        candidate_interval = _effective_interval(candidate["effective_interval"])
        if candidate_interval is None:
            uncompared_reasons[candidate["id"]] = "invalid_interval"
        for rival in selected:
            rival_interval = _effective_interval(rival["effective_interval"])
            if candidate_interval is None or rival_interval is None:
                uncompared_reasons[rival["id"]] = "invalid_interval"
                continue
            forward = self._compare(candidate, rival, candidate_interval, rival_interval)
            reverse = self._compare(rival, candidate, rival_interval, candidate_interval)
            relations[candidate["id"], rival["id"]] = forward
            relations[rival["id"], candidate["id"]] = reverse
            if forward != "equivalent" or reverse != "equivalent":
                continue
            if candidate.get("entity_label") in pending_entity_ids or rival.get("entity_label") in pending_entity_ids:
                continue
            equivalents.append(rival)

        pending_reason: PendingReason | None = None
        invalid = any(reason == "invalid_interval" for reason in uncompared_reasons.values())
        if len(mandatory) > _CANDIDATE_LIMIT:
            pending_reason = "mandatory_overflow"
        elif len(optional) > _CANDIDATE_LIMIT:
            pending_reason = "optional_overflow"
        elif invalid:
            pending_reason = "invalid_interval"
        elif pending_entity_ids:
            pending_reason = "ambiguous_entity"
        return ComparisonResult(
            relations=relations,
            corroborating_origin_ids=_independent_origins(candidate, equivalents),
            pending_entity_ids=pending_entity_ids,
            uncompared_reasons=uncompared_reasons,
            status="pending" if pending_reason else "complete",
            pending_reason=pending_reason,
        )
