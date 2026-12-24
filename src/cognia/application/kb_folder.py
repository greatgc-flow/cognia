"""Inventory and ingest plain files under one authorized local import root."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from unicodedata import category

from cognia.application import refusal
from cognia.application.facade import (
    BUSY_TEXT,
    STORAGE_DAMAGED_TEXT,
    STORAGE_FULL_TEXT,
    STORAGE_LOCKED_TEXT,
    STORAGE_TEXT,
    classified_storage_text,
)
from cognia.application.redact import redact
from cognia.contracts.ports import AuthorityContext, NotFound
from cognia.storage.registered_roots import RegisteredRoots

_LIMIT = 1_048_576
_MANAGED = {
    ".cognia-root", "projections", ".capture-import", ".capture-import.new",
    ".namespace.lock", ".namespace.lock.new", ".namespace.binding", ".namespace.binding.new",
    *(name + suffix for name in ("capture.sqlite", "publication.sqlite")
      for suffix in ("", "-wal", "-shm", "-journal")),
}
_STATUSES = ("added", "updated", "unchanged", "skipped", "failed", "missing", "not_run")
_STOP = {BUSY_TEXT, STORAGE_FULL_TEXT, STORAGE_TEXT, STORAGE_LOCKED_TEXT, STORAGE_DAMAGED_TEXT}


@dataclass(frozen=True)
class Captured:
    source_id: str
    revision: int
    digest: str


@dataclass(frozen=True)
class Inventory:
    root: Path
    root_id: str
    reader: RegisteredRoots
    ctx: AuthorityContext
    captured: dict[str, Captured]
    published: set[tuple[str, int]] | None


def _error(code: str, message: str, *, retryable: bool = False) -> dict:
    return {"code": code, "safe_message": message, "retryable": retryable}


def _failed(error: dict) -> dict:
    return {"status": "failed", "reason": error["code"], "error": error}


def _skipped(reason: str) -> dict:
    return {"status": "skipped", "reason": reason}


def _display(path: str) -> str:
    safe = "".join(ascii(char)[1:-1] if category(char) in {"Cc", "Cf", "Cs"} else char
                   for char in redact(path))
    return safe if len(safe) <= 700 else "..." + safe[-697:]


def _reason(name: str, info: os.stat_result) -> str | None:
    attrs = getattr(info, "st_file_attributes", 0)
    mode = info.st_mode
    if stat.S_ISLNK(mode) or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "link"
    if name.rsplit("/", 1)[-1].startswith(".") or attrs & stat.FILE_ATTRIBUTE_HIDDEN:
        return "hidden"
    try:
        if refusal.spell(name) != name:
            return "name"
    except refusal.Refused:
        return "name"
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
        return "not_plain"
    if stat.S_ISREG(mode) and info.st_nlink != 1:
        return "hard_link"
    return None


def _enumerate(root: Path) -> tuple[dict[str, dict | None], set[str], set[str]]:
    """Collect candidate names and boundaries before processing ordered rows."""
    rows: dict[str, dict | None] = {}
    boundaries = set()
    plain_dirs = set()
    directories = [""]
    while directories:
        parent = directories.pop()
        try:
            with os.scandir(root / parent) as children:
                names = [child.name for child in children]
        except FileNotFoundError:
            if not parent:
                raise
            continue
        except OSError as exc:
            if classified_storage_text(exc) is not None:
                raise
            path = parent or "."
            rows[path] = _failed(_error("PERMANENT_FAILURE", "Could not read this folder."))
            boundaries.add(path)
            continue

        for basename in names:
            if not parent and basename.casefold() in _MANAGED:
                boundaries.add(basename)
                continue
            name = f"{parent}/{basename}" if parent else basename
            try:
                # Windows DirEntry.stat does not supply a usable link count.
                info = (root / name).lstat()
            except FileNotFoundError:
                rows[name] = {"status": "missing"}
                continue
            except OSError as exc:
                message = classified_storage_text(exc)
                error = (_error("UNAVAILABLE", message, retryable=True) if message is not None
                         else _error("PERMANENT_FAILURE", "Could not read this file."))
                rows[name] = _failed(error)
                boundaries.add(name)
                continue
            reason = _reason(name, info)
            if reason is None and stat.S_ISDIR(info.st_mode):
                directories.append(name)
                plain_dirs.add(name)
            else:
                rows[name] = _skipped(reason) if reason is not None else None
                boundaries.add(name)
    return rows, boundaries, plain_dirs


def _windows_names(
    inventory: Inventory, rows: dict[str, dict | None],
) -> tuple[dict[str, str], set[str]]:
    """Match alternate spellings only where the OS confirms the same plain file."""
    spellings: dict[str, list[str]] = {}
    for stored in sorted(inventory.captured):
        spellings.setdefault(os.path.normcase(stored), []).append(stored)
    names = {}
    aliases = set()
    for actual, row in rows.items():
        stored_names = spellings.get(os.path.normcase(actual))
        if row is not None or not stored_names:
            continue
        matches = []
        try:
            actual_info = (inventory.root / actual).lstat()
        except OSError as exc:
            if classified_storage_text(exc) is not None:
                raise
            continue
        for stored in stored_names:
            path = inventory.root / stored
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and _reason(stored, info) is None and os.path.samestat(info, actual_info):
                    matches.append(stored)
            except FileNotFoundError:
                continue
            except OSError as exc:
                if classified_storage_text(exc) is not None:
                    raise
        if matches:
            names[actual] = actual if actual in matches else matches[0]
            aliases.update(matches)
    return names, aliases


def _read(inventory: Inventory, name: str) -> bytes | dict:
    path = inventory.root / name
    try:
        info = path.lstat()
        reason = _reason(name, info)
        if reason is not None or not stat.S_ISREG(info.st_mode):
            return _skipped(reason or "not_plain")
        raw = inventory.reader.read(inventory.ctx, inventory.root_id, name, _LIMIT + 1)
    except NotFound:
        # The qualified reader deliberately masks ordinary access errors.
        try:
            path.lstat()
        except FileNotFoundError:
            return {"status": "missing"}
        except OSError as exc:
            return _read_failure(exc)
        return _failed(_error("PERMANENT_FAILURE", "Could not read this file."))
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, sqlite3.Error) as exc:
        return _read_failure(exc)
    if not raw:
        return _skipped("empty")
    if len(raw) > _LIMIT:
        return _skipped("too_large")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return _skipped("not_utf8")
    return raw


def _read_failure(exc: Exception) -> dict:
    message = classified_storage_text(exc)
    return _failed(_error("UNAVAILABLE", message, retryable=True) if message is not None
                   else _error("PERMANENT_FAILURE", "Could not read this file."))


def _ingest_file(
    inventory: Inventory, name: str, ordinal: int, capture: Callable[[str, int], dict],
    published_revisions: dict[str, int],
) -> dict:
    raw = _read(inventory, name)
    if isinstance(raw, dict):
        return raw
    previous = inventory.captured.get(name)
    if previous is not None and inventory.published is not None and (
            (previous.source_id, previous.revision) in inventory.published and sha256(raw).hexdigest() == previous.digest):
        return {"status": "unchanged"}

    try:
        result = capture(name, ordinal)
    except Exception as exc:
        message = classified_storage_text(exc)
        return _failed(_error("UNAVAILABLE", message, retryable=True) if message is not None
                       else _error("PERMANENT_FAILURE", "Evidence dispatch failed."))
    error = result["error"]
    if error is not None:
        code, message = refusal.explain(refusal.Refused("FILE_MISSING", root_id=inventory.root_id))
        if (error["code"], error["safe_message"]) == (code, message):
            return {"status": "missing"}
        return _failed(error)

    source = result["data"]["source_ref"]
    if previous is None or source["id"] != previous.source_id:
        return {"status": "added"}
    revision = (previous.revision if inventory.published is None
                else published_revisions.get(previous.source_id))
    if revision is None:
        return {"status": "added"}
    return {"status": "updated" if source["revision"] > revision else "unchanged"}


def ingest_folder(inventory: Inventory, capture: Callable[[str, int], dict]) -> dict:
    """Process one ordered walk and keep the completed prefix on a retryable stop."""
    rows, boundaries, plain_dirs = _enumerate(inventory.root)
    names, aliases = _windows_names(inventory, rows) if os.name == "nt" else ({}, set())
    if os.name == "nt":
        boundaries = {os.path.normcase(name) for name in boundaries}
    present = boundaries | {os.path.normcase(name) for name in plain_dirs}
    for name in inventory.captured.keys() - rows.keys() - aliases:
        parts = PurePosixPath(name).parents
        if (os.path.normcase(name) not in present
                and not any(os.path.normcase(parent.as_posix()) in boundaries for parent in parts)):
            rows[name] = {"status": "missing"}

    published_revisions: dict[str, int] = {}
    for source_id, revision in inventory.published or ():
        published_revisions[source_id] = max(revision, published_revisions.get(source_id, 0))

    counts = dict.fromkeys(_STATUSES, 0)
    files = []
    stop = None
    for ordinal, name in enumerate(sorted(rows), 1):
        row = rows[name]
        if stop is None:
            if row is None:
                row = _ingest_file(inventory, names.get(name, name), ordinal, capture, published_revisions)
            error = row.get("error")
            if error is not None and error["code"] == "UNAVAILABLE" and error["safe_message"] in _STOP:
                stop = error
        if stop is not None:
            row = {"status": "not_run", "reason": stop["code"], "error": stop}
        counts[row["status"]] += 1
        files.append({"path": _display(name), **row})
    return {"files": files, "counts": counts}
