"""Times scan_exact_dense only on synthetic float32 rows."""
import random, sys, time
from array import array
from statistics import median
import numpy as np
from cognia.retrieval.exact_dense import scan_exact_dense

DIM, rng = 384, random.Random(7)
q = [rng.gauss(0, 1) for _ in range(DIM)]
print("python", sys.version.split()[0], "numpy", np.__version__, "dim", DIM)
for n in (200, 1000, 3000):
    rows = {f"u{i:06d}": memoryview(array("f", [rng.gauss(0, 1) for _ in range(DIM)])) for i in range(n)}
    ids = frozenset(rows)
    def cur():
        return scan_exact_dense(q, profile_id="p", dimension=DIM, authorized_ids=ids,
                                read_batches=lambda *a: [rows], limit=n, max_batch_bytes=1 << 30)
    def t(f, k=3):
        out = []
        for _ in range(k):
            a = time.perf_counter(); r = f(); out.append((time.perf_counter() - a) * 1000)
        return median(out), r
    a, ra = t(cur, 7)
    print(f"rows={n} current={a:.1f}ms")
