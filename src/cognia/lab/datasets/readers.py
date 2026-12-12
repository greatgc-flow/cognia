"""Bounded readers for local dataset files. Cell text is kept as plain strings."""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

PARQUET_REMEDIATION = "pip extra 'data'"
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_CSV_NEWLINE = re.compile(rb"\r\n?|\n")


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
        return v
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)
    s = _SURROGATE.sub("\ufffd", s)
    b = s.encode("utf-8")
    return s if len(b) <= limit else b[:limit].decode("utf-8", "ignore")


def _read_prefix(path: Path, budget: int) -> tuple[bytes, bool]:
    with path.open("rb", buffering=0) as f:
        data = f.read(budget)
        return data, len(data) < os.fstat(f.fileno()).st_size


def _finish(rows: list[dict], truncated: bool, skipped: int, cols: list[str] | None = None) -> Preview:
    columns = tuple(cols) if cols is not None else tuple(sorted({k for r in rows for k in r}))
    return Preview("OK", columns, tuple(rows), truncated, skipped)


def _lines(data: bytes, cut: bool, max_rows: int, limit: int, max_line: int, *, text: bool) -> Preview:
    rows: list[dict] = []
    columns = ["text"] if text else None
    skipped = 0
    pos = 0
    truncated = cut
    while pos < len(data):
        newline = data.find(b"\n", pos)
        end = len(data) if newline < 0 else newline + 1
        oversized = end - pos > max_line
        incomplete = newline < 0 and cut
        line = data[pos:min(end, pos + max_line)]
        pos = end
        if not text:
            if oversized or incomplete:
                skipped += 1
                continue
            if not line.strip():
                continue
        if len(rows) >= max_rows:
            return _finish(rows, True, skipped, columns)
        if text:
            truncated |= oversized
            rows.append({"text": _cell(line.decode("utf-8", "replace").rstrip("\r\n"), limit)})
            continue
        try:
            obj = json.loads(line.decode("utf-8"))
            if isinstance(obj, dict) and all(not _SURROGATE.search(key) for key in obj):
                rows.append({key: _cell(value, limit) for key, value in obj.items()})
                continue
        except (ValueError, RecursionError):
            pass
        skipped += 1
    return _finish(rows, truncated, skipped, columns)


class _RecordLimit(Exception):
    pass


class _DelimitedLines:
    """Supply complete physical lines from within the current CSV record's byte limit."""

    def __init__(self, data: bytes, cut: bool, limit: int):
        self.data = data
        self.cut = cut
        self.pos = 0
        self.record_end = 0
        self.limit = limit

    def start_record(self) -> None:
        self.record_end = self.pos + self.limit

    def __iter__(self) -> _DelimitedLines:
        return self

    def __next__(self) -> str:
        if self.pos == len(self.data) and not self.cut:
            raise StopIteration
        # Look ahead one byte to distinguish CR from CRLF at the record limit.
        newline = _CSV_NEWLINE.search(self.data, self.pos, self.record_end + 1)
        end = newline.end() if newline else len(self.data)
        if end > self.record_end or (self.cut and end == len(self.data) and (
            newline is None or self.data.endswith(b"\r")
        )):
            raise _RecordLimit
        encoding = "utf-8-sig" if self.pos == 0 else "utf-8"
        line = self.data[self.pos:end].decode(encoding, "replace")
        self.pos = end
        return line


def _delimited(data: bytes, cut: bool, delim: str, max_rows: int, limit: int, max_line: int) -> Preview:
    rows: list[dict] = []
    header: list[str] = []
    lines = _DelimitedLines(data, cut, max_line)
    reader = csv.reader(lines, delimiter=delim, strict=True)
    try:
        lines.start_record()
        header = next(reader, [])
        while len(rows) < max_rows and lines.pos < len(data):
            lines.start_record()
            rec = next(reader)
            rows.append({h: _cell(rec[i] if i < len(rec) else "", limit) for i, h in enumerate(header)})
    except _RecordLimit:
        return _finish(rows, True, 0, header)
    except csv.Error as e:
        return Preview("ERROR", reason=f"csv parse error: {e}"[:200])
    return _finish(rows, cut or lines.pos < len(data), 0, header)


