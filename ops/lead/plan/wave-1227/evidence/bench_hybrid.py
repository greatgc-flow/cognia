"""Baseline for HybridRetriever.search on synthetic units: cold, warm (same query) and new query on the same policy epoch.
No lexical index and no context reader; the embedder is a stub. Usage: bench_hybrid.py TMPDIR N..."""
import cProfile, pstats, random, sys, time
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from cognia.contracts.ports import Lease, RefV1
from cognia.retrieval.catalog import verify_generation
from cognia.retrieval.hybrid import HybridRetriever
from cognia.retrieval.materialize import materialize_generation
from cognia.retrieval.view_units import ViewUnit, build_view_units
from cognia.runtime.profiles import DevicePolicy, ProfileSpec

DIM, NS, GEN = 384, "bench", "bench-g1"
class Policy:
    epoch = 7
    def allows(self, ref): return True
class Guard:
    def guard(self, lease): return nullcontext()

def build(root, n):
    rng = random.Random(n); src = lambda i: RefV1(namespace=NS, kind="source_version", id=f"s{i}", revision=1)
    units = tuple(ViewUnit(f"u{i:06d}", "evidence", f"P{i % 2 + 1}", f"leaf{i:06d}", src(i), f"body {i}", (src(i),)) for i in range(n))
    req = (("P1", "pl1"), ("P2", "pl2")); pol = Policy()
    cat = verify_generation(GEN, ((p, frozenset(u.leaf_id for u in units if u.partition == p)) for p, _ in req), req, ((GEN, p, x) for p, x in req))
    um = build_view_units(generation=GEN, namespace=NS, revision=1, catalog=cat, policy=pol, candidates=units,
                          valid_lineage_refs={(NS, "source_version", f"s{i}", 1) for i in range(n)})
    prof = ProfileSpec(profile_id="bench-dense", repo_id="test/synthetic", device_policy=DevicePolicy(allowlist=("cpu",), ram_cap=0),
                       required_ram=0, dimensions=DIM, query_prefix="q: ", passage_prefix="p: ")
    vec = lambda: [rng.gauss(0, 1) for _ in range(DIM)]; t = datetime(2030, 1, 1, tzinfo=UTC)
    mat = materialize_generation(root=root, unit_map=um, catalog=cat, profile=prof, policy=pol, lease=Lease("b", 7, 1, t, t),
                                 lease_guard=Guard(), embed=lambda texts: [vec() for _ in texts], required_placements=req)
    q = vec()
    return HybridRetriever(root=root, materialized=mat, unit_map=um, profile=prof, embed_query=lambda _: q), pol

def ms(f):
    a = time.perf_counter(); f(); return (time.perf_counter() - a) * 1000

for n in map(int, sys.argv[2:]):
    root = Path(sys.argv[1]) / f"n{n}"; root.mkdir(parents=True, exist_ok=True)
    r, pol = build(root, n); go = lambda q: r.search(query=q, policy=pol, limit=10)
    cold = ms(lambda: go("q0")); warm = median(ms(lambda: go("q0")) for _ in range(5)); new = median(ms(lambda: go(f"q{i}")) for i in range(1, 4))
    pr = cProfile.Profile(); pr.runcall(go, "q-prof"); st = pstats.Stats(pr); tot = st.total_tt
    print(f"units={n} cold={cold:.0f}ms warm_same_query={warm:.1f}ms new_query={new:.0f}ms")
    rows = sorted(((v[3], k) for k, v in st.stats.items() if "cognia" in k[0]), reverse=True)[:9]
    print("  profiled share: " + ", ".join(f"{Path(k[0]).stem}.{k[2]} {c / tot:.0%}" for c, k in rows))
    from hashlib import sha256
    from json import dumps
    auth = lambda: {u for u, x in r._units.items() if r._allows_unit(x, pol)}
    a = auth(); dig = lambda: sha256(dumps(sorted(a)).encode("utf-8")).digest()
    print(f"  D8b target: authorized set {median(ms(auth) for _ in range(9)):.2f}ms + digest {median(ms(dig) for _ in range(9)):.2f}ms per search")
