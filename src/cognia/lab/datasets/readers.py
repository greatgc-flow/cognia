"""Bounded stdlib readers for local dataset files. Cell text is kept as plain strings."""

from __future__ import annotations

import csv
import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path

PARQUET_REMEDIATION = "pip extra 'data'"


@dataclass(frozen=True)
class Preview:
    status: str  # OK | UNSUPPORTED | ERROR
    columns: tuple[str, ...] = ()
    rows: tuple[dict, ...] = ()
    truncated: bool = False
    skipped: int = 0
    reason: str = ""
    remediation: str = ""


def _pyarrow_available() -> bool:
    return importlib.util.find_spec("pyarrow") is not None


def _cell(v: object, limit: int) -> object:
    if v is None or isinstance(v, bool | int | float):
        return v if not isinstance(v, str) else v
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)
    b = s.encode("utf-8", "replace")
    return s if len(b) <= limit else b[:limit].decode("utf-8", "ignore")


def _readline(f, max_line_bytes: int) -> bytes:
    line = f.readline(max_line_bytes)
    if line and not line.endswith(b"\n") and len(line) >= max_line_bytes:
        while True:  # discard the remainder of an oversized line
            rest = f.readline(max_line_bytes)
            if not rest or rest.endswith(b"\n"):
                break
    return line


def _finish(rows: list[dict], truncated: bool, skipped: int, cols: list[str] | None = None) -> Preview:
    columns = tuple(cols) if cols is not None else tuple(sorted({k for r in rows for k in r}))
    return Preview("OK", columns, tuple(rows), truncated, skipped)


def _jsonl(path: Path, max_rows: int, limit: int, max_line: int) -> Preview:
    rows: list[dict] = []
    skipped = 0
    with path.open("rb") as f:
        while True:
            line = _readline(f, max_line)
            if not line:
                return _finish(rows, False, skipped)
            if not line.strip():
                continue
            if len(rows) >= max_rows:
                return _finish(rows, True, skipped)
            try:
                obj = json.loads(line.decode("utf-8"))
            except ValueError:
                skipped += 1
                continue
            if not isinstance(obj, dict):
                skipped += 1
                continue
            rows.append({str(k): _cell(v, limit) for k, v in obj.items()})


def _delimited(path: Path, delim: str, max_rows: int, limit: int, max_line: int) -> Preview:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as f:
        reader = csv.reader(f, delimiter=delim)
        try:
            header = next(reader, None)
            if header is None:
                return _finish([], False, 0, [])
            for rec in reader:
                if len(rows) >= max_rows:
                    return _finish(rows, True, 0, header)
                rows.append({h: _cell(rec[i][:max_line] if i < len(rec) else "", limit) for i, h in enumerate(header)})
        except csv.Error as e:
            return Preview("ERROR", reason=f"csv parse error: {e}"[:200])
    return _finish(rows, False, 0, header)


def _text(path: Path, max_rows: int, limit: int, max_line: int) -> Preview:
    rows: list[dict] = []
    with path.open("rb") as f:
        while True:
            line = _readline(f, max_line)
            if not line:
                return _finish(rows, False, 0, ["text"])
            if len(rows) >= max_rows:
                return _finish(rows, True, 0, ["text"])
            rows.append({"text": _cell(line.decode("utf-8", "replace").rstrip("\r\n"), limit)})


def _parquet(path: Path, max_rows: int, limit: int) -> Preview:
    if not _pyarrow_available():
        return Preview("UNSUPPORTED", reason="pyarrow is not installed", remediation=PARQUET_REMEDIATION)
    import pyarrow.parquet as pq  # type: ignore[import-not-found]

    pf = pq.ParquetFile(str(path))
    rows: list[dict] = []
    for batch in pf.iter_batches(batch_size=max_rows + 1):
        rows = [{k: _cell(v, limit) for k, v in r.items()} for r in batch.to_pylist()]
        break
    truncated = len(rows) > max_rows
    return _finish(rows[:max_rows], truncated, 0, list(pf.schema_arrow.names))


def read_preview(
    path: str | Path,
    *,
    max_rows: int = 20,
    max_cell_bytes: int = 2048,
    max_line_bytes: int = 1_048_576,
) -> Preview:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in {".jsonl", ".csv", ".tsv", ".txt", ".parquet"}:
        return Preview("UNSUPPORTED", reason=f"unsupported file type '{ext}'")
    if not p.is_file():
        return Preview("ERROR", reason="file not found")
    try:
        if ext == ".jsonl":
            return _jsonl(p, max_rows, max_cell_bytes, max_line_bytes)
        if ext in (".csv", ".tsv"):
            return _delimited(p, "\t" if ext == ".tsv" else ",", max_rows, max_cell_bytes, max_line_bytes)
        if ext == ".txt":
            return _text(p, max_rows, max_cell_bytes, max_line_bytes)
        return _parquet(p, max_rows, max_cell_bytes)
    except OSError as e:
        return Preview("ERROR", reason=f"read failed: {type(e).__name__}")
