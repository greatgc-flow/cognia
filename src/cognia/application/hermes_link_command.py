"""Build and install an audited export from a pinned invented source list."""

from __future__ import annotations

import os
import re
import secrets
import stat
from collections import Counter
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import NoReturn

from cognia.application import hermes_link_audit as audit, hermes_link_report as report
from cognia.application import hermes_link_publication as publication
from cognia.application.hermes_link_decisions import (
    COUNTER_LIMIT, DecisionRefused, DecisionStore, Inspection, PolicyInput, StoreView, confirms, history_digest,
)
from cognia.application.hermes_link_export import Export, write
from cognia.application.hermes_link_select import (
    Inventory, SelectionRefused, parse_grade_rules, parse_inventory, select,
)
from cognia.application.hermes_link_source import Form, SourceRefused, parse_forms, strict_json
from cognia.application.portable import RootLock
from cognia.retrieval.canon_snapshot import (
    Passage, SnapshotRefused, load_locator_rules, parse_allowlist, parse_snapshot, resolve_text,
)
from cognia.storage.registered_roots import _reserved_windows_parts, _windows_handle_path


_BYTE_LIMIT = publication.READ_LIMIT
_PART_TOTAL_LIMIT = 4 * _BYTE_LIMIT
_COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
_REF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT


@dataclass(frozen=True)
class _SourcePin:
    source: str
    layout: str
    commit: str


# The empty invented checkout control has no source parts. Further lists require a code review.
_CONTROL_COMMIT = "1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad"
_SAMPLES_COMMIT = "4743b774b80725387f0da86085b330949120fa14"
_SOURCE_PINS = MappingProxyType({
    report.sha256((f'{{"inventory_version":"si-1","commit":"{_CONTROL_COMMIT}",'
                   '"synthetic":true,"items":[]}\n').encode("ascii")):
        _SourcePin("invented-empty-control", "invented", _CONTROL_COMMIT),
    # Invented sample notes for the first-publication trial: the list, then its alias-only negative.
    "aff2b99a11da6cc712184c62b14e46d0b4b827e9103341e91485a645d1827291":
        _SourcePin("ceramic-samples", "invented", _SAMPLES_COMMIT),
    "0a0e0512b5e8000af0acaaecb2ba6c0bf4250433d3afb6040edb20562cabf70b":
        _SourcePin("ceramic-samples", "invented", _SAMPLES_COMMIT),
})

# Locations are relative to a registered instance of the invented layout.
_INVENTED_ROLES = MappingProxyType({
    "checkout": "checkout", "source_root": "checkout/notes", "source_list": "controls/source-list.json",
    "forms": "controls/forms.json", "grade_rules": "controls/grade-rules.json",
    "locator_rules": "controls/locator-rules.json", "store": "controls/store.json",
    "marker": "independent/marker.json", "publication_root": "publication", "publication": "publication/serving",
    "inventory": "controls/inventory.json",
})
_INVENTED_APPROVALS = ("controls/approval.json",)
_INVENTED_APPROVAL_FOLDER = "controls/approvals"
_INVENTED_EVIDENCE = "controls/evidence.json"
_WAIT_FOR_EXPORT = "Wait for the other run to end, then repeat the command."
_PUBLICATION_LOCK = "Make the lock file of the publication folder a plain file again."
_PUBLICATION_ACCESS = "Restore access to a plain lock file in the publication folder and run again."
_STATE_LOCK = "Restore access to the store and marker folders and run again."
_RESTART = "A session that observed withdrawal stays closed and must restart. Text already delivered cannot be recalled."
_NOTHING_SERVED = "Nothing is served now."
_UNRECORDABLE = f"The store cannot record a withdrawal. Keep a copy of the store, then {publication.EMPTY_STORE}."


def _registered_roots() -> tuple[Path, ...]:
    return (Path.home() / ".cognia" / "hermes-export",)


def _unwritten(number: int) -> str:
    """The way out of a failed write of the export that reserved `number`."""
    way = (f"then run again with an export number of at least {number + 1}." if number < COUNTER_LIMIT
           else "no higher export number exists.")
    return f"The export could not be written. Free space or restore write access at the publication folder, {way}"


