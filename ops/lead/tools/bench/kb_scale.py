"""Benchmark invented KB data. Legacy usage: kb_scale.py N STEP [profile] [again] [LINES]."""
import argparse
import contextlib, cProfile, io, json, os, pstats, random, shutil, sys, time
import ctypes
from ctypes import wintypes
import platform
import re
import sqlite3
import stat
import subprocess
from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path
from statistics import median
from unittest.mock import patch
from uuid import uuid4

sys.dont_write_bytecode = True

import cognia
from cognia.application.evidence import LocalEvidence
from cognia.cli.main import main
from cognia.storage import catalogue, migrations, namespace, publish
WORDS = [f"{a}{b}" for a in ("mor", "tel", "san", "quo", "rim", "bel", "dax", "fen") for b in ("ado", "ick", "une", "ora", "ist", "ell")]

def document_text(rng, index, lines):
    body = "".join(" ".join(rng.choices(WORDS, k=9)) + "\n" for _ in range(lines))
    return body + f"rare{index % 50:02d}\n"


def call(*argv):
    out = io.StringIO()
    args = list(map(str, argv))
    wall, cpu = time.perf_counter(), time.process_time()
    with contextlib.redirect_stdout(out):
        code = main(args)
    result = json.loads(out.getvalue())
    if code:
        raise ValueError(result["error"])
    return time.perf_counter() - wall, time.process_time() - cpu, result

def legacy():
    N, STEP = map(int, sys.argv[1:3]); PROFILE = "profile" in sys.argv[3:]; LINES = next((int(a) for a in sys.argv[3:] if a.isdigit()), 60)
    rng = random.Random(7)
    home = Path(os.environ["LOCALAPPDATA"]) / "cognia-search-run" / uuid4().hex
    home.mkdir(parents=True)
    try:
        service, documents, registry = (home / n for n in ("service", "documents", "registry"))
        for f in (service, documents, registry): f.mkdir()
        (documents / ".cognia-root").write_bytes(b"scale trial\n")
        (home / "service.toml").write_text(config_text(home), encoding="utf-8")
        configure(home)
        kb = ("--data-root", service, "kb"); wall = cpu = 0.0; began = time.perf_counter()
        for i in range(1, N + 1):
            (documents / f"f{i}.md").write_text(document_text(rng, i, LINES), encoding="utf-8")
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


QUERIES = ("morado", "rare00", "morado rare00", "morado rare00 rare01")
COMPLETE = "complete.json"
NAMESPACE = "local"
FORMAT = 1


class Refusal(ValueError):
    pass


class PublicParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "kb_scale: invalid arguments\n")


def require(condition, message):
    if not condition:
        raise Refusal(message)


def record(root, **fields):
    print(json.dumps(dict(fields, root_name=root.name), sort_keys=True), flush=True)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def tested_revision():
    source = Path(cognia.__file__).resolve().parent
    return subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
    ).strip()


def path_kind(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and
            not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "link or junction in fixture")
    return info


def scoped_root(root, preparing):
    base = Path(os.environ["LOCALAPPDATA"]) / "cognia-search-run"
    require(root.is_absolute() and root.is_relative_to(base) and root != base and
            ".." not in root.parts, "root must be below LOCALAPPDATA/cognia-search-run")
    for folder in reversed(root.parents):
        require(stat.S_ISDIR(path_kind(folder).st_mode), "expected ancestor directory")
    if preparing:
        require(not os.path.lexists(root), "run root already exists")
    else:
        require(stat.S_ISDIR(path_kind(root).st_mode), "expected run directory")
    return root.resolve()


def config_text(root):
    service, documents = (json.dumps((root / name).as_posix()) for name in ("service", "documents"))
    return (
        f'[[evidence]]\nservice_root = {service}\nnamespace = "{NAMESPACE}"\n'
        'actor = "service-user"\nscopes = ["local"]\nrole = "owner"\npolicy_epoch = 1\n'
        'policy = "local-evidence"\nroot_id = "documents"\nprofile = "builtin-local"\n'
        f'import_roots = {{ documents = {documents} }}\n'
    )


def configure(root):
    os.environ["COGNIA_SERVICE_CONFIG"] = str(root / "service.toml")
    namespace._REGISTRY = root / "registry"


