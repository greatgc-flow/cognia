"""Build and install an audited export from a pinned invented source list."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from cognia.application import hermes_link_audit as audit, hermes_link_report as report
from cognia.application.hermes_link_decisions import DecisionRefused, DecisionStore, PolicyInput
from cognia.application.hermes_link_export import Export, write
from cognia.application.hermes_link_select import (
    Inventory, Selection, SelectionRefused, parse_grade_rules, parse_inventory, select,
)
from cognia.application.hermes_link_source import SourceRefused, parse_forms, strict_json
from cognia.application.portable import RootLock
from cognia.retrieval.canon_snapshot import (
    Passage, SnapshotRefused, load_locator_rules, parse_allowlist, parse_snapshot, resolve_text,
)
from cognia.storage.registered_roots import _reserved_windows_parts, _windows_handle_path


_BYTE_LIMIT = 16_777_216
_PART_TOTAL_LIMIT = 4 * _BYTE_LIMIT
_COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
_DECIMAL = re.compile(r"0|[1-9][0-9]*")
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT

# The empty invented checkout control has no source parts. Further lists require a code review.
_SOURCE_PINS = MappingProxyType({
    report.sha256(b'{"inventory_version":"si-1","commit":"1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad",'
                  b'"synthetic":true,"items":[]}\n'): "invented-empty-control",
})


class CommandRefused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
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
    export_number: int
    approvals: tuple[Path, ...] = ()
    evidence: Path | None = None
    withdraw: str | None = None


@dataclass(frozen=True)
class Outcome:
    code: str
    exit_code: int = 0
    retired: bool = False
    cleanup_failed: bool = False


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


def _absolute(path: Path) -> Path:
    components = path.parts[1:] if path.anchor else path.parts
    if ".." in components or (os.name == "nt" and _reserved_windows_parts(list(components))):
        raise CommandRefused("PATH_REFUSED")
    path = path.absolute()
    for parent in reversed(path.parents):
        _directory(parent)
    _entry(path)
    return path.resolve(strict=False)


def _regular(path: Path) -> os.stat_result | None:
    entry = _entry(path)
    if entry is not None and (not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1):
        raise CommandRefused("PATH_REFUSED")
    return entry


def _overlap(first: Path, second: Path) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


def _validate_roles(request: Request) -> Request:
    scalar_roles = ("checkout", "source_root", "source_list", "forms", "grade_rules", "locator_rules", "store",
                    "marker", "publication_root", "publication", "inventory")
    request = replace(request, **{role: _absolute(getattr(request, role)) for role in scalar_roles},
                      approvals=tuple(map(_absolute, request.approvals)),
                      evidence=_absolute(request.evidence) if request.evidence is not None else None)
    for directory in (request.checkout, request.source_root, request.publication_root):
        _directory(directory)
    if (request.source_root == request.checkout or not request.source_root.is_relative_to(request.checkout)
            or _overlap(request.source_root, request.checkout / ".git")
            or _overlap(request.publication_root, request.checkout)
            or request.publication.parent != request.publication_root
            or request.publication.name.startswith(".")):
        raise CommandRefused("PATH_REFUSED")

    controls = (request.source_list, request.forms, request.grade_rules, request.locator_rules, request.store,
                request.marker, request.inventory, *request.approvals)
    if request.evidence is not None:
        controls += (request.evidence,)
    if (len(set(controls)) != len(controls)
            or any(_overlap(path, request.source_root) or _overlap(path, request.publication_root)
                   or path.name == ".portable.lock" for path in controls)
            or any(_overlap(path, request.checkout) for path in (request.store, request.marker))):
        raise CommandRefused("PATH_REFUSED")
    for path in controls:
        _regular(path)
    return request


def _bounded(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise CommandRefused("INPUT_TOO_LARGE")
    return data


def _read(path: Path, code: str = "CONTROL_UNREADABLE") -> bytes:
    try:
        before = _regular(path)
        if before is not None:
            with path.open("rb") as stream:
                if os.path.samestat(before, os.fstat(stream.fileno())):
                    return _bounded(stream, _BYTE_LIMIT)
    except OSError:
        pass
    raise CommandRefused(code)


def _checkout_head(checkout: Path) -> str:
    if _entry(checkout / ".git") is None:
        raise CommandRefused("CHECKOUT_UNREADABLE")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    try:
        checked = subprocess.run(
            ["git", "--no-replace-objects", "rev-parse", "--verify", "HEAD^{commit}"], cwd=checkout,
            env=env, capture_output=True, timeout=10, check=True,
        )
        return checked.stdout.decode("ascii").removesuffix("\n").removesuffix("\r")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    raise CommandRefused("CHECKOUT_UNREADABLE")


def _listed_paths(request: Request, inventory: Inventory) -> dict[Path, tuple[str, str]]:
    listed: dict[Path, tuple[str, str]] = {}
    for row in inventory.items:
        for part in row.parts:
            segments = part.key.split("/")
            if os.name == "nt" and _reserved_windows_parts(segments):
                raise CommandRefused("PATH_REFUSED")
            path = request.checkout.joinpath(*segments)
            if path == request.source_root or not path.is_relative_to(request.source_root) or path in listed:
                raise CommandRefused("PATH_REFUSED")
            for parent in reversed(path.parents):
                if parent.is_relative_to(request.source_root):
                    _directory(parent)
            _regular(path)
            listed[path] = (row.id, part.key)
    return listed


def _check_source_tree(root: Path, listed: dict[Path, tuple[str, str]]) -> None:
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
                elif path not in listed:
                    raise CommandRefused("OPEN_FINDING")


def _read_part(root: Path, path: Path, limit: int) -> bytes | None:
    before = _regular(path)
    if before is None:
        return None
    with ExitStack() as close:
        if os.name == "nt":
            stream = close.enter_context(path.open("rb"))
            opened_path = _windows_handle_path(stream.fileno())
            if not opened_path.is_relative_to(root) or opened_path != path:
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
    for path, (ident, key) in listed.items():
        data = _read_part(request.source_root, path, min(remaining, _BYTE_LIMIT))
        if data is not None:
            remaining -= len(data)
            parts.setdefault(ident, {})[key] = data
    return parts


@dataclass(frozen=True)
class _Checkpoint:
    number: int
    revision: int
    ids: frozenset[str] = field(repr=False)


def _checkpoint(folder: Path) -> _Checkpoint:
    _directory(folder)
    try:
        record = strict_json(_read(folder / "handoff.json", "CHECKPOINT_INVALID"))
        if (not isinstance(record, dict)
                or record.keys() != {"export_number", "policy_revision", "commit", *report.HANDOFF_FILES}):
            raise ValueError
        number, revision, commit = record["export_number"], record["policy_revision"], record["commit"]
        if (type(number) is not int or number < 1 or not isinstance(revision, str) or not _DECIMAL.fullmatch(revision)
                or not isinstance(commit, str) or not _COMMIT.fullmatch(commit)):
            raise ValueError
        staged = {key: _read(folder / name, "CHECKPOINT_INVALID") for key, name in report.HANDOFF_FILES.items()}
        if any(record[key] != report.sha256(data) for key, data in staged.items()):
            raise ValueError
        allowed = parse_allowlist(staged["allowlist_sha256"], recipient="local")
        snapshot = parse_snapshot(staged["snapshot_sha256"], allowed, echo=commit)
        if snapshot.commit != commit or allowed.ids != snapshot.entries.keys():
            raise ValueError
        return _Checkpoint(number, int(revision), allowed.ids)
    except (ValueError, SnapshotRefused):
        pass
    raise CommandRefused("CHECKPOINT_INVALID")


class _Publication:
    def __init__(self, destination: Path) -> None:
        self.destination = destination
        self.archive = destination.with_name(f".hermes-retired-{destination.name}")
        self.current: _Checkpoint | None = None
        self.floor: _Checkpoint | None = None
        self.retired = False
        self.installed = False

    def load(self) -> None:
        if _entry(self.destination) is not None:
            self.current = _checkpoint(self.destination)
        retired = None
        if _entry(self.archive) is not None:
            _directory(self.archive)
            with os.scandir(self.archive) as entries:
                archived = [Path(entry.path) for entry in entries]
            try:
                if any(not _DECIMAL.fullmatch(path.name) for path in archived):
                    raise ValueError
                if archived:
                    latest = max(archived, key=lambda path: int(path.name))
                    retired = _checkpoint(latest)
                    if str(retired.number) != latest.name:
                        raise ValueError
                elif self.current is None:
                    raise ValueError
            except ValueError:
                raise CommandRefused("CHECKPOINT_INVALID") from None
        if self.current and retired and (self.current.number <= retired.number or self.current.revision < retired.revision):
            raise CommandRefused("CHECKPOINT_INVALID")
        self.floor = self.current or retired

    def check_request(self, number: int) -> None:
        if type(number) is not int or number < 0:
            raise CommandRefused("DECISION_INVALID")
        if self.floor and number <= self.floor.number:
            raise CommandRefused("EXPORT_NUMBER_NOT_INCREASING")

    def check_decisions(self, number: int, revision: int) -> None:
        if self.floor and (number < self.floor.number or revision < self.floor.revision):
            raise CommandRefused("DECISION_ROLLBACK")

    def retire(self) -> None:
        if self.current is None:
            return
        self.archive.mkdir(exist_ok=True)
        _directory(self.archive)
        retained = self.archive / str(self.current.number)
        if _entry(retained) is not None:
            raise CommandRefused("CHECKPOINT_INVALID")
        self.destination.rename(retained)
        self.retired = True
        self.current = None

    def install(self, folder: Path) -> None:
        self.retire()
        if _entry(self.destination) is not None:
            raise CommandRefused("CHECKPOINT_INVALID")
        folder.rename(self.destination)
        self.installed = True


def _compare_inventory(raw: bytes, staged: Export, rules_path: Path) -> None:
    code = "INVENTORY_COMPARISON_MISMATCH"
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


def _export_number(requested: int, current: int) -> None:
    if requested <= current:
        raise CommandRefused("EXPORT_NUMBER_NOT_INCREASING")


def _withdraw(request: Request, publication: _Publication, store: DecisionStore, inventory: Inventory,
              grade_data: bytes, fallback_grade: str, approvals: tuple[bytes, ...]) -> None:
    ident = request.withdraw
    if ident is None:
        return
    # Assess only the withdrawn row before opening source parts. HE3 retains the other stored rows.
    target = replace(inventory, items=tuple(row for row in inventory.items if row.id == ident))
    policy = PolicyInput(target, Selection(inventory.commit, inventory.synthetic, (), {}, ()),
                         request.rule_revision, grade_data)
    evaluated = store.evaluate(policy, approvals=approvals)
    publication.check_decisions(evaluated.export_number, evaluated.policy_revision)
    _export_number(request.export_number, evaluated.export_number)
    grade = evaluated.effective_grades.get(ident, fallback_grade)
    store.set_decision(policy, ident, grade=grade, withdrawn=True, approvals=approvals)
    publication.retire()


def _build(request: Request, publication: _Publication) -> None:
    source_data = _read(request.source_list, "SOURCE_LIST_UNREADABLE")
    source_digest = report.sha256(source_data)
    source = _SOURCE_PINS.get(source_digest)
    if source is None:
        raise CommandRefused("SOURCE_LIST_UNPINNED")
    form_data = _read(request.forms)
    forms = parse_forms(form_data)
    inventory = parse_inventory(source_data, forms)
    head = _checkout_head(request.checkout)
    if not _COMMIT.fullmatch(head) or head != inventory.commit:
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")

    grade_data = _read(request.grade_rules)
    grades = parse_grade_rules(grade_data)
    locator_data = _read(request.locator_rules)
    approvals = tuple(_read(path) for path in request.approvals)
    store = DecisionStore(request.store, request.marker)
    _withdraw(request, publication, store, inventory, grade_data, next(iter(grades.rank)), approvals)

    selection = select(inventory, forms, grades, _parts(request, inventory))
    policy = PolicyInput(inventory, selection, request.rule_revision, grade_data)
    evaluated = store.evaluate(policy, approvals=approvals)
    publication.check_decisions(evaluated.export_number, evaluated.policy_revision)
    _export_number(request.export_number, evaluated.export_number)
    if publication.current and publication.current.ids.intersection(evaluated.withdrawn_ids):
        publication.retire()
    reserved = store.reserve_export(policy, request.export_number, approvals=approvals)

    with TemporaryDirectory(prefix=".hermes-stage-", dir=request.publication_root) as temporary:
        workspace = Path(temporary)
        rules_path = workspace / "locator-rules.json"
        rules_path.write_bytes(locator_data)
        audited = audit.audit_export(selection, reserved, rules_path=rules_path)
        stage = workspace / "export"
        write(stage, audited.export)
        staged = Export(_read(stage / "export.jsonl"), _read(stage / "allowlist.json"))
        if staged != audited.export:
            raise CommandRefused("EXPORT_IO_REFUSED")
        expected_inventory = _read(request.inventory)
        _compare_inventory(expected_inventory, staged, rules_path)
        bindings = {"source_list": source_data, "forms": form_data, "grade_rules": grade_data, "locator_rules": locator_data}
        receipt = report.build_report(audited, source=source, commit=head, inputs=bindings, source_list_sha256=source_digest)
        if len(receipt) > _BYTE_LIMIT:
            raise CommandRefused("INPUT_TOO_LARGE")
        if request.evidence is not None:
            report.verify_report(_read(request.evidence), receipt)
        (stage / "inventory.json").write_bytes(expected_inventory)
        (stage / "audit-report").write_bytes(receipt)
        report.write_handoff(stage, commit=head, decision=reserved)
        publication.install(stage)


def run_export(request: Request) -> Outcome:
    """Serialize cooperating writers, then return a payload-free command result."""
    publication = None
    try:
        request = _validate_roles(request)
        publication = _Publication(request.publication)
        with ExitStack() as locks:
            for root in sorted({request.publication_root, request.store.parent, request.marker.parent}):
                try:
                    locks.enter_context(RootLock(root))
                except ValueError:
                    raise CommandRefused("EXPORT_BUSY") from None
            publication.load()
            publication.check_request(request.export_number)
            _build(request, publication)
    except (CommandRefused, DecisionRefused, SelectionRefused, SourceRefused, SnapshotRefused,
            audit.AuditRefused, report.ReportRefused) as error:
        return Outcome(error.code, 1, bool(publication and publication.retired))
    except (OSError, RuntimeError, ValueError):
        retired = bool(publication and publication.retired)
        if publication and publication.installed:
            return Outcome("OK", retired=retired, cleanup_failed=True)
        return Outcome("EXPORT_IO_REFUSED", 1, retired)
    return Outcome("OK", retired=publication.retired)
