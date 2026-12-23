"""Time kb ingest and kb search against the number of files (invented text). usage: kb_scale.py N STEP [profile] [again] [LINES per file, default 60]"""
import contextlib, cProfile, io, json, os, pstats, random, shutil, sys, time
from pathlib import Path
from uuid import uuid4
from cognia.cli.main import main
from cognia.storage import namespace
N, STEP = map(int, sys.argv[1:3]); PROFILE = "profile" in sys.argv[3:]; LINES = next((int(a) for a in sys.argv[3:] if a.isdigit()), 60)
rng = random.Random(7)
WORDS = [f"{a}{b}" for a in ("mor", "tel", "san", "quo", "rim", "bel", "dax", "fen") for b in ("ado", "ick", "une", "ora", "ist", "ell")]
home = Path(os.environ["LOCALAPPDATA"]) / "cognia-search-run" / uuid4().hex
home.mkdir(parents=True)
def call(*argv):
    out = io.StringIO(); t, c = time.perf_counter(), time.process_time()
    with contextlib.redirect_stdout(out):
        code = main([*map(str, argv)])
    r = json.loads(out.getvalue()); assert not code, r["error"]
    return time.perf_counter() - t, time.process_time() - c, r
try:
    service, documents, registry = (home / n for n in ("service", "documents", "registry"))
    for f in (service, documents, registry): f.mkdir()
    (documents / ".cognia-root").write_bytes(b"scale trial\n")
    q = json.dumps
    (home / "service.toml").write_text(f'[[evidence]]\nservice_root = {q(service.as_posix())}\nnamespace = "local"\nactor = "service-user"\nscopes = ["local"]\nrole = "owner"\npolicy_epoch = 1\npolicy = "local-evidence"\nroot_id = "documents"\nprofile = "builtin-local"\nimport_roots = {{ documents = {q(documents.as_posix())} }}\n', encoding="utf-8")
    os.environ["COGNIA_SERVICE_CONFIG"] = str(home / "service.toml"); namespace._REGISTRY = registry
    kb = ("--data-root", service, "kb"); wall = cpu = 0.0; began = time.perf_counter()
    for i in range(1, N + 1):
        (documents / f"f{i}.md").write_text("".join(" ".join(rng.choices(WORDS, k=9)) + "\n" for _ in range(LINES)) + f"rare{i % 50:02d}\n", encoding="utf-8")
        w, c, _ = call(*kb, "ingest", "--root-id", "documents", "--relative-path", f"f{i}.md", "--idempotency-key", f"k{i}")
        wall += w; cpu += c
        if i % STEP == 0:
            s = [call(*kb, "search", "--top-k", 20, "--", rng.choice(WORDS)) for _ in range(3)]
            rare = sorted(call(*kb, "search", "--top-k", 20, "--", f"rare{rng.randrange(50):02d}")[0] for _ in range(3))[1]  # a word in 1 of 50 files
            size = sum(p.stat().st_size for p in service.rglob("*") if p.is_file()) / 1e6
            print(f"n={i} ingest {wall/STEP:.2f}s cpu {cpu/STEP:.2f}s | search {sorted(x[0] for x in s)[1]:.2f}s cpu {sorted(x[1] for x in s)[1]:.2f}s {s[0][2]['status']} | rare word {rare:.2f}s | disk {size:.0f} MB | total {time.perf_counter()-began:.0f}s", flush=True)
            wall = cpu = 0.0
    if "again" in sys.argv[3:]:  # every file once more, unchanged, with new keys
        w, c, _ = map(sum, zip(*((*call(*kb, "ingest", "--root-id", "documents", "--relative-path", f"f{i}.md", "--idempotency-key", f"again{i}")[:2], 0) for i in range(1, N + 1))))
        print(f"again unchanged n={N} {w/N:.2f}s cpu {c/N:.2f}s per file | total {w:.0f}s", flush=True)
    if PROFILE:  # one more search and one more ingest, own time per function
        (documents / "last.md").write_text("mortel ado\n", encoding="utf-8")
        for name, argv in (("search", (*kb, "search", "--top-k", 20, "--", WORDS[0])), ("ingest", (*kb, "ingest", "--root-id", "documents", "--relative-path", "last.md", "--idempotency-key", "last"))):
            prof = cProfile.Profile(); prof.runcall(call, *argv)
            print(f"== {name} at n={N}"); pstats.Stats(prof).sort_stats("tottime").print_stats(18)
finally:
    shutil.rmtree(home)
