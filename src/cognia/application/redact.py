"""Secret redaction for anything that can reach a client, log or export (UI07)."""
from __future__ import annotations

import re

from cognia.contracts.lab import ErrorInfo

_SECRET_KEYS = r"token|authorization|api[_-]?key|secret|password"
_PATTERNS = (
    re.compile(r"\bhf_[A-Za-z0-9]{16,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(rf"(?i)\b({_SECRET_KEYS})(\s*[=:]\s*)\S+"),
)
_PENDING = re.compile(rf"(?i)\b(?:bearer(?:\s+\S*)?|(?:{_SECRET_KEYS})\s*(?:[=:]\s*\S*)?)\Z|(?<!\S)\S+\Z")


def redact(text: str) -> str:
    return _redact_counted(text)[0]


def _redact_counted(text: str) -> tuple[str, int]:
    text, tokens = _PATTERNS[0].subn("[REDACTED]", text)
    text, bearer = _PATTERNS[1].subn("Bearer [REDACTED]", text)
    count = tokens + bearer

    def assignment(match: re.Match[str]) -> str:
        nonlocal count
        replacement = f"{match.group(1)}{match.group(2)}[REDACTED]"
        count += replacement != match.group()
        return replacement

    safe = _PATTERNS[2].sub(assignment, text)
    return safe, count


class StreamRedactor:
    """Keep incomplete words and credential assignments private until they can be classified."""

    def __init__(self) -> None:
        self._pending = ""

    def feed(self, text: str) -> str:
        text = self._pending + text
        pending = _PENDING.search(text)
        boundary = pending.start() if pending else len(text)
        self._pending = text[boundary:]
        return redact(text[:boundary])

    def finish(self) -> str:
        pending, self._pending = self._pending, ""
        return redact(pending)


def redact_info(info: ErrorInfo) -> ErrorInfo:
    return ErrorInfo(
        code=info.code, stage=redact(info.stage), retryable=info.retryable,
        message=redact(info.message), action=redact(info.action) if info.action else None,
    )


def redact_json(obj):
    """Recursively redact secrets in JSON-compatible data (defence in depth for client responses)."""
    return redact_json_counted(obj)[0]


def redact_json_counted(obj):
    """Return the redacted copy and count all substitutions that changed text."""
    count = 0

    def visit(value):
        nonlocal count
        if isinstance(value, str):
            safe, changes = _redact_counted(value)
            count += changes
            return safe
        if isinstance(value, list):
            return [visit(item) for item in value]
        if isinstance(value, dict):
            return {visit(key): visit(item) for key, item in value.items()}
        return value

    return visit(obj), count
