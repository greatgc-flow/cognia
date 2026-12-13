"""Case history, exports and experimental votes for the authorized lab ledger."""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from html import escape
from typing import Literal

from cognia.application.redact import redact, redact_json
from cognia.contracts.lab import CaseResult, ErrorInfo, LabError
from cognia.lab.datasets.anchors import SpanResult

_SECRET_FIELD = re.compile(r"(?:^|[_-])(?:token|authorization|api[_-]?key|secret|password)$", re.I)
_FORMULA_PREFIXES = "=+-@＝＋－＠"


def _error(stage: str, code: str, message: str) -> LabError:
    return LabError(ErrorInfo(stage=stage, code=code, retryable=False, message=message))


def _starts_with_formula(value: str) -> bool:
    for char in value:
        if not char.isspace() and unicodedata.category(char) not in {"Cc", "Cf"}:
            return char in _FORMULA_PREFIXES
    return False


def _validate_identity(value: object, stage: str) -> None:
    # Case IDs can contain repo-relative paths and row ordinals. They are opaque labels.
    if (
        not isinstance(value, str) or not value or not value.isprintable()
        or value != value.strip() or "<" in value or ">" in value
        or _starts_with_formula(value) or redact(value) != value
    ):
        raise _error(stage, "BAD_REQUEST", "Unsafe report identity.")


def _mask_fields(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            key: "[REDACTED]" if _SECRET_FIELD.search(key) else _mask_fields(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_mask_fields(child) for child in value]
    return value


def _safe_row(row: Mapping[str, object], stage: str) -> dict[str, object]:
    _validate_identity(row.get("case_id"), stage)
    return redact_json(_mask_fields(row))


def _resolved_anchor(anchor_id: str, resolve: Callable[[str], SpanResult]) -> dict[str, object]:
    try:
        span = resolve(anchor_id)
    except LookupError:
        span = None
    except LabError as exc:
        if exc.info.code != "NOT_FOUND":
            raise
        span = None
    if span is not None and span.status == "OK":
        start, end = span.byte_start, span.byte_end
        if start is not None and end is not None and 0 <= start < end:
            return {"anchor_id": anchor_id, "status": span.status, "byte_start": start, "byte_end": end}
    raise _error("history", "INTEGRITY_FAILED", "A case anchor could not be resolved.")


def history(
    cases: Sequence[CaseResult],
    anchors: Mapping[str, tuple[str, ...]],
    *,
    resolve_anchor: Callable[[str], SpanResult],
) -> tuple[dict[str, object], ...]:
    """Return cases in ledger order with verified bounds for supplied references."""
    rows = []
    for case in cases:
        row = _safe_row(case.model_dump(mode="json"), "history")
        row["anchors"] = redact_json([
            _resolved_anchor(anchor_id, resolve_anchor) for anchor_id in anchors.get(case.case_id, ())
        ])
        rows.append(row)
    return tuple(rows)


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, allow_nan=False)


def _csv_cell(value: str) -> str:
    return "'" + value if _starts_with_formula(value) else value


def _html_row(values: Sequence[str], tag: Literal["th", "td"]) -> str:
    return "<tr>" + "".join(f"<{tag}>{escape(value)}</{tag}>" for value in values) + "</tr>"


def export(cases: Sequence[Mapping[str, object]], format: Literal["jsonl", "csv", "html"]) -> str:
    """Serialize redacted case rows with each format's escaping rules."""
    if format not in ("jsonl", "csv", "html"):
        raise _error("export", "BAD_REQUEST", "Invalid report format.")
    rows = [_safe_row(case, "export") for case in cases]
    if format == "jsonl":
        return "".join(json.dumps(row, allow_nan=False) + "\n" for row in rows)

    columns = list(dict.fromkeys(key for row in rows for key in row))
    values = [[_cell_text(row.get(column)) for column in columns] for row in rows]
    if format == "csv":
        output = io.StringIO(newline="")
        if columns:
            writer = csv.writer(output)
            writer.writerow(_csv_cell(column) for column in columns)
            writer.writerows([_csv_cell(cell) for cell in row] for row in values)
        return output.getvalue()

    header = _html_row(columns, "th")
    body = "".join(_html_row(row, "td") for row in values)
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Case report</title>'
        f"<table><thead>{header}</thead><tbody>{body}</tbody></table></html>"
    )


def annotate(
    run_id: str,
    case_id: str,
    vote: Literal["accept", "reject", "uncertain"],
    *,
    append: Callable[[str, str, Literal["accept", "reject", "uncertain"]], None],
) -> None:
    """Append a vote through the lab sink, which checks target authorization."""
    _validate_identity(run_id, "annotate")
    _validate_identity(case_id, "annotate")
    if vote not in ("accept", "reject", "uncertain"):
        raise _error("annotate", "BAD_REQUEST", "Invalid annotation vote.")
    try:
        append(run_id, case_id, vote)
    except LookupError:
        raise _error("annotate", "NOT_FOUND", "Annotation target not found.") from None