class CommandRefused(Exception):
    def __init__(self, code: str, notes: tuple[str, ...] = ()) -> None:
        self.code = code
        self.notes = notes
        super().__init__(code)


@dataclass(frozen=True, repr=False)
class Request:
    checkout: Path
    source_root: Path
    source_list: Path
    forms: Path
    grade_rules: Path
    locator_rules: Path
    store: Path
    marker: Path
    publication_root: Path
    publication: Path
    inventory: Path
    rule_revision: int
    export_number: int | None = None
    approvals: tuple[Path, ...] = ()
    evidence: Path | None = None
    repair: tuple[int, int, str] | None = None  # the confirmed export number, policy revision and store digest
    withdraw: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    code: str
    exit_code: int = 0
    cleanup_failed: bool = False
    notes: tuple[str, ...] = ()


def _entry(path: Path) -> os.stat_result | None:
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & _REPARSE:
        raise CommandRefused("PATH_REFUSED")
    return entry


def _directory(path: Path) -> None:
    entry = _entry(path)
    if entry is None or not stat.S_ISDIR(entry.st_mode):
        raise CommandRefused("PATH_REFUSED")


def _lexical_absolute(path: Path) -> Path:
    components = path.parts[1:] if path.anchor else path.parts
    if (".." in components or (path.anchor and not path.is_absolute())
            or (os.name == "nt" and _reserved_windows_parts(list(components)))):
        raise CommandRefused("PATH_REFUSED")
    return path.absolute()


def _check_path(path: Path, *, allow_missing_parents: bool = False) -> None:
    for parent in reversed(path.parents):
        entry = _entry(parent)
        if entry is None and allow_missing_parents:
            break
        if entry is None or not stat.S_ISDIR(entry.st_mode):
            raise CommandRefused("PATH_REFUSED")
    _entry(path)
    if path.resolve(strict=False).parts != path.parts:
        raise CommandRefused("PATH_REFUSED")


def _regular(path: Path) -> os.stat_result | None:
    entry = _entry(path)
    if entry is not None and (not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1):
        raise CommandRefused("PATH_REFUSED")
    return entry


def _validate_layout(request: Request) -> Request:
    """Place every role lexically; only the publication folder is looked at before the gate."""
    paths = {role: _lexical_absolute(getattr(request, role)) for role in _INVENTED_ROLES}
    request = replace(request, **paths, approvals=tuple(map(_lexical_absolute, request.approvals)),
                      evidence=_lexical_absolute(request.evidence) if request.evidence is not None else None)
    root = request.checkout.parent
    if not any(root.parts == _lexical_absolute(registered).parts for registered in _registered_roots()):
        raise CommandRefused("PATH_REFUSED")
    approval_roles = {(root / path).parts for path in _INVENTED_APPROVALS}
    approval_folder = (root / _INVENTED_APPROVAL_FOLDER).parts
    if (any(paths[role].parts != (root / name).parts for role, name in _INVENTED_ROLES.items())
            or any(path.parts not in approval_roles and path.parts[:-1] != approval_folder
                   for path in request.approvals)
            or len(set(request.approvals)) != len(request.approvals)
            or (request.evidence is not None and request.evidence.parts != (root / _INVENTED_EVIDENCE).parts)):
        raise CommandRefused("PATH_REFUSED")
    _check_path(request.publication_root)
    _directory(request.publication_root)
    return request


def _validate_build_roles(request: Request) -> None:
    """Check what only a build reads; the pair, the journal and the approvals are judged by the gate."""
    if (any(type(number) is not int or number < 0 for number in (request.rule_revision, request.export_number))
            or request.export_number > COUNTER_LIMIT):
        raise CommandRefused("DECISION_INVALID")
    files = [request.source_list, request.forms, request.grade_rules, request.locator_rules, request.inventory]
    if request.evidence is not None:
        files.append(request.evidence)
    for path in (request.checkout, request.source_root, *files):
        _check_path(path, allow_missing_parents=path == request.source_root)
    for path in files:
        _regular(path)