def inventory(root):
    """Hash closed files and include directories and the lexical stamps used by routing."""
    entries, service_bytes, publication_bytes = {}, 0, 0
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            relative = path.relative_to(root)
            if relative == Path(COMPLETE):
                continue
            info = path_kind(path)
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                entries[relative.as_posix()] = None
                continue
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "fixture contains a non-plain file")
            require(not path.name.endswith(("-wal", "-shm", "-journal")), "SQLite sidecar remains")
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            stamp = info.st_mtime_ns if path.name == publish._LEXICAL else None
            entries[relative.as_posix()] = [info.st_size, digest, stamp]
            if relative.parts[0] == "service":
                service_bytes += info.st_size
            elif relative.parts[0] == "documents" and not (
                len(relative.parts) == 2 and path.suffix == ".md"
            ):
                publication_bytes += info.st_size
    return {"inventory": fingerprint(entries), "service_bytes": service_bytes + publication_bytes,
            "service_directory_bytes": service_bytes, "publication_bytes": publication_bytes}


@contextlib.contextmanager
def read_db(path):
    require(stat.S_ISREG(path_kind(path).st_mode), "expected database file")
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        yield db


def publication(root):
    with read_db(root / "service" / publish._STATE) as authority:
        _, pending = migrations.inspect_migrations(authority, migrations.MIGRATIONS)
        require(not pending, "authority migrations pending")
    with read_db(root / "documents" / publish._STATE) as db:
        _, pending = migrations.inspect_migrations(db, migrations.MIGRATIONS)
        require(not pending, "publication migrations pending")
        rows = db.execute("""
            SELECT namespace, generation, manifest
            FROM evidence_pointer JOIN evidence_generation USING (namespace, generation)
        """).fetchall()
    require(len(rows) == 1 and rows[0][0] == NAMESPACE, "publication namespace or pointer mismatch")
    _, generation, manifest = rows[0]
    require(isinstance(generation, str) and re.fullmatch(r"[0-9a-f]{64}", generation),
            "invalid publication generation")
    current = json.loads(manifest)
    return generation, {generation: current, **current.get("carried", {})}


def search(root, query):
    return call("--data-root", root / "service", "kb", "search", "--mode", "fts", "--top-k", 20, "--", query)


def output_digest(result, generation):
    require(result["status"] == "OK" and result["snapshot"] == generation, "unexpected search status or generation")
    return fingerprint({key: value for key, value in result.items() if key != "request_id"})


def prepare(root, files, lines, seed):
    revision = tested_revision()
    root.mkdir()
    for name in ("service", "documents", "registry"):
        (root / name).mkdir()
    documents = root / "documents"
    (documents / ".cognia-root").write_bytes(b"scale trial\n")
    (root / "service.toml").write_text(config_text(root), encoding="utf-8")
    configure(root)
    rng = random.Random(seed)
    completed = 0
    try:
        for index in range(1, files + 1):
            name = f"f{index}.md"
            (documents / name).write_text(document_text(rng, index, lines), encoding="utf-8")
            call("--data-root", root / "service", "kb", "ingest", "--root-id", "documents",
                 "--relative-path", name, "--idempotency-key", f"k{index}")
            completed += 1
            if completed % 100 == 0:
                record(event="prepare_progress", completed=completed, files=files)
        before = inventory(root)
        generation, artifacts = publication(root)
        require(len(artifacts) == files, "wrong number of published sources")
        outputs = {query: output_digest(search(root, query)[2], generation) for query in QUERIES}
        require(before == inventory(root), "prepare search changed the fixture")
        require(tested_revision() == revision, "build revision changed during prepare")
        metadata = dict(format=FORMAT, namespace=NAMESPACE, build_commit=revision,
                        files=files, lines=lines, seed=seed, generation=generation, outputs=outputs, **before)
        with (root / COMPLETE).open("x", encoding="utf-8") as marker:
            json.dump(dict(metadata, root=str(root)), marker, sort_keys=True)
            marker.write("\n")
            marker.flush()
            os.fsync(marker.fileno())
    except BaseException:
        record(root, event="prepare_incomplete", completed=completed, files=files)
        raise
    record(root, event="prepared", **metadata)


