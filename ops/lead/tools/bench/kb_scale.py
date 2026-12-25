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
from importlib.util import find_spec
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4


class Refusal(ValueError):
    pass


def refuse_sourceless_bytecode(source, *, label="imported"):
    for path in source.rglob("*.pyc", case_sensitive=False):
        relative = path.relative_to(source)
        if "__pycache__" not in relative.parts[:-1] and path.is_file():
            raise Refusal(f"{label} source tree contains sourceless bytecode: {relative.as_posix()}")


sys.dont_write_bytecode = True

# Keep the private prefix active for lazy product imports throughout a CLI run.
# Worker launches already supply their own private prefix with -X.
if __name__ == "__main__" and not (
    sys.argv[1:2] in (["_compare-worker"], ["_memory-worker"]) and "pycache_prefix" in sys._xoptions
):
    _cli_cache = TemporaryDirectory(prefix="kb-scale-pycache-")
    sys.pycache_prefix = _cli_cache.name

if __name__ == "__main__" and sys.argv[1:2] in (["prepare"], ["measure"], ["profile"], ["compare"]):
    # Resolve the top-level package without executing its initializer.
    spec = find_spec("cognia")
    if spec is not None and spec.has_location and spec.origin is not None:
        try:
            refuse_sourceless_bytecode(Path(spec.origin).parent)
        except Refusal as error:
            raise SystemExit(f"kb_scale: {error}") from None

import cognia
from cognia.application.evidence import LocalEvidence
from cognia.cli.main import main
from cognia.storage import catalogue, migrations, namespace, publish
from cognia.storage.capture import SQLiteCaptureStore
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
RECORD_FORMAT = 2
PREPARE_PROGRESS_INTERVAL = 100
COMPARE_LIMIT_MULTIPLIER = 1.10
CPU_CLOCK_STEP_S = 1.0 / 64.0
PROTOCOL_FILES = 1000
PROTOCOL_LINES = 60
PROTOCOL_SEED = 7
SS3_BASELINE_REV = "79afa1a"
SS3_QUERY = "rare00"


class PublicParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "kb_scale: invalid arguments\n")


def require(condition, message):
    if not condition:
        raise Refusal(message)


def record(root, *, fixture_id=None, **fields):
    if fixture_id is None:
        metadata, _ = load_marker(root)
        fixture_id = fixture_identifier(metadata)
    print(encode_record(fixture_id, fields), flush=True)


def encode_record(fixture_id, fields):
    return json.dumps(dict(fields, fixture_id=fixture_id, record_format=RECORD_FORMAT), sort_keys=True)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fixture_identifier(metadata):
    if "fixture_id" in metadata:
        return metadata["fixture_id"]
    return fingerprint(["legacy-fixture", metadata["generation"], metadata["inventory"]])


def _git(cwd, *args):
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(cwd), *args],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return 1, ""
    return proc.returncode, proc.stdout


def source_provenance(source, expected_rev=None, *, label="source"):
    target = Path(source).resolve()
    require(target.is_dir(), f"{label} source folder missing")
    code, out = _git(target, "rev-parse", "--show-toplevel")
    require(code == 0 and bool(out.strip()), f"{label} source folder is not inside a Git checkout")
    toplevel = Path(out.strip()).resolve()
    require(target.is_relative_to(toplevel), f"{label} source folder is not inside a Git checkout")
    rel = target.relative_to(toplevel).as_posix()
    code, head_out = _git(toplevel, "rev-parse", "--verify", "HEAD")
    head_commit = head_out.strip()
    require(code == 0 and bool(re.fullmatch(r"[0-9a-f]{40}", head_commit)),
            f"{label} HEAD revision unavailable")
    code, status_out = _git(toplevel, "--literal-pathspecs", "status", "--porcelain",
                            "--untracked-files=all", "--ignore-submodules=none", "--", rel)
    require(code == 0, f"{label} git status failed")
    require(not status_out, f"{label} source folder is dirty")
    tree_spec = f"{head_commit}^{{tree}}" if rel == "." else f"{head_commit}:{rel}"
    code, tree_out = _git(toplevel, "rev-parse", "--verify", tree_spec)
    tree_id = tree_out.strip()
    require(code == 0 and bool(re.fullmatch(r"[0-9a-f]{40}", tree_id)),
            f"{label} source tree unavailable at HEAD")
    code, object_type = _git(toplevel, "cat-file", "-t", tree_id)
    require(code == 0 and object_type.strip() == "tree", f"{label} source path is not a Git tree")
    info = {"head_commit": head_commit, "tree_id": tree_id, "clean": True}
    if expected_rev is not None:
        require(isinstance(expected_rev, str) and bool(re.fullmatch(r"[0-9a-fA-F]{4,40}", expected_rev)),
                f"{label} expected revision must be a Git commit hash")
        code, exp_out = _git(toplevel, "rev-parse", "--verify", f"{expected_rev}^{{commit}}")
        expected_commit = exp_out.strip()
        require(code == 0 and bool(re.fullmatch(r"[0-9a-f]{40}", expected_commit)) and
                expected_commit.startswith(expected_rev.lower()),
                f"{label} expected revision not found")
        exp_tree_spec = f"{expected_commit}^{{tree}}" if rel == "." else f"{expected_commit}:{rel}"
        code, exp_tree_out = _git(toplevel, "rev-parse", "--verify", exp_tree_spec)
        expected_tree = exp_tree_out.strip()
        require(code == 0 and bool(re.fullmatch(r"[0-9a-f]{40}", expected_tree)),
                f"{label} source tree unavailable at expected revision")
        require(tree_id == expected_tree, f"{label} source tree does not match expected revision")
        info["expected_commit"] = expected_commit
    code, head_after = _git(toplevel, "rev-parse", "--verify", "HEAD")
    require(code == 0 and head_after.strip() == head_commit,
            f"{label} HEAD changed during source verification")
    return info


