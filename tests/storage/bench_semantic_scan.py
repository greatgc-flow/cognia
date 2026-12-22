"""Manual bench (not collected by pytest): sidecar write and exact scan at 1,000 and 100,000 rows."""

import random
import shutil
import sqlite3
import struct
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

DIM = 384


@contextmanager
def connect(path: Path, *, create: bool = False, root: Path | None = None) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path)) as connection:
        yield connection


def make_rows(count: int, seed: int = 7) -> Iterator[tuple[str, bytes]]:
    rng = random.Random(seed)
    for index in range(count):
        values = [rng.gauss(0.0, 1.0) for _ in range(DIM)]
        norm = sum(v * v for v in values) ** 0.5
        yield f"u{index:07d}", struct.pack(f"<{DIM}f", *(v / norm for v in values))


def main() -> None:
    from cognia.retrieval.exact_dense import scan_exact_dense
    from cognia.storage import semantic_store as store

    directory = Path(tempfile.mkdtemp(prefix="semantic-bench-"))
    try:
        query = [1.0 / DIM**0.5] * DIM
        for count in (1_000, 100_000):
            path = directory / f"semantic-{count}.sqlite"
            meta = {"schema": "1", "fingerprint": "0" * 64, "generation_key": "bench",
                    "lexical_hash": "0" * 64, "dimension": str(DIM), "count": str(count), "complete": "1"}
            store.write_sidecar(connect, path, meta, make_rows(count))
            started = time.perf_counter()
            seen = 0
            for batch in store.read_batches(connect, path):
                seen += len(batch)
                scan_exact_dense(query, profile_id="bench", dimension=DIM, authorized_ids=set(batch),
                                 read_batches=lambda *_, batch=batch: (batch,), limit=10)
            elapsed = time.perf_counter() - started
            print(f"{count} rows: scanned {seen} in {elapsed:.3f} s, file {path.stat().st_size} bytes")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    main()