def load_marker(root):
    path = root / COMPLETE
    info = path_kind(path)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid complete marker")
    raw = path.read_bytes()
    marker = json.loads(raw)
    require(isinstance(marker, dict) and marker.get("format") == FORMAT and
            marker.get("root") == str(root) and marker.get("namespace") == NAMESPACE,
            "invalid complete marker or wrong run root")
    require(all(type(marker.get(key)) is int for key in ("files", "lines", "seed")) and
            marker["files"] > 0 and marker["lines"] > 0 and
            all(isinstance(marker.get(key), str) for key in ("generation", "inventory", "build_commit")) and
            type(marker.get("service_bytes")) is int and isinstance(marker.get("outputs"), dict) and
            set(marker["outputs"]) == set(QUERIES), "incomplete fixture metadata")
    return marker, raw


def check_output(metadata, query, result):
    digest = output_digest(result, metadata["generation"])
    require(digest == metadata["outputs"][query], f"output fingerprint changed: {query}")
    return digest


@contextlib.contextmanager
def query_only():
    def refused(operation):
        def fail(*args, **kwargs):
            attempts[operation] += 1
            raise ValueError(f"{operation} attempted during search")
        return fail

    attempts = Counter(ingest=0, migration=0)
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(LocalEvidence, "_capture", refused("ingest")))
        for module in (migrations, namespace, publish):
            stack.enter_context(patch.object(module, "migrate", refused("migration")))
        yield attempts
    require(not any(attempts.values()), f"query attempted writes: {dict(attempts)}")


