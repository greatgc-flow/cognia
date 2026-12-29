"""Local knowledge base backup, verified restore and explicit binding changes."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import tomllib
from contextlib import contextmanager
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from unicodedata import category
from uuid import uuid4

from cognia.application import evidence, evidence_config, ingest, kb_setup, refusal, schema_refusal
from cognia.application.facade import BUSY_TEXT, MOVED_TEXT, classified_storage_text
from cognia.application.next_command import set_home
from cognia.application.policy_config import PolicyConfigError, parse_policy_slo_config, service_config_path
from cognia.application.private_folders import (
    FolderNotPrivate,
    _FolderProblem,
    check_config,
    directory_prefix,
    problem,
)
from cognia.application.redact import redact
from cognia.contracts.ports import NotFound
from cognia.storage import catalogue, namespace, publish
from cognia.storage.backup import copy_sqlite_snapshot
from cognia.storage.migrations import SchemaNewer


_MANIFEST = "cognia-backup.json"
_SIDECAR = "kb-entry.json"
_MARKER = ".cognia-root"
_LAYOUT = "Choose plain, separate folders for the knowledge base and backup."
_OCCUPIED = "Choose an absent or empty destination folder."
_INVALID = "Backup manifest is invalid or contains an unsafe path."
_MOVE = "Use --from with the old service folder of this moved knowledge base."
_DIFFERENT = "This service_root already has different settings. Choose a new folder."
_ALIAS = "Backup refused: a source entry is not a plain file or folder."
_FAILED = "Could not complete the knowledge base operation. Check the folders and run the command again."
_DENIED = "Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server."
_CONTAINS = ("Your documents and every captured version, also removed ones still in history. "
             "Not encrypted: anyone who can read this folder can read them.")
_SERVICE_DATABASES = {"publication.sqlite", "lease.sqlite3"}
_SERVICE_FILES = _SERVICE_DATABASES | {".capture-import"}
_ROOT_DATABASES = {"publication.sqlite", "capture.sqlite"}
_PROJECTION_DATABASES = {catalogue.NAME.casefold(), publish._LEXICAL.casefold()}
_SQLITE_SIDECAR = re.compile(r"(.+)-(?:wal|shm|journal)")
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])", re.IGNORECASE)
_SEMANTIC_DB = re.compile(r"semantic-[0-9a-f]{16}\.sqlite\Z")
_SEMANTIC_TEMP = re.compile(r"semantic-[0-9a-f]{16}\.[0-9a-f]{32}\.tmp(?:-wal|-shm|-journal)?")
_BUFFER = 1024 * 1024


class BackupRefused(ValueError):
    def __init__(self, message: str, code: str = "INVALID_REQUEST"):
        super().__init__(message)
        self.code = code


class Unconfigured(Exception):
    """The selected knowledge base has no recorded settings."""


def failure(exc: Exception) -> tuple[str, str, bool] | None:
    if isinstance(exc, kb_setup.SetupRefused):
        return exc.code, str(exc), exc.retryable
    if isinstance(exc, BackupRefused):
        return exc.code, str(exc), False
    if isinstance(exc, refusal.Refused):
        return (*refusal.explain(exc), False)
    if isinstance(exc, namespace.NamespaceBusy):
        return "UNAVAILABLE", BUSY_TEXT, True
    if isinstance(exc, namespace.NamespaceMoved):
        return "CONFLICT", MOVED_TEXT, False
    if isinstance(exc, namespace.InconsistentMove):
        return "INVALID_REQUEST", _MOVE, False
    if isinstance(exc, SchemaNewer):
        return "PERMANENT_FAILURE", schema_refusal.message(saved=exc.saved), False
    if isinstance(exc, FolderNotPrivate):
        return None
    if message := classified_storage_text(exc):
        return "UNAVAILABLE", message, True
    if isinstance(exc, PolicyConfigError):
        return "INVALID_REQUEST", _LAYOUT, False
    if isinstance(exc, (OSError, sqlite3.Error, NotFound)):
        return "PERMANENT_FAILURE", _FAILED, False
    return None


def _display(value: str | Path) -> str:
    text = "".join(ascii(char)[1:-1] if category(char) in {"Cc", "Cf", "Cs"} else char
                   for char in redact(str(value)))
    return text if len(text) <= 700 else "..." + text[-697:]


def _component(name: str) -> bool:
    return bool(name and not name.endswith((".", " ")) and
                not any(char in '/\\:*?"<>|' or category(char) in {"Cc", "Cf", "Cs"} for char in name) and
                not _RESERVED.fullmatch(name.split(".")[0].rstrip(" ")))


def _folder(path: Path, *, missing: bool = False, message: str = _LAYOUT) -> Path:
    path = path.absolute()
    if not all(_component(part) for part in path.parts[1:]):
        raise BackupRefused(message)
    try:
        existing, absent = directory_prefix(path)
    except _FolderProblem:
        raise BackupRefused(message) from None
    if existing.resolve(strict=True) != existing or (absent is not None and not missing):
        raise BackupRefused(message)
    return existing.resolve(strict=True).joinpath(*path.relative_to(existing).parts)


def _disjoint(paths) -> None:
    if any(a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(paths, 2)):
        raise BackupRefused(_LAYOUT)


def _destination(path: Path) -> Path:
    parent = _folder(path.absolute().parent)
    target = _folder(parent / path.name, missing=True)
    if target.exists() and any(target.iterdir()):
        raise BackupRefused(_OCCUPIED)
    return target


def _plain(path: Path):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise BackupRefused(_ALIAS)
    if stat.S_ISDIR(info.st_mode):
        return info
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise BackupRefused(_ALIAS)
    return info


def _plain_file(path: Path):
    info = _plain(path)
    if not stat.S_ISREG(info.st_mode):
        raise BackupRefused(_ALIAS)
    return info


def _is_service(parts: tuple[str, ...]) -> bool:
    top = parts[0].casefold()
    return (len(parts) == 1 and top in _SERVICE_FILES or
            len(parts) > 1 and top == "evidence-receipts")


def _snapshot_needed(parts: tuple[str, ...], service: bool) -> bool:
    name = parts[-1].casefold()
    if len(parts) == 1:
        return name in (_SERVICE_DATABASES if service else _ROOT_DATABASES)
    return (not service and len(parts) == 2 and parts[0].casefold() == "projections"
            and (name in _PROJECTION_DATABASES or bool(_SEMANTIC_DB.fullmatch(name))))


def _excluded(parts: tuple[str, ...], *, service: bool) -> bool:
    name = parts[-1].casefold()
    sidecar = _SQLITE_SIDECAR.fullmatch(name)
    if sidecar and _snapshot_needed((*parts[:-1], sidecar[1]), service):
        return True
    if len(parts) == 1:
        if name in {".namespace.lock", ".namespace.lock.new", ".namespace.binding", ".namespace.binding.new",
                    ".capture-import.new"} or (name == ".capture-import" and not service):
            return True
    return (not service and parts[0].casefold() == "projections"
            and bool(_SEMANTIC_TEMP.fullmatch(name)))


def _walk(folder: Path, prefix: tuple[str, ...] = ()):
    for path in sorted(folder.iterdir()):
        parts = (*prefix, path.name)
        yield path, parts


def _source_files(folder: Path, *, service: bool, prefix: tuple[str, ...] = ()):
    for path, parts in _walk(folder, prefix):
        if _excluded(parts, service=service):
            continue
        top = parts[0].casefold()
        # The service allowlist omits private snapshots. Output and restore stages are siblings of the target.
        if service and top not in _SERVICE_FILES | {"evidence-receipts"}:
            continue
        info = _plain(path)
        if not _component(path.name):
            raise BackupRefused(_ALIAS)
        if stat.S_ISDIR(info.st_mode):
            if service and top != "evidence-receipts":
                raise BackupRefused(_ALIAS)
            yield from _source_files(path, service=service, prefix=parts)
        elif not service or _is_service(parts):
            yield path, parts
        else:
            raise BackupRefused(_ALIAS)


def _signature(info):
    # On Windows st_ctime_ns differs between a path and an open handle of the same file.
    return info.st_dev, info.st_ino, info.st_nlink, info.st_size, info.st_mtime_ns


def _transfer(source: Path, destination: Path | None = None) -> tuple[int, str]:
    before = _signature(_plain_file(source))
    digest = sha256()
    size = 0
    with source.open("rb") as reader:
        if _signature(os.fstat(reader.fileno())) != before:
            raise BackupRefused(_ALIAS)
        if destination is None:
            while chunk := reader.read(_BUFFER):
                digest.update(chunk)
                size += len(chunk)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as writer:
                while chunk := reader.read(_BUFFER):
                    digest.update(chunk)
                    size += len(chunk)
                    if writer.write(chunk) != len(chunk):
                        raise OSError("Incomplete knowledge base file write")
                writer.flush()
                os.fsync(writer.fileno())
    if _signature(_plain_file(source)) != before or size != before[3]:
        raise OSError("Knowledge base source changed during read")
    return size, digest.hexdigest()


def _write_json(path: Path, document: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(document, stream, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def _json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise BackupRefused(_INVALID)
    return result


def _read_json(path: Path, *, private: bool = False):
    try:
        _plain_file(path)
        if private:
            publish._qualify(path, directory=False)
        stream = publish._file(path, writable=False) if private else path.open("rb")
        with stream as data:
            return json.load(data, object_pairs_hook=_json_object)
    except (FileNotFoundError, UnicodeError, ValueError, RecursionError, NotFound):
        raise BackupRefused(_INVALID) from None


@contextmanager
def _stage(parent: Path, kind: str, *, private: bool = False):
    stage = parent / f".kb-{kind}-{uuid4().hex}"
    stage.mkdir(mode=0o700)
    identity = stage.lstat()
    try:
        if private:
            namespace.prepare_data_root(stage)
        yield stage
    finally:
        try:
            current = _plain(stage)
        except FileNotFoundError:
            current = None
        if current is not None:
            if not stat.S_ISDIR(current.st_mode) or not os.path.samestat(identity, current):
                raise BackupRefused(_LAYOUT)
            shutil.rmtree(stage)


def _commit(stage: Path, target: Path) -> None:
    removed = False
    if _destination(target).exists():
        try:
            target.rmdir()
        except OSError as exc:
            if target.is_dir() and any(target.iterdir()):
                raise BackupRefused(_OCCUPIED) from exc
            raise
        removed = True
    try:
        stage.rename(target)
    except OSError:
        if removed:
            try:
                target.mkdir(mode=0o700)
            except FileExistsError:
                pass
        raise


def _verify_owner(config, name, scopes) -> None:
    actor = config.identity
    if (actor.role != "owner" or actor.namespace != name or
            scopes is not None and set(scopes) != set(actor.effective_scope_ids)):
        raise BackupRefused(_DENIED, "DENIED")


def _config_document(selector: Path):
    location = service_config_path()
    if location is None:
        return None, {}, {}
    from cognia.application.wiring import _service_config_locations

    given, resolved = _service_config_locations(location, selector)
    _folder(given.parent, missing=True)
    if given != resolved:
        raise BackupRefused(_LAYOUT)
    document = {}
    if publish._managed_exists(given):
        publish._qualify(given, directory=False)
        try:
            with publish._file(given, writable=False) as stream:
                document = tomllib.loads(stream.read().decode("utf-8"))
        except (UnicodeError, tomllib.TOMLDecodeError):
            raise PolicyConfigError("INVALID_CONFIG_SYNTAX", "Invalid service TOML") from None
    settings = parse_policy_slo_config(document)
    evidence_config.scan((given, resolved), document.get("evidence", []), settings.slo,
                         max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds,
                         local_selector=selector)
    entries = {evidence_config.resolve_config_path(Path(item["service_root"])): item
               for item in document.get("evidence", [])}
    return given, document, entries


def _strict_entry(raw: dict, document: dict):
    settings = parse_policy_slo_config(document)
    return evidence_config._entry(raw, settings.slo,
                                  max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds)


def _same_config(expected, actual) -> bool:
    return actual is not None and (
        expected.service_root, expected.identity, expected.registered_roots, expected.root_id, expected.semantic
    ) == (actual.service_root, actual.identity, actual.registered_roots, actual.root_id, actual.semantic)


def _path_free(raw: dict) -> dict:
    return {key: val for key, val in raw.items() if key not in {"service_root", "import_roots"}}


def _at(entry: dict, service: Path, roots: dict[str, Path]) -> dict:
    return dict(_path_free(entry), service_root=service.as_posix(),
                import_roots={name: path.as_posix() for name, path in roots.items()})


def _from_bundle(entry: object, layout: Path, manifest_path: Path) -> dict:
    try:
        if not isinstance(entry, dict) or {"service_root", "import_roots"} & entry.keys():
            raise BackupRefused(_INVALID)
        names = entry.get("root_names")
        if (not isinstance(names, list) or not all(isinstance(name, str) and _component(name) for name in names)
                or len({name.casefold() for name in names}) != len(names)
                or "service" in {name.casefold() for name in names}):
            raise BackupRefused(_INVALID)
        raw = _at({key: val for key, val in entry.items() if key != "root_names"},
                  layout / "service", {name: layout / name for name in names})
        settings = parse_policy_slo_config({})
        evidence_config.scan((manifest_path, manifest_path.resolve()), [raw], settings.slo,
                             max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds)
        return raw
    except (PolicyConfigError, _FolderProblem, TypeError):
        raise BackupRefused(_INVALID) from None


def _qualify_marker(config) -> None:
    root = config.registered_roots[config.identity.namespace, config.root_id]
    try:
        _plain_file(root / _MARKER)
        publish._qualify(root / _MARKER, directory=False)
    except FileNotFoundError:
        raise refusal.Refused("ROOT_UNMARKED", root_id=config.root_id) from None
    except (BackupRefused, NotFound):
        raise BackupRefused(_LAYOUT) from None
    ingest.qualify_import_root(config.identity, config.root_id, root)


def _save_files(inputs, stage: Path, snapshots: Path) -> list[dict]:
    records = []
    for folder, prefix, service in inputs:
        (stage / prefix).mkdir(parents=True)
        for source, parts in _source_files(folder, service=service):
            relative = prefix + "/" + "/".join(parts)
            if _snapshot_needed(parts, service):
                snapshot = snapshots / f"{len(records)}-{source.name}"
                with publish._connect(source, create=False) as live, publish._connect(snapshot) as copy:
                    copy_sqlite_snapshot(live, copy)
                source = snapshot
            size, digest = _transfer(source, stage / relative)
            if _transfer(stage / relative) != (size, digest):
                raise OSError("Knowledge base copy verification failed")
            records.append({"path": relative, "size": size, "sha256": digest})
    return sorted(records, key=lambda row: row["path"])


def backup(facade, selector: Path, destination: Path, name: str, scopes) -> dict:
    config = getattr(facade, "_config", None)
    if config is None:
        raise Unconfigured()
    _verify_owner(config, name, scopes)
    check_config(config, selector)
    service = _folder(config.service_root)
    target = _destination(destination)
    location, document, entries = _config_document(service)
    raw = entries.get(service)
    if raw is None or location is None or not _same_config(_strict_entry(raw, document), config):
        raise Unconfigured()
    roots = {root_id: _folder(path) for (_, root_id), path in config.registered_roots.items()}
    _disjoint([service, *roots.values(), target, location, namespace._REGISTRY.resolve()])
    entry = _path_free(raw) | {"root_names": sorted(roots)}
    _from_bundle(entry, target, target.parent / _MANIFEST)
    _qualify_marker(config)
    inputs = [(service, "service", True), *((path, "roots/" + root_id, False) for root_id, path in roots.items())]
    with namespace.open_namespace(name, authorities=[(name, service / publish._STATE)],
                                  import_roots=config.registered_roots):
        with _stage(target.parent, "output") as stage:
            with _stage(service, "snapshot", private=True) as snapshots:
                records = _save_files(inputs, stage, snapshots)
            manifest = {"format": 1, "entry": entry, "files": records}
            _records(manifest, entry)
            _write_json(stage / _MANIFEST, manifest)
            _commit(stage, target)
    return {"backup": _display(target), "files": len(records),
            "bytes": sum(record["size"] for record in records), "contains": _CONTAINS}


def _records(manifest, entry: dict) -> dict[str, tuple[int, str]]:
    if (not isinstance(manifest, dict) or manifest.keys() != {"format", "entry", "files"} or
            type(manifest["format"]) is not int or manifest["format"] != 1 or not isinstance(manifest["files"], list)):
        raise BackupRefused(_INVALID)
    names = set(entry["root_names"])
    prefixes: dict[str, tuple[str, bool]] = {}
    files = {}
    for record in manifest["files"]:
        if not isinstance(record, dict) or record.keys() != {"path", "size", "sha256"}:
            raise BackupRefused(_INVALID)
        path, size, digest = record["path"], record["size"], record["sha256"]
        if (not isinstance(path, str) or type(size) is not int or size < 0 or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise BackupRefused(_INVALID)
        parts = tuple(path.split("/"))
        if not all(map(_component, parts)):
            raise BackupRefused(_INVALID)
        service = parts[0] == "service"
        if service and len(parts) > 1 and _is_service(parts[1:]):
            relative = parts[1:]
        elif len(parts) > 2 and parts[0] == "roots" and parts[1] in names:
            relative = parts[2:]
        else:
            raise BackupRefused(_INVALID)
        if _excluded(relative, service=service):
            raise BackupRefused(_INVALID)
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            key = prefix.casefold()
            is_file = index == len(parts)
            if key in prefixes and (is_file or prefixes[key] != (prefix, False)):
                raise BackupRefused(_INVALID)
            prefixes[key] = (prefix, is_file)
        files[path] = (size, digest)
    marker = files.get(f"roots/{entry['root_id']}/{_MARKER}")
    if marker is None or not 1 <= marker[0] <= 4096:
        raise BackupRefused(_INVALID)
    return files


def _damaged(path: str) -> BackupRefused:
    return BackupRefused(f"Backup is damaged: {_display(path)}.", "PERMANENT_FAILURE")


def _verify_payload(folder: Path, files: dict, names: list[str]) -> None:
    seen = set()
    directories = {"service", "roots", *(f"roots/{name}" for name in names)}
    physical: set[str] = set()

    def check(directory: Path, prefix: tuple[str, ...] = ()) -> None:
        for path, parts in _walk(directory, prefix):
            rel = "/".join(parts)
            if rel == _MANIFEST:
                continue
            try:
                info = _plain(path)
                if not _component(path.name) or rel.casefold() in physical:
                    raise _damaged(rel)
                physical.add(rel.casefold())
                folder_entry = stat.S_ISDIR(info.st_mode)
                if folder_entry and rel in files:
                    raise _damaged(rel)
                if not folder_entry and (
                        rel not in files or info.st_size != files[rel][0] or _transfer(path) != files[rel]):
                    raise _damaged(rel)
                seen.add(rel)
            except (BackupRefused, FileNotFoundError):
                raise _damaged(rel) from None
            if folder_entry:
                check(path, parts)

    check(folder)
    missing = sorted((files.keys() | directories) - seen)
    if missing:
        raise _damaged(missing[0])


def restore(source: Path, destination: Path) -> dict:
    source = _folder(source)
    target = destination.absolute()
    location = service_config_path()
    _disjoint([source, target, namespace._REGISTRY.resolve(), *([location.resolve()] if location else [])])
    manifest_path = source / _MANIFEST
    manifest = _read_json(manifest_path)
    if not isinstance(manifest, dict):
        raise BackupRefused(_INVALID)
    entry = manifest.get("entry")
    raw = _from_bundle(entry, target, manifest_path)
    files = _records(manifest, entry)
    _verify_payload(source, files, entry["root_names"])
    target = _destination(target)
    if refused := problem(target, allow_missing=True):
        raise FolderNotPrivate(*refused)
    with _stage(target.parent, "restore", private=True) as stage:
        for name in ["service", *entry["root_names"]]:
            (stage / name).mkdir()
        for relative, expected in files.items():
            dest = stage / relative.removeprefix("roots/")
            if _transfer(source / relative, dest) != expected or _transfer(dest) != expected:
                raise _damaged(relative)
        _write_json(stage / "service" / _SIDECAR, entry)
        _commit(stage, target)
    service = target / "service"
    select_home = set_home(service) or "Set COGNIA_HOME to the restored service folder."
    next_command = "cognia kb "
    if raw["namespace"] != "local":
        next_command += f"--namespace {raw['namespace']} "
    return {"service_root": _display(service),
            "import_roots": {name: _display(target / name) for name in entry["root_names"]},
            "next": [select_home, next_command + "rebind"]}


def _translated(entry: dict, old: Path, target: Path) -> dict:
    roots = {}
    for name, value in entry["import_roots"].items():
        path = _folder(Path(value), missing=True, message=_MOVE)
        if not path.is_relative_to(old.parent):
            raise BackupRefused(_MOVE)
        roots[name] = target.parent / path.relative_to(old.parent)
    return _at(entry, target, roots)


def _render(entry: dict) -> str:
    def quote(value):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")

    roots = ", ".join(f"{quote(key)} = {quote(value)}" for key, value in entry["import_roots"].items())
    fields = [f"{key} = {quote(value)}" for key, value in entry.items() if key != "import_roots"]
    return "\n".join(["[[evidence]]", *fields, "import_roots = { " + roots + " }", ""])


def _matches(existing: dict, raw: dict) -> bool:
    if _path_free(existing) != _path_free(raw):
        return False
    return ({key: evidence_config.resolve_config_path(Path(value))
             for key, value in existing["import_roots"].items()} ==
            {key: evidence_config.resolve_config_path(Path(value)) for key, value in raw["import_roots"].items()})


def rebind(selector: Path, old_service: Path | None, name: str, scopes) -> dict:
    target = _folder(selector)
    location, document, entries = _config_document(target)
    if location is None:
        raise kb_setup.SetupRefused("Set COGNIA_SERVICE_CONFIG to the file to write.")
    sidecar = target / _SIDECAR
    restored = publish._managed_exists(sidecar)
    old = None
    selected = entries.get(target)
    if restored:
        if old_service is not None:
            raise BackupRefused(_MOVE)
        if refused := problem(target):
            raise FolderNotPrivate(*refused)
        raw = _from_bundle(_read_json(sidecar, private=True), target.parent, location)
    elif old_service is not None:
        old = _folder(old_service, missing=True, message=_MOVE)
        if old == target or old.exists() or old not in entries:
            raise BackupRefused(_MOVE)
        raw = _translated(entries[old], old, target)
    elif selected is not None:
        raw = selected
    else:
        raise Unconfigured()
    if selected is not None and not _matches(selected, raw):
        raise BackupRefused(_DIFFERENT)
    config = _strict_entry(raw, document)
    _verify_owner(config, name, scopes)
    check_config(config, selector)
    _disjoint([target, *config.registered_roots.values(), location, namespace._REGISTRY.resolve()])
    _qualify_marker(config)
    with namespace.prepare_rebind(name, target / publish._STATE, config.registered_roots, old) as commit:
        template = kb_setup._TEMPLATE.read_bytes() if not location.exists() else b""
        written = kb_setup.write_entry(target, _render(raw), new_file_prefix=template)
        _, _, reloaded = _config_document(target)
        opened = evidence.open_evidence(target, preserve_storage_faults=True, check_local_folders=True)
        if (target not in reloaded or not _matches(reloaded[target], raw) or
                not _same_config(config, getattr(opened, "_config", None))):
            raise BackupRefused(_DIFFERENT)
        rebound = commit()
        if restored:
            publish._qualify(sidecar, directory=False)
            sidecar.unlink()
    return {"service_root": _display(target), "rebound": rebound, "config_written": written}
