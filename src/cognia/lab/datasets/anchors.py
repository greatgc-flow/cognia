"""Character -> UTF-8 byte offset mapping for evidence spans (KorQuAD/KLUE MRC)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SURROGATE = re.compile(r"[\ud800-\udfff]")


@dataclass(frozen=True)
class SpanResult:
    status: str  # OK | MISMATCH | OUT_OF_RANGE | INVALID
    char_start: int
    char_end: int | None
    byte_start: int | None = None
    byte_end: int | None = None
    reason: str = ""
    candidates: tuple[int, ...] = ()  # char offsets where the answer text actually occurs


def map_span(context: str, answer_start: int, answer_text: str, *, max_candidates: int = 5) -> SpanResult:
    """Map a code-point span to UTF-8 byte offsets and verify it equals ``answer_text``.

    ``answer_start`` is a Python (code point) index; CR and LF each count as one character.
    The context is never normalized: a mismatch is reported, not repaired.
    """
    if not answer_text:
        return SpanResult("INVALID", answer_start, None, reason="empty answer text")
    end = answer_start + len(answer_text)
    if answer_start < 0 or end > len(context):
        return SpanResult("OUT_OF_RANGE", answer_start, end, reason="span outside context")
    if _SURROGATE.search(context):
        return SpanResult("INVALID", answer_start, end, reason="context is not valid Unicode text")
    if context[answer_start:end] != answer_text:
        cands: list[int] = []
        i = context.find(answer_text)
        while i != -1 and len(cands) < max_candidates:
            cands.append(i)
            i = context.find(answer_text, i + 1)
        return SpanResult(
            "MISMATCH", answer_start, end,
            reason="span text mismatch at declared offset", candidates=tuple(cands),
        )
    bs = len(context[:answer_start].encode("utf-8"))
    be = bs + len(answer_text.encode("utf-8"))
    return SpanResult("OK", answer_start, end, bs, be)
