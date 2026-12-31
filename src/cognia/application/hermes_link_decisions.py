"""Local synthetic Hermes export policy, reservations and explicit recovery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence, Set
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import partial, wraps
from pathlib import Path
from threading import get_ident
from types import MappingProxyType

from cognia.application.hermes_link_export import Item
from cognia.application.hermes_link_select import (
    GradeRules,
    Inventory,
    Selection,
    SelectionRefused,
    Withheld,
    parse_grade_rules,
)
from cognia.application.hermes_link_source import strict_json
from cognia.application.portable import RootLock, _check_entry

_DIGEST = re.compile(r"[0-9a-f]{64}")
COUNTER_LIMIT = 10**18 - 1  # export numbers and policy revisions; 18 digits, as --repair reads them


class DecisionRefused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _invalid(place: str) -> DecisionRefused:
    return DecisionRefused("DECISION_INVALID", place)


def _record(value: object, keys: str, place: str) -> dict:
    if not isinstance(value, dict) or value.keys() != set(keys.split()):
        raise _invalid(place)
    return value


def _counter(value: object, place: str) -> int:
    if type(value) is not int or value < 0:
        raise _invalid(place)
    return value


def _number(value: object, place: str) -> int:
    """An export number or policy revision: a counter that --repair can read."""
    number = _counter(value, place)
    if number > COUNTER_LIMIT:
        raise _invalid(place)
    return number


def is_id(value: object) -> bool:
    """A name or ID, in a record or in the publication journal."""
    return isinstance(value, str) and value != ""


def _name(value: object, place: str) -> str:
    if not is_id(value):
        raise _invalid(place)
    return value


def _flag(value: object, place: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(place)
    return value


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def is_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


canonical = _json


def history_digest(history: Sequence[object]) -> str:
    return _digest(_json(history))


def held_ids(history: object) -> frozenset[str]:
    """IDs whose latest decision in a raw history is withdrawn; empty for any other shape."""
    latest = {}
    if not isinstance(history, (list, tuple)):
        return frozenset()
    for event in history:
        if not isinstance(event, dict) or "decision" not in event:
            return frozenset()
        decision = event["decision"]
        if decision is None:
            continue
        if (not isinstance(decision, dict) or not is_id(decision.get("id"))
                or not isinstance(decision.get("withdrawn"), bool)):
            return frozenset()
        latest[decision["id"]] = decision["withdrawn"]
    return frozenset(ident for ident, withdrawn in latest.items() if withdrawn)


def _decode(data: bytes, place: str) -> object:
    try:
        return strict_json(data)
    except ValueError:
        pass
    raise _invalid(place)


def _read(path: Path, place: str, *, optional: bool = False, raw: bool = False) -> object:
    """A state file read from a plain file on a path without links; absent only when it has no entry."""
    try:
        _check_entry(path)
        entry = path.lstat()
        data = path.read_bytes() if stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1 else None
    except FileNotFoundError:
        if optional:
            return _MISSING
    except (OSError, ValueError):
        pass
    else:
        if data is not None:
            return data if raw else _decode(data, place)
    raise DecisionRefused("DECISION_UNREADABLE", place)


_MISSING = object()


def _attempt(read, *args, **kwargs) -> tuple[object, str | None]:
    """The value of `read`, or the code of its refusal."""
    try:
        return read(*args, **kwargs), None
    except DecisionRefused as error:
        return None, error.code
    except RecursionError:
        return None, "DECISION_INVALID"


def _discard(staged: Sequence[tuple[Path, Path, str]]) -> bool:
    removed = True
    for temporary, _, _ in staged:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            removed = False
    return removed


def _write(
    writes: Sequence[tuple[Path, dict, str]], check: Callable[[Mapping[str, bytes]], None] = lambda done: None
) -> None:
    """Prepare every record beside its file, then replace the files in order.

    `check` runs before each replace with the bytes already replaced, by place.
    """
    staged, data, done = [], {}, {}
    place = ""
    try:
        for path, record, place in writes:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
                staged.append((Path(temporary.name), path, place))
                data[place] = _json(record)
                temporary.write(data[place])
                temporary.flush()
                os.fsync(temporary.fileno())
        while staged:
            check(done)
            temporary, path, place = staged[0]
            os.replace(temporary, path)
            done[place] = data[place]
            del staged[0]
        return
    except OSError:
        pass
    except BaseException:
        _discard(staged)
        raise
    if not _discard(staged):
        place = f"{place} staging cleanup"
    raise DecisionRefused("DECISION_UNWRITABLE", place)


def write_record(
    path: Path, record: dict, place: str, check: Callable[[Mapping[str, bytes]], None] = lambda done: None
) -> None:
    _write(((path, record, place),), check)


@dataclass(frozen=True, repr=False)
class StoreView:
    """A store record as read; its numbers are verified only when the pair replays."""

    export_number: object
    policy_revision: object
    history: tuple

    @property
    def held(self) -> frozenset[str]:
        return held_ids(self.history)


@dataclass(frozen=True, repr=False)
class Inspection:
    """The pair as the command's gate sees it."""

    state: str  # "OK", "DIFFERS" or "BLOCKED"
    reason: str | None = None  # of "BLOCKED": "APPROVAL_REQUIRED", "record" or "marker"
    store: StoreView | None = None
    marker: tuple[int, int] | None = None
    files: tuple[bytes | None, bytes | None] = (None, None)  # the store and marker bytes judged here
    unusable: bool = False  # the store was read, and its history does not replay


