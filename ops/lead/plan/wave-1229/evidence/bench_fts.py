"""Size and query time of three FTS5 layouts on synthetic rows (invented text only).
Usage: bench_fts.py WORKDIR [ROWS]"""
import os, random, re, sqlite3, statistics, sys, time, unicodedata
work, rows = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5000
SP = re.compile(r"(?<=[가-힣])\s+(?=[가-힣])"); H = re.compile(r"[가-힣]+")
W = re.compile(r"[^\W_]+"); PT = re.compile(r"[가-힣]+|[^가-힣]+")
bi = lambda r: [r] if len(r) == 1 else [r[i:i+2] for i in range(len(r)-1)]
def grams(b):
    out = []
    for w in W.findall(unicodedata.normalize("NFC", b).lower()):
        ps = PT.findall(w)
        if any(H.fullmatch(p) for p in ps):
            out.append(" ".join(t for p in ps for t in (bi(p) if H.fullmatch(p) else ["x"+p])))
    return " 0 ".join(out)
def cgrams(b):
    return " 0 ".join(" ".join(bi(r)) for r in H.findall(SP.sub("", unicodedata.normalize("NFC", b))))
R = random.Random(1229)
SYL = [chr(0xAC00 + R.randrange(11172)) for _ in range(400)]
KO = ["".join(R.choices(SYL, k=R.choice((2, 2, 2, 3, 3, 4)))) for _ in range(4000)] + ["검색", "한국어", "서버", "설정"]
EN = ["".join(R.choices("abcdefghijklmnopqrstuvwxyz", k=R.randint(3, 9))) for _ in range(4000)] + ["oauth", "server"]
JO = ["", "", "은", "는", "이", "을", "를", "의", "에", "에서", "으로"]
zipf = lambda v: v[min(int(R.paretovariate(0.6)) - 1, len(v) - 1)]
VK, VE = KO[:], EN[:]; R.shuffle(VK); R.shuffle(VE)
def body(k):
    ko = k % 2 == 0; n = R.randint(20, 60)
    ws = [(zipf(VK) + R.choice(JO)) if (R.random() < (.92 if ko else 0)) else zipf(VE) for _ in range(n)]
    if ko and k % 40 == 0: ws[3:3] = ["한국어", "검색은"]
    if ko and k % 50 == 0: ws.append("OAuth를")
    return " ".join(ws) + "\n"
B = [body(k) for k in range(rows)]
raw = sum(len(b.encode()) for b in B)
def build(name, ddl, rowf):
    p = os.path.join(work, name + ".sqlite")
    if os.path.exists(p): os.remove(p)
    c = sqlite3.connect(p); c.execute(ddl); t = time.perf_counter()
    n = len(rowf(B[0])); c.executemany(f"insert into f values ({','.join('?'*n)})", (rowf(b) for b in B)); c.commit()
    dt = time.perf_counter() - t; c.execute("insert into f(f) values('optimize')"); c.commit(); c.execute("vacuum")
    return c, os.path.getsize(p), dt
def g(s):
    ph = " ".join(bi(s))
    return f'(grams : "{ph}" OR body : "{s}"*)' if len(s) == 2 else f'(grams : "{ph}" OR cgrams : "{ph}" OR body : "{s}"*)'
Q = {  # label: (default, bigram, bigram body alternative, trigram)
 "2 syllables": ('body : "검색" OR compact : "검색"', g("검색"), 'body : "검색"*', None),
 "3 syllables": ('body : "한국어" OR compact : "한국어"', g("한국어"), 'body : "한국어"*', '"한국어"'),
 "compound 5": ('body : "한국어검색" OR compact : "한국어검색"', g("한국어검색"), 'body : "한국어검색"*', '"한국어검색"'),
 "two words": ('(body : "한국어" OR compact : "한국어") AND (body : "검색" OR compact : "검색")', g("한국어") + " AND " + g("검색"), 'body : "한국어"* AND body : "검색"*', None),
 "Latin": ('body : "oauth" OR compact : "oauth"', '(body : "oauth" OR grams : "xoauth")', 'body : "oauth"', '"oauth"'),
 "frequent word": tuple([f'body : "{VK[0]}" OR compact : "{VK[0]}"', g(VK[0]), f'body : "{VK[0]}"*', f'"{VK[0]}"' if len(VK[0]) > 2 else None]),
}
T = {"default (body, compact)": (0, *build("d", "create virtual table f using fts5(body, compact)", lambda b: (b, SP.sub("", b)))),
     "bigram (4 columns)": (1, *build("b", "create virtual table f using fts5(body, compact, grams, cgrams)", lambda b: (b, SP.sub("", b), grams(b), cgrams(b)))),
     "trigram (body)": (3, *build("t", "create virtual table f using fts5(body, tokenize='trigram')", lambda b: (b,)))}
print(f"sqlite {sqlite3.sqlite_version}, python {sys.version.split()[0]}, rows {rows}, raw text {raw/1e6:.2f} MB")
def run(c, e, order):
    return c.execute(f"select rowid from f where f match ? order by {order}, rowid", (e,)).fetchall()
base = T["default (body, compact)"][2]
for name, (i, c, size, dt) in T.items():
    print(f"\n{name}: {size/1e6:.2f} MB ({size/base:.2f}x default, {size/raw:.2f}x raw), build {dt:.2f} s")
    o = "bm25(f, 4.0, 0.0, 1.0, 1.0)" if i == 1 else "bm25(f)"
    for lab, q in Q.items():
        if not q[i]: print(f"  {lab}: not answerable (< 3 characters)"); continue
        ts = []
        for _ in range(31):
            t = time.perf_counter(); r = run(c, q[i], o)
            if i == 1:
                hit = {x[0] for x in c.execute("select rowid from f where f match ?", (q[2],))}; r.sort(key=lambda x: x[0] not in hit)
            ts.append((time.perf_counter() - t) * 1e3)
        print(f"  {lab}: median {statistics.median(ts):.2f} ms, {len(r)} hits")