def _parquet(path: Path, max_rows: int, limit: int, budget: int) -> Preview:
    if not _pyarrow_available():
        return Preview("UNSUPPORTED", reason="pyarrow is not installed", remediation=PARQUET_REMEDIATION)
    import pyarrow as pa  # type: ignore[import-not-found]
    import pyarrow.parquet as pq  # type: ignore[import-not-found]

    try:
        with path.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size < 12:
                return Preview("ERROR", reason="invalid parquet footer")
            f.seek(-8, os.SEEK_END)
            footer = f.read(8)
            metadata_size = int.from_bytes(footer[:4], "little")
            if footer[4:] != b"PAR1" or not 0 < metadata_size <= size - 12:
                return Preview("ERROR", reason="invalid parquet footer")
            if metadata_size > budget:
                return _finish([], True, 0)
            f.seek(0)
            pf = pq.ParquetFile(
                f, pre_buffer=False, thrift_string_size_limit=budget, thrift_container_size_limit=100_000,
            )
            try:
                return _parquet_rows(pf, max_rows, limit, budget - metadata_size)
            finally:
                pf.close()
    except (pa.ArrowException, OSError, ValueError) as exc:
        return Preview("ERROR", reason=f"parquet read failed: {type(exc).__name__}")


def _parquet_rows(pf, max_rows: int, limit: int, budget: int) -> Preview:
    rows: list[dict] = []
    columns = list(pf.schema_arrow.names)
    decode_remaining = budget
    materialize_remaining = budget
    for index in range(pf.metadata.num_row_groups):
        if len(rows) >= max_rows:
            break
        group = pf.metadata.row_group(index)
        if min(group.num_rows, group.num_columns, group.total_byte_size) < 0:
            return Preview("ERROR", reason="invalid parquet row group size")
        # Charge the whole group because reading one row can decode whole pages
        # and dictionaries. Also charge value slots for densely packed levels.
        compressed = 0
        uncompressed = 0
        value_slots = group.num_rows * group.num_columns
        for i in range(group.num_columns):
            chunk = group.column(i)
            if min(chunk.total_compressed_size, chunk.total_uncompressed_size, chunk.num_values) < 0:
                return Preview("ERROR", reason="invalid parquet column chunk size")
            compressed += chunk.total_compressed_size
            uncompressed += chunk.total_uncompressed_size
            value_slots += chunk.num_values
        decode_remaining -= max(compressed, uncompressed, group.total_byte_size) + 8 * value_slots
        if decode_remaining < 0:
            return _finish(rows, True, 0, columns)
        for batch in pf.iter_batches(batch_size=1, row_groups=[index], use_threads=False):
            materialize_remaining -= batch.nbytes
            if materialize_remaining < 0:
                return _finish(rows, True, 0, columns)
            rows.extend({k: _cell(v, limit) for k, v in row.items()} for row in batch.to_pylist())
            if len(rows) >= max_rows:
                break
    return _finish(rows, len(rows) < pf.metadata.num_rows, 0, columns)


def read_preview(
    path: str | Path,
    *,
    max_rows: int = 20,
    max_cell_bytes: int = 2048,
    max_line_bytes: int = 1_048_576,
    max_scan_bytes: int = 8 * 1024**2,
) -> Preview:
    """Preview bounded input. CSV/TSV apply the line limit to each logical record."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in {".jsonl", ".csv", ".tsv", ".txt", ".parquet"}:
        return Preview("UNSUPPORTED", reason=f"unsupported file type '{ext}'")
    if not p.is_file():
        return Preview("ERROR", reason="file not found")
    if max_rows < 0 or max_cell_bytes < 0 or max_line_bytes < 1 or max_scan_bytes < 1:
        return Preview("ERROR", reason="invalid preview limits")
    try:
        if ext == ".parquet":
            return _parquet(p, max_rows, max_cell_bytes, max_scan_bytes)
        data, cut = _read_prefix(p, max_scan_bytes)
        if ext in (".csv", ".tsv"):
            return _delimited(data, cut, "\t" if ext == ".tsv" else ",", max_rows, max_cell_bytes, max_line_bytes)
        return _lines(data, cut, max_rows, max_cell_bytes, max_line_bytes, text=ext == ".txt")
    except OSError as e:
        return Preview("ERROR", reason=f"read failed: {type(e).__name__}")
