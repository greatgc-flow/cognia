"""Run the shipped Cognia KB CLI on one set, or check the runner on invented controls.

A RUNNING manifest without a live process means the run was interrupted.
"""

import argparse
from bisect import bisect_right
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout, suppress
from datetime import UTC, datetime
import ctypes
import faulthandler
import hashlib
from importlib import metadata
import io
from itertools import accumulate
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from time import perf_counter, sleep
from uuid import uuid4


CLI_MODES = {"lexical": "fts", "meaning": "meaning", "hybrid": "meaning"}
DEPTH = 100
SCORE_WINDOW = {"slots": 10, "slot_lines": 5, "widen": 2}
TERM_WARNINGS = {"LEXICAL_ONLY", "RESULT_TRUNCATED", "CANDIDATE_UNDERFILL"}
PROFILE = "e5-small"
PIN = Path("qw2/pins/e5-small.json")
FALLBACK = {"LEXICAL_ONLY", "CHANNEL_UNAVAILABLE"}
CONTROLS = ("wrong-commit", "dirty-tree", "no-pin", "removed-pin", "good")
BUILD_TIMEOUT_SECONDS = 60 * 60
SEARCH_TIMEOUT_SECONDS = 15 * 60
LOCK_RETRY_SECONDS = 30


class Rejected(ValueError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def json_line(value):
    return json.dumps(value, ensure_ascii=False) + "\n"


def retry_locked(operation, *args):
    deadline = None
    while True:
        try:
            return operation(*args)
        except (OSError, sqlite3.OperationalError) as exc:
            # SQLite reports its own codes for locks and Windows file access errors.
            sqlite_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            # open() reports a refused file as PermissionError without a Windows code.
            if not isinstance(exc, PermissionError) and getattr(
                exc, "winerror", None) not in {5, 32, 33} and sqlite_code not in {
                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR,
            }:
                raise
            now = perf_counter()
            if deadline is None:
                deadline = now + LOCK_RETRY_SECONDS
            if now >= deadline:
                raise
            sleep(min(0.25, deadline - now))


def save_json(path, value, *, reserve=False):
    pending = path.with_suffix(".json.tmp")
    payload = (json.dumps(value, indent=2) + "\n").encode("ascii")
    with pending.open("r+b" if pending.exists() else "xb") as stream:
        stream.write(payload)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())
    retry_locked(pending.replace, path)
    if reserve:
        # Keep space for terminal metadata even if the result files fill the volume.
        pending.write_bytes(bytes(len(payload) + 64 * 1024))


def safe_child(root, relative):
    path = root / relative
    if path.resolve() != path or path == root or not path.is_relative_to(root) or ".." in path.parts:
        raise ValueError(f"expected a path inside {root}: {relative}")
    return path


def input_bytes(path, never_read):
    if os.path.normcase(path.name) in never_read:
        raise ValueError("scorer files cannot be runner inputs")
    return path.read_bytes()


