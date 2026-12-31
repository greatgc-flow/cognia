"""The publication journal of a Hermes export and the gate it sets before any write."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from cognia.application import hermes_link_decisions as decisions
from cognia.application.hermes_link_source import strict_json

_VERSION = "hj-1"
READ_LIMIT = 16_777_216  # the largest journal a run reads


@dataclass(frozen=True)
class Floor:
    """The pair of the last accepted run."""

    export_number: int
    policy_revision: int
    history_length: int
    history_digest: str

    @classmethod
    def of(cls, pair: decisions.StoreView) -> Floor:
        return cls(pair.export_number, pair.policy_revision, len(pair.history),
                   decisions.history_digest(pair.history))

    def extended_by(self, history: tuple) -> bool:
        length = self.history_length
        return len(history) >= length and decisions.history_digest(history[:length]) == self.history_digest


def retirement(pair: decisions.Inspection, journal: Journal | str) -> frozenset[str]:
    """IDs that the serving folder must not keep after this run's gate, whatever the gate said.

    What the journal had accepted is left out only for a history that replays and extends its floor.
    """
    held = pair.store.held if pair.store else frozenset()
    if not isinstance(journal, Journal):
        return held
    replayed = pair.state != "BLOCKED" or pair.reason == "marker"
    trusted = replayed and journal.floor.extended_by(pair.store.history)
    return held | journal.pending | journal.seen | (frozenset() if trusted else journal.held)


@dataclass(frozen=True, repr=False)
class Journal:
    floor: Floor
    held: frozenset[str] = frozenset()
    seen: frozenset[str] = frozenset()
    pending: frozenset[str] = frozenset()

    def record(self) -> dict:
        return {"journal_version": _VERSION, "floor": vars(self.floor),
                **{name: sorted(getattr(self, name)) for name in ("held", "seen", "pending")}}


def parse(data: bytes) -> Journal | None:
    """The journal in `data`, or None when it is not exactly the canonical record."""
    try:
        row = strict_json(data)
        floor = Floor(**row["floor"])
        ids = {name: row[name] for name in ("held", "seen", "pending")}
        counters = (floor.export_number, floor.policy_revision, floor.history_length)
        if (row["journal_version"] != _VERSION
                or any(type(number) is not int or not 0 <= number <= decisions.COUNTER_LIMIT for number in counters)
                or floor.policy_revision > floor.history_length  # each revision is one event
                or not decisions.is_digest(floor.history_digest)
                or any(not isinstance(values, list) or not all(map(decisions.is_id, values))
                       or values != sorted(set(values)) for values in ids.values())):
            return None
        journal = Journal(floor, **{name: frozenset(values) for name, values in ids.items()})
        return journal if decisions.canonical(journal.record()) == data else None
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


def write(
    path: Path, journal: Journal, check: Callable[[Mapping[str, bytes]], None] = lambda done: None
) -> bool:
    """Replace the journal atomically; False when the write was refused.

    A record that would not be read back as this journal is refused, so the old one stays.
    """
    data = decisions.canonical(journal.record())
    if len(data) > READ_LIMIT or parse(data) != journal:
        return False
    try:
        decisions.write_record(path, journal.record(), "journal", check)
    except decisions.DecisionRefused:
        return False
    return True


@dataclass(frozen=True)
class Refusal:
    code: str
    way_out: str
    detail: str | None = None


_BLOCKED = ("Restore access, pass the required approvals, or put the marker and store back from their copies. "
            "Never write a marker by hand.")
_REPAIR = "run --repair E:R:D with the numbers and the digest of the marker line"
EMPTY_STORE = ('write {"store_version":"hd-1","export_number":0,"policy_revision":0,"history":[]} as the store, '
               f"keep the marker, run again, then {_REPAIR} that run prints, and enter lost decisions again")
_NO_COPY = f" With no good copy of the store, set aside what is there, then {EMPTY_STORE}."
_DIFFERS = f"Put back a store and marker that were written together, or {_REPAIR}."
_LOST = "decisions written on the set-aside pair are lost, so repeat its withdrawals."
_ROLLBACK = ("The store or marker is older than an accepted run, or records less than a refused run saw withdrawn. "
             f"Put the newer pair back; {_LOST} Or {_REPAIR}.")
_NO_REBUILD = f"Put the journal of this publication back, or {_REPAIR}."
CONFIRMATION = f"A confirmed value differs from the marker line. Check the numbers, then {_REPAIR}."
NOT_STORED = "The withdrawal request is not stored. Repeat it once this is resolved."
UNKNOWN = "An ID is in neither the store history nor the journal, so none was stored. Check the IDs and run again."
NOTHING_TO_REPAIR = "Run the ordinary command; it records what is still pending."
_UNSTORED = "Restore write access to the store and marker folders."
_TOO_FAR = "A repair would have to catch up more policy revisions than it can"
_STORE_BEHIND = (f"{_TOO_FAR}. Keep the publication journal. Put back a store and marker that were written together, "
                 f"at or near the journal's floor; {_LOST} Then run again.")
_MARKER_AHEAD = (f"{_TOO_FAR}, as the marker is too far ahead of the store. Restore the marker copy that belongs to "
                 "the present store, then run the ordinary command, and in that run repeat every withdrawal made after "
                 "this store was written.")
INPUTS = "Correct the argument or file that this run read, or put it back from its copy, then run again."
_UNREADABLE = ("Restore access to the publication journal and keep it where it is. If access cannot make it "
               f"readable, keep it under another name and {_REPAIR}.")
UNWRITABLE = "Restore write access to the publication folder and run again."
NOT_UPDATED = ("The publication journal could not be updated. "
               "Restore access to it before anything is put back.")
CHANGED = "The store, marker or journal changed during the run. Check that nothing else writes them, then run again."


def gate(pair: decisions.Inspection, journal: Journal | str, *, published: bool) -> Refusal | None:
    """The first refusal for the pair and the journal, or None when the run may write.

    `journal` is a `Journal` or one of "ABSENT", "UNREADABLE" and "DAMAGED". `published` says that the
    serving or retired folder exists; it matters only for an absent journal.
    """
    if pair.state == "BLOCKED":
        if pair.reason == "APPROVAL_REQUIRED":
            return Refusal(pair.reason, _BLOCKED)
        way_out = _BLOCKED + _NO_COPY if pair.store is None or pair.unusable else _BLOCKED
        return Refusal("RESTORE_UNCONFIRMED", way_out, pair.reason)
    if journal == "UNREADABLE":
        return Refusal("JOURNAL_UNREADABLE", _UNREADABLE)
    if pair.state == "DIFFERS":
        return Refusal("RESTORE_UNCONFIRMED", _DIFFERS, "differs")
    if journal == "DAMAGED":
        return Refusal("JOURNAL_INVALID", _NO_REBUILD)
    store = pair.store
    if journal == "ABSENT":
        virgin = store.export_number == 0 and not any(event["reservation"] for event in store.history)
        return None if virgin and not published else Refusal("JOURNAL_MISSING", _NO_REBUILD)
    if (store.export_number < journal.floor.export_number or not journal.floor.extended_by(store.history)
            or journal.seen - store.held - _recorded(journal.floor, store)):
        return Refusal("RESTORE_UNCONFIRMED", _ROLLBACK, "rollback")
    return None


def too_far(store: decisions.StoreView, journal: Journal | str) -> str:
    """The way out of a catch-up that is too large, by what drives it: the journal floor or only the marker."""
    behind = isinstance(journal, Journal) and store.policy_revision < journal.floor.policy_revision
    return _STORE_BEHIND if behind else _MARKER_AHEAD


def unstored(pair: decisions.Inspection, journal: Journal | str) -> str:
    """The way out of a refused pair write, from what is on disk now: whole, or cut between the two files."""
    refusal = gate(pair, journal, published=False)
    return f"{_UNSTORED} {'Then run again.' if refusal is None else refusal.way_out}"


def _recorded(floor: Floor, pair: decisions.StoreView) -> set[str]:
    """IDs that a history extending `floor` has withdrawn or reinstated after it."""
    held_before = decisions.held_ids(pair.history[:floor.history_length])
    return {event["decision"]["id"] for event in pair.history[floor.history_length:] if event["decision"]
            and (event["decision"]["withdrawn"] or event["decision"]["id"] in held_before)}


def _named(history: tuple) -> set[str]:
    """Every ID that a replayed history speaks of."""
    return {ident for event in history
            for ident in (*event["inventory"], *([event["decision"]["id"]] if event["decision"] else ()))}


def accept(
    journal: Journal | None, pair: decisions.StoreView, repair: bool = False,
    requested: frozenset[str] = frozenset(),
) -> Journal:
    """The journal of a run that passed the gate or adopted the pair: the floor moves to it.

    Only a repair carries what a refused run saw, and what an accepted run held if the history left it.
    A request is stored whole, or not at all when the history and the journal do not know one of its IDs.
    """
    pending: frozenset[str] = frozenset()
    if journal is not None:
        pending = journal.pending
        extends = journal.floor.extended_by(pair.history)
        if extends:
            pending -= _recorded(journal.floor, pair)
        if repair:
            pending |= journal.seen | (frozenset() if extends else journal.held)
    if requested and requested <= _named(pair.history) | (journal.held | journal.pending if journal else set()):
        pending |= requested
    return Journal(Floor.of(pair), pair.held, pending=pending - pair.held)


def carry(journal: Journal, pair: decisions.StoreView) -> Journal:
    """What a repair writes before the pair: what a refused run saw becomes pending, so no cut loses it."""
    return replace(journal, pending=journal.pending | (journal.seen - pair.held))


def observe(journal: Journal, pair: decisions.StoreView) -> Journal:
    """The journal of a refused run: remember what a later history has withdrawn."""
    if len(pair.history) > journal.floor.history_length and journal.floor.extended_by(pair.history):
        return replace(journal, seen=journal.seen | pair.held)
    return journal
