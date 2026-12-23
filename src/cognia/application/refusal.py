"""Why adding a file is refused, in the user's words. Imports no storage, so the CLI can use it."""

import os
from pathlib import Path, PureWindowsPath

from cognia.contracts.ports import NotFound


class Refused(NotFound):
    """A refusal with a user-actionable reason; still a NotFound for existing callers."""

    def __init__(self, reason: str, **facts: int | str) -> None:
        super().__init__("Source not found.")
        self.reason = reason
        self.facts = facts


REASONS: dict[str, tuple[str, str]] = {
    "ROOT_UNMARKED": ("NOT_FOUND", "Import root '{root_id}' has no usable .cognia-root file. "
                      "Create a small text file with that name in the folder, then retry."),
    "PATH_ABSOLUTE": ("INVALID_REQUEST", "Give the path relative to the import root "
                      "(for example 회의 자료/notes.txt), not a full path."),
    "PATH_UNSAFE": ("INVALID_REQUEST", "This path is refused ({rule}). "
                    "Use plain folder and file names under the import root."),
    "FILE_MISSING": ("NOT_FOUND", "No file at that path under import root '{root_id}'. "
                     "Check spelling and folders."),
    "FILE_NOT_PLAIN": ("INVALID_REQUEST", "That path is a link, junction or folder, not a plain file. "
                       "Point at the file itself."),
    "TOO_LARGE": ("BUDGET_EXHAUSTED", "File is {size:,} bytes; the limit is {limit:,} bytes (1 MiB). "
                  "Split the file."),
    "KEY_REUSED": ("CONFLICT", "This --idempotency-key was already used for different content. "
                   "Use a new --idempotency-key."),
    "REMOVED_SINCE": ("CONFLICT", "That idempotency key was used before the file was removed. "
                      "Run `kb ingest` with a new key to add the file again."),
    "REBUILD_REQUIRED": ("CONFLICT", "The search index was built by an older version and needs a rebuild. "
                         "Run `kb ingest` with a new key for each added file, then remove."),
    "JOB_WAITING": ("CONFLICT", "The capture job for that file ({job_id}) is not published yet. "
                    "Run the same `kb ingest` command again (same key), then remove."),
    "NOT_PUBLISHED": ("NOT_FOUND", "That path has no published source."),
}


def explain(exc: Refused) -> tuple[str, str]:
    """Return the CKS error code and the user text for a refusal."""
    code, template = REASONS[exc.reason]
    return code, template.format(**exc.facts)[:2048]


def spell(relative_path: str) -> str:
    """One checked spelling of a relative path: `/` separators, no leading `./`, plain names only."""
    spelled = relative_path.replace("\\", "/")
    if PureWindowsPath(spelled).anchor:
        raise Refused("PATH_ABSOLUTE")
    while spelled.startswith("./"):
        spelled = spelled[2:]
    for part in spelled.split("/"):
        if not part:
            raise Refused("PATH_UNSAFE", rule="empty folder name")
        if part in {".", ".."}:
            raise Refused("PATH_UNSAFE", rule="'.' or '..' part")
        if any(ch in '\\:*?"<>|' or ord(ch) < 32 for ch in part):
            raise Refused("PATH_UNSAFE", rule="forbidden character")
        if os.name == "nt":
            reserved = (os.path.isreserved(part) if hasattr(os.path, "isreserved")
                        else part.endswith((".", " ")) or Path(part).is_reserved())
            if reserved:
                raise Refused("PATH_UNSAFE", rule="reserved Windows name")
    return spelled