@dataclass(frozen=True, repr=False)
class PolicyInput:
    inventory: Inventory
    selection: Selection
    rule_revision: int
    rule_data: bytes


@dataclass(frozen=True, repr=False, eq=False)
class _PrivateGrades(Mapping[str, str]):
    values_by_id: Mapping[str, str]

    def __getitem__(self, key: str) -> str:
        return self.values_by_id[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.values_by_id)

    def __len__(self) -> int:
        return len(self.values_by_id)


@dataclass(frozen=True)
class DecisionResult:
    export_number: int
    policy_revision: int
    items: tuple[Item, ...] = field(repr=False)
    effective_grades: Mapping[str, str] = field(repr=False)
    withdrawn_ids: frozenset[str] = field(repr=False)
    refused_ids: frozenset[str] = field(repr=False)
    withheld: tuple[Withheld, ...] = field(repr=False)
    history: tuple = field(default=(), repr=False)
    files: tuple[bytes, ...] = field(default=(), repr=False)  # the store and marker bytes a reservation wrote

    def check_candidate_set(self, candidate_ids: Sequence[str]) -> None:
        if self.refused_ids.intersection(candidate_ids):
            raise DecisionRefused("CANDIDATE_REFUSED", "candidate set")


@dataclass(frozen=True, repr=False)
class _Rules:
    revision: int
    data: bytes
    grades: GradeRules

    def binding(self) -> dict:
        return {"revision": self.revision, "digest": _digest(self.data)}


def _rules(revision: object, data: bytes) -> _Rules:
    number = _counter(revision, "rule revision")
    try:
        return _Rules(number, data, parse_grade_rules(data))
    except SelectionRefused:
        pass
    raise _invalid("rules")


@dataclass(frozen=True, repr=False)
class _Fact:
    grade: str | None
    candidate: bool

    def record(self) -> dict:
        return {"grade": self.grade, "candidate": self.candidate}


@dataclass(frozen=True, repr=False)
class _Decision:
    grade: str
    withdrawn: bool

    def record(self) -> dict:
        return {"grade": self.grade, "withdrawn": self.withdrawn}


@dataclass(frozen=True, repr=False)
class _Policy:
    rules: _Rules
    facts: dict[str, _Fact]
    decisions: dict[str, _Decision]

    def fact(self, ident: str, *, stored: bool = False) -> dict:
        inventory = self.facts.get(ident, _Fact(None, False))
        decision = self.decisions.get(ident)
        ranks = self.rules.grades.rank
        if decision is not None and decision.grade not in ranks:
            raise _invalid("stored grade")
        inventory_grade = inventory.grade if inventory.grade in ranks else None
        if decision is None:
            grade = inventory_grade
        elif stored or inventory_grade is None:
            grade = decision.grade
        else:
            grade = max((decision.grade, inventory_grade), key=ranks.__getitem__)
        withdrawn = decision is not None and decision.withdrawn
        return {
            "grade": grade,
            "withdrawn": withdrawn,
            "eligible": not withdrawn and grade in self.rules.grades.eligible
            and (stored or inventory.candidate),
        }