def configure_cpu(scratch, threads):
    scratch.mkdir(exist_ok=True)
    os.environ.update(
        CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false",
        OMP_NUM_THREADS=str(threads), OMP_THREAD_LIMIT=str(threads), MKL_NUM_THREADS=str(threads),
        OPENBLAS_NUM_THREADS=str(threads), BLIS_NUM_THREADS=str(threads),
        HF_HOME=str(scratch / "hf"), XDG_CACHE_HOME=str(scratch / "cache"),
        TORCH_HOME=str(scratch / "torch"), TEMP=str(scratch), TMP=str(scratch),
    )
    os.environ.pop("TRANSFORMERS_CACHE", None)
    os.environ["HF_HUB_CACHE"] = str(scratch / "hf" / "hub")
    os.environ["HUGGINGFACE_HUB_CACHE"] = os.environ["HF_HUB_CACHE"]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    mask = ctypes.c_size_t
    kernel.GetCurrentProcess.restype = handle
    kernel.GetProcessAffinityMask.argtypes = [handle, ctypes.POINTER(mask), ctypes.POINTER(mask)]
    kernel.SetProcessAffinityMask.argtypes = [handle, mask]
    kernel.SetPriorityClass.argtypes = [handle, ctypes.c_ulong]
    process = kernel.GetCurrentProcess()
    allowed, system = mask(), mask()
    if not kernel.GetProcessAffinityMask(process, ctypes.byref(allowed), ctypes.byref(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    bits = [1 << bit for bit in range(allowed.value.bit_length()) if allowed.value & (1 << bit)]
    if (not kernel.SetProcessAffinityMask(process, sum(bits[:threads]))
            or not kernel.SetPriorityClass(process, subprocess.BELOW_NORMAL_PRIORITY_CLASS)):
        raise ctypes.WinError(ctypes.get_last_error())


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"terms.json has a duplicate key: {key!r}")
        result[key] = value
    return result


def load_set(root, settings, inputs):
    never_read = {"answers.jsonl"} | {os.path.normcase(name) for name in settings.get("never_read", [])}

    def read(path):
        path = safe_child(root, path)
        raw = input_bytes(path, never_read)
        inputs[path.relative_to(root).as_posix()] = sha(raw)
        return raw

    corpus = safe_child(root, settings["corpus_dir"])
    suffix = settings["document_suffix"].casefold()
    paths = sorted(corpus.iterdir())
    if not paths or any(not path.is_file() or path.suffix.casefold() != suffix for path in paths):
        raise ValueError("corpus must contain only files of the configured suffix")
    expected = settings.get("expected")
    if expected is not None and len(paths) != expected["documents"]:
        raise ValueError("unexpected document count")
    documents = {path.name: read(path) for path in paths}
    uses_terms = any(search["input"] == "terms" for search in settings["searches"])
    if uses_terms:
        for name, raw in documents.items():
            if re.search(rb"\r(?!\n)", raw):
                raise ValueError(f"bare CR in corpus document: {name}")
    questions = {}
    for line in read(settings["questions_file"]).split(b"\n"):
        if not line.strip():
            continue
        row = json.loads(line)
        query_id, query = row["query_id"], row["text"]
        if (not isinstance(query_id, str) or not query_id or query_id in questions
                or not isinstance(query, str) or not query.strip()):
            raise ValueError("missing or repeated question ID, or empty question")
        questions[query_id] = query
    if not questions or (expected is not None and len(questions) != expected["questions"]):
        raise ValueError("unexpected question count")
    terms = {}
    if uses_terms:
        terms = json.loads(read("terms.json"), object_pairs_hook=unique_json_object)
        if (not isinstance(terms, dict) or terms.keys() != questions.keys()
                or any(not isinstance(words, list) or not 1 <= len(words) <= 5
                       or any(not isinstance(word, str) or not word.strip() for word in words)
                       for words in terms.values())):
            raise ValueError("terms.json must give 1 to 5 non-empty words per question ID")
        lengths = json.loads(read("lengths.json"))
        actual = {Path(name).stem: raw.count(b"\n") + (not raw.endswith(b"\n"))
                  for name, raw in documents.items()}
        if lengths != actual:
            raise ValueError("lengths.json differs from the corpus line counts")
    return documents, questions, terms


def git(code, *args):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    return subprocess.run(["git", "-C", str(code), "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
                          env=env, capture_output=True, check=True).stdout


def product_info(settings, report):
    code = Path(os.path.expandvars(settings["product_dir"])).resolve(strict=True)
    if Path(os.fsdecode(git(code, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve() != code:
        raise Rejected("product_dir must be the worktree root", "PRODUCT_ROOT")
    commit = git(code, "rev-parse", "HEAD").decode("ascii").strip()
    if commit != settings["product_commit"]:
        raise Rejected("configured product commit differs from HEAD", "WRONG_COMMIT")
    if git(code, "status", "--porcelain", "--untracked-files=all"):
        raise Rejected("product worktree is dirty", "DIRTY_TREE")
    report["product_commit"] = commit
    package_dir = safe_child(code, Path("src/cognia"))
    sys.path.insert(0, str(package_dir.parent))
    import cognia

    if Path(cognia.__file__).resolve(strict=True) != package_dir / "__init__.py":
        raise Rejected("imported Cognia is outside the verified package", "PRODUCT_IMPORT")
    report["cognia_file"] = cognia.__file__
    for package in ("cognia", "numpy", "torch", "transformers", "tokenizers", "safetensors", "huggingface-hub"):
        try:
            report["versions"][package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            report["versions"][package] = None


def refresh_pin(service, artifact, profile, license_id, timeout):
    from cognia.application.wiring import ADAPTER_VERSION, build_service
    from cognia.contracts.lab import DownloadPlan, JobState
    from huggingface_hub.constants import HF_HUB_OFFLINE

    if not HF_HUB_OFFLINE:
        raise ValueError("pin refresh requires Hugging Face Hub offline mode")
    # Local hashes were added during installation and were absent from the approved plan.
    files = tuple(
        item.model_copy(update={"sha256": None, "digest_source": "none"})
        if item.digest_source == "local" else item
        for item in artifact.files
    )
    for gated in (False, True):
        plan = DownloadPlan(
            repo=artifact.repo, files=files, cached_bytes=sum(item.size for item in files),
            license=license_id, gated=gated, engine=profile.engine, adapter_version=ADAPTER_VERSION,
        )
        if plan.plan_digest == artifact.plan_digest == artifact.artifact_id:
            break
    else:
        raise ValueError("cannot reconstruct the approved plan for the registered artifact")

    lab = build_service(service)
    with closing(lab.store):
        job = lab.install(plan, plan.plan_digest, "meaning-pin-refresh")
        try:
            receipt = lab.wait(job.job_id, timeout=timeout)
        except TimeoutError:
            lab.cancel(job.job_id)
            raise
        finally:
            lab.wait_idle()
        if receipt.state is not JobState.SUCCEEDED or receipt.result_ref != artifact.artifact_id:
            raise Rejected(f"pin refresh install {receipt.state.value}: {receipt.error}")


def stage_pin(settings, service, report):
    from cognia.application.wiring import _arm_profile, _pin_record, read_arm_pins
    from cognia.contracts.lab import InstalledArtifact
    from cognia.lab.artifacts.registry import SQLiteArtifactRegistry
    from cognia.lab.artifacts.store import BlobStore
    from cognia.retrieval.semantic import fingerprint

    source = Path(os.path.expandvars(settings["model_data_root"])).resolve(strict=True)
    inputs = report["model_inputs"]
    source_pin = safe_child(source, PIN)
    raw_pin = source_pin.read_bytes()
    inputs[PIN.as_posix()] = sha(raw_pin)
    pin = json.loads(raw_pin)
    if pin["profile_id"] != PROFILE or pin["device"] != "cpu" or not isinstance(pin["runtime"], str):
        raise ValueError("the supplied model pin is not valid for CPU e5-small")
    refresh = report["pin_refresh"] = {
        "status": "failed", "old_runtime": pin["runtime"], "new_runtime": None,
        "files_unchanged": None,
    }
    registry = source / "artifacts.sqlite3"
    wal = registry.with_name(registry.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("the source artifact registry has an uncheckpointed WAL")
    inputs[registry.name] = digest(registry)
    with closing(sqlite3.connect(registry.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        row = db.execute("SELECT payload FROM artifacts WHERE artifact_id=?", (pin["artifact_id"],)).fetchone()
    if row is None:
        raise ValueError("the supplied pin has no registered artifact")
    artifact = InstalledArtifact.model_validate_json(row[0])
    profile = _arm_profile(artifact.artifact_id, artifact.repo, artifact.files)
    if profile is None or profile.profile_id != PROFILE or not artifact.pinned:
        raise ValueError("the source artifact is not pinned for e5-small")
    expected = _pin_record(profile, artifact, pin["license"])
    if pin != {**expected, "runtime": pin["runtime"]}:
        raise ValueError("the supplied pin differs from the registered artifact beyond its runtime")

    store = BlobStore(service)
    view = service / "artifacts" / "model"
    files_before = {}
    for item in artifact.files:
        blob = store.blob_path(item.sha256)
        relative = blob.relative_to(service)
        blob.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(safe_child(source, relative), blob)
        files_before[item.path] = inputs[relative.as_posix()] = digest(blob)
        target = store.child(view, item.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(blob, target)
    SQLiteArtifactRegistry(store).register(artifact.model_copy(update={"local_dir": str(view)}))
    current = pin["runtime"] == expected["runtime"]
    if current:
        path = service / PIN
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_pin, path)
        if digest(path) != inputs[PIN.as_posix()]:
            raise ValueError("the source pin changed during staging")
    else:
        refresh_pin(service, artifact, profile, pin["license"], settings["setup_timeout_s"])

    pin = read_arm_pins(service, PROFILE)
    files_after = {item.path: digest(store.child(view, item.path)) for item in artifact.files}
    refresh.update(new_runtime=pin["runtime"], file_hashes_before=files_before, file_hashes_after=files_after,
                   files_unchanged=files_before == files_after)
    if not refresh["files_unchanged"]:
        raise Rejected("model file hashes changed while staging the pin")
    if pin != expected:
        raise Rejected("the staged pin differs from the expected current pin")
    refresh["status"] = "skipped" if current else "refreshed"
    if current:
        refresh["reason"] = "already_current"
    report["model"] = {"name": pin["repo_id"], "revision": pin["revision"], "files": files_after}
    report["model_fingerprint"] = fingerprint(pin)
    return f"sem.{report['model_fingerprint'][:12]}.f820"


def failure(result, code):
    return f"exit {code}, status {result.get('status')}, error {result.get('error')}"


def judge_embed(result, code, sources):
    if code or result.get("status") != "OK":
        raise Rejected("embed: " + failure(result, code))
    data = result["data"]
    if data.get("failed") != [] or type(data.get("remaining")) is not int or data["remaining"] != 0:
        raise Rejected(f"embed: failed={data.get('failed')}, remaining={data.get('remaining')}")
    embedded, skipped = data.get("embedded"), data.get("skipped")
    if not isinstance(embedded, list) or not isinstance(skipped, list):
        raise Rejected("embed: source lists missing")
    unique = set(embedded + skipped)
    if len(unique) != len(embedded) + len(skipped) or unique != sources.keys():
        raise Rejected("embed: source lists do not partition the ingested sources")


def judge_answer(result, code, routing):
    if code or result.get("status") != "OK":
        raise Rejected("search: " + failure(result, code))
    data = result.get("data") or {}
    if not isinstance(data.get("hits"), list):
        raise Rejected("search: hit list missing")
    coverage = data.get("coverage") or {}
    if coverage.get("missing") != []:
        raise Rejected(f"search: missing coverage {coverage.get('missing')!r}")
    warnings = {warning["code"] for warning in result["warnings"]}
    if routing is not None and (coverage.get("routing") != routing or warnings & FALLBACK):
        raise Rejected(f"search: expected routing {routing}, got {coverage.get('routing')!r}; "
                       f"fallback warnings {sorted(warnings & FALLBACK)}")


def make_service(work):
    service, documents, registry = (work / label for label in ("service", "documents", "registry"))
    for folder in (service, documents, registry):
        folder.mkdir()
    (documents / ".cognia-root").write_bytes(b"disposable search measurement\n")
    config = work / "service.toml"
    config.write_text(
        "[[evidence]]\n"
        f"service_root = {json.dumps(service.as_posix())}\n"
        'namespace = "local"\nactor = "service-user"\nscopes = ["local"]\nrole = "owner"\n'
        'policy_epoch = 1\npolicy = "local-evidence"\nroot_id = "documents"\nprofile = "builtin-local"\n'
        f'semantic_profile = "{PROFILE}"\n'
        f"import_roots = {{ documents = {json.dumps(documents.as_posix())} }}\n",
        encoding="utf-8",
    )
    return bind_service(work)


def bind_service(work):
    os.environ["COGNIA_SERVICE_CONFIG"] = str(work / "service.toml")
    from cognia.storage import namespace
    namespace._REGISTRY = work / "registry"
    return work / "service", work / "documents"


def invoke(service, journal, report, operation, *args, **label):
    from cognia.cli.main import main

    out, err = io.StringIO(), io.StringIO()
    start = perf_counter()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--data-root", str(service), "kb", operation, *map(str, args)])
    except SystemExit as exc:
        journal.write(json_line(dict(command=operation, **label, seconds=perf_counter() - start,
                                     exit=exc.code, stderr=err.getvalue(), stdout=out.getvalue(),
                                     error_code="CLI_EXIT")))
        raise Rejected(f"{operation}: CLI exited", "CLI_EXIT") from None
    seconds = perf_counter() - start
    event = {"command": operation, **label, "seconds": seconds, "exit": code}
    if stderr := err.getvalue():
        event["stderr"] = stderr
    try:
        result = json.loads(out.getvalue())
    except ValueError:
        journal.write(json_line({**event, "stdout": out.getvalue()}))
        raise Rejected(f"{operation}: CLI returned invalid JSON (exit {code})") from None
    event["result"] = result
    journal.write(json_line(event))
    journal.flush()
    account(report, event)
    return result, code


def account(report, event):
    operation, result = event["command"], event["result"]
    report["seconds"][operation] = report["seconds"].get(operation, 0) + event["seconds"]
    counts = report["warnings"]
    for warning in result["warnings"]:
        key = warning["code"]
        counts[key] = counts.get(key, 0) + 1
    report["versions"]["cli_envelope"] = result["version"]


def spots(hits, sources):
    for hit in hits:
        anchor, = hit["anchors"]
        source_id, starts, size = sources[anchor["source"]["id"]]
        first, end = anchor["start_byte"], anchor["end_byte"]
        if not 0 <= first < end <= size:
            raise ValueError(f"invalid anchor offsets for {source_id}")
        yield source_id, bisect_right(starts, first), bisect_right(starts, end - 1)


def result_row(query_id, ranked_lists, window):
    seen = {}
    for term, ranked in enumerate(ranked_lists):
        done = set()
        for rank, spot in enumerate(ranked[:DEPTH], 1):
            if spot not in done:
                done.add(spot)
                votes, best = seen.get(spot, (0, (rank, term)))
                seen[spot] = votes + 1, min(best, (rank, term))
    covered, results = set(), []
    for source_id, first, last in sorted(seen, key=lambda spot: (-seen[spot][0], seen[spot][1])):
        if all((source_id, line) in covered for line in range(first, last + 1)):
            continue
        start = max(1, first - window["widen"])
        end = min(window["lengths"][source_id], last + window["widen"])
        for line in range(start, end + 1, window["slot_lines"]):
            if len(results) == window["slots"]:
                return {"query_id": query_id, "results": results}
            stop = min(end, line + window["slot_lines"] - 1)
            results.append(dict(rank=len(results) + 1, source_id=source_id, line_start=line, line_end=stop))
            covered.update((source_id, n) for n in range(line, stop + 1))
    return {"query_id": query_id, "results": results}


def validate_settings(settings, *, control=False):
    if type(settings["threads"]) is not int or not 1 <= settings["threads"] <= 4:
        raise ValueError("threads must be between 1 and 4")
    if "modes" in settings:
        raise ValueError("use searches instead of modes")
    if type(settings["builds"]) is not int or settings["builds"] < 1:
        raise ValueError("builds must be a positive integer")
    if settings.get("parallel_builds", False) is not False:
        raise ValueError("only serial builds are supported")
    searches = settings["searches"]
    if not isinstance(searches, list) or not searches:
        raise ValueError("searches must be a non-empty list")
    names = {"commands"}
    modes = set()
    question_modes = set()
    for search in searches:
        if not isinstance(search, dict) or search.keys() != {"name", "input", "mode"}:
            raise ValueError("each search must give a name, input and mode")
        name, source, mode = search["name"], search["input"], search["mode"]
        if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name)
                or re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", name, re.IGNORECASE)
                or name.casefold() in names or source not in ("question", "terms")
                or not isinstance(mode, str) or mode not in CLI_MODES):
            raise ValueError("invalid or repeated search name, input or mode")
        names.add(name.casefold())
        modes.add(mode)
        if source == "question":
            question_modes.add(mode)
    top_k = settings["top_k"]
    if type(top_k) is not int or not 1 <= top_k <= DEPTH:
        raise ValueError("top_k must be between 1 and 100")
    window = settings["result_window"]
    for key, minimum in (("slots", 1), ("slot_lines", 1), ("widen", 0)):
        if type(window[key]) is not int or window[key] < minimum:
            raise ValueError(f"invalid result_window.{key}")
    frozen = settings.get("frozen", False)
    if type(frozen) is not bool or (frozen and (modes != question_modes or modes != {"lexical", "meaning"})):
        raise ValueError("invalid frozen search settings")
    if frozen and not control:
        if settings["builds"] < 2:
            raise ValueError("frozen runs require at least two builds")
        if not any(search["input"] == "terms" and search["mode"] == "meaning" for search in searches):
            raise ValueError("frozen runs require a terms/meaning search")
    if (frozen or any(search["input"] == "terms" for search in searches)) and (
            top_k != DEPTH or any(window[key] != value for key, value in SCORE_WINDOW.items())):
        raise ValueError("frozen and term searches require the scorer's depth and line windows")
    if not re.fullmatch(r"\.[a-zA-Z0-9]+", settings["document_suffix"]):
        raise ValueError("invalid document_suffix")
    names = settings.get("never_read", ["answers.jsonl"])
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not name or "/" in name or "\\" in name for name in names
    ):
        raise ValueError("never_read must list exact file names")
    counts = settings.get("expected", {"documents": 1, "questions": 1})
    if (not isinstance(counts, dict) or counts.keys() != {"documents", "questions"}
            or any(type(n) is not int or n < 1 for n in counts.values())):
        raise ValueError("expected must give positive document and question counts")
    timeout, free = settings.setdefault("setup_timeout_s", 300), settings.setdefault("min_free_gb", 5)
    if (not all(type(n) in (int, float) and isfinite(n) for n in (timeout, free))
            or timeout <= 0 or free < 0):
        raise ValueError("setup timeout must be positive and minimum free space nonnegative")
    limits = {"build_command": BUILD_TIMEOUT_SECONDS, "search": SEARCH_TIMEOUT_SECONDS}
    if settings.setdefault("limits_s", limits) != limits:
        raise ValueError(f"limits_s must state this program's limits: {limits}")


def search_hits(call, report, case, routing, search, query_id, term, text, top_k):
    mode = search["mode"]
    result, code = call("search", "--mode", CLI_MODES[mode], "--top-k", top_k, "--", text,
                        mode=mode, search=search["name"], query_id=query_id, term=term)
    warnings = {warning["code"] for warning in result["warnings"]}
    try:
        judge_answer(result, code, None if mode == "lexical" else routing)
        if search["input"] == "terms" and (unexpected := warnings - TERM_WARNINGS):
            raise Rejected(f"search: unexpected warnings {sorted(unexpected)}")
    except Rejected as exc:
        if case == "removed-pin":
            data = result.get("data") or {}
            hits = data.get("hits") or []
            report["control_proved"] = (
                code == 0 and result.get("status") == "OK" and bool(hits)
                and all(hit["channel"] == "lexical" for hit in hits)
                and data["coverage"].get("missing") == [] and FALLBACK <= warnings
            )
        raise Rejected(f"{search['name']} {query_id}: {exc}") from None
    if case == "removed-pin":
        raise ValueError("the answer judge accepted the no-pin fallback")
    return result["data"]["hits"]


def build_index(service, import_root, settings, documents, asked, report, case, first_model, call, mark_place):
    window = dict(settings["result_window"], lengths={})
    sources = {}
    searches = settings["searches"]
    report["phase"] = "INGEST"
    for name, contents in documents.items():
        (import_root / name).write_bytes(contents)
        result, code = call("ingest", "--root-id", "documents", f"--relative-path={name}",
                            "--idempotency-key", "ingest-" + sha(name.encode()), document=name)
        if code or result.get("status") != "ACCEPTED":
            raise Rejected(f"ingest {name}: {failure(result, code)}")
        if any(warning["code"] == "LINES_NOT_SEARCHABLE" for warning in result["warnings"]):
            raise Rejected(f"ingest {name}: lines are not searchable", "LINES_NOT_SEARCHABLE")
        source_ref = result["data"]["source_ref"]["id"]
        source_id = Path(name).stem
        if source_ref in sources or source_id in window["lengths"]:
            raise ValueError("documents have duplicate source IDs")
        if asked["terms"]:
            starts = [0, *(match.end() for match in re.finditer(b"\n", contents))]
            if starts[-1] != len(contents):
                starts.append(len(contents))
        else:
            starts = list(accumulate(map(len, contents.splitlines(keepends=True)), initial=0))
        sources[source_ref] = source_id, starts, len(contents)
        window["lengths"][source_id] = len(starts) - 1

    routing = None
    if any(search["mode"] != "lexical" for search in searches):
        report["phase"] = "SETUP_MODEL"
        mark_place("setup_model")
        if case != "no-pin":
            routing = stage_pin(settings, service, report)
            if report["number"] > 1 and report["model"] != first_model:
                raise Rejected(f"build {report['number']} used a different model name, revision or file hash",
                               "MODEL_MISMATCH")
        else:
            report["pin_refresh"] = {"status": "skipped", "reason": "pin_absent_control"}
        report["phase"] = "EMBED"
        result, code = call("embed")
        report["embed"] = result.get("data")
        report["embed_counts"] = {key: len(values) if isinstance(values, list) else values
                                  for key, values in (report["embed"] or {}).items()
                                  if key in {"embedded", "skipped", "failed", "remaining"}}
        report["skipped_explanation"] = "Product reports sources whose current semantic sidecar already validates."
        try:
            judge_embed(result, code, sources)
        except Rejected:
            if case == "no-pin":
                report["control_proved"] = (code != 0 and result.get("status") == "FAILED"
                                            and (result.get("error") or {}).get("code") == "UNAVAILABLE"
                                            and not (service / PIN).exists())
            raise
        if case == "no-pin" or (case and not result["data"]["embedded"]):
            raise Rejected("unexpected embed result for the control")
        if case == "removed-pin":
            (service / PIN).unlink()

    return window, sources, routing


def index_fingerprint(work):
    # Publication/capture content, and the catalogue, lexical indexes and vector sidecars.
    # Lease/job databases, logs and SQLite's transient lock files are excluded.
    paths = [work / part / name for part in ("service", "documents")
             for name in ("publication.sqlite", "capture.sqlite")]

    def present(path):
        try:
            path.stat()
        except FileNotFoundError:
            return False
        return True

    def unreadable(error):
        raise error

    hashes = {}
    for path in paths:
        if present(path):
            with closing(sqlite3.connect(safe_child(work, path).as_uri() + "?mode=ro", uri=True)) as db:
                hashes[path.relative_to(work).as_posix()] = sha("\n".join(db.iterdump()).encode())
    projections = work / "documents" / "projections"
    marker = work / "documents" / ".cognia-root"
    if present(marker):
        hashes[marker.relative_to(work).as_posix()] = digest(safe_child(work, marker))
    entries = (root / name for root, dirs, files in projections.walk(on_error=unreadable)
               for name in (*dirs, *files)) if present(projections) else ()
    for path in sorted(entries):
        if path.suffix == ".sqlite" or path.name in {"wiki.md", "dense.bin"}:
            hashes[path.relative_to(work).as_posix()] = digest(safe_child(work, path))
    return hashes


def read_json(path, default=None):
    # The child replaces its files while the parent reads them; Windows then refuses one side for a moment.
    return json.loads(retry_locked(path.read_bytes)) if path.exists() else default


def command_timeout(command):
    return SEARCH_TIMEOUT_SECONDS if command == "search" else BUILD_TIMEOUT_SECONDS


def exercise(output, work, settings, documents, asked, report, case, first_model, started, base, trace=None):
    prefix = f"build.{report['number']}."
    journal_path = output / f"{prefix}commands.jsonl"
    ready = work / "ready.json"
    saved = read_json(ready)
    if saved is None:
        service, import_root = make_service(work)
    else:
        service, import_root = bind_service(work)
        report.update(saved["report"])
        try:
            unchanged = retry_locked(index_fingerprint, work) == report["index_fingerprint"]
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise Rejected(f"could not verify the completed index: {exc}", "INDEX_UNREADABLE") from exc
        if not unchanged:
            raise Rejected("the completed index differs from its build fingerprint", "INDEX_CHANGED")

    def mark_place(command, **label):
        if trace is not None:
            faulthandler.dump_traceback_later(command_timeout(command), file=trace)
        save_json(work / "place.json", dict(command=command, **label, started=perf_counter()))

    with (journal_path.open("a", encoding="utf-8", newline="\n") as journal,
          journal_path.open("rb") as recorded):
        if saved is not None:
            recorded.seek(saved["offset"])
        replay = (json.loads(line) for line in recorded) if saved is not None else iter(())
        fresh = False

        def call(operation, *args, **label):
            nonlocal fresh
            fresh = False
            place = dict(command=operation, **label)
            for attempt in range(1, 4):
                event = next(replay, None)
                if event is None:
                    fresh = True
                    mark_place(operation, **label)
                    result, code = invoke(service, journal, report, operation, *args, **label, attempt=attempt)
                else:
                    if any(event.get(key) != value for key, value in place.items()) or event["attempt"] != attempt:
                        raise Rejected("journal command does not match the search plan", "JOURNAL")
                    if "result" not in event:
                        raise Rejected(f"{operation}: CLI returned no usable answer", event.get("error_code"))
                    account(report, event)
                    result, code = event["result"], event["exit"]
                if (result.get("error") or {}).get("retryable") is not True:
                    return result, code
            if not code and result.get("status") in {"OK", "ACCEPTED"}:
                raise Rejected(f"{operation}: retryable answer after 3 tries")
            return result, code

        if saved is None:
            window, sources, routing = build_index(service, import_root, settings, documents, asked,
                                                   report, case, first_model, call, mark_place)
            report["index_fingerprint"] = index_fingerprint(work)
            report.update(phase="SEARCH", first_search_utc=datetime.now(UTC).isoformat())
            save_json(ready, dict(window=window, sources=sources, routing=routing, report=report,
                                  offset=journal_path.stat().st_size))
        else:
            window, sources, routing = (saved[key] for key in ("window", "sources", "routing"))

        summary = report["summary"] = {}
        report["searches_asked"] = 0
        for search in settings["searches"]:
            name = search["name"]
            counts = summary[name] = {"questions": 0, "questions_with_hits": 0}
            ranked_hash = hashlib.sha256()
            with (output / f"{prefix}{name}.jsonl").open("wb", buffering=0) as rows:
                for query_id, texts in sorted(asked[search["input"]].items()):
                    ranked_lists = []
                    for term, text in enumerate(texts):
                        try:
                            hits = search_hits(call, report, case, routing, search, query_id, term,
                                               text, settings["top_k"])
                        finally:
                            report["searches_asked"] += 1
                            count = base + report["searches_asked"]
                            if fresh and count % 50 == 0:
                                print(f"{count} searches in {perf_counter() - started:.1f}s",
                                      file=sys.__stderr__, flush=True)
                        ranked_lists.append(list(spots(hits, sources)))
                    ranked_hash.update(json_line([query_id, ranked_lists]).encode("utf-8"))
                    row = json_line(result_row(query_id, ranked_lists, window)).encode("utf-8")
                    offset = rows.tell()
                    try:
                        if rows.write(row) != len(row):
                            raise OSError("incomplete result row")
                        rows.flush()
                        os.fsync(rows.fileno())
                    except (OSError, KeyboardInterrupt):
                        rows.truncate(offset)
                        os.fsync(rows.fileno())
                        raise
                    counts["questions"] += 1
                    counts["questions_with_hits"] += any(ranked_lists)
            counts["ranked_sha256"] = ranked_hash.hexdigest()
            counts["output_sha256"] = digest(output / f"{prefix}{name}.jsonl")


def check_git_control(output, report, case):
    code = output / f"git-control-{uuid4().hex}"
    code.mkdir()
    try:
        git(code, "init", "--quiet", "--template=")
        git(code, "-c", "core.hooksPath=.git/control-hooks", "-c", "user.name=Runner",
            "-c", "user.email=runner@example.invalid",
            "commit", "--quiet", "--allow-empty", "--no-gpg-sign", "-m", "Control")
        head = git(code, "rev-parse", "HEAD").decode("ascii").strip()
        if case == "dirty-tree":
            (code / "dirty.txt").write_bytes(b"untracked\n")
            git(code, "config", "core.excludesFile", ".git/control-excludes")
        commit = head if case == "dirty-tree" else "0" * len(head)
        product_info({"product_dir": str(code), "product_commit": commit}, report)
        raise Rejected("product verification accepted the control")
    finally:
        for path in (code / ".git" / "objects").glob("[0-9a-f][0-9a-f]/*"):
            path.chmod(0o600)  # Git's loose objects are read-only on Windows.
        shutil.rmtree(code)


def child_entry(trace):
    with trace.open("w", encoding="utf-8") as stream:
        faulthandler.enable(stream)
        faulthandler.dump_traceback_later(BUILD_TIMEOUT_SECONDS, file=stream)
        try:
            child_build(*json.load(sys.stdin.buffer), trace=stream)
        finally:
            faulthandler.cancel_dump_traceback_later()
            faulthandler.disable()


def child_build(output, work, settings, documents, asked, build, case, first_model, started, base, trace=None):
    output, work = Path(output), Path(work)
    error = None
    try:
        configure_cpu(work / "runtime", settings["threads"])
        if package := build.pop("cognia_file", None):
            sys.path.insert(0, str(Path(package).parents[1]))
        exercise(output, work, settings, {name: bytes.fromhex(raw) for name, raw in documents.items()},
                 asked, build, case, first_model, started, base, trace)
    except Exception as exc:
        error = [str(exc) or type(exc).__name__, getattr(exc, "code", None)]
    save_json(work / "result.json", dict(build=build, error=error))


def child_command(trace):
    return [sys.executable, "-B", str(Path(__file__).resolve()), "--build-child", str(trace)]


@contextmanager
def child_job():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, size, ulong = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32

    class BasicLimits(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", ulong), ("working_set", size * 2),
                    ("process_limit", ulong), ("affinity", size), ("priority", ulong), ("schedule", ulong)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io_counters", ctypes.c_uint64 * 6), ("memory", size * 4)]

    kernel.CreateJobObjectW.restype = handle
    kernel.SetInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, ulong]
    kernel.AssignProcessToJobObject.argtypes = [handle, handle]
    kernel.CloseHandle.argtypes = [handle]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield kernel, job
    finally:
        kernel.CloseHandle(job)


def launch_child(trace, args, update):
    trace.touch()
    with child_job() as (kernel, job), subprocess.Popen(
        child_command(trace), stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    ) as child:
        try:
            # The child waits for its request until the OS has tied its lifetime to the parent.
            if not kernel.AssignProcessToJobObject(job, int(child._handle)):
                error = ctypes.WinError(ctypes.get_last_error())
                if child.poll() is None:
                    raise error
            with suppress(BrokenPipeError):
                child.stdin.write(json.dumps(args).encode("ascii"))
            with suppress(BrokenPipeError):
                child.stdin.close()
            while True:
                try:
                    return child.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    if update():
                        child.kill()
                        return child.wait()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


def journal_progress(path, place):
    searches, last, retries, truncated = set(), {}, 0, 0
    with path.open("r+b") as stream:
        for line in stream:
            if not line.endswith(b"\n"):
                truncated = len(line)
                stream.truncate(stream.tell() - truncated)
                os.fsync(stream.fileno())
                break
            last = json.loads(line)
            retries += last.get("attempt", 1) > 1
            if last["command"] == "search":
                searches.add((last["search"], last["query_id"], last["term"]))
    if place["command"] == "search":
        searches.add((place["search"], place["query_id"], place["term"]))
    return last, retries, truncated, len(searches)


def run_build(output, work, settings, documents, asked, run_report, build, case, started):
    number = build["number"]
    journal = output / f"build.{number}.commands.jsonl"
    journal.touch(exist_ok=False)
    manifest = output / "run.json"
    first_model = run_report["builds"][0].get("model")
    base = run_report["searches_asked"]
    earlier_retries = run_report["retries"]
    initial = {**build, "cognia_file": run_report.get("cognia_file")}
    encoded = {name: raw.hex() for name, raw in documents.items()}

    def update():
        if build["first_search_utc"] is None and (ready := read_json(work / "ready.json")):
            build.update(ready["report"])
            run_report["first_search_utc"] = run_report["first_search_utc"] or build["first_search_utc"]
            run_report["phase"] = build["phase"]
            save_json(manifest, run_report, reserve=True)

    work.mkdir()
    while True:
        trace = output / f"build.{number}.child.{len(run_report['restarts'])}.trace"
        launched = perf_counter()
        expired = None

        def monitor():
            nonlocal expired
            update()
            place = read_json(work / "place.json", {"command": "setup"})
            command_started = place.pop("started", launched)
            if command_started < launched:
                place, command_started = {"command": "setup"}, launched
            limit = command_timeout(place["command"])
            if perf_counter() - command_started >= limit:
                expired = place, limit
            return expired is not None

        try:
            exit_code = launch_child(trace, (str(output), str(work), settings, encoded, asked, initial.copy(),
                                            case, first_model, started, base), monitor)
        finally:
            update()
            place = expired[0] if expired else read_json(work / "place.json", {"command": "setup"})
            place.pop("started", None)
            last, retries, truncated, searches = journal_progress(journal, place)
            run_report["retries"] = earlier_retries + retries
            run_report["place"] = dict(build=number, **place)
            build["phase"] = place["command"].upper()
            run_report["searches_asked"] = base + searches
        outcome_path = work / "result.json"
        if not expired and (outcome := read_json(outcome_path)):
            build.update(outcome["build"])
            if "searches_asked" in outcome["build"]:
                run_report["searches_asked"] = base + outcome["build"]["searches_asked"]
            if outcome["error"]:
                raise Rejected(*outcome["error"])
            return
        restarts = run_report["restarts"]
        restart = len(restarts) < 10 and sum(item["place"] == run_report["place"] for item in restarts) < 2
        restarts.append(dict(
            place=run_report["place"], build=number, exit_code=f"0x{exit_code & 0xFFFFFFFF:08X}",
            last_finished={key: last[key] for key in ("command", "document", "search", "query_id", "term", "attempt")
                           if key in last} or None,
            utc=datetime.now(UTC).isoformat(), trace_file=trace.name, truncated_bytes=truncated, will_restart=restart,
        ))
        if expired:
            restarts[-1]["timeout_seconds"] = expired[1]
        save_json(manifest, run_report, reserve=True)
        if not restart:
            raise Rejected("child process exceeded the crash limit", "CHILD_CRASH")
        if not (work / "ready.json").exists():
            retry_locked(shutil.rmtree, safe_child(work.parent, work))
            work.mkdir()
        elif expired:
            outcome_path.unlink(missing_ok=True)


def discard_uncommitted(output, names):
    # EOF also arrives if the publishing parent is forcibly terminated.
    sys.stdin.buffer.read()
    if read_json(output / "run.json", {}).get("status") != "COMPLETE":
        for name in names:
            for suffix in (".jsonl.tmp", ".jsonl"):
                safe_child(output, name + suffix).unlink(missing_ok=True)


def run(output, settings_path, set_root=None, case=None):
    started = perf_counter()
    report = {
        "status": "RUNNING", "started_utc": datetime.now(UTC).isoformat(), "phase": "SETTINGS",
        "script": None, "settings": None, "inputs": {}, "builds": [], "builds_agree": None,
        "first_search_utc": None, "searches_asked": 0, "restarts": [], "retries": 0,
        "command_timeouts_seconds": {command: command_timeout(command) for command in ("ingest", "embed", "search")},
        "warnings": {}, "seconds": {}, "versions": {"python": sys.version, "platform": sys.platform},
    }
    manifest = output / "run.json"
    work = None
    publication = []
    try:
        report["script"] = digest(Path(__file__))
        settings_path = settings_path.resolve(strict=True)
        if set_root is not None and settings_path.is_relative_to(set_root.resolve()):
            raise Rejected("the settings file lies inside the set")
        raw = input_bytes(settings_path, {"answers.jsonl"})
        report["settings"] = sha(raw)
        settings = json.loads(raw)
        validate_settings(settings, control=case is not None)
        report["phase"] = "PRODUCT"
        if case in CONTROLS[:2]:
            check_git_control(output, report, case)
        report["configured_product_commit"] = settings["product_commit"]
        product_info(settings, report)
        report["phase"] = "WORK"
        work_root = Path(os.path.expandvars(settings["work_root"])).resolve(strict=True)
        candidate = work_root / f"run-{uuid4().hex}"
        report["work"] = str(candidate)
        save_json(manifest, report)
        free = min(shutil.disk_usage(path).free for path in (output, work_root))
        if free < settings["min_free_gb"] * 1_000_000_000:
            raise Rejected("insufficient disk space for measurement", "DISK_SPACE")
        candidate.mkdir()
        work = candidate
        report["phase"] = "SET"
        if case:
            documents = {"C1.md": b"The marigold locker holds the rain gauge.\n"}
            questions = {"C1": "marigold locker"}
            terms = {}
            report["inputs"] = {"C1.md": sha(documents["C1.md"]), "C1 query": sha(questions["C1"].encode())}
            settings = {**settings, "searches": [{"name": "meaning", "input": "question", "mode": "meaning"}]}
        else:
            documents, questions, terms = load_set(set_root.resolve(strict=True), settings, report["inputs"])
        asked = {"question": {key: [text] for key, text in questions.items()}, "terms": terms}
        for number in range(1, settings["builds"] + 1):
            build_started = perf_counter()
            build = {"number": number, "phase": "SETUP", "warnings": {}, "seconds": {},
                     "model_inputs": {}, "versions": dict(report["versions"]), "first_search_utc": None}
            report["builds"].append(build)
            build_work = work / f"build-{number}"
            try:
                run_build(output, build_work, settings, documents, asked, report, build, case, started)
            finally:
                report["phase"] = build["phase"]
                build["seconds"]["total"] = perf_counter() - build_started
                if "control_proved" in build:
                    report["control_proved"] = build["control_proved"]

        report["phase"] = "COMPARE_BUILDS"
        first = report["builds"][0]["summary"]
        differing = [name for name, counts in first.items()
                     if any(build["summary"][name] != counts for build in report["builds"][1:])]
        if settings["builds"] > 1:
            report["builds_agree"] = not differing
        if differing:
            report["differing_searches"] = differing
            raise Rejected(f"rebuilt index returned different results for {', '.join(differing)}", "BUILD_MISMATCH")
        report["summary"] = first
        report["status"] = "COMPLETE"
    except (Exception, KeyboardInterrupt) as exc:
        code = "INTERRUPTED" if isinstance(exc, KeyboardInterrupt) else getattr(exc, "code", None)
        report.update(status="FAILED", error_code=code or report["phase"], reason=str(exc) or type(exc).__name__)
        if case in CONTROLS[:2]:
            report["control_proved"] = report["error_code"] == case.replace("-", "_").upper()
    if work is not None:
        try:
            shutil.rmtree(safe_child(work_root, work))
        except KeyboardInterrupt:
            report.update(status="FAILED", error_code="INTERRUPTED", reason="KeyboardInterrupt")
        except (OSError, ValueError) as exc:
            report["cleanup_error"] = str(exc) or type(exc).__name__
    report["outputs"] = {}
    for path in sorted(output.glob("*.jsonl")):
        try:
            report["outputs"][path.name] = digest(path)
        except KeyboardInterrupt:
            report.update(status="FAILED", error_code="INTERRUPTED", reason="KeyboardInterrupt")
            break
        except OSError as exc:  # the other files keep their hashes
            report.setdefault("output_hash_errors", {})[path.name] = str(exc)
            if report["status"] == "COMPLETE":
                report.update(status="FAILED", error_code="OUTPUT_HASH", reason=str(exc))
    report["seconds"]["total"] = perf_counter() - started
    guard = None
    try:
        if report["status"] == "COMPLETE":
            report["phase"] = "PUBLISH"
            report["place"] = {"command": "publish"}
            guard = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--publication-guard", str(output), *first],
                stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            for name in first:
                pending, target = output / f"{name}.jsonl.tmp", output / f"{name}.jsonl"
                publication.append((pending, target))
                shutil.copyfile(output / f"build.1.{name}.jsonl", pending)
                report["outputs"][target.name] = digest(pending)
            for pending, target in publication:
                pending.replace(target)
        report["finished_utc"] = datetime.now(UTC).isoformat()
        save_json(manifest, report)
    except (OSError, KeyboardInterrupt) as exc:
        for pending, target in publication:
            pending.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            report["outputs"].pop(target.name, None)
        report.update(status="FAILED", error_code="INTERRUPTED" if isinstance(exc, KeyboardInterrupt) else "PUBLISH",
                      reason=str(exc) or type(exc).__name__, finished_utc=datetime.now(UTC).isoformat())
        save_json(manifest, report)
    finally:
        if guard is not None:
            guard.stdin.close()
            guard.wait()
    if report["status"] == "FAILED":
        with suppress(OSError):
            (output / "FAILED").write_text(report["reason"] + "\n", encoding="utf-8")
    return report


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        raise Rejected(message, "ARGUMENTS")


def main(argv):
    parser = QuietParser(description=__doc__)
    controls = bool(argv and argv[0] == "controls")
    if not controls:
        parser.add_argument("set", type=Path)
    else:
        parser.add_argument("--case", action="append", choices=CONTROLS)
    parser.add_argument("output", type=Path)
    parser.add_argument("settings", type=Path)
    args = parser.parse_args(argv[1:] if controls else argv)
    output = Path(os.path.abspath(args.output))
    output.mkdir()
    passed_all = True
    for case in ((args.case or CONTROLS) if controls else (None,)):
        folder = output / case if case else output
        if case:
            folder.mkdir()
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            report = run(folder, args.settings, getattr(args, "set", None), case)
        passed = report.get("control_proved") is True if case and case != "good" else report["status"] == "COMPLETE"
        status = ("PASS" if passed else "FAIL") if controls else report["status"]
        print(status, report.get("error_code", "OK"), f"{report['seconds']['total']:.3f}s")
        passed_all &= passed
    return 0 if passed_all else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    if sys.argv[1:2] == ["--build-child"]:
        child_entry(Path(sys.argv[2]))
        sys.exit(0)
    if sys.argv[1:2] == ["--publication-guard"]:
        discard_uncommitted(Path(sys.argv[2]).resolve(), sys.argv[3:])
        sys.exit(0)
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, KeyboardInterrupt) as error:
        print("FAILED", getattr(error, "code", None) or type(error).__name__, file=sys.stderr)
        sys.exit(1)
