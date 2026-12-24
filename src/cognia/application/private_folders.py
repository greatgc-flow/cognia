"""Read-only private-folder diagnostics for the local operator."""

from __future__ import annotations

import stat
from pathlib import Path
from typing import TYPE_CHECKING
from unicodedata import category

from cognia.application.policy_config import PolicyConfigError
from cognia.application.redact import redact
from cognia.storage import publish
from cognia.storage.faults import storage_fault

if TYPE_CHECKING:
    from cognia.application.evidence import LocalConfig


def directory_prefix(folder: Path) -> tuple[Path, Path | None]:
    """Return the deepest existing plain directory and first missing component."""
    current = Path(folder.anchor)
    for component in (*reversed(folder.parents), folder):
        try:
            info = component.lstat()
        except FileNotFoundError:
            return current, component
        except OSError as exc:
            if storage_fault(exc):
                raise
            raise _FolderProblem(component, "has permissions Cognia cannot read") from exc
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise _FolderProblem(component, "is a link or junction")
        if not stat.S_ISDIR(info.st_mode):
            raise _FolderProblem(component, "is not a folder")
        current = component
    return current, None


class _FolderProblem(ValueError):
    def __init__(self, folder: Path, reason: str):
        self.folder = folder
        self.reason = reason
        super().__init__(reason)


def problem(folder: Path, *, allow_missing: bool = False) -> tuple[Path, str] | None:
    """Inspect the original spelling without opening through aliases."""
    try:
        existing, missing = directory_prefix(folder)
    except _FolderProblem as exc:
        return exc.folder, exc.reason
    if missing is not None and (not allow_missing or missing == Path(folder.anchor)):
        return missing, "no longer exists"
    strict = {existing, existing.parent} if missing is None else {existing}
    for component in (existing, *existing.parents):
        try:
            if publish._private(component, directory=True, ancestor=component not in strict) is not True:
                return component, "does not have verifiably private permissions"
        except FileNotFoundError:
            return component, "no longer exists"
        except OSError as exc:
            if storage_fault(exc):
                raise
            return component, "has permissions Cognia cannot read"
    return None


def check_config(config: LocalConfig, selector: Path) -> None:
    """Check the operator's selector and the selected entry's folder spellings."""
    roots = (config.service_root, *config.registered_roots.values())
    declared = getattr(config, "declared_folders", ()) or roots
    checked = set()
    for index, (original, canonical) in enumerate(zip(declared, roots, strict=True)):
        folders = (selector.absolute(), original, canonical) if index == 0 else (original, canonical)
        for folder in folders:
            if folder not in checked:
                if (refusal := problem(folder, allow_missing=index == 0)) is not None:
                    raise FolderNotPrivate(*refusal)
                checked.add(folder)


class FolderNotPrivate(PolicyConfigError):
    def __init__(self, folder: Path, reason: str):
        super().__init__("FOLDER_NOT_PRIVATE", reason)
        home = Path.home()
        display = str(folder)
        if folder.is_relative_to(home):
            display = "%USERPROFILE%" + display[len(str(home)):]
        display = "".join(
            ascii(char)[1:-1] if category(char) in {"Cc", "Cf", "Cs"} else char
            for char in redact(display)
        )
        if len(display) > 120:
            display = "..." + display[-117:]
        self.advice = (
            f'Folder "{display}" {reason}. '
            r'In cmd run: cognia kb setup "%USERPROFILE%\CogniaKB"'
            " If that folder is already in use, choose another name under %USERPROFILE%."
        )
