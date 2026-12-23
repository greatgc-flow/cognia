"""What the local service answers, read by its handlers and by the tool list that offers it."""

from __future__ import annotations

from collections.abc import Sequence


SERVED = {
    "search": {"views": ("evidence",), "mode": ("exact", "lexical")},
    "trace": {"direction": ("ancestors",)},
    "context": {"views": ("evidence",)},
}


def default_scopes(scope_ids: Sequence[str]) -> tuple[str, ...] | None:
    """The scope set to offer: "local" if granted, else the only grant, else none.

    Each distinct set is its own capture store, so all grants together are not a default.
    """
    if "local" in scope_ids:
        return ("local",)
    return tuple(scope_ids) if len(scope_ids) == 1 else None