def _policy_input(policy: PolicyInput) -> _Policy:
    rules = _rules(policy.rule_revision, policy.rule_data)
    inventory, selection = policy.inventory, policy.selection
    if not inventory.synthetic or not selection.synthetic or inventory.commit != selection.commit:
        raise _invalid("policy input")
    candidate_ids = {item.id for item in selection.items}
    facts = {
        item.id: _Fact(
            item.grade,
            item.id in candidate_ids and item.confirmed and item.grade in rules.grades.eligible,
        )
        for item in inventory.items
    }
    if not candidate_ids <= facts.keys():
        raise _invalid("candidate set")
    return _Policy(rules, facts, {})


def _approval_records(records: Sequence[bytes]) -> set[bytes]:
    approved = set()
    for number, data in enumerate(records, 1):
        place = f"approval {number}"
        row = _record(
            _decode(data, place),
            "approval_version id policy_revision previous proposed previous_rule proposed_rule",
            place,
        )
        if row["approval_version"] != "ha-1":
            raise _invalid(place)
        _name(row["id"], place)
        _counter(row["policy_revision"], place)
        for key in ("previous", "proposed"):
            decision = _record(row[key], "grade withdrawn eligible", place)
            if decision["grade"] is not None:
                _name(decision["grade"], place)
            _flag(decision["withdrawn"], place)
            _flag(decision["eligible"], place)
        for key in ("previous_rule", "proposed_rule"):
            binding = _record(row[key], "revision digest", place)
            _counter(binding["revision"], place)
            if not _DIGEST.fullmatch(_name(binding["digest"], place)):
                raise _invalid(place)
        approved.add(_json(row))
    return approved


def _relaxes(before: dict, after: dict, old: _Rules, new: _Rules) -> bool:
    if after["withdrawn"]:
        return False
    previous_rank = old.grades.rank.get(before["grade"])
    proposed_rank = new.grades.rank.get(after["grade"])
    return (
        before["withdrawn"]
        or (after["eligible"] and not before["eligible"])
        or (previous_rank is not None and proposed_rank is not None and proposed_rank < previous_rank)
    )


def _transition(
    previous: _Policy, proposed: _Policy, current_ids: Set[str], revision: int,
    approved: set[bytes], changed: str | None,
) -> bool:
    old, new = previous.rules, proposed.rules
    if new.revision < old.revision or (new.revision == old.revision and old.data != new.data):
        raise _invalid("rule binding")
    old_binding, new_binding = old.binding(), new.binding()
    rules_changed = old_binding != new_binding
    original_relaxed = (
        old.grades.equal_original == "withhold" and new.grades.equal_original == "allow_if_audited"
    )
    newly_eligible = new.grades.eligible - old.grades.eligible
    approved_grades: set[str] = set()
    original_approved = False
    relaxed = False
    known_ids = previous.facts.keys() | proposed.decisions.keys()
    affected_ids = known_ids | current_ids if newly_eligible or original_relaxed else known_ids
    for ident in affected_ids:
        before, after = previous.fact(ident), proposed.fact(ident)
        transitions = []
        relaxed_grades = (
            newly_eligible.intersection((after["grade"], proposed.facts[ident].grade))
            if newly_eligible and after["eligible"] else frozenset()
        )
        original_allowed = after["eligible"] and original_relaxed
        if relaxed_grades or original_allowed or (ident in known_ids and _relaxes(before, after, old, new)):
            transitions.append((before, after))
        if ident == changed or (rules_changed and ident in previous.decisions):
            before, after = previous.fact(ident, stored=True), proposed.fact(ident, stored=True)
            if _relaxes(before, after, old, new):
                transitions.append((before, after))
        for before, after in transitions:
            expected = {
                "approval_version": "ha-1", "id": ident, "policy_revision": revision,
                "previous": before, "proposed": after,
                "previous_rule": old_binding, "proposed_rule": new_binding,
            }
            if _json(expected) not in approved:
                raise DecisionRefused("APPROVAL_REQUIRED", "policy transition")
            relaxed = True
        if ident in current_ids:
            approved_grades.update(relaxed_grades)
            original_approved |= original_allowed
    # Item-scoped approvals can bind a rule relaxation only through affected current items.
    if newly_eligible - approved_grades or (original_relaxed and not original_approved):
        raise DecisionRefused("APPROVAL_REQUIRED", "policy transition")
    return relaxed