def observed_cpu_step(samples):
    distinct = sorted(set(samples))
    return min((b - a for a, b in zip(distinct, distinct[1:])), default=None)


def is_protocol_fixture(metadata):
    return (metadata["files"] == PROTOCOL_FILES
            and metadata["lines"] == PROTOCOL_LINES
            and metadata["seed"] == PROTOCOL_SEED
            and metadata["format"] == FORMAT
            and metadata["namespace"] == NAMESPACE
            and set(metadata["outputs"]) == set(QUERIES))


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


def search_batch(root, query, repeats):
    if repeats == 1:
        wall, cpu, result = search(root, query)
        return wall, cpu, [result]
    argv = ["--data-root", str(root / "service"), "kb", "search", "--mode", "fts", "--top-k", "20", "--", query]
    results = []
    wall, cpu = time.perf_counter(), time.process_time()
    for _ in range(repeats):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(argv)
        result = json.loads(out.getvalue())
        if code:
            raise ValueError(result["error"])
        results.append(result)
    return (time.perf_counter() - wall) / repeats, (time.process_time() - cpu) / repeats, results


def output_digest(result, generation):
    require(result["status"] == "OK" and result["snapshot"] == generation, "unexpected search status or generation")
    return fingerprint({key: value for key, value in result.items() if key != "request_id"})


def prepare(root, files, lines, seed):
    provenance = source_provenance(Path(cognia.__file__).resolve().parent, label="build")
    revision = provenance["head_commit"]
    fixture_id = uuid4().hex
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
            if completed % PREPARE_PROGRESS_INTERVAL == 0:
                record(root, fixture_id=fixture_id, event="prepare_progress", completed=completed, files=files)
        before = inventory(root)
        generation, artifacts = publication(root)
        require(len(artifacts) == files, "wrong number of published sources")
        outputs = {query: output_digest(search(root, query)[2], generation) for query in QUERIES}
        require(before == inventory(root), "prepare search changed the fixture")
        require(source_provenance(Path(cognia.__file__).resolve().parent, label="build") == provenance,
                "build source changed during prepare")
        metadata = dict(format=FORMAT, namespace=NAMESPACE, build_commit=revision,
                        build_tree_id=provenance["tree_id"], build_source_clean=provenance["clean"],
                        files=files, lines=lines, seed=seed, generation=generation, outputs=outputs, **before)
        with (root / COMPLETE).open("x", encoding="utf-8") as marker:
            json.dump(dict(metadata, root=str(root), fixture_id=fixture_id), marker, sort_keys=True)
            marker.write("\n")
            marker.flush()
            os.fsync(marker.fileno())
    except BaseException:
        record(root, fixture_id=fixture_id, event="prepare_incomplete", completed=completed, files=files)
        raise
    record(root, fixture_id=fixture_id, event="prepared", **metadata)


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
    if "fixture_id" in marker:
        require(isinstance(marker["fixture_id"], str) and re.fullmatch(r"[0-9a-f]{32}", marker["fixture_id"]),
                "invalid fixture identifier")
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


def measure(root, metadata, samples, repeats=1):
    pairs = {query: [] for query in QUERIES}
    for query in QUERIES:
        check_output(metadata, query, search(root, query)[2])
    for index in range(samples):
        start = index % len(QUERIES)
        for query in QUERIES[start:] + QUERIES[:start]:
            wall, cpu, results = search_batch(root, query, repeats)
            for result in results:
                check_output(metadata, query, result)
            pairs[query].append((wall, cpu))
    return {query: timings(pairs[query]) for query in QUERIES}


# Each root owns CPU until a nested root takes over. Functions absent from
# this table inherit the active bucket, including native SQLite calls.
PROFILE_ROOTS = (
    (publish, "_connect", "source_open_setup", "removable", "lexical source only"),
    (publish.LexicalIndex, "part_counts", "source_ranking_reads", "removable", "call"),
    (publish.LexicalIndex, "part_rowids", "source_ranking_reads", "removable", "call"),
    (publish.LexicalIndex, "facts_for", "source_ranking_reads", "removable", "call"),
    (publish.LexicalIndex, "literal_hit", "literal_full_reads", "removable", "call"),
    (publish.LexicalIndex, "full_facts", "literal_full_reads", "removable", "call"),
    (publish.Publisher, "_source_folder", "source_qualification", "retained", "call"),
    (publish, "_stamped_index", "source_qualification", "retained", "context entry and exit"),
    (publish, "_qualified_path", "source_qualification", "retained", "context entry and exit"),
    (publish, "_managed_exists", "path_and_stamp_checks", "retained", "call"),
    (publish, "_managed_stat", "path_and_stamp_checks", "retained", "call"),
    (publish, "_stamp_matches", "path_and_stamp_checks", "retained", "call"),
    (publish.Publisher, "_visible_set", "initial_visibility", "retained", "first visibility call"),
    (publish.Publisher, "_visible_set", "final_visibility", "retained", "later visibility calls"),
    (publish.Publisher, "_confirm", "served_verification", "retained", "call"),
    (publish.Publisher, "pin", "pin_and_manifest", "retained", "context entry and exit"),
    (publish.Publisher, "_pinned", "pin_and_manifest", "retained", "call"),
    (LocalEvidence, "_with_origin", "display_resolution", "retained", "call"),
    (LocalEvidence, "_warn_missing_files", "display_resolution", "retained", "call"),
    (publish.LexicalIndex, "_facts", "rank_facts", "retained", "call"),
    (sys.modules[publish.LexicalIndex.__module__], "ranked_facts_from_row", "rank_facts", "retained", "call"),
)
PROFILE_GROUPS = {bucket: group for _, _, bucket, group, _ in PROFILE_ROOTS} | {"other": "other"}


