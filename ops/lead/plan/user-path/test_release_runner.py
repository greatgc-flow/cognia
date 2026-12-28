"""Synthetic release checks. Run with py -3.13 -I -B test_release_runner.py."""
import argparse
from contextlib import closing, nullcontext, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4


HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


legacy = load("user_path")
release = load("release_runner")
checks = release.load_checks()
CANDIDATE = "a" * 40
BASELINE = "b" * 40
LEDGER = [[i, f"migration-{i}"] for i in range(1, 8)]
FAKE_RESTORE = """
import json, os, pathlib, sys
if sys.argv[1] == 'env':
    print(json.dumps(dict(os.environ)))
    sys.exit(0)
if sys.argv[1] == 'partial':
    pathlib.Path(sys.argv[2]).mkdir()
print(json.dumps({'status': 'FAILED', 'error': {'code': 'PERMANENT_FAILURE',
                                                 'safe_message': 'Backup is damaged: notes.txt'}}))
sys.exit(1)
"""


class FakeKnowledge:
    """Tiny lexical fixture with a latest view and a durable revision archive."""

    def __init__(self, r):
        self.r, self.calls = r, []
        self.version = release.BASELINES[r.args.baseline]
        self.updated = False

    def roots(self, env):
        base = Path(self.r.envs[env]["COGNIA_HOME"]).parent
        return base / "service", base / "documents"

    def setup(self, env, base):
        r = self.r
        service, docs = checks.layout_config(r, env, base / "service", base / "documents")
        self.initialize(env, service, docs)
        return service, docs

    def initialize(self, env, service, docs):
        r = self.r
        registry = Path(r.envs[env]["HOME"]) / ".cognia" / "namespaces"
        registry.mkdir(parents=True)
        forward = legacy.sha(b"local") + ".binding"
        (registry / forward).write_bytes(checks.sha256(checks.ntpath.normcase(
            str(service / "publication.sqlite")).encode()).digest())
        (service / ".namespace.binding").write_bytes(checks.sha256(b"local").digest())
        with closing(sqlite3.connect(service / "publication.sqlite")) as db, db:
            db.execute("CREATE TABLE schema_migration(version, digest)")
            db.executemany("INSERT INTO schema_migration VALUES(?,?)", LEDGER[:self.version])
        with closing(sqlite3.connect(docs / "capture.sqlite")) as db, db:
            db.executescript("""
                CREATE TABLE source(source_id, namespace, scope_ids, root_id, origin_key, origin_kind, removed);
                CREATE TABLE source_version(source_id, namespace, scope_ids, revision, raw_hash);
                CREATE TABLE raw_object(namespace, scope_ids, sha256, content);
            """)

    def hit(self, ref, name, data):
        stored = {"source": ref, "start_byte": 0, "end_byte": len(data),
                  "quote_hash": legacy.sha(data), "parser_fp": legacy.PARSER_FP}
        unit = f"{ref['id']}-{ref['revision']}-0"
        span = {"namespace": "local", "kind": "span", "revision": ref["revision"],
                "id": legacy.sha(json.dumps([unit, stored], sort_keys=True).encode())}
        anchor = stored | {"origin": dict(zip(legacy.ORIGIN, ("documents", name, 1, 1)))}
        if self.historical():
            return {"target": span, "anchors": [stored], "unit_id": unit,
                    "partition": "evidence", "channel": "lexical", "rank": 1}
        return {"target": span, "anchors": [anchor], "unit_id": unit}

    def historical(self):
        return self.version == 6 and (not self.updated or self.r.venv.name == ".old-control")

    def kb(self, verb, *words, env="upgrade"):
        self.calls.append((verb, words))
        if verb == "setup":
            service, docs = self.setup(env, Path(words[0]))
            return self.reply(service_root=str(service), documents=str(docs))
        if verb == "restore":
            bundle, dest = map(Path, words)
            shutil.copytree(bundle / "roots", dest)
            (dest / "service/kb-entry.json").write_text(
                json.dumps({"root_names": ["documents"]}), encoding="utf8")
            return self.reply(service_root=str(dest / "service"),
                              import_roots={"documents": str(dest / "documents")})
        service, docs = self.roots(env)
        if verb == "rebind":
            return self.reply(rebound=True, service_root=str(service))
        if verb == "backup":
            bundle = Path(words[0])
            shutil.copytree(service, bundle / "roots/service")
            shutil.copytree(docs, bundle / "roots/documents")
            records = list(release.inspect_inventory(bundle).values())
            (bundle / "cognia-backup.json").write_text(json.dumps(
                {"format": 1, "entry": {"root_names": ["documents"]}, "files": records}), encoding="utf8")
            return self.reply(backup=str(bundle), files=len(records), bytes=sum(row["size"] for row in records))
        if not (docs / "capture.sqlite").exists():
            self.initialize(env, service, docs)
        with closing(sqlite3.connect(service / "publication.sqlite")) as db, db:
            schema = db.execute("SELECT MAX(version) FROM schema_migration").fetchone()[0]
            if self.historical() and schema == 7:
                return {"exit": 1, "status": "FAILED", "code": "PERMANENT_FAILURE",
                        "says": "Evidence dispatch failed"}
            if not self.historical() and schema == 6 and verb == "ingest":
                db.execute("INSERT INTO schema_migration VALUES(?,?)", LEDGER[-1])
        with closing(sqlite3.connect(docs / "capture.sqlite")) as db, db:
            return self.capture_operation(db, docs, verb, words)

    def capture_operation(self, db, docs, verb, words):
        latest = list(db.execute("""
            SELECT s.source_id, s.origin_key, s.removed, v.revision, r.content
            FROM source s JOIN source_version v USING(source_id)
            JOIN raw_object r ON v.raw_hash=r.sha256
            WHERE v.revision=(SELECT max(revision) FROM source_version WHERE source_id=s.source_id)
        """))
        if verb == "job":
            return self.reply(state="SUCCEEDED")
        if verb == "ingest":
            matching = [docs / words[3]] if "--relative-path" in words else sorted(docs.glob("*.txt"))
            added = updated = 0
            for item in matching:
                old = next((row for row in latest if row[1] == item.name), None)
                data, source = item.read_bytes(), legacy.sha(item.name.encode())[:32]
                if old and old[4] == data:
                    continue
                if old:
                    updated += 1
                else:
                    added += 1
                    db.execute("INSERT INTO source VALUES(?,'local','[\"local\"]','documents',?,'path',0)",
                               (source, item.name))
                digest = legacy.sha(data)
                db.execute("INSERT INTO raw_object VALUES('local','[\"local\"]',?,?)", (digest, data))
                db.execute("INSERT INTO source_version VALUES(?,'local','[\"local\"]',?,?)",
                           (source, old[3] + 1 if old else 1, digest))
            if "--relative-path" in words:
                return self.reply("ACCEPTED", job_id="invented-job")
            return self.reply(counts=dict(added=added, updated=updated, failed=0, not_run=0))
        if verb == "remove":
            db.execute("UPDATE source SET removed=1 WHERE origin_key=?", (words[-1],))
            return self.reply(removed=True)
        coverage = {"required": ["evidence"], "completed": ["evidence"], "missing": []}
        found = []
        for source, name, removed, revision, data in latest:
            ref = {"namespace": "local", "kind": "source_version", "revision": revision, "id": source}
            hit = self.hit(ref, name, data)
            if verb == "search" and not removed and words[0].encode() in data:
                found.append(hit)
            if verb == "trace" and words[0] == source and int(words[-1]) == revision:
                return self.reply(root=ref, origin=hit["anchors"][0].get("origin"), nodes=[ref], edges=[])
            if verb == "read" and words[0] == hit["target"]["id"]:
                return self.reply(ref=hit["target"], anchors=hit["anchors"], text=data.decode())
        if verb == "search":
            return self.reply(hits=found, coverage=coverage, next_cursor=None)
        return {"exit": 1, "status": "FAILED", "code": "NOT_FOUND", "says": "Latest snapshot has no such ref."}

    def reply(self, status="OK", **data):
        return {"exit": 0, "status": status, "code": None, "says": "", "warnings": [],
                **{"data." + key: self.r.rel(value) for key, value in data.items()}}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        stdout = redirect_stdout(self.output)
        stdout.__enter__()
        self.addCleanup(stdout.__exit__, None, None, None)
        self.token = uuid4().hex
        self.root = release.add_owned(HERE / (".release-test-" + self.token), self.token)
        self.fake = self.root / "fake_cognia.py"
        self.fake.write_text(FAKE_RESTORE, encoding="utf8")

    def tearDown(self):
        target = self.root.resolve(strict=True)
        self.assertEqual((self.root, HERE), (target, target.parent))
        release.check_owned(target, self.token)
        shutil.rmtree(target)

    def args(self, phase="install", **changes):
        values = dict(work=str(self.root / "work"), repo=str(self.root / "repository"),
                      candidate=CANDIDATE, minor="3.13", python=None, wheelhouse=None,
                      baseline="6ed7e60" if phase == "upgrade" else None, release_phase=phase)
        return argparse.Namespace(**(values | changes))

    def runner(self, phase="install"):
        r = release.ReleaseRun(self.args(phase), self.root, self.root / "evidence", time.monotonic() + 70)
        r.token, r.wheelhouse = self.token, None
        (r.records / "raw").mkdir(parents=True)
        r.envs["bootstrap"] = r.profile(r.work / "bootstrap")
        r.prepare()
        return r

    def fake_command(self, action, *words, env=None):
        seen = subprocess.run([sys.executable, "-I", "-B", str(self.fake), action, *map(str, words)],
                              cwd=self.root, env=env or release.basic_env(), capture_output=True,
                              encoding="utf8", timeout=5)
        return seen.returncode, seen.stdout, seen.stderr

    def test_missing_flags(self):
        for phase, keys in (("install", ("work", "repo", "candidate", "minor")), ("upgrade", ("baseline",))):
            for key in keys:
                with self.subTest(phase=phase, key=key), self.assertRaisesRegex(release.Blocked, "missing"):
                    release.options(self.args(phase, **{key: None}))
        with self.assertRaisesRegex(release.Blocked, "--minor"):
            release.options(self.args("upgrade", minor=None, python=sys.executable))

    def test_unsafe_parent_refuses_without_writes(self):
        parent = self.root / "work"
        parent.mkdir()
        with patch.object(release, "admit_parent", side_effect=release.Blocked("wrong filesystem")) as admit:
            self.assertEqual(3, release.main(self.args()))
            admit.assert_called_once()
        self.assertEqual([], list(parent.iterdir()))
        self.assertIn("not_in_scope", self.output.getvalue())
        with patch.object(release, "admit_parent") as admit:
            self.assertEqual(3, release.main(self.args(repo=str(parent / "nested"))))
            admit.assert_not_called()

    def test_reparse_and_volume_root(self):
        with self.assertRaisesRegex(release.Blocked, "volume root"):
            release.safe_path(Path(self.root.anchor))
        observed = self.root.stat()
        clue = SimpleNamespace(st_mode=observed.st_mode, st_file_attributes=0x400)
        lstat = Path.lstat
        with patch.object(Path, "lstat", lambda path: clue if path == self.root else lstat(path)):
            with self.assertRaisesRegex(release.Blocked, "reparse"):
                release.safe_path(self.root)

    def test_wrong_commit_and_version(self):
        with self.assertRaisesRegex(release.Blocked, "frozen HEAD"):
            release.pinned_commit({"top": str(self.root), "head": BASELINE, "tracked": ""}, self.root, CANDIDATE)
        direct = self.root / "python.exe"
        direct.touch()
        args = self.args(python=str(direct))
        def report(minor):
            return lambda argv: (0, f"cpython {minor}.1\n{direct}", "")
        with self.assertRaisesRegex(release.Blocked, "required"):
            release.interpreter(args, report("3.12"))
        argv, facts = release.interpreter(args, report("3.13"))
        self.assertEqual(([str(direct)], False), (argv, facts["readme_launcher"]))
        (self.root / "pyvenv.cfg").touch()
        with self.assertRaisesRegex(release.Blocked, "select a base"):
            release.interpreter(args, lambda argv: self.fail("launched a venv shim"))

    def test_dispatch_persists_preflight_rows_and_cleanup_precedence(self):
        parent = self.root / "work"
        parent.mkdir()
        order = []
        def observe(step, result):
            self.assertEqual([], list(parent.iterdir()))
            order.append(step)
            return result
        def wrong_python(*args):
            observe("python", None)
            raise release.Blocked("wrong Python minor")
        with patch.object(release, "admit_parent", side_effect=lambda *a: observe("parent", ("guid", "NVME"))), \
                patch.object(release, "interpreter", side_effect=wrong_python), \
                patch.object(release, "private_parent", side_effect=lambda *a: observe("privacy", None)), \
                patch.object(release, "volume", side_effect=lambda *a: observe("volume", "guid")):
            self.assertEqual(3, release.main(self.args()))
        self.assertEqual(["parent", "python", "privacy", "volume"], order)
        summary = next(parent.glob("*/evidence/summary.txt"))
        rows = self.read_rows(summary.parent)
        self.assertEqual("blocked", rows["P00"]["status"])
        self.assertEqual("not_run", rows["B00"]["status"])
        self.assertEqual("not_in_scope", rows["E3b"]["status"])
        self.assertIn("exit 3", summary.read_text(encoding="utf8"))
        self.assertFalse((summary.parents[1] / "src").exists())

    def test_private_probe_refusal_and_unwritable_sink(self):
        r = self.runner()
        admission = lambda: {"candidate": CANDIDATE}
        r.repo = self.root
        r.git_exe, r.checkout = "git", {}
        def phase(run):
            def blocked():
                raise release.Blocked("private-folder probe refused")
            run.row("P02", "private installed probe", blocked, ("P03",))
            run.row("B01", "setup", lambda: self.fail("product work launched"), ("P02",))
        with patch.object(release, "load_checks", return_value=SimpleNamespace(fresh_install=phase)), \
                patch.object(release, "readme_bindings", return_value={}), \
                patch.object(release, "git_state", return_value={}):
            self.assertEqual(3, release.run_phase(r, admission, time.monotonic(), dict(os.environ)))
        rows = self.read_rows(r.records)
        self.assertEqual(("blocked", "not_run"), (rows["P02"]["status"], rows["B01"]["status"]))
        with patch.object(r, "change", side_effect=PermissionError("record sink refused")):
            self.assertEqual(1, release.finish(r, time.monotonic(), ([123], []), None))
        self.assertIn("exit 1", self.output.getvalue())

    def test_bad_readme_and_status_boundaries(self):
        r = self.runner()
        (self.root / "README.md").write_text("~~~ignore\n~~~\n" + chr(96)*3 + "json\n{\n" + chr(96)*3,
                                             encoding="utf8")
        r.row("P03", "README", lambda: release.readme_bindings(r, self.root))
        r.row("MALFORMED", "product stdout", lambda: r.envelope(0, "garbled stdout", ""))
        r.row("WRAPPER", "wrapper", lambda: json.loads("garbled wrapper JSON"))
        r.row("SKIP", "dependent", lambda: self.fail("dependent ran"), ("WRAPPER",))
        rows = self.read_rows(r.records)
        self.assertEqual(["blocked", "fail", "runner_error", "not_run"],
                         [rows[key]["status"] for key in ("P03", "MALFORMED", "WRAPPER", "SKIP")])
        self.assertEqual(2, release.outcome(list(rows.values())))
        self.assertEqual(1, release.outcome(list(rows.values()), cleanup=([], ["cleanup"])))
        self.assertEqual(0, release.outcome([{"status": "pass"}, {"status": "not_in_scope"}]))

    def test_synthetic_child_environment(self):
        r = self.runner()
        env = r.envs["original"]
        code, out, _ = self.fake_command("env", env=env)
        self.assertEqual(0, code)
        seen = {key.upper(): value for key, value in json.loads(out).items()}
        for key in ("USERPROFILE", "HOME", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA"):
            self.assertTrue(Path(seen[key]).is_relative_to(r.p1))
        for key in ("VIRTUAL_ENV", "PYTHONPATH", "COGNIA_SERVICE_CONFIG", "PIP_INDEX_URL"):
            self.assertNotIn(key, seen)
        self.assertNotIn(str(Path.home()).casefold(), json.dumps(seen).replace("\\\\", "\\").casefold())

    def test_damaged_backup_inventory(self):
        for action in ("refuse", "partial", "acl"):
            with self.subTest(action=action):
                r = getattr(self, "damage_runner", None)
                if not r:
                    r = self.damage_runner = self.runner()
                bundle = self.root / f"{action}-bundle"
                notes = bundle / "roots" / "documents" / "notes.txt"
                notes.parent.mkdir(parents=True)
                notes.write_bytes(b"Synthetic note.\n")
                records = list(release.inspect_inventory(bundle).values())
                (bundle / "cognia-backup.json").write_text(json.dumps(
                    {"format": 1, "entry": {"root_names": ["documents"]}, "files": records}), encoding="utf8")
                changed = set()
                original_permissions = release.permissions
                def fake_restore(verb, copy, dest, env="original"):
                    self.assertEqual("restore", verb)
                    if action == "acl":
                        changed.add(r.p1)
                    return r.envelope(*self.fake_command(action, dest))
                target, copy = self.root / f"{action}-target", self.root / f"{action}-damaged"
                with patch.object(r, "kb", side_effect=fake_restore), patch.object(
                        release, "permissions", side_effect=lambda path:
                        "different permission" if path in changed else original_permissions(path)):
                    if action == "refuse":
                        self.assertTrue(checks.damaged_backup(r, bundle, copy, target)["unchanged"])
                    else:
                        with self.assertRaises(release.ProductFailure):
                            checks.damaged_backup(r, bundle, copy, target)

    def test_reused_refusal_inventories_config_file(self):
        r = self.runner()
        config = r.work / legacy.CONFIG
        config.parent.mkdir(parents=True)
        config.write_text("synthetic config", encoding="utf8")
        self.assertIn(".", legacy.inventory(r, legacy.USED)[0]["files"])

    def test_selector_replays_exact_command(self):
        r = self.runner()
        expected = r.p1 / "CogniaKB/service"
        supplied = f'set COGNIA_HOME={expected}'
        r.kept["next"] = [supplied]
        r.envs["original"]["COGNIA_HOME"] = str(expected)
        step = next(step for step in legacy.STEPS if step.id == "B07")
        with patch.object(r, "cmd", return_value=(0, f"COGNIA_HOME={expected}\r\n", "")) as cmd:
            checks.replay_note_selector(r, step, "next")
            self.assertEqual(supplied + "&& set COGNIA_HOME", cmd.call_args.args[0])
            self.assertNotIn("COGNIA_HOME", cmd.call_args.args[2])
        with patch.object(r, "cmd") as cmd, self.assertRaises(release.ProductFailure):
            r.set_line(supplied + "&echo broken", "original", expected)
        cmd.assert_not_called()

    def test_mcp_shutdown_requires_live_process(self):
        r = self.runner()
        tree = SimpleNamespace(proc=SimpleNamespace(poll=lambda: 0))
        # Use a hashable stand-in in the same owned-job set used by production.
        class ExitedJob:
            proc = tree.proc
        r.mcp = ExitedJob()
        with patch.object(legacy.Tree, "live", {r.mcp}), \
                patch.object(r, "stop") as stop, \
                patch.object(r, "row", side_effect=lambda id_, title, fn, *deps, **kw: fn() if id_ == "M03" else None):
            with self.assertRaises(release.ProductFailure):
                checks.fresh_install(r)
        self.assertTrue(stop.call_args.kwargs["forced"])

    def test_http_deadline_includes_headers_and_slow_body(self):
        r = self.runner()
        with socket.create_server(("127.0.0.1", 0)) as server:
            r.port = server.getsockname()[1]
            server.settimeout(1)
            ended = threading.Event()
            def drip():
                try:
                    sock, _ = server.accept()
                    with sock:
                        sock.recv(4096)
                        sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
                        for _ in range(100):
                            sock.sendall(b"x")
                            time.sleep(0.02)
                except OSError:
                    pass
                finally:
                    ended.set()
            worker = threading.Thread(target=drip, daemon=True)
            worker.start()
            start = time.monotonic()
            with patch.object(r, "left", return_value=0.16), self.assertRaisesRegex(release.OverTime, "GET /slow"):
                r.release_http("/slow")
            self.assertLess(time.monotonic() - start, 1)
            self.assertTrue(ended.wait(1))
        self.assertTrue(r.events[-1]["timed_out"])

    def test_mcp_deadline_includes_blocked_send(self):
        r = self.runner()
        unblocked = threading.Event()
        r.mcp = SimpleNamespace(out=[], text=lambda: ("", ""), proc=SimpleNamespace(stdin=SimpleNamespace(
            write=lambda blob: unblocked.wait(2), flush=lambda: None)))
        with patch.object(r, "left", return_value=0.1), patch.object(
                r, "stop", side_effect=lambda *a, **k: unblocked.set()) as stop:
            with self.assertRaisesRegex(release.OverTime, "MCP tools/list send"):
                r.release_mcp("tools/list", {})
        stop.assert_called_once()
        self.assertTrue(r.events[-1]["timed_out"])

    def test_old_read_refusal_and_storage_inventory(self):
        r = self.runner("upgrade")
        fake = FakeKnowledge(r)
        with patch.object(r, "probe", return_value={}):
            service, docs = fake.setup("upgrade", self.root / "profiles/upgrade/CogniaKB")
        roots = {"service": service, "documents": docs}
        generic = {"exit": 1, "status": "FAILED", "code": "PERMANENT_FAILURE", "says": "Evidence dispatch failed"}
        r.row("OLD", "old read", lambda: checks.check_old_read(generic))
        self.assertEqual("inconclusive", r.rows[-1]["status"])
        checks.check_old_read(generic | {"code": "SCHEMA_NEWER"})
        stable = checks.old_trial_state(r, "upgrade", roots, "before")
        config = Path(r.envs["upgrade"]["LOCALAPPDATA"]) / "cognia/service.toml"
        with config.open("a", encoding="utf8") as stream:
            stream.write("\n# changed config\n")
        (Path(r.envs["upgrade"]["HOME"]) / ".cognia/namespaces/unexpected.binding").write_bytes(b"new claim")
        (docs / "empty").mkdir()
        updated = checks.old_trial_state(r, "upgrade", roots, "after")
        self.assertEqual(stable["databases"], updated["databases"])
        self.assertNotEqual(stable["profile"]["files"], updated["profile"]["files"])
        self.assertIn("CogniaKB/documents/empty", updated["profile"]["layout"])

    def test_seed_upgrade_restore_through_dispatch(self):
        self.exercise_upgrade_dispatch("6ed7e60")

    def test_migration_dispatch_preserves_independent_outcomes(self):
        self.exercise_upgrade_dispatch("acc0569")

    def exercise_upgrade_dispatch(self, baseline):
        r = self.runner("upgrade")
        r.args.baseline = r.baseline = baseline
        fake = FakeKnowledge(r)
        r.repo, r.git_exe, r.checkout = self.root, "git", {}
        def git(*words):
            return 0, BASELINE, ""
        def archive(commit, dest):
            dest.mkdir(parents=True)
            (dest / "pyproject.toml").write_text('[project]\nversion = "0.0.1"\n', encoding="utf8")
            return dest
        def probe(env, action="identity", target=None):
            return {"problem": "None", "ledger": LEDGER}
        def update(*args, **kwargs):
            fake.updated = True
            return {"fingerprint": "new"}
        with patch.object(r, "git", side_effect=git), patch.object(r, "archive", side_effect=archive), \
                patch.object(r, "kb", side_effect=fake.kb), patch.object(r, "probe", side_effect=probe), \
                patch.object(release, "git_state", return_value={}), \
                patch.object(release, "readme_bindings", return_value={}), \
                patch.object(release, "load_checks", return_value=checks), \
                patch.object(checks, "make_venv", return_value={"fingerprint": "old", "distribution": "0.0.1"}), \
                patch.object(checks, "pip_install", side_effect=update):
            expected = 2 if baseline == "acc0569" else 0
            self.assertEqual(expected, release.run_phase(r, lambda: {}, time.monotonic(), dict(os.environ)),
                             self.output.getvalue())
        rows = self.read_rows(r.records)
        for id_ in ("U2-seed", "U1", "U2-read", "U2-write", "U3-rollback", "U3-reopen", "PROCESS", "BOUNDARY"):
            self.assertEqual("pass", rows[id_]["status"], rows[id_])
        if baseline == "acc0569":
            self.assertEqual("inconclusive", rows["U3-old-read"]["status"])
            self.assertEqual("fail", rows["U3-old-write"]["status"])
        else:
            self.assertEqual("pass", rows["U3-backup"]["status"])
        early = [words for verb, words in fake.calls if verb == "trace" and words[-1] == "1"
                 and words[0] == legacy.sha(b"notes.txt")[:32]]
        self.assertEqual(1, len(early))
        self.assertEqual(checks.SEED_ONE.hex(), rows["U2-seed"]["observed"]["capture"]["first"]["raw_hex"])
        self.assertTrue((r.records / "summary.txt").is_file())

    def test_only_online_readme_install_writes_gate_receipt(self):
        r = self.runner()
        r.row("B00", "synthetic install passed", lambda: {})
        r.installed, r.venv = {"fingerprint": "fixture"}, self.root / "installed"
        r.launch_facts = {"readme_launcher": True}
        receipt = r.records / "install-receipt.json"
        r.wheelhouse = self.root / "read-only-wheels"
        self.assertEqual(0, release.finish(r, time.monotonic(), ([], []), None))
        self.assertFalse(receipt.exists())
        r.rows = [r.rows[0]]
        r.wheelhouse = None
        self.assertEqual(0, release.finish(r, time.monotonic(), ([], []), None))
        self.assertEqual(CANDIDATE, json.loads(receipt.read_text(encoding="utf8"))["candidate"])

    def test_pip_install_activation_cwd_for_all_venv_cases(self):
        r = self.runner()
        cases = (
            ("primary", r.work / "src with blank" / "primary", None, False, True),
            ("old-control", r.work / "src with blank" / "old", r.work / "old-control-venv", False, False),
            ("candidate-update", r.work / "src with blank" / "candidate", r.work / "baseline-venv", True, False),
        )
        for label, source, external_venv, upgrade, relative in cases:
            with self.subTest(label=label):
                venv = external_venv or source / ".venv"
                member = source / release.MEMBER
                member.parent.mkdir(parents=True, exist_ok=True)
                member.write_bytes(b"synthetic installed member")
                r.neutral = r.work / "neutral folder"
                r.neutral.mkdir(parents=True, exist_ok=True)
                venv.mkdir(parents=True, exist_ok=True)
                calls = []
                def simulated_cmd(text, title, env, *, cwd=None, limit=None, wide=False):
                    calls.append((text, cwd))
                    if title.startswith("pip "):
                        report = Path(text.rsplit(' --report "', 1)[1].rstrip('"'))
                        report.write_text("{}", encoding="utf8")
                        return 0, "", ""
                    return 0, f"{venv / 'Scripts' / 'python.exe'}\n{venv / 'Scripts' / 'cognia.exe'}\n", ""
                with patch.object(checks, "package_source", lambda wheel, env: nullcontext()), \
                        patch.object(checks, "version_probe", side_effect=lambda path: path / "Scripts/python.exe"), \
                        patch.object(checks, "fingerprint", side_effect=lambda path: release.path_run.sha(member.read_bytes())), \
                        patch.object(checks, "installed_member", return_value=venv / "site-packages/cognia.py"), \
                        patch.object(r, "cmd", side_effect=simulated_cmd), \
                        patch.object(r, "execute", return_value=(0, "[]", "")), \
                        patch.object(r, "probe", return_value={"schemas": [1]}), \
                        patch.object(r, "select_venv"):
                    checks.pip_install(r, source, venv, label, upgrade=upgrade)
                command, cwd = calls[1]
                activation = (f'call "{venv / "Scripts" / "activate.bat"}"' if upgrade or not relative
                              else legacy.DOC["B00"][2])
                expected = activation
                if relative:
                    expected += f' && cd /d "{r.neutral}"'
                expected += " && where.exe python && where.exe cognia && python -m pip check"
                self.assertEqual(expected, command)
                self.assertEqual(source if relative else r.neutral, cwd)

    @staticmethod
    def read_rows(records):
        return {row["id"]: row for row in map(json.loads,
                (records / "results.jsonl").read_text(encoding="utf8").splitlines())}


if __name__ == "__main__":
    unittest.main()