@dataclass(frozen=True, repr=False)
class _State:
    export_number: int
    revision: int
    history: tuple[dict, ...]
    policy: _Policy | None

    def history_digest(self) -> str:
        return _digest(_json(self.history))

    def marker(self) -> dict:
        marker = {
            "marker_version": "hw-1",
            "export_number": self.export_number,
            "policy_revision": self.revision,
        }
        if self.history:
            marker["history_digest"] = self.history_digest()
        return marker

    def store(self) -> dict:
        return {
            "store_version": "hd-1", "export_number": self.export_number,
            "policy_revision": self.revision, "history": self.history,
        }


def _propose(
    previous: _Policy | None, incoming: _Policy, change: tuple[str, _Decision] | None
) -> _Policy:
    prior_facts = previous.facts if previous else {}
    prior_decisions = previous.decisions if previous else {}
    decisions = dict(prior_decisions)
    if change is not None:
        ident, decision = change
        if ident not in incoming.facts or decision.grade not in incoming.rules.grades.rank:
            raise _invalid("decision item or grade")
        decisions[ident] = decision
    return _Policy(incoming.rules, prior_facts | incoming.facts, decisions)


def _prior_policy(previous: _Policy | None, incoming: _Policy, changed: str | None) -> _Policy:
    if previous is None:
        return incoming
    if changed is not None and changed in incoming.facts and changed not in previous.facts:
        return replace(previous, facts=previous.facts | {changed: incoming.facts[changed]})
    return previous


def _event(
    incoming: _Policy, change: tuple[str, _Decision] | None, *, reservation: bool = False
) -> dict:
    return {
        "event_version": "he-1",
        "reservation": reservation,
        "rule_revision": incoming.rules.revision,
        "rule_data": incoming.rules.data.hex(),
        "inventory": {ident: fact.record() for ident, fact in incoming.facts.items()},
        "decision": None if change is None else {"id": change[0], **change[1].record()},
    }


def _parse_event(raw: object, index: int) -> tuple[_Policy, tuple[str, _Decision] | None, bool]:
    place = f"history event {index}"
    keys = "event_version rule_revision rule_data inventory decision reservation"
    if isinstance(raw, dict) and "revision" in raw:  # judged by the replay, which knows the revision before
        keys += " revision"
    row = _record(raw, keys, place)
    if row["event_version"] != "he-1" or not isinstance(row["inventory"], dict):
        raise _invalid(place)
    encoded = _name(row["rule_data"], place)
    try:
        data = bytes.fromhex(encoded)
    except ValueError:
        data = b""
    if data.hex() != encoded:
        raise _invalid(place)
    rules = _rules(row["rule_revision"], data)
    facts = {}
    for ident, value in row["inventory"].items():
        fact = _record(value, "grade candidate", place)
        grade = fact["grade"]
        if grade is not None:
            _name(grade, place)
        candidate = _flag(fact["candidate"], place)
        if candidate and grade not in rules.grades.eligible:
            raise _invalid(place)
        facts[_name(ident, place)] = _Fact(grade, candidate)
    change = None
    if row["decision"] is not None:
        decision = _record(row["decision"], "id grade withdrawn", place)
        change = (
            _name(decision["id"], place),
            _Decision(_name(decision["grade"], place), _flag(decision["withdrawn"], place)),
        )
    reservation = _flag(row["reservation"], place)
    if reservation and change is not None:
        raise _invalid(place)
    return _Policy(rules, facts, {}), change, reservation


def confirms(pair: Inspection, export_number: int, policy_revision: int, digest: str) -> bool:
    """Whether a person named the marker's numbers and the digest of the store history that a repair adopts."""
    return (pair.state != "BLOCKED" and pair.marker == (export_number, policy_revision)
            and history_digest(pair.store.history) == digest)