class BucketTimer:
    def __init__(self, clock=time.process_time_ns):
        self.clock = clock
        self.cpu = dict.fromkeys(PROFILE_GROUPS, 0)
        self.calls = Counter()
        self.stack = ["other"]
        self.last = clock()

    def charge(self):
        now = self.clock()
        self.cpu[self.stack[-1]] += now - self.last
        self.last = now

    def call(self, bucket, function, *args, **kwargs):
        self.calls[bucket] += 1
        self.charge()
        self.stack.append(bucket)
        try:
            return function(*args, **kwargs)
        finally:
            self.charge()
            self.stack.pop()


class TimedContext:
    def __init__(self, timer, bucket, context):
        self.timer, self.bucket, self.context = timer, bucket, context

    def __enter__(self):
        return self.timer.call(self.bucket, self.context.__enter__)

    def __exit__(self, *exc):
        return self.timer.call(self.bucket, self.context.__exit__, *exc)


def profile_sample(root, query):
    visibility_calls = 0
    display_root = None
    warned_versions = {}
    duplicate_calls = duplicate_cpu_ns = 0

    def wrap(original, name, bucket, scope):
        def wrapped(*args, **kwargs):
            nonlocal visibility_calls, display_root
            if scope == "first visibility call":
                visibility_calls += 1
                active_bucket = bucket if visibility_calls == 1 else "final_visibility"
                return timer.call(active_bucket, original, *args, **kwargs)
            # Work under a retained root stays in that root, whatever its own scope.
            if timer.stack[-1] in {"initial_visibility", "final_visibility", "served_verification",
                                   "pin_and_manifest", "display_resolution"}:
                return original(*args, **kwargs)
            if bucket == "display_resolution":
                display_root = name
                try:
                    return timer.call(bucket, original, *args, **kwargs)
                finally:
                    display_root = None
            if scope == "context entry and exit":
                return TimedContext(timer, bucket, original(*args, **kwargs))
            if scope == "lexical source only":
                path = args[0] if args else kwargs["path"]
                context = original(*args, **kwargs)
                if path.name == publish._LEXICAL and path.parent.parent.name == publish._PROJECTIONS:
                    return TimedContext(timer, bucket, context)
                return context
            return timer.call(bucket, original, *args, **kwargs)
        return wrapped

    def resolve_sources(store, ctx, refs):
        nonlocal warned_versions
        versions = batch_resolve(store, ctx, refs)
        if display_root == "_warn_missing_files":
            warned_versions = versions
        return versions

    def resolve_source(store, ctx, ref):
        nonlocal duplicate_calls, duplicate_cpu_ns
        if display_root != "_with_origin" or (
            ref["namespace"], ref["kind"], ref["id"], ref["revision"]
        ) not in warned_versions:
            return single_resolve(store, ctx, ref)
        duplicate_calls += 1
        timer.charge()
        start = timer.last
        try:
            return single_resolve(store, ctx, ref)
        finally:
            # Record a subset of display_resolution without moving its CPU or calls.
            timer.charge()
            duplicate_cpu_ns += timer.last - start

    batch_resolve = SQLiteCaptureStore.resolve_sources
    single_resolve = SQLiteCaptureStore.resolve_source
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(SQLiteCaptureStore, "resolve_sources", resolve_sources))
        stack.enter_context(patch.object(SQLiteCaptureStore, "resolve_source", resolve_source))
        for owner, name, bucket, _, scope in PROFILE_ROOTS:
            if scope == "later visibility calls":
                continue  # The first entry installs the shared dispatcher.
            if not hasattr(owner, name):
                continue  # A root that only one of the measured revisions has.
            wrapped = wrap(getattr(owner, name), name, bucket, scope)
            if isinstance(vars(owner)[name], staticmethod):
                wrapped = staticmethod(wrapped)
            stack.enter_context(patch.object(owner, name, wrapped))
        timer = BucketTimer()
        _, _, result = search(root, query)
        timer.charge()
    duplicate = {"exclusive_cpu_s": duplicate_cpu_ns / 1e9, "calls": duplicate_calls}
    return result, {bucket: ns / 1e9 for bucket, ns in timer.cpu.items()}, timer.calls, duplicate


def profile_method():
    return {
        "method": "Exclusive process CPU timed at nested roots. Shared callees inherit the active "
                  "root on each call. Context managers time entry and exit around the yielded body. "
                  "Per-query bucket CPU is the mean across profiled runs; shares divide by the "
                  "mean total, including other CPU.",
        "limit": "Instrumentation, process clock granularity and CPU from other process threads can "
                 "affect shares. A short root can register zero CPU even when called. Unmapped code "
                 "inherits the active root or goes to other. Source folder and file qualification "
                 "(source_qualification) stays in the retained group although the design drops it "
                 "for members outside the selected page, so the removable total is a lower bound; "
                 "path_and_stamp_checks counts helper calls, not file-system probes. C1 estimation "
                 "still needs allowances for new catalogue work and page-selected opens and reads.",
        "function_buckets": [
            {"function": f"{owner.__module__ if isinstance(owner, type) else owner.__name__}."
                         f"{owner.__name__ + '.' if isinstance(owner, type) else ''}{name}",
             "bucket": bucket, "group": group, "scope": scope}
            for owner, name, bucket, group, scope in PROFILE_ROOTS
            if scope == "later visibility calls" or hasattr(owner, name)
        ],
        "duplicate_origin_resolution": "Subset of display_resolution. Times resolve_source in "
                                       "_with_origin only for refs returned by _warn_missing_files' "
                                       "resolve_sources. CPU is averaged per query; calls are summed.",
    }