def _bounded(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise CommandRefused("INPUT_TOO_LARGE")
    return data


def _read(
    path: Path, code: str = "CONTROL_UNREADABLE", *, preserve_io: bool = False,
) -> bytes:
    try:
        before = _regular(path)
        if before is not None:
            with path.open("rb") as stream:
                if os.path.samestat(before, os.fstat(stream.fileno())):
                    return _bounded(stream, _BYTE_LIMIT)
    except OSError:
        if preserve_io:
            raise
    raise CommandRefused(code)


def _checkout_head(checkout: Path) -> str:
    # Resolve the ref value using only plain in-tree metadata. No Git config or object lookup runs.
    dot_git = checkout / ".git"
    try:
        entry = _entry(dot_git)
        if entry is None:
            raise CommandRefused("CHECKOUT_UNREADABLE")
        if not stat.S_ISDIR(entry.st_mode) or _entry(dot_git / "commondir") is not None:
            raise CommandRefused("PATH_REFUSED")
        head = _read(dot_git / "HEAD", "CHECKOUT_UNREADABLE", preserve_io=True).removesuffix(b"\n").removesuffix(b"\r")
        if not head.startswith(b"ref: "):
            return head.decode("ascii")

        ref = head.removeprefix(b"ref: ")
        name = ref.decode("utf-8")
        parts = name.split("/")
        if (parts[:2] != ["refs", "heads"] or len(parts) < 3 or _REF_FORBIDDEN.search(name)
                or ".." in name or "@{" in name
                or any(not part or part.startswith(".") or part.endswith((".", ".lock")) for part in parts)
                or (os.name == "nt" and _reserved_windows_parts(parts))):
            raise CommandRefused("PATH_REFUSED")
        loose = dot_git.joinpath(*parts)
        parent = dot_git
        for part in parts[:-1]:
            parent /= part
            info = _entry(parent)
            if info is None:
                break
            if not stat.S_ISDIR(info.st_mode):
                raise CommandRefused("PATH_REFUSED")
        else:
            if _regular(loose) is not None:
                value = _read(loose, "CHECKOUT_UNREADABLE", preserve_io=True).removesuffix(b"\n").removesuffix(b"\r")
                if value.startswith(b"ref:"):
                    raise CommandRefused("PATH_REFUSED")
                return value.decode("ascii")

        packed = _read(dot_git / "packed-refs", "CHECKOUT_UNREADABLE", preserve_io=True)
        for line in packed.splitlines():
            commit, _, key = line.partition(b" ")
            if not line.startswith((b"#", b"^")) and key == ref:
                return commit.decode("ascii")
    except UnicodeError:
        pass
    raise CommandRefused("CHECKOUT_UNREADABLE")


def _listed_paths(
    request: Request, inventory: Inventory,
) -> dict[tuple[str, ...], tuple[str, str, os.stat_result | None]]:
    listed: dict[tuple[str, ...], tuple[str, str, os.stat_result | None]] = {}
    for row in inventory.items:
        for part in row.parts:
            segments = part.key.split("/")
            if os.name == "nt" and _reserved_windows_parts(segments):
                raise CommandRefused("PATH_REFUSED")
            path = request.checkout.joinpath(*segments)
            if (path == request.source_root or path.parts[:len(request.source_root.parts)] != request.source_root.parts
                    or path.parts in listed):
                raise CommandRefused("PATH_REFUSED")
            for parent in reversed(path.parents):
                if parent.is_relative_to(request.source_root):
                    _directory(parent)
            listed[path.parts] = (row.id, part.key, _regular(path))
    return listed


def _check_source_tree(
    root: Path, listed: dict[tuple[str, ...], tuple[str, str, os.stat_result | None]],
) -> None:
    pending = [root]
    while pending:
        directory = pending.pop()
        _directory(directory)
        with os.scandir(directory) as children:
            for child in children:
                path = Path(child.path)
                info = child.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & _REPARSE:
                    pending.append(path)
                else:
                    # Compare directory entry spelling before consulting file identity.
                    expected = listed.get(path.parts)
                    if expected is None or expected[2] is None:
                        raise CommandRefused("OPEN_FINDING")
                    actual = path.lstat() if os.name == "nt" else info
                    if not os.path.samestat(actual, expected[2]):
                        raise CommandRefused("OPEN_FINDING")


def _read_part(root: Path, path: Path, limit: int, expected: os.stat_result | None) -> bytes | None:
    before = _regular(path)
    if before is None and expected is None:
        return None
    if before is None or expected is None or not os.path.samestat(before, expected):
        raise CommandRefused("PATH_REFUSED")
    with ExitStack() as close:
        if os.name == "nt":
            stream = close.enter_context(path.open("rb"))
            opened_path = _windows_handle_path(stream.fileno())
            if opened_path.parts != path.parts:
                raise CommandRefused("PATH_REFUSED")
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directory = os.open(root.anchor, flags)
            try:
                for component in path.parts[1:-1]:
                    child = os.open(component, flags, dir_fd=directory)
                    os.close(directory)
                    directory = child
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            finally:
                os.close(directory)
            close.callback(os.close, fd)
            stream = close.enter_context(os.fdopen(fd, "rb", closefd=False))
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not os.path.samestat(before, opened):
            raise CommandRefused("PATH_REFUSED")
        return _bounded(stream, limit)


def _parts(request: Request, inventory: Inventory) -> dict[str, dict[str, bytes]]:
    listed = _listed_paths(request, inventory)
    _check_source_tree(request.source_root, listed)
    parts: dict[str, dict[str, bytes]] = {}
    remaining = _PART_TOTAL_LIMIT
    for components, (ident, key, expected) in listed.items():
        path = Path(*components)
        data = _read_part(request.source_root, path, min(remaining, _BYTE_LIMIT), expected)
        if data is not None:
            remaining -= len(data)
            parts.setdefault(ident, {})[key] = data
    return parts


def _expected_inventory(raw: bytes, code: str) -> tuple[list[str], Counter[tuple[str, str, int, int, str]]]:
    try:
        expected = strict_json(raw)
    except ValueError:
        raise CommandRefused(code) from None
    if not isinstance(expected, dict) or expected.keys() != {"readable_ids", "citations"}:
        raise CommandRefused(code)
    ids, citations = expected["readable_ids"], expected["citations"]
    if not isinstance(ids, list) or any(not isinstance(ident, str) for ident in ids) or not isinstance(citations, list):
        raise CommandRefused(code)
    expected_citations = Counter()
    for row in citations:
        if (not isinstance(row, dict) or row.keys() != {"id", "target", "first", "last", "text"}
                or any(not isinstance(row[key], str) for key in ("id", "target", "text"))
                or any(type(row[key]) is not int for key in ("first", "last"))):
            raise CommandRefused(code)
        expected_citations[row["id"], row["target"], row["first"], row["last"], row["text"]] += 1
    return ids, expected_citations


def _compare_inventory(raw: bytes, staged: Export, rules_path: Path) -> None:
    code = "INVENTORY_COMPARISON_MISMATCH"
    ids, expected_citations = _expected_inventory(raw, code)
    allowed = parse_allowlist(staged.allowlist, recipient="local")
    snapshot = parse_snapshot(staged.snapshot, allowed)
    if len(ids) != len(allowed.ids) or set(ids) != allowed.ids or snapshot.entries.keys() != allowed.ids:
        raise CommandRefused(code)
    rules = load_locator_rules(rules_path)
    actual = Counter()
    for ident, entry in snapshot.entries.items():
        for passage in resolve_text(snapshot, entry.raw.decode("utf-8"), rules):
            if not isinstance(passage, Passage) or passage.entry_id not in allowed.ids:
                raise CommandRefused(code)
            actual[ident, passage.entry_id, passage.first_line, passage.last_line, passage.text] += 1
    if actual != expected_citations:
        raise CommandRefused(code)


@dataclass(frozen=True, repr=False)
class _SourceInput:
    pin: _SourcePin
    data: bytes
    forms_data: bytes
    forms: Mapping[str, Form]
    inventory: Inventory


def _source_preflight(request: Request) -> _SourceInput:
    head = _checkout_head(request.checkout)
    if not _COMMIT.fullmatch(head):
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    _directory(request.source_root)
    data = _read(request.source_list, "SOURCE_LIST_UNREADABLE", preserve_io=True)
    pin = _SOURCE_PINS.get(report.sha256(data))
    if pin is None or pin.layout != "invented":
        raise CommandRefused("SOURCE_LIST_UNPINNED")
    if pin.commit != head:
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    forms_data = _read(request.forms, preserve_io=True)
    forms = parse_forms(forms_data)
    inventory = parse_inventory(data, forms)
    if inventory.commit != head:
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    return _SourceInput(pin, data, forms_data, forms, inventory)


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _occupied(path: Path) -> bool:
    """Whether a retired name is taken; a name that cannot be checked counts as taken."""
    try:
        return _present(path)
    except OSError:
        return True


def _journal_path(destination: Path) -> Path:
    return destination.with_name(f".hermes-journal-{destination.name}.json")


def _clean(folder: Path, ids: frozenset[str]) -> bool:
    """Whether the folder certainly serves none of `ids`; any doubt says no."""
    try:
        _directory(folder)
        allowed = parse_allowlist(_read(folder / "allowlist.json"), recipient="local")
        snapshot = parse_snapshot(_read(folder / "export.jsonl"), allowed)
        # An entry the list does not name is hidden from readers, yet its text is in the folder.
        unlisted = {ident for ident, why in snapshot.hidden.items() if why == "not_allowed"}
        return not ids & (allowed.ids | snapshot.entries.keys() | unlisted)
    except Exception:  # whatever cannot be read or parsed is not certainly clean
        return False


def _retired_place(destination: Path) -> Path:
    return destination.with_name(f".hermes-retired-{destination.name}")


def _set_aside(destination: Path) -> None:
    """Rename what holds the serving name, a junction itself included, into a new retired folder."""
    place = _retired_place(destination)
    place.mkdir(mode=0o700, exist_ok=True)
    _directory(place)  # a link would take the folder wherever it points
    destination.rename(place / secrets.token_hex(16))


def _say_restart(notices: list[str]) -> None:
    if _RESTART not in notices:
        notices.append(_RESTART)


def _retire(destination: Path, ids: frozenset[str], notices: list[str]) -> None:
    """Take out of service a folder that may serve one of `ids`."""
    if not ids or not _occupied(destination) or _clean(destination, ids):
        return
    try:
        _set_aside(destination)
    except (CommandRefused, OSError):
        raise CommandRefused("WITHDRAWAL_STILL_SERVING", (f"{_held_open(destination)}.",)) from None
    _say_restart(notices)


def _held_open(destination: Path) -> str:
    return (f"Close every program that uses the {destination.name} folder, "
            f"or move {_retired_place(destination).name} aside, then run again")


def _marker_line(pair: Inspection) -> str:
    marker = "-" if pair.marker is None else f"{pair.marker[0]}:{pair.marker[1]}"
    digest = "-" if pair.store is None else history_digest(pair.store.history)
    return f"marker {marker} store {digest}"


def _read_approvals(paths: tuple[Path, ...]) -> tuple[bytes, ...] | None:
    try:
        for path in paths:
            _check_path(path)
        return tuple(_read(path) for path in paths)
    except (CommandRefused, OSError, RuntimeError):
        return None


def _read_journal(path: Path) -> publication.Journal | str:
    try:
        if not _present(path):
            return "ABSENT"
        data = _read(path)
    except (CommandRefused, OSError):
        return "UNREADABLE"
    return publication.parse(data) or "DAMAGED"


class _Changed(Exception):
    """A file is not what the run last read or wrote; `args` is the reading that showed it."""


@dataclass
class _Run:
    """What a run expects on disk, and every withdrawn ID it has learned from anything it read."""

    store: DecisionStore
    approvals: tuple[bytes, ...] | None
    destination: Path
    locked: bool
    notices: list[str]
    requested: frozenset[str] = frozenset()  # what this call asks to withdraw
    files: tuple = (None, None)  # the store and marker bytes
    journal: publication.Journal | str = "ABSENT"
    ids: frozenset[str] = frozenset()
    unwritten: str | None = None  # the way out once the run writes its export

    def __post_init__(self) -> None:
        self.ids |= self.requested  # they leave the serving folder whatever the gate says

    def read(self) -> tuple[Inspection, publication.Journal | str]:
        inspect = self.store.inspect if self.locked else self.store.inspect_unlocked
        return inspect(self.approvals), _read_journal(_journal_path(self.destination))

    def learn(self, pair: Inspection, journal: publication.Journal | str) -> None:
        self.ids |= publication.retirement(pair, journal)

    def compare(self, done: Mapping[str, bytes] = MappingProxyType({})) -> None:
        """The check directly before every replace and the install; `done` is what this write has replaced."""
        pair, journal = self.read()
        expected = (done.get("store", self.files[0]), done.get("marker", self.files[1]))
        if (pair.files, journal) != (expected, self.journal):
            raise _Changed(pair, journal)

    def write_journal(self, journal: publication.Journal) -> bool:
        written = publication.write(_journal_path(self.destination), journal, self.compare)
        if written:
            self.journal = journal
        return written


def _refuse_gate(
    run: _Run, refusal: publication.Refusal, pair: Inspection, journal: publication.Journal | str
) -> NoReturn:
    """The one way of a refused gate, for the gate's reading or the one that showed a change."""
    run.files, run.journal = pair.files, journal
    run.learn(pair, journal)
    lost = False
    if isinstance(journal, publication.Journal) and pair.store is not None:
        seen = publication.observe(journal, pair.store)
        try:
            # The gate's refusal stands when this write is lost; the run then says so.
            lost = seen != journal and not run.write_journal(seen)
        except _Changed as changed:  # nothing is written over, and nothing is tried again
            run.learn(*changed.args)
            lost = True
    notes = () if refusal.detail is None else (f"detail {refusal.detail}",)
    if refusal.code != "APPROVAL_REQUIRED":
        notes += (_marker_line(pair),)
    stored = journal.pending if isinstance(journal, publication.Journal) else frozenset()
    notes += (refusal.way_out, *(() if run.locked else (_STATE_LOCK,)),
              *((publication.NOT_UPDATED,) if lost else ()),
              *((publication.NOT_STORED,) if run.requested - stored - (pair.store.held if pair.store else set())
                else ()))
    _retire(run.destination, run.ids, run.notices)
    raise CommandRefused(refusal.code, notes)


def _run_rules(request: Request) -> tuple[int, bytes]:
    """The grade rules of this run, read only for a history that has none."""
    _check_path(request.grade_rules)
    return request.rule_revision, _read(request.grade_rules)


def _gate(run: _Run, request: Request) -> Inspection:
    """Move the journal floor to a confirmed pair and retire what must not be served, or refuse."""
    pair, journal = run.read()
    published = journal == "ABSENT" and (_occupied(run.destination) or _occupied(_retired_place(run.destination)))
    refusal = publication.gate(pair, journal, published=published)
    if request.repair is not None and pair.state != "BLOCKED" and journal != "UNREADABLE":
        if refusal is None:
            refusal = publication.Refusal("NOTHING_TO_REPAIR", publication.NOTHING_TO_REPAIR)
        elif not confirms(pair, *request.repair):
            refusal = publication.Refusal("RESTORE_UNCONFIRMED", publication.CONFIRMATION, "confirmation")
        else:
            return _repair(run, request, pair, journal)
    if refusal is not None:
        _refuse_gate(run, refusal, pair, journal)
    run.files, run.journal = pair.files, journal
    return _accept(run, pair, journal)


def _repair(run: _Run, request: Request, pair: Inspection, journal: publication.Journal | str) -> Inspection:
    """Keep in the journal what a refused run saw, then adopt the confirmed history."""
    run.files, run.journal = pair.files, journal
    floor = (0, 0)
    try:
        if isinstance(journal, publication.Journal):
            floor = (journal.floor.export_number, journal.floor.policy_revision)
            carried = publication.carry(journal, pair.store)
            if carried != journal and not run.write_journal(carried):
                raise CommandRefused("JOURNAL_UNWRITABLE", (_marker_line(pair), publication.UNWRITABLE))
        adopted = run.store.adopt(
            *request.repair, floor, partial(_run_rules, request), approvals=run.approvals, accepted=pair,
            check=run.compare)
    except (CommandRefused, DecisionRefused, OSError, _Changed) as error:  # step 4 runs whatever stopped it
        run.learn(pair, journal)
        code = getattr(error, "code", None)
        if code == "REVISION_EXHAUSTED":
            _refuse_gate(run, publication.EXHAUSTED, pair, run.journal)
        if isinstance(error, _Changed) or code == "DECISION_UNWRITABLE":  # both are answered by a fresh reading
            raise
        _retire(run.destination, run.ids, run.notices)
        raise
    run.files = adopted.files
    run.notices.append(publication.REPAIRED)  # every way to a repair ends here, whatever led to it
    return _accept(run, adopted, run.journal, repair=True)


def _accept(run: _Run, pair: Inspection, journal: publication.Journal | str, *, repair: bool = False) -> Inspection:
    """Move the journal to the pair, then retire; `journal` is the one on disk."""
    before = journal if isinstance(journal, publication.Journal) else None
    accepted = publication.accept(before, pair.store, repair, run.requested)
    try:
        lost = accepted != journal and not run.write_journal(accepted)
    except _Changed:
        run.learn(pair, journal)  # nothing was accepted, so all of this reading still counts
        raise
    # only an accepted journal releases what the history reinstated
    run.learn(pair, run.journal)
    _retire(run.destination, run.ids, run.notices)
    if lost:
        unstored = (publication.NOT_STORED,) if run.requested - pair.store.held else ()
        raise CommandRefused("JOURNAL_UNWRITABLE", (_marker_line(pair), publication.UNWRITABLE, *unstored))
    return pair


def _record_pending(run: _Run, request: Request, pair: Inspection) -> Inspection:
    """Record each pending withdrawal in the pair, then let the journal drop them."""
    if not run.journal.pending:
        return pair
    for ident in sorted(run.journal.pending - pair.store.held):
        try:
            pair = run.store.withdraw(
                ident, partial(_run_rules, request), approvals=run.approvals, accepted=pair, check=run.compare)
        except DecisionRefused as error:
            if error.code == "DECISION_UNWRITABLE":
                raise
            notes = (_UNRECORDABLE,) if error.code == "WITHDRAWAL_REFUSED" else ()
            raise CommandRefused(error.code, notes) from None
        run.files = pair.files
    if not run.write_journal(publication.accept(None, pair.store)):
        raise CommandRefused("JOURNAL_UNWRITABLE", (_marker_line(pair), publication.UNWRITABLE))
    return pair


def _build(request: Request, source: _SourceInput, run: _Run, accepted: Inspection, locks: ExitStack) -> str:
    """Install the export and return the marker line of the pair that its reservation wrote."""
    grade_data = _read(request.grade_rules)
    grades = parse_grade_rules(grade_data)
    locator_data = _read(request.locator_rules)
    inventory = source.inventory
    selection = select(inventory, source.forms, grades, _parts(request, inventory))
    policy = PolicyInput(inventory, selection, request.rule_revision, grade_data)
    reserved = run.store.reserve_export(
        policy, request.export_number, approvals=run.approvals, accepted=accepted, check=run.compare)
    pair = Inspection(
        "OK", store=StoreView(reserved.export_number, reserved.policy_revision, reserved.history),
        marker=(reserved.export_number, reserved.policy_revision),
    )
    run.files = reserved.files
    if not run.write_journal(replace(run.journal, floor=publication.Floor.of(pair.store))):
        raise CommandRefused("JOURNAL_UNWRITABLE", (_marker_line(pair), publication.UNWRITABLE))

    run.unwritten = _unwritten(request.export_number)
    workspace = Path(locks.enter_context(TemporaryDirectory(prefix=".hermes-stage-", dir=request.publication_root)))
    rules_path = workspace / "locator-rules.json"
    rules_path.write_bytes(locator_data)
    audited = audit.audit_export(selection, reserved, rules_path=rules_path)
    stage = workspace / "export"
    write(stage, audited.export)
    try:
        staged = Export(_read(stage / "export.jsonl"), _read(stage / "allowlist.json"))
    except CommandRefused:  # a generated file that is gone or unreadable is no input
        staged = None
    if staged != audited.export:
        raise OSError("the staged export does not read back")  # a failed write of the export
    expected_inventory = _read(request.inventory)
    _compare_inventory(expected_inventory, staged, rules_path)
    bindings = {"source_list": source.data, "forms": source.forms_data, "grade_rules": grade_data,
                "locator_rules": locator_data}
    receipt = report.build_report(audited, source=source.pin.source, commit=inventory.commit, inputs=bindings)
    if len(receipt) > _BYTE_LIMIT:
        raise CommandRefused("INPUT_TOO_LARGE")
    if request.evidence is not None:
        report.verify_report(_read(request.evidence), receipt)
    (stage / "inventory.json").write_bytes(expected_inventory)
    (stage / "audit-report").write_bytes(receipt)
    report.write_handoff(stage, commit=inventory.commit, decision=reserved)
    run.compare()
    _install(stage, request.publication, run.notices)
    return _marker_line(pair)


def _install(stage: Path, destination: Path, notices: list[str]) -> None:
    """Set aside what is served, then give the staged folder the serving name."""
    if _occupied(destination):
        try:
            _set_aside(destination)
        except (CommandRefused, OSError):
            way_out = f"{_held_open(destination)} with a higher export number."
            raise CommandRefused("REPLACE_REFUSED", (way_out,)) from None
        _say_restart(notices)
    stage.rename(destination)


def run_export(request: Request) -> Outcome:
    """Serialize cooperating writers through the installation."""
    installed = False
    run = None
    notices: list[str] = []  # said on every outcome once the serving folder was set aside
    try:
        request = _validate_layout(request)
        with ExitStack() as locks:
            try:
                locks.enter_context(RootLock(request.publication_root))
            except ValueError as error:
                if str(error) == "ROOT_BUSY":
                    raise CommandRefused("EXPORT_BUSY", (_WAIT_FOR_EXPORT,)) from None
                raise CommandRefused("PATH_REFUSED", (_PUBLICATION_LOCK,)) from None
            except OSError:
                raise CommandRefused("EXPORT_IO_REFUSED", (_PUBLICATION_ACCESS,)) from None
            store = DecisionStore(request.store, request.marker)
            locked = True
            try:
                locks.enter_context(store.locked())
            except DecisionRefused as error:
                if error.code == "DECISION_BUSY":
                    raise CommandRefused("EXPORT_BUSY", (_WAIT_FOR_EXPORT,)) from None
                locked = False  # the pair is blocked, which does not keep a withdrawn entry served
            run = _Run(store, _read_approvals(request.approvals), request.publication, locked, notices,
                       frozenset(request.withdraw))
            try:
                pair = _record_pending(run, request, _gate(run, request))
                if request.export_number is None:  # a repair or a withdrawal builds nothing
                    if not run.requested <= pair.store.held:
                        raise CommandRefused("WITHDRAWAL_UNKNOWN", (publication.UNKNOWN,))
                    written = _marker_line(pair)
                else:
                    if 0 <= request.export_number <= pair.store.export_number:
                        number = pair.store.export_number
                        way_out = (f"Use an export number of at least {number + 1}." if number < COUNTER_LIMIT
                                   else "No higher export number exists.")
                        raise CommandRefused("EXPORT_NUMBER_NOT_INCREASING", (way_out,))
                    _validate_build_roles(request)
                    written = _build(request, _source_preflight(request), run, pair, locks)
                    installed = True
            except _Changed as changed:
                pair, journal = changed.args
                detail = "record" if pair.files[0] is None else "marker" if pair.files[1] is None else "differs"
                refusal = publication.Refusal("RESTORE_UNCONFIRMED", publication.CHANGED, detail)
                _refuse_gate(run, refusal, pair, journal)
            except DecisionRefused as error:
                if error.code != "DECISION_UNWRITABLE":  # one way for every refused pair write
                    raise
                pair, journal = run.read()
                way_out = publication.unstored(pair, journal)
                _refuse_gate(run, publication.Refusal(error.code, way_out), pair, journal)
    except (CommandRefused, DecisionRefused, SelectionRefused, SourceRefused, SnapshotRefused,
            audit.AuditRefused, report.ReportRefused) as error:
        notes = getattr(error, "notes", ())
        if not notes and run is not None:  # a refusal met after the roles were placed has a way out too
            notes = (publication.INPUTS,)
        return Outcome(error.code, 1, notes=(*notes, *notices))
    except (OSError, RuntimeError, ValueError) as error:
        if installed:
            return Outcome("OK", cleanup_failed=True, notes=(written, *notices))
        way_out = () if run is None else (publication.INPUTS,)
        if run is not None and run.unwritten and isinstance(error, OSError):  # INPUTS is for what a run reads
            way_out = (*((_NOTHING_SERVED,) if _RESTART in notices else ()), run.unwritten)
        return Outcome("EXPORT_IO_REFUSED", 1, notes=(*way_out, *notices))
    return Outcome("OK", notes=(written, *notices))