def _replay(raw: object, approved: set[bytes]) -> _State:
    place = "store"
    row = _record(raw, "store_version export_number policy_revision history", place)
    if row["store_version"] != "hd-1" or not isinstance(row["history"], list):
        raise _invalid(place)
    number = _number(row["export_number"], place)
    history = row["history"]
    previous = None
    revision = 0
    for index, event in enumerate(history, 1):
        incoming, change, reservation = _parse_event(event, index)
        changed = change[0] if change else None
        prior = _prior_policy(previous, incoming, changed)
        proposed = _propose(previous, incoming, change)
        relaxed = _transition(prior, proposed, incoming.facts.keys(), revision, approved, changed)
        if reservation and relaxed:
            raise _invalid(f"history event {index}")
        if "revision" not in event:
            revision += not reservation
        else:  # the one event of a repair states the revision that it reaches
            stated = _number(event["revision"], f"history event {index}")
            if change or reservation or stated <= revision:
                raise _invalid(f"history event {index}")
            revision = stated
        previous = proposed
    if _number(row["policy_revision"], place) != revision:
        raise _invalid("store policy revision")
    return _State(number, revision, tuple(history), previous)


def _marker_numbers(value: object) -> tuple[int, int] | None:
    """Export number and policy revision of a well-formed marker, whatever store it belongs to."""
    fields = {"marker_version", "export_number", "policy_revision"}
    if not isinstance(value, dict) or value.keys() - {"history_digest"} != fields or value["marker_version"] != "hw-1":
        return None
    numbers = (value["export_number"], value["policy_revision"])
    if any(type(number) is not int or not 0 <= number <= COUNTER_LIMIT for number in numbers):
        return None
    if "history_digest" not in value:  # only the virgin marker has none
        return numbers if numbers == (0, 0) else None
    return numbers if is_digest(value["history_digest"]) else None


def _check_marker(value: object, state: _State) -> None:
    fields = "marker_version export_number policy_revision"
    if state.history:
        fields += " history_digest"
    row = _record(value, fields, "marker")
    _counter(row["export_number"], "marker export number")
    _counter(row["policy_revision"], "marker policy revision")
    if row != state.marker():
        raise DecisionRefused("DECISION_MISMATCH", "store and marker")


def _result(state: _State, policy: _Policy, selection: Selection) -> DecisionResult:
    refused = {row.id for row in selection.withheld}
    facts = {ident: policy.fact(ident) for ident in policy.facts}
    items = tuple(item for item in selection.items if item.id not in refused and facts[item.id]["eligible"])
    refused.update(item.id for item in selection.items if not facts[item.id]["eligible"])
    withdrawn = frozenset(ident for ident, fact in facts.items() if fact["withdrawn"])
    grades = {ident: fact["grade"] for ident, fact in facts.items() if fact["grade"] is not None}
    return DecisionResult(
        state.export_number, state.revision, items, _PrivateGrades(MappingProxyType(grades)),
        withdrawn, frozenset(refused) | withdrawn, selection.withheld, state.history,
    )


def _policy_changed(previous: _Policy, proposed: _Policy) -> bool:
    return (
        previous.rules.binding() != proposed.rules.binding()
        or previous.facts != proposed.facts
        or previous.decisions != proposed.decisions
    )