def profile_queries(root, metadata, samples):
    results = measure(root, metadata, samples)
    for query in QUERIES:
        runs = []
        calls = Counter()
        duplicates = []
        for _ in range(samples):
            result, cpu, root_calls, duplicate = profile_sample(root, query)
            check_output(metadata, query, result)
            runs.append(cpu)
            calls.update(root_calls)
            duplicates.append(duplicate)
        cpu = {bucket: mean(run[bucket] for run in runs) for bucket in PROFILE_GROUPS}
        totals = {group: sum(cpu[bucket] for bucket, classification in PROFILE_GROUPS.items()
                             if classification == group)
                  for group in ("removable", "retained", "other")}
        total = sum(totals.values())
        require(total > 0, "profile CPU below timer resolution")
        results[query]["profile"] = {
            "total_cpu_s": total,
            **{f"{group}_cpu_s": seconds for group, seconds in totals.items()},
            "buckets": {bucket: {"exclusive_cpu_s": seconds, "share_of_total": seconds / total,
                                 "root_calls": calls[bucket],
                                 "group": PROFILE_GROUPS[bucket]} for bucket, seconds in cpu.items()},
            "cpu_samples_s": runs,
            "total_cpu_samples_s": [sum(run.values()) for run in runs],
            "duplicate_origin_resolution": {
                "exclusive_cpu_s": mean(run["exclusive_cpu_s"] for run in duplicates),
                "calls": sum(run["calls"] for run in duplicates),
                "samples": duplicates,
            },
            "residual_estimate_cpu_s": results[query]["cpu_median_s"] * (1 - totals["removable"] / total),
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


def compare_worker(root, query, repeats):
    require(repeats >= 1, "repeats must be positive")
    metadata, _ = load_marker(root)
    require((root / "service.toml").read_text(encoding="utf-8") == config_text(root), "wrong service config")
    configure(root)
    with query_only():
        check_output(metadata, query, search(root, query)[2])
        wall, cpu, results = search_batch(root, query, repeats)
        digests = {check_output(metadata, query, result) for result in results}
        require(len(digests) == 1, f"output fingerprint changed: {query}")
    record(root, wall_s=wall, cpu_s=cpu, output=next(iter(digests)),
           package_dir=str(Path(cognia.__file__).resolve().parent))


def round_orders(rounds, first="baseline"):
    require(first in ("baseline", "candidate"), "first must be baseline or candidate")
    other = "candidate" if first == "baseline" else "baseline"
    return [(first, other) if index % 2 == 0 else (other, first) for index in range(rounds)]


def compare_verdict(baseline_cpu, candidate_cpu, order, repeats, *, protocol_fixture=True, gate=False):
    require(len(baseline_cpu) >= 5 and len(baseline_cpu) == len(candidate_cpu) == len(order),
            "compare verdict requires at least 5 aligned rounds")
    require(repeats >= 1, "repeats must be positive")
    if protocol_fixture:
        require(all(value > 0 for value in baseline_cpu), "baseline CPU must be positive")

    # A short non-gate sample can finish within a single CPU clock tick.
    def ratio(candidate, baseline):
        return candidate / baseline if baseline else None

    baseline_median = median(baseline_cpu)
    candidate_median = median(candidate_cpu)
    cutoff = COMPARE_LIMIT_MULTIPLIER * baseline_median
    step = CPU_CLOCK_STEP_S / repeats
    ratio_of_medians = ratio(candidate_median, baseline_median)
    median_of_ratios = (median(cand / base for base, cand in zip(baseline_cpu, candidate_cpu))
                        if all(baseline_cpu) else None)
    first_sides = [item if isinstance(item, str) else item[0] for item in order]
    base_first = [index for index, side in enumerate(first_sides) if side == "baseline"]
    cand_first = [index for index, side in enumerate(first_sides) if side == "candidate"]
    require(base_first and cand_first, "both order groups must be non-empty")
    base_first_ratio = ratio(median(candidate_cpu[i] for i in base_first), median(baseline_cpu[i] for i in base_first))
    cand_first_ratio = ratio(median(candidate_cpu[i] for i in cand_first), median(baseline_cpu[i] for i in cand_first))
    reasons = []
    if not gate:
        verdict = "not_a_gate_run"
        reason = "gate_not_requested" if protocol_fixture else "nonprotocol_fixture"
    else:
        if abs(candidate_median - cutoff) <= step:
            reasons.append("within_clock_step")
        if (base_first_ratio <= COMPARE_LIMIT_MULTIPLIER) != (cand_first_ratio <= COMPARE_LIMIT_MULTIPLIER):
            reasons.append("order_groups_disagree")
        if (ratio_of_medians <= COMPARE_LIMIT_MULTIPLIER) != (median_of_ratios <= COMPARE_LIMIT_MULTIPLIER):
            reasons.append("ratio_estimators_disagree")
        if reasons:
            verdict, reason = "inconclusive", "; ".join(reasons)
        elif candidate_median <= cutoff:
            verdict, reason = "pass", "candidate_median_within_cutoff"
        else:
            verdict, reason = "fail", "candidate_median_above_cutoff"
    return {
        "verdict": verdict,
        "reason": reason,
        "baseline_cpu_median_s": baseline_median,
        "candidate_cpu_median_s": candidate_median,
        "ratio_of_cpu_medians": ratio_of_medians,
        "median_of_cpu_ratios": median_of_ratios,
        "order_group_ratios": {"baseline_first": base_first_ratio, "candidate_first": cand_first_ratio},
        "cutoff_cpu_s": cutoff,
        "cpu_clock_step_s": CPU_CLOCK_STEP_S,
        "effective_clock_step_s": step,
        "observed_cpu_clock_step_s": observed_cpu_step([*baseline_cpu, *candidate_cpu]),
        "limit_multiplier": COMPARE_LIMIT_MULTIPLIER,
    }


def run_worker(mode, root, query, *options, source_dir=None):
    env = os.environ.copy()
    if source_dir is not None:
        env["PYTHONPATH"] = str(source_dir)
    with TemporaryDirectory(prefix="kb-scale-pycache-") as cache:
        # -B disables writes. The prefix redirects reads even when Python ignores environment variables.
        env["PYTHONPYCACHEPREFIX"] = cache
        return subprocess.run(
            [sys.executable, "-B", "-X", f"pycache_prefix={cache}", __file__, mode,
             "--root", str(root), "--query", query, *options],
            capture_output=True, text=True, check=False, env=env,
        )


def run_compare_worker(root, source_dir, query, repeats):
    worker = run_worker("_compare-worker", root, query, "--repeats", str(repeats), source_dir=source_dir)
    require(worker.returncode == 0, f"compare worker failed for {query}")
    lines = [line for line in worker.stdout.splitlines() if line.strip()]
    require(len(lines) == 1, f"compare worker produced unexpected output for {query}")
    return json.loads(lines[0])


def compare_queries(root, baseline_src, candidate_src, rounds, repeats, first, queries,
                    runner=run_compare_worker, *, protocol_fixture=True, gate=False):
    require(rounds >= 5, "rounds must be at least 5")
    require(repeats >= 1, "repeats must be positive")
    require(baseline_src.is_dir(), "baseline source folder missing")
    require(candidate_src.is_dir(), "candidate source folder missing")
    baseline_dir, candidate_dir = baseline_src.resolve(), candidate_src.resolve()
    require(baseline_dir != candidate_dir, "baseline and candidate source folders must differ")
    sides = {"baseline": baseline_dir, "candidate": candidate_dir}
    order = round_orders(rounds, first)
    results = {}
    for query in queries:
        load_start = host_load()
        base_cpu, base_wall, cand_cpu, cand_wall = [], [], [], []
        expected_digest = None
        for pair in order:
            round_data = {}
            for side in pair:
                payload = runner(root, sides[side], query, repeats)
                package_dir = payload.get("package_dir")
                require(isinstance(package_dir, str) and
                        Path(package_dir).resolve() == sides[side] / "cognia",
                        f"{side} imported cognia from wrong folder")
                round_data[side] = payload
            require(round_data["baseline"]["output"] == round_data["candidate"]["output"],
                    f"output digest mismatch between baseline and candidate: {query}")
            digest = round_data["baseline"]["output"]
            if expected_digest is None:
                expected_digest = digest
            else:
                require(digest == expected_digest, f"output fingerprint changed: {query}")
            base_cpu.append(round_data["baseline"]["cpu_s"])
            base_wall.append(round_data["baseline"]["wall_s"])
            cand_cpu.append(round_data["candidate"]["cpu_s"])
            cand_wall.append(round_data["candidate"]["wall_s"])
        load_end = host_load()
        summary = compare_verdict(base_cpu, cand_cpu, order, repeats, protocol_fixture=protocol_fixture, gate=gate)
        results[query] = dict(
            repeats=repeats, rounds=rounds, order=[list(pair) for pair in order],
            baseline_cpu_samples_s=base_cpu, baseline_wall_samples_s=base_wall,
            candidate_cpu_samples_s=cand_cpu, candidate_wall_samples_s=cand_wall,
            baseline_wall_median_s=median(base_wall), candidate_wall_median_s=median(cand_wall),
            host_load_start=load_start, host_load_end=load_end, output=expected_digest, **summary,
        )
    return results


def validate_results_path(path, root, *sources):
    destination = path.resolve()
    require(not destination.is_relative_to(root), "results file must be outside the fixture")
    if os.path.lexists(path):
        info = path_kind(path)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid results file")
    else:
        require(path.parent.is_dir(), "invalid results file directory")
    require(not any(destination.is_relative_to(source.resolve()) for source in sources),
            "results file must be outside the source folders")


def preflight_results(path, root, *sources):
    validate_results_path(path, root, *sources)
    # Open in the actual append mode so ACL and invalid-name failures surface here.
    try:
        with path.open("a+b") as stream, results_lock(stream):
            pass
    except OSError:
        raise Refusal("results file is not writable") from None


@contextlib.contextmanager
def results_lock(stream):
    """Serialize history updates on the open file, including a retry claim."""
    if os.name == "nt":
        import msvcrt

        def lock_byte(mode):
            fd = stream.fileno()
            position = os.lseek(fd, 0, io.SEEK_CUR)
            try:
                os.lseek(fd, 0, io.SEEK_SET)
                msvcrt.locking(fd, mode, 1)
            finally:
                os.lseek(fd, position, io.SEEK_SET)

        def lock():
            lock_byte(msvcrt.LK_NBLCK)

        def unlock():
            lock_byte(msvcrt.LK_UNLCK)
    else:
        import fcntl

        def lock():
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        def unlock():
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    try:
        lock()
    except OSError:
        raise Refusal("cannot lock results history") from None
    try:
        yield
    finally:
        unlock()


def write_results(stream, output):
    prefix = b""
    if stream.seek(0, io.SEEK_END):
        stream.seek(-1, io.SEEK_END)
        if stream.read(1) != b"\n":
            prefix = b"\n"
    stream.write(prefix + output.encode("utf-8"))
    stream.flush()


def append_results(path, root, output, *sources):
    validate_results_path(path, root, *sources)
    with path.open("a+b") as stream, results_lock(stream):
        write_results(stream, output)


def ss3_retry_source(stream, metadata, baseline_tree, candidate_tree):
    """Validate the final run in the history against the current protocol inputs."""
    try:
        stream.seek(0)
        history = [json.loads(line) for line in stream.read().decode("utf-8-sig").splitlines() if line.strip()]
    except (OSError, ValueError):
        raise Refusal("cannot read SS-3 retry record") from None
    require(all(isinstance(row, dict) for row in history), "invalid SS-3 retry record")
    start = next((index for index in reversed(range(len(history))) if history[index].get("event") == "run"),
                 len(history))
    rows = history[start:start + 3]
    require(len(rows) == 3, "SS-3 retry requires a complete matching run")
    header, query, verified = rows
    parent = fingerprint(rows)
    require(header.get("retry_of") is None and not any(
        row.get("event") in ("run", "retry_started") and row.get("retry_of") == parent for row in history
    ), "SS-3 parent has already been retried")
    require(start + 3 == len(history), "SS-3 retry requires a complete matching run")
    expected = dict(gate_mode="ss3", retry_of=None, rounds=7, repeats=10,
                    baseline_tree_id=baseline_tree, candidate_tree_id=candidate_tree)
    require(all(header.get(key) == value for key, value in expected.items()) and
            header.get("protocol_fixture") is True and
            header.get("baseline_source_clean") is True and header.get("candidate_source_clean") is True and
            header.get("mode") == "compare" and header.get("first") == "baseline" and
            header.get("search_mode") == "fts" and header.get("top_k") == 20 and
            header.get("queries") == [SS3_QUERY], "SS-3 retry requires a matching baseline-first K=10 gate run")
    fixture_id = fixture_identifier(metadata)
    require(verified.get("event") == "verified" and verified.get("unchanged") is True and
            all(row.get("record_format") == RECORD_FORMAT and row.get("fixture_id") == fixture_id
                for row in rows), "SS-3 retry requires a complete verified run")
    require(all(header.get(key) == metadata[key] for key in
                ("format", "namespace", "files", "lines", "seed", "build_commit", "generation", "inventory",
                 "outputs")) and
            all(verified.get(key) == metadata[key] for key in ("files", "generation", "service_bytes")) and
            verified.get("service_bytes_after") == metadata["service_bytes"] and
            query.get("output") == metadata["outputs"][SS3_QUERY],
            "SS-3 retry requires matching fixture and output fingerprints")
    order = [list(pair) for pair in round_orders(7, "baseline")]
    require(query.get("event") == "query" and query.get("query") == SS3_QUERY and query.get("order") == order and
            query.get("protocol_fixture") is True and
            query.get("baseline_source_clean") is True and query.get("candidate_source_clean") is True and
            all(query.get(key) == value for key, value in expected.items()),
            "SS-3 retry requires matching inconclusive K=10 query records")
    samples = {}
    for side in ("baseline", "candidate"):
        for clock in ("cpu", "wall"):
            values = query.get(f"{side}_{clock}_samples_s")
            require(isinstance(values, list) and len(values) == 7 and all(
                type(value) in (float, int) and 0 <= value <= sys.float_info.max and
                (value > 0 or (side, clock) == ("candidate", "cpu")) for value in values
            ), "SS-3 retry requires seven valid CPU and wall sample pairs")
            samples[side, clock] = values
    verdict = compare_verdict(samples["baseline", "cpu"], samples["candidate", "cpu"], order, 10, gate=True)
    require(verdict["verdict"] == "inconclusive" and query.get("verdict") == "inconclusive",
            "SS-3 retry requires an inconclusive K=10 verdict")
    return parent


def claim_ss3_retry(path, root, metadata, baseline_tree, candidate_tree):
    validate_results_path(path, root)
    try:
        stream = path.open("r+b")
    except OSError:
        raise Refusal("cannot read SS-3 retry record") from None
    with stream, results_lock(stream):
        parent = ss3_retry_source(stream, metadata, baseline_tree, candidate_tree)
        claim = dict(event="retry_started", mode="compare", gate_mode="ss3", retry_of=parent)
        write_results(stream, encode_record(fixture_identifier(metadata), claim) + "\n")
        os.fsync(stream.fileno())
    return parent


def run_compare(root, args, runner=run_compare_worker):
    gate = args.gate == "ss3"
    queries = args.queries
    if queries is None:
        queries = (SS3_QUERY,) if gate else QUERIES
    require(len(set(queries)) == len(queries), "duplicate query")
    if gate:
        require(tuple(queries) == (SS3_QUERY,), "SS-3 gate requires --queries rare00")
    results_path = args.results_file
    if args.retry_of is not None:
        require(gate and args.repeats == 20, "--retry-of requires SS-3 K=20")
        if results_path is not None:
            require(results_path.resolve() == args.retry_of.resolve(),
                    "SS-3 retry must use its parent results file")
        else:
            results_path = args.retry_of
    sources = (args.baseline_src, args.candidate_src)
    if results_path is not None:
        validate_results_path(results_path, root, *sources)

    metadata, marker = load_marker(root)
    before = inventory(root)
    require(all(metadata[key] == value for key, value in before.items()), "prepared file inventory changed")
    generation, artifacts = publication(root)
    require(generation == metadata["generation"] and len(artifacts) == metadata["files"] and
            all(artifact["source"]["namespace"] == NAMESPACE for artifact in artifacts.values()),
            "prepared publication changed")
    require((root / "service.toml").read_text(encoding="utf-8") == config_text(root), "wrong service config")
    require(re.fullmatch(r"[0-9a-f]{40}", metadata["build_commit"]) and
            all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in metadata["outputs"].values()), "invalid fixture fingerprints")
    protocol_fixture = is_protocol_fixture(metadata)
    retry_source = None
    if gate:
        require(protocol_fixture, "SS-3 gate requires protocol fixture (1000 files, 60 lines, seed 7)")
        require(args.rounds == 7, "SS-3 gate requires 7 rounds")
        require((args.repeats, args.first) in ((10, "baseline"), (20, "candidate")),
                "SS-3 gate requires K=10 baseline first or K=20 candidate first")
        require(args.repeats != 20 or args.retry_of is not None, "SS-3 K=20 requires --retry-of")
    require(protocol_fixture or args.allow_nonprotocol_fixture,
            f"compare requires protocol fixture ({PROTOCOL_FILES} files, {PROTOCOL_LINES} lines, "
            f"seed {PROTOCOL_SEED}); pass --allow-nonprotocol-fixture for non-gate runs")
    require(args.baseline_src.is_dir(), "baseline source folder missing")
    require(args.candidate_src.is_dir(), "candidate source folder missing")
    require(args.baseline_src.resolve() != args.candidate_src.resolve(),
            "baseline and candidate source folders must differ")
    require(args.baseline_rev and args.candidate_rev, "both expected revisions are required")
    refuse_sourceless_bytecode(args.baseline_src.resolve(), label="baseline")
    refuse_sourceless_bytecode(args.candidate_src.resolve(), label="candidate")
    baseline_prov = source_provenance(args.baseline_src, args.baseline_rev, label="baseline")
    candidate_prov = source_provenance(args.candidate_src, args.candidate_rev, label="candidate")
    require(baseline_prov["tree_id"] != candidate_prov["tree_id"],
            "baseline and candidate source trees must differ")
    if gate:
        gate_baseline = source_provenance(args.baseline_src, SS3_BASELINE_REV, label="SS-3 baseline")
        require(gate_baseline["head_commit"] == baseline_prov["head_commit"] and
                gate_baseline["tree_id"] == baseline_prov["tree_id"],
                "SS-3 baseline source changed during verification")
    if args.retry_of is not None:
        retry_source = claim_ss3_retry(results_path, root, metadata, baseline_prov["tree_id"],
                                       candidate_prov["tree_id"])
    elif results_path is not None:
        preflight_results(results_path, root, *sources)
    try:
        results = compare_queries(root, args.baseline_src, args.candidate_src,
                                  args.rounds, args.repeats, args.first, queries, runner=runner,
                                  protocol_fixture=protocol_fixture, gate=gate)
    finally:
        after = inventory(root)
        require(after == before and publication(root)[0] == generation and
                load_marker(root)[1] == marker, "compare run changed the prepared fixture")
    baseline_after = source_provenance(args.baseline_src, args.baseline_rev, label="baseline")
    candidate_after = source_provenance(args.candidate_src, args.candidate_rev, label="candidate")
    require(baseline_after == baseline_prov, "baseline source changed during compare")
    require(candidate_after == candidate_prov, "candidate source changed during compare")
    # These samples are CPU seconds per query, after dividing each batch by repeats.
    all_cpu = [sample for result in results.values()
               for sample in (*result["baseline_cpu_samples_s"], *result["candidate_cpu_samples_s"])]
    observed_step = observed_cpu_step(all_cpu)
    provenance_fields = dict(
        gate_mode=args.gate,
        retry_of=retry_source,
        baseline_commit=baseline_prov["head_commit"],
        candidate_commit=candidate_prov["head_commit"],
        baseline_expected_commit=baseline_prov["expected_commit"],
        candidate_expected_commit=candidate_prov["expected_commit"],
        baseline_tree_id=baseline_prov["tree_id"],
        candidate_tree_id=candidate_prov["tree_id"],
        baseline_source_clean=baseline_prov["clean"],
        candidate_source_clean=candidate_prov["clean"],
    )
    first_query, last_query = queries[0], queries[-1]
    rows = [dict(event="run", mode="compare", **provenance_fields, protocol_fixture=protocol_fixture,
                 cpu_clock_step_s=CPU_CLOCK_STEP_S, effective_clock_step_s=CPU_CLOCK_STEP_S / args.repeats,
                 observed_cpu_clock_step_s=observed_step,
                 python=platform.python_version(), sqlite=sqlite3.sqlite_version, os=platform.platform(),
                 host_load_start=results[first_query]["host_load_start"],
                 host_load_end=results[last_query]["host_load_end"],
                 rounds=args.rounds, repeats=args.repeats, first=args.first, queries=list(queries),
                 limit_multiplier=COMPARE_LIMIT_MULTIPLIER, search_mode="fts", top_k=20, format=FORMAT,
                 namespace=NAMESPACE, build_commit=metadata["build_commit"], files=metadata["files"],
                 lines=metadata["lines"], seed=metadata["seed"], generation=generation,
                 outputs=metadata["outputs"], **before)]
    for query, result in results.items():
        rows.append(dict(event="query", query=query, protocol_fixture=protocol_fixture,
                         **provenance_fields, **result))
    rows.append(dict(event="verified", files=metadata["files"], unchanged=True, generation=generation,
                     service_bytes=before["service_bytes"], service_bytes_after=after["service_bytes"]))
    fixture_id = fixture_identifier(metadata)
    output = "\n".join(encode_record(fixture_id, row) for row in rows) + "\n"
    if results_path is not None:
        append_results(results_path, root, output, *sources)
    print(output, end="", flush=True)


