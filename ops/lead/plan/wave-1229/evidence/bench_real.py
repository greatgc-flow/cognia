"""R17: size and lookup time of the real LexicalIndex on the corpus of bench_fts.py.
Usage: PYTHONPATH=<tree>/src python bench_real.py WORKDIR LABEL [ROWS]   (run once per tree; compare the sizes)"""
import os, sqlite3, statistics, sys, time
from hashlib import sha256
from pathlib import Path
from cognia.compiler.spans import PrimarySpan, SpanBatch
from cognia.domain.anchors import make_anchor
from cognia.retrieval.lexical import LexicalIndex
work, label, rows = sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 5000
ns = {"__name__": "corpus"}; argv, sys.argv = sys.argv, ["x", work, str(rows)]
exec(Path(__file__).with_name("bench_fts.py").read_text("utf-8").split("raw = sum(")[0], ns)
SOURCE = {"namespace": "fixture", "kind": "source_version", "id": "S1", "revision": 1}; FP = sha256(b"p").hexdigest()
enc = [b.encode() for b in ns["B"]]; raw = b"".join(enc); spans, ids, at = [], {}, 0
for k, b in enumerate(enc):
    a = make_anchor(SOURCE, raw, at, at + len(b), FP); spans.append(PrimarySpan(at, at + len(b), a["quote_hash"], "text", a)); ids[at] = f"u{k}"; at += len(b)
p = os.path.join(work, label + ".sqlite")
if os.path.exists(p): os.remove(p)
db = sqlite3.connect(p); ix = LexicalIndex(db); t = time.perf_counter(); ix.stage("g", SpanBatch(SOURCE, FP, tuple(spans), {}), raw, ids); db.commit()
dt = time.perf_counter() - t; db.execute("vacuum"); print(f"{label}: sqlite {sqlite3.sqlite_version}, rows {rows}, {os.path.getsize(p)/1e6:.2f} MB, stage {dt:.2f} s")
for q in ["검색", "한국어", "한국어검색", "한국어 검색", "oauth", ns["VK"][0], ns["VK"][0] + " 검색", ns["VE"][0]]:
    ts = []
    for _ in range(15):
        t = time.perf_counter(); r = ix.lookup("g", q); ts.append((time.perf_counter() - t) * 1e3)
    print(f"  {'frequent Hangul word' if q == ns['VK'][0] else q}: median {statistics.median(ts):.2f} ms, {len(r)} hits")