def _locking(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self.locked():
            return method(self, *args, **kwargs)

    return locked


@dataclass(frozen=True)
class DecisionStore:
    """A single-writer store and its independently retained high-water marker."""

    store_path: Path = field(repr=False)
    marker_path: Path = field(repr=False)
    _holding: list[int] = field(default_factory=list, init=False, repr=False, compare=False)

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the locks of both state folders; the owning thread may re-enter, any other holder is busy."""
        if get_ident() in self._holding:
            yield
            return
        with ExitStack() as locks:
            refused = None
            try:
                for root in sorted({self.store_path.parent, self.marker_path.parent}):
                    locks.enter_context(RootLock(root))
            except ValueError as error:
                refused = "DECISION_BUSY" if str(error) == "ROOT_BUSY" else "DECISION_UNREADABLE"
            except OSError:
                refused = "DECISION_UNREADABLE"
            if refused:
                raise DecisionRefused(refused, "state lock")
            self._holding.append(get_ident())
            try:
                yield
            finally:
                self._holding.clear()

    def _files(self) -> tuple[bytes | None, bytes | None]:
        """The store and marker bytes, None for one that cannot be read."""
        return (_attempt(_read, self.store_path, "store", raw=True)[0],
                _attempt(_read, self.marker_path, "marker", raw=True)[0])

    def _distinct(self) -> bool:
        return _attempt(self._check_distinct)[1] is None

    def _check_distinct(self) -> None:
        try:
            same = self.store_path.resolve() == self.marker_path.resolve()
        except (OSError, RuntimeError):
            same = True
        if same:
            raise _invalid("store and marker paths")

    def _read_store(self, approved: set[bytes], data: bytes | None = None) -> tuple[_State, bytes]:
        """The replayed store and the bytes it came from, read now unless given."""
        self._check_distinct()
        if data is None:
            data = _read(self.store_path, "store", raw=True)
        return _replay(_decode(data, "store"), approved), data

    def _load(
        self, approved: set[bytes], accepted: Inspection | None = None
    ) -> tuple[_State, tuple[bytes, bytes]]:
        """The verified state and the bytes it came from; with `accepted`, judged OK, only its bytes."""
        if accepted is None:
            state, store = self._read_store(approved)
            marker = _read(self.marker_path, "marker", raw=True)
        else:
            for data, place in zip(accepted.files, ("store", "marker"), strict=True):
                if data is None:
                    raise DecisionRefused("DECISION_UNREADABLE", place)
            store, marker = accepted.files
            state, _ = self._read_store(approved, store)
        _check_marker(_decode(marker, "marker"), state)
        return state, (store, marker)

    def _compare(self, loaded: tuple[bytes, bytes | None], done: Mapping[str, bytes]) -> None:
        """Refuse unless both files hold `loaded` with `done` replaced; a None marker was absent."""
        paths = (self.store_path, self.marker_path)
        for path, place, expected in zip(paths, ("store", "marker"), loaded, strict=True):
            expected = done.get(place, expected)
            current = _read(path, place, optional=expected is None, raw=True)
            if current != (_MISSING if expected is None else expected):
                raise DecisionRefused("DECISION_MISMATCH", "loaded pair")

    def _commit(self, loaded: tuple[bytes, bytes | None], *writes: tuple[Path, dict, str]) -> None:
        """Write decision records only while both files still hold `loaded`.

        Files offer no compare-and-swap, so a change between this check and the replace goes unseen.
        """
        _write(writes, partial(self._compare, loaded))

    @_locking
    def inspect(self, approvals: Sequence[bytes] | None = ()) -> Inspection:
        """Classify the pair without writing; `None` approvals could not be read. Bad content never raises."""
        return self._judge(approvals)

    def inspect_unlocked(self, approvals: Sequence[bytes] | None = ()) -> Inspection:
        """For a pair whose state lock cannot be taken: what can be read of it, and never better than blocked."""
        seen = self._judge(approvals)
        reason = seen.reason if seen.state == "BLOCKED" else "record"
        return replace(seen, state="BLOCKED", reason=reason, unusable=False)

    def _judge(self, approvals: Sequence[bytes] | None) -> Inspection:
        files = self._files()
        raw, value = (None if data is None else _attempt(_decode, data, "pair")[0] for data in files)
        view = None
        if isinstance(raw, dict) and isinstance(raw.get("history"), list):
            view = StoreView(raw.get("export_number"), raw.get("policy_revision"), tuple(raw["history"]))
        marker = _marker_numbers(value)
        approved, unapproved = _attempt(_approval_records, () if approvals is None else approvals)
        reason, unusable = None, False
        if view is None:
            reason = "record"
        elif approvals is None or unapproved:
            reason = "APPROVAL_REQUIRED"
        else:
            state, refused = _attempt(self._check_distinct)
            if not refused:
                state, refused = _attempt(_replay, raw, approved)
            if refused:
                reason = "APPROVAL_REQUIRED" if refused == "APPROVAL_REQUIRED" else "record"
                unusable = state is None and reason == "record" and self._distinct()
        if reason is None and marker is None:
            reason = "marker"
        if reason is not None:
            return Inspection("BLOCKED", reason, view, marker, files, unusable)
        _, differs = _attempt(_check_marker, value, state)
        return Inspection("DIFFERS" if differs else "OK", None, view, marker, files)

    def _persist(self, state: _State, check: Callable[[Mapping[str, bytes]], None]) -> tuple[bytes, bytes]:
        store, marker = state.store(), state.marker()
        _write(((self.marker_path, marker, "marker"), (self.store_path, store, "store")), check)
        return _json(store), _json(marker)

    @staticmethod
    def _evaluate(state: _State, incoming: _Policy, approved: set[bytes]) -> _Policy:
        proposed = _propose(state.policy, incoming, None)
        prior = state.policy or incoming
        if _transition(prior, proposed, incoming.facts.keys(), state.revision, approved, None):
            raise DecisionRefused("POLICY_UPDATE_REQUIRED", "policy transition")
        return proposed

    def evaluate(self, policy: PolicyInput, *, approvals: Sequence[bytes] = ()) -> DecisionResult:
        approved = _approval_records(approvals)
        state, _ = self._load(approved)
        effective = self._evaluate(state, _policy_input(policy), approved)
        return _result(state, effective, policy.selection)

    @_locking
    def reserve_export(
        self, policy: PolicyInput, export_number: int, *, approvals: Sequence[bytes] = (),
        accepted: Inspection | None = None, check: Callable[[Mapping[str, bytes]], None] | None = None,
    ) -> DecisionResult:
        approved = _approval_records(approvals)
        state, loaded = self._load(approved, accepted)
        check = check or partial(self._compare, loaded)
        refused = None
        try:
            number = _number(export_number, "requested export number")
            if number <= state.export_number:
                raise DecisionRefused("EXPORT_NUMBER_NOT_INCREASING", "requested export number")
            incoming = _policy_input(policy)
            effective = self._evaluate(state, incoming, approved)
        except DecisionRefused as error:
            refused = error
        if refused:
            check({})  # a pair changed meanwhile is the answer, not what it made us refuse
            raise refused
        history = state.history
        if state.policy is None or _policy_changed(state.policy, effective):
            history = (*history, _event(incoming, None, reservation=True))
        reserved = replace(state, export_number=number, history=history, policy=effective)
        files = self._persist(reserved, check)
        return replace(_result(reserved, effective, policy.selection), files=files)

    def _update(
        self, policy: PolicyInput, change: tuple[str, _Decision] | None, approvals: Sequence[bytes]
    ) -> None:
        approved = _approval_records(approvals)
        state, loaded = self._load(approved)
        incoming = _policy_input(policy)
        changed = change[0] if change else None
        prior = _prior_policy(state.policy, incoming, changed)
        if change is not None:
            ident, decision = change
            if (
                state.policy is not None and ident in incoming.facts
                and state.policy.decisions.get(ident) == decision
            ):
                self._evaluate(state, incoming, approved)
                return
        proposed = _propose(state.policy, incoming, change)
        _transition(prior, proposed, incoming.facts.keys(), state.revision, approved, changed)
        if state.policy is not None and not _policy_changed(state.policy, proposed):
            return
        self._persist(replace(
            state, revision=state.revision + 1, history=(*state.history, _event(incoming, change)),
            policy=proposed,
        ), partial(self._compare, loaded))

    @_locking
    def set_decision(
        self, policy: PolicyInput, ident: str, *, grade: str, withdrawn: bool = False,
        approvals: Sequence[bytes] = (),
    ) -> None:
        decision = _Decision(_name(grade, "decision grade"), _flag(withdrawn, "decision withdrawal"))
        self._update(policy, (_name(ident, "decision item"), decision), approvals)

    @_locking
    def record_policy(self, policy: PolicyInput, *, approvals: Sequence[bytes] = ()) -> None:
        self._update(policy, None, approvals)

    def _append(
        self, state: _State, number: int, event: dict, approved: set[bytes],
        check: Callable[[Mapping[str, bytes]], None],
    ) -> Inspection:
        """Replay the whole new history, then persist it; returns the pair as written."""
        raw = {
            "store_version": "hd-1", "export_number": number,
            "policy_revision": event.get("revision", state.revision + 1), "history": [*state.history, event],
        }
        written, refused = _attempt(_replay, raw, approved)
        if refused:
            raise DecisionRefused(refused, "new history")
        files = self._persist(written, check)
        return Inspection(
            "OK", store=StoreView(number, written.revision, written.history),
            marker=(number, written.revision), files=files,
        )

    @_locking
    def withdraw(
        self, ident: str, fallback_rules: Callable[[], tuple[int, bytes]], *, approvals: Sequence[bytes] = (),
        accepted: Inspection | None = None, check: Callable[[Mapping[str, bytes]], None] | None = None,
    ) -> Inspection:
        """Record a withdrawal from the stored facts alone: no inventory and no reservation.

        The rules are the latest in the history, else `fallback_rules`. An ID without a ranked grade
        gets the strictest.
        """
        approved = _approval_records(approvals)
        state, loaded = self._load(approved, accepted)
        rules = state.policy.rules if state.policy else _rules(*fallback_rules())
        ranks = rules.grades.rank
        grade = state.policy.fact(ident, stored=True)["grade"] if state.policy else None
        if grade not in ranks:
            grade = max(ranks, key=ranks.__getitem__)
        incoming = _Policy(rules, {_name(ident, "decision item"): _Fact(grade, False)}, {})
        event = _event(incoming, (ident, _Decision(grade, True)))
        try:
            return self._append(
                state, state.export_number, event, approved, check or partial(self._compare, loaded))
        except DecisionRefused as error:
            if error.detail != "new history":
                raise
        raise DecisionRefused("WITHDRAWAL_REFUSED", "new history")

    @_locking
    def adopt(
        self, export_number: int, policy_revision: int, digest: str, floor: tuple[int, int],
        fallback_rules: Callable[[], tuple[int, bytes]], *, approvals: Sequence[bytes] = (),
        accepted: Inspection | None = None, check: Callable[[Mapping[str, bytes]], None] | None = None,
    ) -> Inspection:
        """Make the confirmed store history the pair again, under numbers never used before.

        `export_number` and `policy_revision` must be the marker's and `digest` the store history's.
        `floor` holds the export number and policy revision of the last accepted run.
        """
        approved = _approval_records(approvals)
        pair = accepted or self.inspect(approvals)
        if not confirms(pair, export_number, policy_revision, digest):
            raise DecisionRefused("CONFIRMATION_MISMATCH", "recovery coordinates")
        state, store = self._read_store(approved, pair.files[0])
        number = max(export_number, state.export_number, floor[0])
        revision = max(policy_revision, state.revision, floor[1]) + 1
        rules = state.policy.rules if state.policy else _rules(*fallback_rules())
        if revision > COUNTER_LIMIT:
            raise DecisionRefused("REVISION_EXHAUSTED", "policy revision")
        event = {**_event(_Policy(rules, {}, {}), None), "revision": revision}
        return self._append(state, number, event, approved, check or partial(self._compare, (store, pair.files[1])))

    @_locking
    def confirm_restore(
        self, policy: PolicyInput, *, export_number: int, policy_revision: int | None = None,
        history_digest: str | None = None, approvals: Sequence[bytes] = (),
    ) -> None:
        """Recreate a lost marker using coordinates and a history digest retained independently."""
        approved = _approval_records(approvals)
        state, store = self._read_store(approved)
        number = _number(export_number, "confirmed export number")
        revision = _number(policy_revision, "confirmed policy revision")
        marker = _read(self.marker_path, "marker", optional=True, raw=True)
        loaded = (store, None if marker is _MISSING else marker)
        if revision != state.revision or number < state.export_number:
            raise DecisionRefused("CONFIRMATION_MISMATCH", "recovery coordinates")
        if marker is _MISSING and number != state.export_number:
            raise DecisionRefused("CONFIRMATION_MISMATCH", "recovery coordinates")
        if (marker is _MISSING or history_digest is not None) and history_digest != state.history_digest():
            raise DecisionRefused("CONFIRMATION_MISMATCH", "recovery history")
        confirmed = replace(state, export_number=number)
        if marker is not _MISSING:
            _check_marker(_decode(marker, "marker"), confirmed)
        self._evaluate(confirmed, _policy_input(policy), approved)
        if marker is _MISSING:
            self._commit(loaded, (self.marker_path, confirmed.marker(), "marker"))
        elif number != state.export_number:
            self._commit(loaded, (self.store_path, confirmed.store(), "store"))
