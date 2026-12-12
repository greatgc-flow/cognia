"""Shared validation and safe error messages for artifact adapters."""

import re

from cognia.contracts.lab import ErrorInfo, LabError, check_relative_path

ORIGIN = "https://huggingface.co"
HUB_HOSTS = frozenset({"huggingface.co", "hf.co"})
PICKLE_SUFFIXES = frozenset({".bin", ".pt", ".pth", ".ckpt"})
_DEVICE = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])(?:\.|$)")


def error(code: str, stage: str, message: str, *, retryable: bool = False,
          action: str | None = None) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, message=message, retryable=retryable, action=action))


def relative_path(path: str) -> str:
    """Enforce portable path semantics for both repository and local paths."""
    check_relative_path(path)
    if any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
           or char in '<>:"|?*%' for char in path):
        raise ValueError("unsafe path characters")
    if any(segment.endswith((".", " ")) or _DEVICE.match(segment) for segment in path.split("/")):
        raise ValueError("unsafe path component")
    return path
