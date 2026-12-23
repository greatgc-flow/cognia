"""Measure the wave-1227 assumptions: numpy error, einsum repeatability, view size, scan gain."""
import math, random, sys, time
import numpy as np
from array import array

print("python", sys.version.split()[0], "numpy", np.__version__, "sizeof(memoryview)", sys.getsizeof(memoryview(b"")),
      sys.getsizeof(memoryview(array("f", [0.0] * 384))))
rng = np.random.default_rng(7)

def exact(q, row):
    d = math.fsum(a * b for a, b in zip(q, row)); n = math.sqrt(math.fsum(a * a for a in row)); m = math.sqrt(math.fsum(a * a for a in q))
    return d / (n * m)

for dim, n in ((4, 3000), (384, 1500), (1024, 500)):
    m = rng.standard_normal((n, dim)).astype(np.float32); q = rng.standard_normal(dim).astype(np.float32).tolist()
    views = [memoryview(r.tobytes()).cast("f") for r in m]
    def scan():
        out = []
        qa = np.asarray(q, np.float64); qn = math.sqrt(math.fsum(a * a for a in q))
        for i in range(0, n, 512):
            b = np.stack([np.frombuffer(v, np.float32) for v in views[i:i + 512]]).astype(np.float64)
            out.append(np.einsum("ij,j->i", b, qa) / (np.sqrt(np.einsum("ij,ij->i", b, b)) * qn))
        return np.concatenate(out)
    t = time.perf_counter(); s = scan(); tn = time.perf_counter() - t
    t = time.perf_counter(); e = np.array([exact(q, v.tolist()) for v in views]); te = time.perf_counter() - t
    same = all(np.array_equal(s, scan()) for _ in range(20))
    print(f"dim {dim} rows {n}: max error {np.abs(s - e).max():.2e}, 20 repeats identical {same}, scalar {te*1e3:.1f} ms, numpy {tn*1e3:.1f} ms, gain {te/tn:.0f}x")
