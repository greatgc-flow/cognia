"""What a user reads when a later Cognia wrote the stored data. Imports no storage, so the CLI can use it."""

from itertools import product


_CAUSE = "This database uses a newer Cognia format."
_UNCHANGED = "Cognia left your data unchanged."
_SAVED = (
    "Cognia stopped this write to the newer database. Changes already saved by this command are still in place."
)
_KB_RECOVERY = (
    "Install the newer version of Cognia. To recover from a compatible pre-upgrade backup, use cognia kb restore and "
    "follow the backup and restore guide (https://github.com/greatgc-flow/cognia#backup-and-restore)."
)
_UPGRADE = "Install the newer version of Cognia to use this database."


def message(*, saved: bool = False, kb: bool = True) -> str:
    """Compose the refusal. `saved`: the command may have committed changes. `kb`: a KB backup can help."""
    return " ".join((_CAUSE, _SAVED if saved else _UNCHANGED, _KB_RECOVERY if kb else _UPGRADE))


_MESSAGES = frozenset(message(saved=saved, kb=kb) for saved, kb in product((False, True), repeat=2))


def recognized(text: str | None) -> bool:
    """Whether a result text is this refusal, after any JSON mapping."""
    return text in _MESSAGES