def diagnostics(root, query, metadata, smoke):
    counts = Counter(source_folders=0, lexical_opens=0, lexical_hashes=0, served_hashes=0)
    stats, lookups = [], []

    def observe(owner, name, callback, stack):
        original = getattr(owner, name)

        def wrapped(*args, **kwargs):
            return callback(original, *args, **kwargs)

        stack.enter_context(patch.object(owner, name, wrapped))

    def increment(label, predicate):
        def count(original, *args, **kwargs):
            if predicate(*args):
                counts[label] += 1
            return original(*args, **kwargs)
        return count

    def lookup(original, *args, **kwargs):
        result = original(*args, **kwargs)
        lookups.append(result)
        return result

    def weights(original, units, dfs):
        stats.append({"units": units, "dfs": list(dfs)})
        return original(units, dfs)

    with contextlib.ExitStack() as stack:
        observe(sqlite3, "connect", increment("lexical_opens", lambda target, *_:
                str(target).partition("?")[0].replace("\\", "/").endswith("/" + publish._LEXICAL)), stack)
        observe(publish, "_hash_matches", increment("lexical_hashes", lambda path, *_:
                path.name == publish._LEXICAL), stack)
        observe(publish, "_hash_served", increment("served_hashes", lambda *_: True), stack)
        observe(publish.Publisher, "_source_folder", increment("source_folders", lambda *_: True), stack)
        observe(publish.Publisher, "search_pinned", lookup, stack)
        observe(publish, "weights", weights, stack)
        _, _, result = search(root, query)
    digest = check_output(metadata, query, result)
    require(len(lookups) == 1, f"unexpected lookup count: {query}")
    found, = lookups
    hits = len(result["data"]["hits"])
    sources = len({key for key, _, _ in found.hits})
    literal = sum(hit.unit_id == query for _, hit, _ in found.hits)
    full = len(found.hits) - found.partial - literal
    underfill = any(warning["code"] == "CANDIDATE_UNDERFILL" for warning in result["warnings"])
    require(not found.missing and not found.legacy and not found.stale and found.searched == metadata["files"],
            f"incomplete lookup: {query}")
    if not smoke:
        if query == QUERIES[0]:
            require(hits == 20 and sources == metadata["files"], "common term did not match every source or fill page")
        elif " " in query:
            require(literal == full == 0 and found.partial > 0 and underfill, f"partial tier oracle failed: {query}")
        else:
            require(sources == metadata["files"] // 50, "rare term source count differs")
    counts["total_lexical_hashes"] = counts["lexical_hashes"] + counts["served_hashes"]
    return dict(counts, literal_candidates=literal, full_candidates=full, partial_candidates=found.partial, hits=hits,
                matching_sources=sources, searched_refs=found.searched, underfill=underfill,
                stats=stats, stats_sources=found.searched if stats else 0, output=digest)


def timings(pairs):
    wall, cpu = zip(*pairs)
    return dict(wall_median_s=median(wall), cpu_median_s=median(cpu),
                wall_range_s=[min(wall), max(wall)], cpu_range_s=[min(cpu), max(cpu)],
                wall_cpu_samples_s=pairs)


def measure(root, metadata, samples):
    pairs = {query: [] for query in QUERIES}
    for query in QUERIES:
        check_output(metadata, query, search(root, query)[2])
    for index in range(samples):
        start = index % len(QUERIES)
        for query in QUERIES[start:] + QUERIES[:start]:
            wall, cpu, result = search(root, query)
            check_output(metadata, query, result)
            pairs[query].append((wall, cpu))
    return {query: timings(pairs[query]) for query in QUERIES}


# Attribute exclusive CPU at the function or its calling path. Shared callees
# (including SQLite builtins) retain the exclusive time recorded on each edge.
PROFILE_BUCKETS = {
    "source_path_stamp_and_open_setup": {
        "_source_folder", "_managed", "_managed_exists", "_qualify", "_private", "_qualify_tree",
        "_qualified_path", "_connect", "_stamped_index", "_stamp_matches", "_search_index",
        "_hash_matches", "_reopened", "_directory", "_windows_handle",
    },
    "sqlite_literal_full_reads": {"literal_hit", "full_facts", "nonmatches"},
    "partial_count": {"part_counts", "weights", "floor"},
    "partial_candidates": {"_partial_tier", "part_rowids", "facts_for", "coverage"},
    "pin_manifest": {"pin", "_pinned", "current", "_snapshot_manifest", "_active", "resolve_pin"},
    "initial_visibility": {"initial_visibility"},
    "final_visibility": {"final_visibility"},
    "served_confirmation": {"_confirm", "_hash_served"},
    "display_resolution_raw_bytes": {"_with_origin", "_warn_missing_files"},
    "rank_facts_sort": {"_facts", "unit_facts", "_typed", "full_key", "partial_key", "_numbered", "_served"},
}
BUCKET_BY_FUNCTION = {name: bucket for bucket, functions in PROFILE_BUCKETS.items() for name in functions}
OVERRIDING_BUCKETS = {"pin_manifest", "initial_visibility", "final_visibility", "served_confirmation",
                      "display_resolution_raw_bytes"}


def profile_buckets(profiler):
    stats = pstats.Stats(profiler)
    assigned, active = {}, set()

    def explicit(function):
        file, _, name = function
        if file == __file__ or "cognia" in Path(file).parts:
            return BUCKET_BY_FUNCTION.get(name)

    def context(function):
        if function in assigned:
            return assigned[function]
        if function in active:
            return {"unattributed": 1.0}
        active.add(function)
        inherited = Counter()
        for caller, edge in stats.stats[function][4].items():
            for bucket, fraction in context(caller).items():
                inherited[bucket] += edge[0] * fraction
        total = sum(inherited.values())
        if total:
            inherited = {bucket: weight / total for bucket, weight in inherited.items()}
        else:
            inherited = {"unattributed": 1.0}
        assigned[function] = refine(function, inherited)
        active.remove(function)
        return assigned[function]

    def refine(function, inherited, caller=None):
        own = explicit(function)
        if caller and function[2] == "<method 'sort' of 'list' objects>" and caller[2] == "_search_ranked":
            own = "rank_facts_sort"
        if not own:
            return inherited
        return Counter({bucket: fraction for bucket, fraction in inherited.items()
                        if bucket in OVERRIDING_BUCKETS}) + Counter({
            own: sum(fraction for bucket, fraction in inherited.items() if bucket not in OVERRIDING_BUCKETS)
        })

    buckets = Counter({bucket: 0.0 for bucket in (*PROFILE_BUCKETS, "unattributed")})
    calls = Counter({bucket: 0.0 for bucket in buckets})

    def add(cpu, count, fractions):
        for bucket, fraction in fractions.items():
            buckets[bucket] += cpu * fraction
            calls[bucket] += count * fraction

    for function, (_, count, own_cpu, _, callers) in stats.stats.items():
        for caller, (edge_count, _, edge_cpu, _) in callers.items():
            add(edge_cpu, edge_count, refine(function, context(caller), caller))
        add(max(0, own_cpu - sum(edge[2] for edge in callers.values())),
            max(0, count - sum(edge[0] for edge in callers.values())), context(function))
    return dict(buckets), dict(calls)


def profile_queries(root, metadata, samples):
    visible_set = publish.Publisher._visible_set

    def initial_visibility(*args):
        return visible_set(*args)

    def final_visibility(*args):
        return visible_set(*args)

    def split_visibility(*args):
        nonlocal visibility_calls
        visibility_calls += 1
        return (initial_visibility if visibility_calls == 1 else final_visibility)(*args)

    results = measure(root, metadata, samples)
    for query in QUERIES:
        runs, counts = [], []
        for _ in range(samples):
            visibility_calls = 0
            profiler = cProfile.Profile(timer=time.process_time)
            with patch.object(publish.Publisher, "_visible_set", split_visibility):
                _, _, result = profiler.runcall(search, root, query)
            check_output(metadata, query, result)
            cpu, calls = profile_buckets(profiler)
            runs.append(cpu)
            counts.append(calls)
        attributed = [sum(run[bucket] for bucket in PROFILE_BUCKETS) for run in runs]
        results[query]["profile"] = {
            "attributed_cpu_median_s": median(attributed),
            "buckets": {
                bucket: {
                    "cpu_median_s": median(run[bucket] for run in runs),
                    "calls_median": median(run[bucket] for run in counts),
                    "attributed_share": median(run[bucket] / total if total else 0
                                               for run, total in zip(runs, attributed)),
                } for bucket in PROFILE_BUCKETS
            },
            "unattributed_cpu_median_s": median(run["unattributed"] for run in runs),
            "cpu_samples_s": runs,
        }
    return results


def windows_peak_mib():
    class MemoryCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_fault_count", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak_working_set", "working_set",
                "peak_paged_pool", "paged_pool", "peak_nonpaged_pool", "nonpaged_pool",
                "pagefile", "peak_pagefile")
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    get_memory = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
    info = MemoryCounters()
    info.cb = ctypes.sizeof(info)
    if not get_memory(kernel.GetCurrentProcess(), ctypes.byref(info), info.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return info.peak_working_set / (1024 ** 2)


def memory_worker(root, query):
    metadata, _ = load_marker(root)
    require((root / "service.toml").read_text(encoding="utf-8") == config_text(root), "wrong service config")
    configure(root)
    with query_only():
        for _ in range(2):
            check_output(metadata, query, search(root, query)[2])
    record(root, peak_working_set_mib=windows_peak_mib())


def memory_queries(root, samples):
    results = {}
    for query in QUERIES:
        peaks = []
        for _ in range(samples):
            worker = subprocess.run(
                [sys.executable, "-B", __file__, "_memory-worker", "--root", str(root), "--query", query],
                capture_output=True, text=True, check=False,
            )
            require(worker.returncode == 0, f"memory worker failed for {query}")
            peaks.append(json.loads(worker.stdout)["peak_working_set_mib"])
        results[query] = dict(peak_working_set_max_mib=max(peaks), peak_working_set_samples_mib=peaks)
    return results


def host_load():
    if os.name != "nt":
        return {"load_average": os.getloadavg(), "logical_cpus": os.cpu_count()}
    get_times = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemTimes
    get_times.argtypes = (ctypes.POINTER(ctypes.c_uint64),) * 3

    def snapshot():
        times = [ctypes.c_uint64() for _ in range(3)]
        if not get_times(*(ctypes.byref(value) for value in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        return [value.value for value in times]

    before = snapshot()
    time.sleep(0.1)
    idle, kernel, user = (end - start for start, end in zip(before, snapshot()))
    return {"busy_fraction": (kernel + user - idle) / (kernel + user) if kernel + user else None,
            "interval_s": 0.1, "logical_cpus": os.cpu_count()}


def catalogue_probe(root, artifacts, samples):
    keys = sorted(artifacts)
    chunks = list(catalogue._chunks(keys))
    member_sql = "SELECT gen, lexical_hash, rows, legacy FROM catalogue_member WHERE gen IN ({batch})"
    join_sql = """SELECT u.gen, COUNT(*), COUNT(catalogue_fts.rowid)
        FROM catalogue_units AS u LEFT JOIN catalogue_fts ON catalogue_fts.rowid = u.row_id
        WHERE u.gen IN ({batch}) GROUP BY u.gen"""
    path = root / "documents" / publish._PROJECTIONS / catalogue.NAME

    def sample(statements, *, explain=False):
        plans, members, counts = {}, {}, {}
        wall, cpu = time.perf_counter(), time.process_time()
        with read_db(path) as db:
            db.execute("BEGIN")
            for name, sql in statements.items():
                if "{batch}" in sql:
                    rows_by_gen = members if name == "members" else counts
                    for chunk, marks in chunks:
                        query = sql.format(batch=marks)
                        key = f"{name}:{len(chunk)}"
                        if explain and key not in plans:
                            plans[key] = db.execute("EXPLAIN QUERY PLAN " + query, chunk).fetchall()
                        rows_by_gen.update((gen, tuple(values)) for gen, *values in db.execute(query, chunk))
                else:
                    if explain:
                        plans[name] = db.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
                    counts[name], = db.execute(sql).fetchall()
            valid = {gen: rows for gen, (digest, rows, legacy) in members.items()
                     if digest == artifacts[gen].get("lexical_hash") and legacy == 0
                     and type(rows) is int and rows >= 0}
        pair = (time.perf_counter() - wall, time.process_time() - cpu)
        return pair, plans, valid, counts

    variants = {}
    for name, table in (("A", "catalogue_fts_content"), ("B", "catalogue_fts_docsize")):
        statements = dict(members=member_sql,
                          member_rows="SELECT COALESCE(SUM(rows), 0), COALESCE(SUM(CASE WHEN typeof(rows) != 'integer' "
                                      "OR rows < 0 THEN 1 ELSE 0 END), 0) FROM catalogue_member",
                          units="SELECT COUNT(*) FROM catalogue_units", fts=f"SELECT COUNT(*) FROM {table}")
        _, plans, _, _ = sample(statements, explain=True)
        pairs = []
        for _ in range(samples):
            pair, _, valid, counts = sample(statements)
            pairs.append(pair)
        member_rows, invalid = counts["member_rows"]
        totals = dict(member_rows=member_rows, units=counts["units"][0], fts=counts["fts"][0])
        variants[name] = dict(sql=statements, explain_query_plan=plans,
                              totals=totals, totals_agree=len(set(totals.values())) == 1,
                              invalid_member_rows=invalid or 0, eligible_members=len(valid), **timings(pairs))

    # Time the fallback once for comparison, even on a healthy fixture.
    statements = dict(members=member_sql, companions=join_sql)
    pair, _, valid, counts = sample(statements)
    with read_db(path) as db:
        plans = {f"{name}:{len(chunk)}": db.execute("EXPLAIN QUERY PLAN " + sql.format(batch=marks), chunk).fetchall()
                 for chunk, marks in chunks for name, sql in statements.items()}
    slow = dict(sql=statements, explain_query_plan=plans, **timings([pair]),
                mismatched_generations=len(keys) - sum(counts.get(gen, (0, 0)) == (rows, rows)
                                                       for gen, rows in valid.items()))
    return dict(batch_size=catalogue._CHUNK, eligible_generations=len(keys), variants=variants, slow_path=slow)


def catalogue_budget(path, root, generation, fixture_inventory):
    if path is None:
        return {}
    try:
        stream = path.open(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    budget = {}
    with stream:
        baseline = False
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("event") == "run":
                baseline = (row.get("mode") == "measure" and row.get("root_name") == root.name
                            and row.get("generation") == generation and row.get("inventory") == fixture_inventory)
            elif baseline and row.get("event") == "query" and row.get("query") == "rare00":
                budget = dict(budget_cpu_s=0.05 * row["cpu_median_s"])
    return budget


def run_queries(root, args):
    metadata, marker = load_marker(root)
    before = inventory(root)
    require(all(metadata[key] == value for key, value in before.items()), "prepared file inventory changed")
    generation, artifacts = publication(root)
    require(generation == metadata["generation"] and len(artifacts) == metadata["files"] and
            all(artifact["source"]["namespace"] == NAMESPACE for artifact in artifacts.values()),
            "prepared publication changed")
    require((root / "service.toml").read_text(encoding="utf-8") == config_text(root), "wrong service config")
    smoke = args.smoke if args.mode == "measure" else metadata["files"] == 2
    require(not smoke or metadata["files"] == 2, "smoke requires two prepared files")
    configure(root)
    revision = tested_revision()
    load = host_load()
    mode = ("profile" if args.mode == "profile" else "memory" if args.memory else
            "catalogue-check" if args.catalogue_check else "measure")
    try:
        with query_only() as attempts:
            if mode == "profile":
                results = profile_queries(root, metadata, args.samples)
            elif mode == "memory":
                results = memory_queries(root, args.samples)
            elif mode == "catalogue-check":
                results = {}
                budget = catalogue_budget(args.results_file, root, generation, before["inventory"])
                probe = catalogue_probe(root, artifacts, args.samples)
            else:
                results = measure(root, metadata, args.samples)
            if mode != "catalogue-check":
                counters = {query: diagnostics(root, query, metadata, smoke) for query in QUERIES}
    finally:
        after = inventory(root)
        require(after == before and publication(root)[0] == generation and
                load_marker(root)[1] == marker, "query run changed the prepared fixture")
    require(tested_revision() == revision, "tested revision changed during run")
    require(re.fullmatch(r"[0-9a-f]{40}", metadata["build_commit"]) and
            all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in metadata["outputs"].values()), "invalid fixture fingerprints")
    record(root, event="run", mode=mode, tested_commit=revision, python=platform.python_version(),
           sqlite=sqlite3.sqlite_version, os=platform.platform(), host_load=load,
           samples=args.samples, search_mode="fts", top_k=20, format=FORMAT, namespace=NAMESPACE,
           build_commit=metadata["build_commit"], files=metadata["files"], lines=metadata["lines"],
           seed=metadata["seed"], generation=generation, outputs=metadata["outputs"], **before)
    for query, result in results.items():
        record(root, event="query", query=query, diagnostics=counters[query], **result)
    if mode == "catalogue-check":
        record(root, event="catalogue_check", **probe, **budget)
    record(root, event="verified", files=metadata["files"], unchanged=True, ingest_calls=attempts["ingest"],
           migration_calls=attempts["migration"], generation=generation,
           service_bytes=before["service_bytes"], service_bytes_after=after["service_bytes"])


def command():
    parser = PublicParser(prog="kb_scale", description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build = modes.add_parser("prepare")
    build.add_argument("--files", type=int, required=True)
    build.add_argument("--lines", type=int, default=60)
    build.add_argument("--seed", type=int, default=7)
    measure_mode = modes.add_parser("measure")
    profile_mode = modes.add_parser("profile")
    worker = modes.add_parser("_memory-worker")
    worker.add_argument("--query", choices=QUERIES, required=True)
    measure_mode.add_argument("--smoke", action="store_true")
    options = measure_mode.add_mutually_exclusive_group()
    options.add_argument("--memory", action="store_true")
    options.add_argument("--catalogue-check", action="store_true")
    measure_mode.add_argument("--results-file", type=Path,
                              help="read prior baseline records from the JSONL file used for catalogue-check results")
    for mode in (build, measure_mode, profile_mode, worker):
        mode.add_argument("--root", type=Path, required=True)
    measure_mode.add_argument("--samples", type=int)
    profile_mode.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    try:
        root = scoped_root(args.root, preparing=args.mode == "prepare")
        if args.mode == "prepare":
            require(args.files > 0 and args.lines > 0, "files and lines must be positive")
            prepare(root, args.files, args.lines, args.seed)
        elif args.mode == "_memory-worker":
            require(os.name == "nt", "peak working set requires Windows")
            memory_worker(root, args.query)
        else:
            if args.mode == "measure" and args.samples is None:
                args.samples = 3 if args.memory else 7
            require(args.mode != "measure" or not args.memory or os.name == "nt",
                    "peak working set requires Windows")
            require(args.mode != "measure" or args.results_file is None or args.catalogue_check,
                    "--results-file requires --catalogue-check")
            require(args.samples > 0, "samples must be positive")
            run_queries(root, args)
    except Refusal as error:
        parser.exit(1, f"kb_scale: {error}\n")
    except KeyboardInterrupt:
        parser.exit(1, "kb_scale: interrupted\n")
    except Exception as error:
        parser.exit(1, f"kb_scale: {args.mode} failed ({type(error).__name__})\n")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].lstrip("+-").isdigit():
        legacy()
    else:
        command()
