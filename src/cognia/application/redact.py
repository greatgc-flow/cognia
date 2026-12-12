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
    text = _PATTERNS[0].sub("[REDACTED]", text)
    text = _PATTERNS[1].sub("Bearer [REDACTED]", text)
    return _PATTERNS[2].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)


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
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [redact_json(x) for x in obj]
    if isinstance(obj, dict):
        return {redact(k): redact_json(v) for k, v in obj.items()}
    return obj