def memory_queries(root, samples):
    results = {}
    for query in QUERIES:
        peaks = []
        for _ in range(samples):
            worker = run_worker("_memory-worker", root, query)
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


def catalogue_budget(path, metadata):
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
                baseline = (row.get("mode") == "measure" and row.get("generation") == metadata["generation"]
                            and row.get("inventory") == metadata["inventory"]
                            and fixture_identifier(row) == fixture_identifier(metadata))
            elif baseline and row.get("event") == "query" and row.get("query") == "rare00":
                budget = dict(budget_cpu_s=0.05 * row["cpu_median_s"])
    return budget


def run_queries(root, args):
    mode = ("profile" if args.mode == "profile" else "memory" if args.memory else
            "catalogue-check" if args.catalogue_check else "measure")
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
    source = Path(cognia.__file__).resolve().parent
    provenance = source_provenance(source, label="tested")
    revision = provenance["head_commit"]
    if args.results_file is not None and mode in {"measure", "profile"}:
        preflight_results(args.results_file, root, source)
    load = host_load()
    try:
        with query_only() as attempts:
            if mode == "profile":
                results = profile_queries(root, metadata, args.samples)
            elif mode == "memory":
                results = memory_queries(root, args.samples)
            elif mode == "catalogue-check":
                results = {}
                budget = catalogue_budget(args.results_file, metadata)
                probe = catalogue_probe(root, artifacts, args.samples)
            else:
                results = measure(root, metadata, args.samples, args.repeats)
            if mode != "catalogue-check":
                counters = {query: diagnostics(root, query, metadata, smoke) for query in QUERIES}
    finally:
        after = inventory(root)
        require(after == before and publication(root)[0] == generation and
                load_marker(root)[1] == marker, "query run changed the prepared fixture")
    require(source_provenance(Path(cognia.__file__).resolve().parent, label="tested") == provenance,
            "tested source changed during run")
    require(re.fullmatch(r"[0-9a-f]{40}", metadata["build_commit"]) and
            all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in metadata["outputs"].values()), "invalid fixture fingerprints")
    if mode in {"measure", "profile"}:
        all_cpu = [cpu for result in results.values() for _, cpu in result["wall_cpu_samples_s"]]
    elif mode == "catalogue-check":
        all_cpu = [cpu for variant in probe["variants"].values() for _, cpu in variant["wall_cpu_samples_s"]]
        all_cpu.extend(cpu for _, cpu in probe["slow_path"]["wall_cpu_samples_s"])
    else:
        all_cpu = []
    rows = [dict(event="run", mode=mode, tested_commit=revision, tested_tree_id=provenance["tree_id"],
                 tested_source_clean=provenance["clean"], cpu_clock_step_s=CPU_CLOCK_STEP_S,
                 observed_cpu_clock_step_s=observed_cpu_step(all_cpu),
                 python=platform.python_version(),
                 sqlite=sqlite3.sqlite_version, os=platform.platform(), host_load=load,
                 samples=args.samples, search_mode="fts", top_k=20, format=FORMAT, namespace=NAMESPACE,
                 build_commit=metadata["build_commit"], build_tree_id=metadata.get("build_tree_id"),
                 build_source_clean=metadata.get("build_source_clean"), files=metadata["files"], lines=metadata["lines"],
                 seed=metadata["seed"], generation=generation, outputs=metadata["outputs"], **before)]
    if mode == "measure":
        rows[0]["fixture_build_commit"] = metadata["build_commit"]
    if mode == "measure" and args.repeats > 1:
        rows[0]["repeats"] = args.repeats
    if mode == "profile":
        rows[0]["profile_method"] = profile_method()
    for query, result in results.items():
        rows.append(dict(event="query", query=query, diagnostics=counters[query], **result))
    if mode == "catalogue-check":
        rows.append(dict(event="catalogue_check", **probe, **budget))
    rows.append(dict(event="verified", files=metadata["files"], unchanged=True, ingest_calls=attempts["ingest"],
                     migration_calls=attempts["migration"], generation=generation,
                     service_bytes=before["service_bytes"], service_bytes_after=after["service_bytes"]))
    fixture_id = fixture_identifier(metadata)
    output = "\n".join(encode_record(fixture_id, row) for row in rows) + "\n"
    if args.results_file is not None and mode in {"measure", "profile"}:
        append_results(args.results_file, root, output, source)
    print(output, end="", flush=True)


