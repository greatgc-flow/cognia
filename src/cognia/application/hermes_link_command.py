"""Build and install an audited export from a pinned invented source list."""

from __future__ import annotations

import json
import os
import re
import stat
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from cognia.application import (
    hermes_link_audit as audit, hermes_link_decisions as he3, hermes_link_report as report,
)
from cognia.application.hermes_link_decisions import DecisionRefused, DecisionResult, DecisionStore, PolicyInput
from cognia.application.hermes_link_export import Export, write
from cognia.application.hermes_link_select import (
    Inventory, InventoryItem, Selection, SelectionRefused, _valid_name, parse_grade_rules, parse_inventory, select,
)
from cognia.application.hermes_link_source import Form, SourceRefused, parse_forms, strict_json
from cognia.application.portable import RootLock
from cognia.retrieval.canon_snapshot import (
    Passage, Snapshot, SnapshotRefused, load_locator_rules, parse_allowlist, parse_snapshot, resolve_text,
)
from cognia.storage.registered_roots import _reserved_windows_parts, _windows_handle_path


_BYTE_LIMIT = 16_777_216
_PART_TOTAL_LIMIT = 4 * _BYTE_LIMIT
_COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
_DECIMAL = re.compile(r"0|[1-9][0-9]*")
_RETIRED = re.compile(r"([1-9][0-9]*)(?:-(0|[1-9][0-9]*)-(0|[1-9][0-9]*)"
                      r"(?:-(0|[1-9][0-9]*)-([0-9a-f]{64}))?)?")
_WITHDRAWAL = re.compile(r"withdrawal-(0|[1-9][0-9]*)-(0|[1-9][0-9]*)")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_REF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
_JOURNAL_LIMIT = 4 * _BYTE_LIMIT + 4096


@dataclass(frozen=True)
class _SourcePin:
    source: str
    layout: str
    commit: str


