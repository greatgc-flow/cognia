"""Shared policy for closed folders and top-down directory walks."""

import os
import unicodedata
from pathlib import Path

CONFIG = Path(__file__).with_name("closed_folders.txt")
LOCAL_CONFIG_NAME = "closed_folders.local.txt"


def _key(path):
    name = str(path)
    if os.name == "nt" and name.startswith("\\\\?\\"):
        name = "\\\\" + name[8:] if name[4:8].casefold() == "unc\\" else name[4:]
    # Decompose before case folding to preserve canonical equivalence.
    return tuple(
        unicodedata.normalize("NFC", unicodedata.normalize("NFD", part).casefold())
        for part in Path(os.path.abspath(name)).parts
    )


def _rules():
    local_config = CONFIG.with_name(LOCAL_CONFIG_NAME)
    for config in (CONFIG, local_config):
        try:
            lines = config.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            if config == CONFIG:
                raise
            continue

        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            walk_only = line.startswith("walk-only\t")
            folder = Path(line.removeprefix("walk-only\t").strip())
            if not folder.is_absolute():
                raise ValueError(f"{config.name}:{number}: expected an absolute folder")
            yield _key(folder), _key(folder.resolve()), walk_only


def _closed(path, rules, explicit_file=False):
    named, resolved = _key(path), _key(path.resolve())
    for folder, target, walk_only in rules:
        if any(key[:len(base)] == base for key in (named, resolved) for base in (folder, target)):
            if not (explicit_file and walk_only and named[:-1] == folder and resolved[:-1] == target
                    and not path.is_symlink() and path.is_file()):
                return True
    return False


def is_closed(path, *, explicit_file=False):
    """Check a path. Only an explicitly named immediate file can use walk-only."""
    return _closed(Path(path), tuple(_rules()), explicit_file)


def walk(root, *, onerror=None):
    """Yield os.walk triples, pruning closed folders, symlinks and junctions."""
    rules = tuple(_rules())
    root = Path(root)

    def allowed(path):
        return not (path.is_symlink() or path.is_junction() or _closed(path, rules))

    if allowed(root):
        for here, dirs, files in os.walk(root, onerror=onerror):
            parent = Path(here)
            dirs[:] = [name for name in dirs if allowed(parent / name)]
            files[:] = [name for name in files if allowed(parent / name)]
            permitted = set(dirs)
            yield here, dirs, files
            dirs[:] = [name for name in dirs if name in permitted]
