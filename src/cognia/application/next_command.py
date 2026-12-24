"""Render copyable commands for the Windows command prompt."""

from __future__ import annotations

import re
from pathlib import Path
from unicodedata import category

from cognia.application.redact import redact


def labelled(label: str, *commands: str) -> str:
    return "\n".join((label, *commands))


def word(value: str, placeholder: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}", value) else f'"{placeholder}"'


def set_home(path: str | Path) -> str | None:
    value = str(path)
    if redact(value) != value or any(char in '"%!' or category(char) == "Cc" for char in value):
        return None
    return f'set "COGNIA_HOME={value}"'