# The empty invented checkout control has no source parts. Further lists require a code review.
_CONTROL_COMMIT = "1adc208f3a8cab6c21cfb2a147ba32cfe6f38fad"
_SOURCE_PINS = MappingProxyType({
    report.sha256((f'{{"inventory_version":"si-1","commit":"{_CONTROL_COMMIT}",'
                   '"synthetic":true,"items":[]}\n').encode("ascii")):
        _SourcePin("invented-empty-control", "invented", _CONTROL_COMMIT),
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
_INVENTED_EVIDENCE = "controls/evidence.json"


def _registered_roots() -> tuple[Path, ...]:
    return (Path.home() / ".cognia" / "hermes-export",)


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


@contextmanager
def _defer_io(failed_paths: set[Path], *paths: Path) -> Iterator[None]:
    try:
        yield
    except OSError:
        failed_paths.update(paths)


def _validate_roles(request: Request) -> tuple[Request, set[Path]]:
    if any(type(number) is not int or number < 0 for number in (request.rule_revision, request.export_number)):
        raise CommandRefused("DECISION_INVALID")
    paths = {role: _lexical_absolute(getattr(request, role)) for role in _INVENTED_ROLES}
    request = replace(request, **paths, approvals=tuple(map(_lexical_absolute, request.approvals)),
                      evidence=_lexical_absolute(request.evidence) if request.evidence is not None else None)
    root = request.checkout.parent
    if not any(root.parts == _lexical_absolute(registered).parts for registered in _registered_roots()):
        raise CommandRefused("PATH_REFUSED")
    historical = tuple(root / path for path in _INVENTED_APPROVALS)
    approval_roles = {item.parts for item in historical}
    if (any(paths[role].parts != (root / name).parts for role, name in _INVENTED_ROLES.items())
            or any(path.parts not in approval_roles for path in request.approvals)
            or len(set(request.approvals)) != len(request.approvals)
            or (request.evidence is not None and request.evidence.parts != (root / _INVENTED_EVIDENCE).parts)):
        raise CommandRefused("PATH_REFUSED")
    directories = {request.checkout, request.source_root, request.publication_root, request.publication}
    authorized = (*paths.values(), *historical)
    if request.evidence is not None:
        authorized += (request.evidence,)
    failed: set[Path] = set()
    for path in authorized:
        with _defer_io(failed, path):
            _check_path(path, allow_missing_parents=path == request.source_root)
            if path not in directories:
                _regular(path)
            elif path == request.publication_root or (path == request.publication and _entry(path) is not None):
                _directory(path)
    return request, failed


def _bounded(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise CommandRefused("INPUT_TOO_LARGE")
    return data


def _read(
    path: Path, code: str = "CONTROL_UNREADABLE", *, limit: int = _BYTE_LIMIT, preserve_io: bool = False,
) -> bytes:
    try:
        before = _regular(path)
        if before is not None:
            with path.open("rb") as stream:
                if os.path.samestat(before, os.fstat(stream.fileno())):
                    return _bounded(stream, limit)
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


@dataclass(frozen=True)
class _Checkpoint:
    number: int
    revision: int
    ids: frozenset[str] = field(repr=False)


def _served(folder: Path) -> tuple[Snapshot, dict[str, str]]:
    _directory(folder)
    export = _read(folder / "export.jsonl", "CHECKPOINT_INVALID")
    allowlist = _read(folder / "allowlist.json", "CHECKPOINT_INVALID")
    try:
        snapshot = parse_snapshot(export, parse_allowlist(allowlist, recipient="local"))
    except SnapshotRefused:
        raise CommandRefused("CHECKPOINT_INVALID") from None
    return snapshot, {"snapshot_sha256": report.sha256(export), "allowlist_sha256": report.sha256(allowlist)}


@dataclass(frozen=True)
class _Handoff:
    number: int
    record: dict = field(repr=False)


def _handoff(folder: Path) -> _Handoff:
    """Read the archive number from the handoff before verifying the checkpoint."""
    try:
        record = strict_json(_read(folder / "handoff.json", "CHECKPOINT_INVALID"))
        if isinstance(record, dict):
            number = record.get("export_number")
            if type(number) is int and number >= 1:
                return _Handoff(number, record)
    except ValueError:
        pass
    raise CommandRefused("CHECKPOINT_INVALID")


def _checkpoint(folder: Path, handoff: _Handoff, snapshot: Snapshot, digests: dict[str, str]) -> _Checkpoint:
    code = "CHECKPOINT_INVALID"
    record = handoff.record
    if record.keys() != {"export_number", "policy_revision", "commit", *report.HANDOFF_FILES}:
        raise CommandRefused(code)
    revision, commit = record["policy_revision"], record["commit"]
    if (not isinstance(revision, str) or not _DECIMAL.fullmatch(revision)
            or not isinstance(commit, str) or not _COMMIT.fullmatch(commit)):
        raise CommandRefused(code)
    try:
        revision_number = int(revision)
    except ValueError:
        raise CommandRefused(code) from None
    actual = {
        key: digests[key] if key in digests else report.sha256(_read(folder / name, code))
        for key, name in report.HANDOFF_FILES.items()
    }
    allowed = snapshot.allowlist.ids
    if any(record[key] != digest for key, digest in actual.items()) or snapshot.commit != commit:
        raise CommandRefused(code)
    if allowed != snapshot.entries.keys():
        raise CommandRefused(code)
    ids, _ = _expected_inventory(_read(folder / "inventory.json", code), code)
    if len(ids) != len(allowed) or set(ids) != allowed:
        raise CommandRefused(code)
    return _Checkpoint(handoff.number, revision_number, allowed)


@dataclass(frozen=True)
class _Floor:
    number: int
    revision: int
    history: tuple[int, str] | None = None

    @classmethod
    def committed(cls, state: he3._State) -> _Floor:
        return cls(state.export_number, state.revision, (len(state.history), state.history_digest()))

    def check(self, state: he3._State) -> None:
        if state.export_number < self.number or state.revision < self.revision:
            raise CommandRefused("DECISION_ROLLBACK")
        if self.history is not None:
            length, digest = self.history
            if len(state.history) < length or he3._digest(he3._json(state.history[:length])) != digest:
                raise CommandRefused("DECISION_ROLLBACK")


class _Publication:
    def __init__(self, destination: Path) -> None:
        self.destination = destination
        self.archive = destination.with_name(f".hermes-retired-{destination.name}")
        self.journal = destination.with_name(f".hermes-journal-{destination.name}.json")
        self.current: _Checkpoint | None = None
        self.legacy_seals: list[Path] = []
        self.legacy_pending = False
        self.retired = False
        self.installed = False

    def load_archives(self, serving: _Checkpoint | None, just_retired: Path | None) -> list[_Floor]:
        if _entry(self.archive) is None:
            return []
        _directory(self.archive)
        with os.scandir(self.archive) as entries:
            archived = [Path(entry.path) for entry in entries]
        floors: list[_Floor] = []
        seen: set[int] = set()
        for path in archived:
            # Recovery has already verified this checkpoint and checked its floor.
            if just_retired is not None and path.parts == just_retired.parts:
                continue
            _directory(path)
            if path.name == "pending":
                self.legacy_pending = True
            elif match := _WITHDRAWAL.fullmatch(path.name):
                floors.append(_Floor(*map(int, match.groups())))
                self.legacy_seals.append(path)
            elif match := _RETIRED.fullmatch(path.name):
                published, number, revision, length, digest = match.groups()
                handoff = _checkpoint(path, _handoff(path), *_served(path))
                if handoff.number in seen or handoff.number != int(published):
                    raise CommandRefused("CHECKPOINT_INVALID")
                if serving and (serving.number <= handoff.number or serving.revision < handoff.revision):
                    raise CommandRefused("CHECKPOINT_INVALID")
                seen.add(handoff.number)
                floors.append(_Floor(handoff.number, handoff.revision))
                if number is not None:
                    if int(number) < handoff.number or int(revision) < handoff.revision:
                        raise CommandRefused("CHECKPOINT_INVALID")
                    anchor = (int(length), digest) if length is not None else None
                    floors.append(_Floor(int(number), int(revision), anchor))
            else:
                raise CommandRefused("CHECKPOINT_INVALID")
        return floors

    def retire(self, number: int | None = None, *, recorded: _Floor | None = None) -> Path | None:
        if number is None:
            if self.current is None:
                return None
            number = self.current.number
        name = str(number)
        if recorded is not None and recorded.history is not None:
            length, digest = recorded.history
            name += f"-{recorded.number}-{recorded.revision}-{length}-{digest}"
        retained = self.archive / name
        try:
            self.archive.mkdir(exist_ok=True)
            _directory(self.archive)
            if _entry(retained) is not None:
                raise CommandRefused("CHECKPOINT_INVALID")
            self.destination.rename(retained)
        except OSError:
            if recorded is not None:
                raise CommandRefused("WITHDRAWAL_STILL_SERVING") from None
            raise
        self.retired = True
        self.current = None
        return retained

    def install(self, folder: Path) -> None:
        self.retire()
        if _entry(self.destination) is not None:
            raise CommandRefused("CHECKPOINT_INVALID")
        folder.rename(self.destination)
        self.installed = True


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


def _replace_bytes(path: Path, data: bytes) -> None:
    with TemporaryDirectory(prefix=".hermes-write-", dir=path.parent) as temporary:
        staged = Path(temporary) / "state"
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)


def _write_decision(path: Path, data: bytes) -> None:
    try:
        _replace_bytes(path, data)
    except OSError:
        raise DecisionRefused("DECISION_UNWRITABLE", "decision pair") from None


@dataclass(frozen=True, repr=False)
class _Images:
    store: bytes
    marker: bytes

    def digests(self) -> tuple[str, str]:
        return report.sha256(self.store), report.sha256(self.marker)

    @classmethod
    def from_state(cls, state: he3._State) -> _Images:
        return cls(he3._json(state.store()), he3._json(state.marker()))

    def inspect(self, approved: set[bytes]) -> _Pair:
        state = he3._replay(he3._decode(self.store, "store"), approved)
        try:
            he3._check_marker(he3._decode(self.marker, "marker"), state)
        except DecisionRefused as error:
            return _Pair(self, state, error)
        return _Pair(self, state)


@dataclass(frozen=True, repr=False)
class _Pair:
    images: _Images
    state: he3._State
    marker_error: DecisionRefused | None = None

    @property
    def withdrawn(self) -> frozenset[str]:
        policy = self.state.policy
        return frozenset(key for key, decision in policy.decisions.items() if decision.withdrawn) if policy else frozenset()


_Binding = tuple[tuple[int, int, str], tuple[int, int, str]]


def _binding(store: DecisionStore) -> _Binding:
    store_dir = store.store_path.parent.stat()
    marker_dir = store.marker_path.parent.stat()
    return ((store_dir.st_dev, store_dir.st_ino, store.store_path.name),
            (marker_dir.st_dev, marker_dir.st_ino, store.marker_path.name))


def _fields(value: object, names: str) -> dict:
    if not isinstance(value, dict) or value.keys() != set(names.split()):
        raise ValueError
    return value


def _counter(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError
    return value


def _digest_field(value: object) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ValueError
    return value


def _floor_field(value: object) -> _Floor:
    row = _fields(value, "number revision history")
    history = row["history"]
    anchor = None
    if history is not None:
        if not isinstance(history, list) or len(history) != 2:
            raise ValueError
        anchor = (_counter(history[0]), _digest_field(history[1]))
    return _Floor(_counter(row["number"]), _counter(row["revision"]), anchor)


@dataclass(frozen=True, repr=False)
class _Prepared:
    operation: str
    before: _Floor
    digests: tuple[str, str]
    after: _Images

    @classmethod
    def read(cls, value: object) -> _Prepared:
        row = _fields(value, "operation before digests after")
        pair = row["digests"]
        images = _fields(row["after"], "store marker")
        if (row["operation"] not in ("withdrawal", "reservation")
                or not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(value, str) for value in images.values())):
            raise ValueError
        before = _floor_field(row["before"])
        if before.history is None:
            raise ValueError
        after = _Images(bytes.fromhex(images["store"]), bytes.fromhex(images["marker"]))
        if max(len(after.store), len(after.marker)) > _BYTE_LIMIT:
            raise ValueError
        return cls(row["operation"], before, (_digest_field(pair[0]), _digest_field(pair[1])), after)

    def classify(self, images: _Images) -> str:
        store, marker = images.digests()
        after_store, after_marker = self.after.digests()
        if (store, marker) == self.digests:
            return "before"
        if (store, marker) == (self.digests[0], after_marker):
            return "marker-only"
        if (store, marker) == (after_store, after_marker):
            return "after"
        return "advanced"

    def validate(self, approved: set[bytes]) -> tuple[_Pair, InventoryItem | None]:
        if max(len(self.after.store), len(self.after.marker)) > _BYTE_LIMIT:
            raise CommandRefused("INPUT_TOO_LARGE")
        pair = self.after.inspect(approved)
        if pair.marker_error is not None:
            raise pair.marker_error
        state = pair.state
        self.before.check(state)
        assert self.before.history is not None
        events = state.history[self.before.history[0]:]
        if self.operation == "reservation":
            if (state.export_number <= self.before.number or state.revision != self.before.revision
                    or len(events) > 1 or (events and not events[0]["reservation"])):
                raise CommandRefused("CHECKPOINT_INVALID")
            return pair, None
        if (state.export_number != self.before.number or state.revision != self.before.revision + 1
                or len(events) != 1):
            raise CommandRefused("CHECKPOINT_INVALID")
        incoming, change, reservation = he3._parse_event(events[0], len(state.history))
        if (reservation or change is None or not change[1].withdrawn or set(incoming.facts) != {change[0]}
                or incoming.facts[change[0]].candidate):
            raise CommandRefused("CHECKPOINT_INVALID")
        ident = change[0]
        return pair, InventoryItem(ident, "content", "", incoming.facts[ident].grade, False, (), (), None, None)


@dataclass(frozen=True, repr=False)
class _Journal:
    binding: _Binding
    floor: _Floor
    prepared: _Prepared | None = None

    @classmethod
    def read(cls, path: Path, binding: _Binding) -> _Journal:
        try:
            data = _read(path, "CHECKPOINT_INVALID", limit=_JOURNAL_LIMIT)
        except CommandRefused:
            raise CommandRefused("CHECKPOINT_INVALID") from None
        try:
            row = _fields(strict_json(data), "version binding floor prepared")
            if row["version"] != 1:
                raise ValueError
            if row["binding"] != [list(location) for location in binding]:
                raise CommandRefused("PATH_REFUSED")
            prepared = _Prepared.read(row["prepared"]) if row["prepared"] is not None else None
            return cls(binding, _floor_field(row["floor"]), prepared)
        except (ValueError, RecursionError):
            raise CommandRefused("CHECKPOINT_INVALID") from None

    def write(self, path: Path) -> None:
        def floor_value(floor: _Floor) -> dict:
            return {"number": floor.number, "revision": floor.revision, "history": floor.history}

        intent = self.prepared
        prepared = None if intent is None else {
            "operation": intent.operation, "before": floor_value(intent.before), "digests": intent.digests,
            "after": {"store": intent.after.store.hex(), "marker": intent.after.marker.hex()},
        }
        data = he3._json({"version": 1, "binding": self.binding, "floor": floor_value(self.floor),
                         "prepared": prepared})
        if len(data) > _JOURNAL_LIMIT:
            raise CommandRefused("INPUT_TOO_LARGE")
        _replace_bytes(path, data)


class _DraftStore(DecisionStore):
    """Run HE3 transitions against verified state and capture its exact persistence image."""

    def __init__(self, store: DecisionStore, state: he3._State) -> None:
        super().__init__(store.store_path, store.marker_path)
        self.state = state
        self.proposed = state

    def _load(self, approved: set[bytes]) -> he3._State:
        return self.state

    def _persist(self, state: he3._State) -> None:
        self.proposed = state


class _Recovery:
    def __init__(self, publication: _Publication, store: DecisionStore, approved: set[bytes]) -> None:
        self.publication = publication
        self.store = store
        self.approved = approved
        self.binding = _binding(store)
        self.pair = self.read_pair()

    def read_images(self) -> _Images:
        return _Images(_read(self.store.store_path, "DECISION_UNREADABLE"),
                       _read(self.store.marker_path, "DECISION_UNREADABLE"))

    def read_pair(self) -> _Pair:
        return self.read_images().inspect(self.approved)

    def write_journal(self, journal: _Journal) -> None:
        journal.write(self.publication.journal)
        self.journal = journal

    def seal(self) -> None:
        self.write_journal(replace(self.journal, floor=_Floor.committed(self.pair.state), prepared=None))

    def _fresh_installation(self) -> bool:
        state = self.pair.state
        return (state.export_number == 0 and not any(event["reservation"] for event in state.history)
                and _entry(self.publication.destination) is None and _entry(self.publication.archive) is None)

    def _load_journal(self) -> _Journal:
        path = self.publication.journal
        try:
            present = _entry(path) is not None
            if not present and self._fresh_installation():
                return _Journal(self.binding, _Floor.committed(self.pair.state))
        except (OSError, CommandRefused):
            raise CommandRefused("CHECKPOINT_INVALID") from None
        if not present:
            raise CommandRefused("CHECKPOINT_INVALID")
        return _Journal.read(path, self.binding)

    def resume(self) -> None:
        """S1–S3. Check the durable floor, retire withdrawals, then reconcile."""
        self.journal = self._load_journal()
        prepared = self.journal.prepared
        position = prepared.classify(self.pair.images) if prepared is not None else None
        marker_error = self.pair.marker_error
        state = self.pair.state
        recoverable = marker_error is None or position == "marker-only"
        if recoverable:
            self.journal.floor.check(state)
        serving, just_retired = self._resume_serving(prepared, position, recoverable)

        archive_floors = self.publication.load_archives(serving, just_retired)
        if marker_error is not None and position != "marker-only":
            if self.publication.legacy_pending:
                raise CommandRefused("WITHDRAWAL_PENDING")
            raise marker_error
        for floor in archive_floors:
            floor.check(state)
        if self.publication.legacy_seals and marker_error is None:
            committed = _Floor.committed(state)
            if just_retired is None or self.journal.floor != committed:
                self.write_journal(replace(self.journal, floor=committed))
            for seal in self.publication.legacy_seals:
                seal.rmdir()
        if self.publication.legacy_pending:
            raise CommandRefused("WITHDRAWAL_PENDING")
        if prepared is None:
            return

        after, target = prepared.validate(self.approved)
        self._check_prepared_base(prepared, position)
        if position in ("before", "marker-only"):
            self.commit(prepared, after)
        elif position == "after":
            self.seal()
        else:
            self.advance(target)

    def _resume_serving(
        self, prepared: _Prepared | None, position: str | None, recoverable: bool,
    ) -> tuple[_Checkpoint | None, Path | None]:
        folder = self.publication.destination
        if _entry(folder) is None:
            return None, None
        snapshot, digests = _served(folder)
        state = self.pair.state
        recorded = None
        if self.pair.marker_error is None and snapshot.entries.keys() & self.pair.withdrawn:
            recorded = _Floor.committed(state)
        retire = recorded is not None or (
            recoverable and self._prepared_serves(prepared, position, snapshot)
        )
        try:
            handoff = _handoff(folder)
        except CommandRefused:
            if retire:
                self.publication.retire(self.journal.floor.number, recorded=recorded)
            raise
        just_retired = self.publication.retire(handoff.number, recorded=recorded) if retire else None
        serving = _checkpoint(just_retired or folder, handoff, snapshot, digests)
        if recoverable:
            _Floor(serving.number, serving.revision).check(state)
        if just_retired is None:
            self.publication.current = serving
        if recorded is not None:
            self.write_journal(replace(self.journal, floor=recorded))
        return serving, just_retired

    def _prepared_serves(self, prepared: _Prepared | None, position: str | None, snapshot: Snapshot) -> bool:
        if prepared is None or prepared.operation != "withdrawal":
            return False
        try:
            _, target = prepared.validate(self.approved)
            self._check_prepared_base(prepared, position)
        except (CommandRefused, DecisionRefused):
            # Reconciliation reports intent errors after verifying the checkpoints.
            return False
        return target is not None and target.id in snapshot.entries

    def _check_prepared_base(self, prepared: _Prepared, position: str | None) -> None:
        state = self.pair.state
        if position in ("before", "marker-only") and _Floor.committed(state) != prepared.before:
            raise CommandRefused("DECISION_ROLLBACK")
        if position == "advanced":
            prepared.before.check(state)
            if _Floor.committed(state) == prepared.before:
                raise CommandRefused("DECISION_ROLLBACK")

    def advance(self, target: InventoryItem | None) -> None:
        state = self.pair.state
        if target is None or target.id in self.pair.withdrawn:
            self.seal()
            return

        if state.policy is None:
            raise CommandRefused("DECISION_ROLLBACK")
        rules = state.policy.rules
        inventory = Inventory("", True, (target,))
        policy = PolicyInput(inventory, _empty_selection(inventory), rules.revision, rules.data)
        self.withdraw(policy, target.id, tuple(self.approved), next(iter(rules.grades.rank)))

    def prepare(self, operation: str, proposed: he3._State) -> None:
        """S4 or S8. Persist one exact HE3 proposal before changing the pair."""
        before = _Floor.committed(self.pair.state)
        prepared = _Prepared(operation, before, self.pair.images.digests(), _Images.from_state(proposed))
        after, _ = prepared.validate(self.approved)
        self.write_journal(replace(self.journal, floor=before, prepared=prepared))
        self.commit(prepared, after)

    def commit(self, prepared: _Prepared, after: _Pair) -> None:
        """S5–S7. Retire affected bytes, replay missing writes in HE3 order, and seal."""
        if _binding(self.store) != self.binding:
            raise CommandRefused("PATH_REFUSED")
        images = self.read_images()
        position = prepared.classify(images)
        if position == "advanced" or images != self.pair.images:
            raise CommandRefused("DECISION_MISMATCH")
        current = self.publication.current
        if current is not None and current.ids & after.withdrawn:
            self.publication.retire()
        if position == "before":
            _write_decision(self.store.marker_path, prepared.after.marker)
        if position in ("before", "marker-only"):
            _write_decision(self.store.store_path, prepared.after.store)
        self.pair = self.read_pair()
        if self.pair.marker_error is not None:
            raise self.pair.marker_error
        if self.pair.images != prepared.after:
            raise CommandRefused("DECISION_MISMATCH")
        self.seal()

    def withdraw(self, policy: PolicyInput, ident: str, approvals: tuple[bytes, ...], fallback_grade: str) -> None:
        if ident in self.pair.withdrawn:
            return
        inventory = replace(policy.inventory, items=tuple(row for row in policy.inventory.items if row.id == ident))
        policy = replace(policy, inventory=inventory, selection=_empty_selection(inventory))
        draft = _DraftStore(self.store, self.pair.state)
        effective = draft.evaluate(policy, approvals=approvals)
        draft.set_decision(policy, ident, grade=effective.effective_grades.get(ident, fallback_grade),
                           withdrawn=True, approvals=approvals)
        self.prepare("withdrawal", draft.proposed)

    def reserve(self, policy: PolicyInput, number: int, approvals: tuple[bytes, ...]) -> DecisionResult:
        draft = _DraftStore(self.store, self.pair.state)
        reserved = draft.reserve_export(policy, number, approvals=approvals)
        self.prepare("reservation", draft.proposed)
        return reserved


def _empty_selection(inventory: Inventory) -> Selection:
    return Selection(inventory.commit, inventory.synthetic, (), {}, ())


@dataclass(frozen=True, repr=False)
class _SourceInput:
    pin: _SourcePin
    data: bytes
    digest: str
    forms_data: bytes
    forms: Mapping[str, Form]
    inventory: Inventory


def _source_preflight(request: Request) -> _SourceInput:
    head = _checkout_head(request.checkout)
    if not _COMMIT.fullmatch(head):
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    _directory(request.source_root)
    data = _read(request.source_list, "SOURCE_LIST_UNREADABLE", preserve_io=True)
    digest = report.sha256(data)
    pin = _SOURCE_PINS.get(digest)
    if pin is None or pin.layout != "invented":
        raise CommandRefused("SOURCE_LIST_UNPINNED")
    if pin.commit != head:
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    forms_data = _read(request.forms, preserve_io=True)
    forms = parse_forms(forms_data)
    inventory = parse_inventory(data, forms)
    if inventory.commit != head:
        raise CommandRefused("SOURCE_COMMIT_MISMATCH")
    return _SourceInput(pin, data, digest, forms_data, forms, inventory)


def _approvals(
    request: Request, failed_paths: set[Path],
) -> tuple[set[bytes], tuple[bytes, ...], CommandRefused | DecisionRefused | None]:
    approved: set[bytes] = set()
    supplied: list[bytes] = []
    refusal = None
    for name in _INVENTED_APPROVALS:
        path = request.checkout.parent / name
        if path in failed_paths:
            continue
        requested = path in request.approvals
        with _defer_io(failed_paths, path):
            if _entry(path) is None and not requested:
                continue
            try:
                data = _read(path, preserve_io=True)
                approved.update(he3._approval_records((data,)))
            except (CommandRefused, DecisionRefused) as error:
                if requested:
                    refusal = error
            else:
                if requested:
                    supplied.append(data)
    return approved, tuple(supplied), refusal


def _build(request: Request, recovery: _Recovery, source: _SourceInput, approvals: tuple[bytes, ...]) -> None:
    """S4 and S8–S9. Screen fresh work, reserve its number and install a verified stage."""
    if request.export_number <= recovery.pair.state.export_number:
        raise CommandRefused("EXPORT_NUMBER_NOT_INCREASING")
    grade_data = _read(request.grade_rules)
    grades = parse_grade_rules(grade_data)
    inventory = source.inventory
    policy = PolicyInput(inventory, _empty_selection(inventory), request.rule_revision, grade_data)
    if request.withdraw is not None:
        recovery.withdraw(policy, request.withdraw, approvals, next(iter(grades.rank)))

    locator_data = _read(request.locator_rules)
    selection = select(inventory, source.forms, grades, _parts(request, inventory))
    policy = replace(policy, selection=selection)
    reserved = recovery.reserve(policy, request.export_number, approvals)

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
        bindings = {"source_list": source.data, "forms": source.forms_data, "grade_rules": grade_data,
                    "locator_rules": locator_data}
        receipt = report.build_report(audited, source=source.pin.source, commit=inventory.commit, inputs=bindings,
                                      source_list_sha256=source.digest)
        if len(receipt) > _BYTE_LIMIT:
            raise CommandRefused("INPUT_TOO_LARGE")
        if request.evidence is not None:
            report.verify_report(_read(request.evidence), receipt)
        (stage / "inventory.json").write_bytes(expected_inventory)
        (stage / "audit-report").write_bytes(receipt)
        report.write_handoff(stage, commit=inventory.commit, decision=reserved)
        recovery.publication.install(stage)


def run_export(request: Request) -> Outcome:
    """Serialize cooperating writers, then return a payload-free command result."""
    if request.withdraw is not None and not _valid_name(request.withdraw, _CONTROL_COMMIT):
        return Outcome("INVALID_SYNTAX", 2)
    publication = None
    try:
        request, failed_paths = _validate_roles(request)
        source_error = None
        source = None
        if not failed_paths:
            try:
                # Source inputs are used together. Stop the entire preflight on its first I/O failure.
                with _defer_io(failed_paths, request.checkout, request.source_root, request.source_list, request.forms):
                    source = _source_preflight(request)
            except (CommandRefused, SelectionRefused, SourceRefused) as error:
                source_error = error
            except RecursionError:
                source_error = CommandRefused("EXPORT_IO_REFUSED")
        publication = _Publication(request.publication)
        store = DecisionStore(request.store, request.marker)
        recovery_paths = {request.publication_root, request.publication, request.store, request.marker}
        if failed_paths & recovery_paths:
            # Recovery cannot verify the serving checkpoint and decision pair without these paths.
            raise CommandRefused("EXPORT_IO_REFUSED")
        with ExitStack() as locks:
            # Cooperating writers lock both registered decision directories through install.
            for root in sorted({request.publication_root, request.store.parent, request.marker.parent}):
                try:
                    locks.enter_context(RootLock(root))
                except ValueError:
                    raise CommandRefused("EXPORT_BUSY") from None
            approved, approvals, approval_error = _approvals(request, failed_paths)
            recovery = _Recovery(publication, store, approved)
            recovery.resume()
            if failed_paths:
                raise CommandRefused("EXPORT_IO_REFUSED")
            if source_error is not None:
                raise source_error
            if approval_error is not None:
                raise approval_error
            assert source is not None
            _build(request, recovery, source, approvals)
    except (CommandRefused, DecisionRefused, SelectionRefused, SourceRefused, SnapshotRefused,
            audit.AuditRefused, report.ReportRefused) as error:
        return Outcome(error.code, 1, bool(publication and publication.retired))
    except (OSError, RuntimeError, ValueError):
        retired = bool(publication and publication.retired)
        if publication and publication.installed:
            return Outcome("OK", retired=retired, cleanup_failed=True)
        return Outcome("EXPORT_IO_REFUSED", 1, retired)
    return Outcome("OK", retired=publication.retired)