def command():
    parser = PublicParser(prog="kb_scale", description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build = modes.add_parser("prepare")
    build.add_argument("--files", type=int, required=True)
    build.add_argument("--lines", type=int, default=60)
    build.add_argument("--seed", type=int, default=7)
    measure_mode = modes.add_parser("measure")
    profile_mode = modes.add_parser("profile")
    compare_mode = modes.add_parser("compare")
    worker = modes.add_parser("_memory-worker")
    worker.add_argument("--query", choices=QUERIES, required=True)
    cmp_worker = modes.add_parser("_compare-worker")
    cmp_worker.add_argument("--query", choices=QUERIES, required=True)
    cmp_worker.add_argument("--repeats", type=int, default=1)
    measure_mode.add_argument("--smoke", action="store_true")
    measure_mode.add_argument("--repeats", type=int, default=1)
    options = measure_mode.add_mutually_exclusive_group()
    options.add_argument("--memory", action="store_true")
    options.add_argument("--catalogue-check", action="store_true")
    measure_mode.add_argument("--results-file", type=Path,
                              help="append verified measure records, or read baseline records for catalogue-check")
    profile_mode.add_argument("--results-file", type=Path, help="append verified profile records")
    compare_mode.add_argument("--baseline-src", type=Path, required=True)
    compare_mode.add_argument("--candidate-src", type=Path, required=True)
    compare_mode.add_argument("--baseline-rev", required=True)
    compare_mode.add_argument("--candidate-rev", required=True)
    compare_mode.add_argument("--allow-nonprotocol-fixture", action="store_true")
    compare_mode.add_argument("--gate", choices=("ss3",), help="apply the SS-3 acceptance protocol")
    compare_mode.add_argument("--retry-of", type=Path,
                              help="results history containing the inconclusive K=10 run and receiving the retry")
    compare_mode.add_argument("--rounds", type=int, default=7)
    compare_mode.add_argument("--repeats", type=int, default=10)
    compare_mode.add_argument("--first", choices=("baseline", "candidate"), default="baseline")
    compare_mode.add_argument("--queries", nargs="+", choices=QUERIES,
                              help="queries to compare (SS-3: rare00, otherwise: all queries)")
    compare_mode.add_argument("--results-file", type=Path, help="append verified compare records")
    for mode in (build, measure_mode, profile_mode, compare_mode, worker, cmp_worker):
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
        elif args.mode == "_compare-worker":
            require(args.repeats >= 1, "repeats must be positive")
            compare_worker(root, args.query, args.repeats)
        elif args.mode == "compare":
            require(args.rounds >= 5, "rounds must be at least 5")
            require(args.repeats >= 1, "repeats must be positive")
            require(args.baseline_src.is_dir(), "baseline source folder missing")
            require(args.candidate_src.is_dir(), "candidate source folder missing")
            require(args.baseline_src.resolve() != args.candidate_src.resolve(),
                    "baseline and candidate source folders must differ")
            run_compare(root, args)
        else:
            if args.mode == "measure":
                if args.samples is None:
                    args.samples = 3 if args.memory else 7
                require(args.repeats >= 1, "repeats must be positive")
                require(args.repeats == 1 or (not args.memory and not args.catalogue_check),
                        "--repeats applies only to measure runs")
            require(args.mode != "measure" or not args.memory or os.name == "nt",
                    "peak working set requires Windows")
            require(args.mode != "measure" or not args.memory or args.results_file is None,
                    "--results-file does not apply to memory runs")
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
