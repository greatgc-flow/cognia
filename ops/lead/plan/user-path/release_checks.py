"""Install and upgrade checks used by the Windows release runner."""
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import ntpath
from pathlib import Path
import re
import selectors
import signal
import socket
import socketserver
import sqlite3
import subprocess
import threading
import tomllib
from uuid import uuid4

from release_runner import (
    BASELINES, MEMBER, TRANSIENT, Blocked, BoundaryError, Inconclusive, OverTime, ProductFailure,
    inspect_inventory, installed_private, path_run, quiescent, qualify_tree, safe_path,
    basic_env, fingerprint, installed_member, require, tree_state, version_probe,
)

REFERENCE = "118896869dfc137374771582f8a0fcf585d40f10"
SCHEMA = 7  # the ledger version a candidate upgrade must reach
# What the candidate must answer when it refuses a newer KB ledger before writing anything: fixed wording around
# the address of the recovery guide. Only the address's shape is fixed, so that a moved repository still passes.
NEWER_KB_REFUSAL = re.compile(
    re.escape("This database uses a newer Cognia format. Cognia left your data unchanged. "
              "Install the newer version of Cognia. To recover from a compatible pre-upgrade backup, "
              "use cognia kb restore and follow the backup and restore guide (")
    + r"https://github\.com/[A-Za-z0-9-]+/cognia#backup-and-restore"
    + re.escape(").")
)

def read_json(path):
    return json.loads(safe_path(path, exists=True, folder=False).read_text(encoding="utf-8"))



class PackageProxy(socketserver.StreamRequestHandler):
    """Limit the pip proxy to the two approved HTTPS hosts."""

    def handle(self):
        self.connection.settimeout(30)
        try:
            request = self.rfile.readline(4096).split()
            host = request[1] if len(request) == 3 else b""
            if not request or request[0] != b"CONNECT" or host not in (
                    b"pypi.org:443", b"files.pythonhosted.org:443"):
                self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                return
            for _ in range(64):
                if self.rfile.readline(4096) in (b"\r\n", b""):
                    break
            else:
                return
            with socket.create_connection((host.decode().split(":")[0], 443), timeout=20) as upstream:
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                upstream.settimeout(30)
                with selectors.DefaultSelector() as watch:
                    watch.register(self.connection, selectors.EVENT_READ, upstream)
                    watch.register(upstream, selectors.EVENT_READ, self.connection)
                    while ready := watch.select(30):
                        for key, _ in ready:
                            data = key.fileobj.recv(65536)
                            if not data:
                                return
                            key.data.sendall(data)
        except OSError:
            return



class RehearsalProxy(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(1)
        try:
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
        except OSError:
            pass


@contextmanager
def package_proxy(handler=PackageProxy):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            thread.join()



@contextmanager
def package_source(wheelhouse, env, *, rehearsal=False):
    if wheelhouse:
        qualify_tree(wheelhouse)
        env.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=wheelhouse.as_uri())
        yield
    else:
        with package_proxy(RehearsalProxy if rehearsal else PackageProxy) as proxy:
            env.update(PIP_INDEX_URL="https://pypi.org/simple", PIP_PROXY=proxy, HTTP_PROXY=proxy,
                       HTTPS_PROXY=proxy, ALL_PROXY=proxy)
            yield


def pip_environment(r):
    env = dict(r.envs["bootstrap"])
    cache = r.work / "cache" / "pip"
    r.change("mkdir", cache, parents=True, exist_ok=True)
    env.update(PIP_CONFIG_FILE="NUL", PIP_CACHE_DIR=str(cache), PIP_DISABLE_PIP_VERSION_CHECK="1",
               PIP_NO_INPUT="1", PIP_USER="0")
    return env


def pip_command(source, venv, action, *, upgrade=False):
    if upgrade:
        prefix = path_run.DOC["G03"][0].split(" install ", 1)[0]
        return f'call "{venv / "Scripts" / "activate.bat"}" && {prefix} {action}'
    prefix = (path_run.DOC["B00"][1].split(" install ", 1)[0] if venv == source / ".venv"
              else f'"{version_probe(venv)}" -m pip')
    return f"{prefix} {action}"


def activation_command(r, source, venv, action):
    if venv == source / ".venv":
        activation = path_run.DOC["B00"][2] + f' && cd /d "{r.neutral}"'
        return f"{activation} && {action}", source
    return f'call "{venv / "Scripts" / "activate.bat"}" && {action}', r.neutral


def pip_install(r, source, venv, label, *, upgrade=False):
    env = pip_environment(r)
    report = r.records / f"pip-{label}.json"
    r.target(report, folder=False)
    recipe = pip_command(source, venv, "install --upgrade ." if upgrade else "install .", upgrade=upgrade)
    with package_source(r.wheelhouse, env):
        code, out, err = r.cmd(recipe + f' --report "{report}"', f"pip {label}", env, cwd=source, limit=300)
    if code:
        message = out + "\n" + err
        if re.search(r"ProxyError|ConnectionError|Connection refused|RemoteDisconnected|"
                     r"Temporary failure|ReadTimeout|(?:502|503|504) Server Error", message, re.I):
            raise Blocked("package hosting was unavailable; see pip stderr")
        raise ProductFailure("successful README source install", {"exit": code, "report": str(report)})
    if not report.is_file():
        raise BoundaryError("successful pip child produced no install report")
    check_env = env | {"PIP_PROXY": "", "HTTP_PROXY": "http://127.0.0.1:9",
                       "HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9"}
    check, cwd = activation_command(r, source, venv, "where.exe python && where.exe cognia && python -m pip check")
    code, out, err = r.cmd(check, "README activation and pip check", check_env, cwd=cwd)
    require(0, code)
    locations = [Path(line) for line in out.splitlines() if Path(line).is_absolute()]
    python = next((p for p in locations if p.name.lower() == "python.exe"), None)
    cognia = next((p for p in locations if p.name.lower() == "cognia.exe"), None)
    if (python, cognia) != (version_probe(venv), venv / "Scripts" / "cognia.exe"):
        raise BoundaryError("cmd activation chose programs outside the test venv")
    r.select_venv(venv)
    code, out, err = r.execute([str(python), "-I", "-B", "-m", "pip", "list", "--format=json",
                               "--disable-pip-version-check"], "dependency versions", r.envs["bootstrap"], cwd=r.neutral)
    require(0, code)
    info = r.probe("bootstrap", "schemas")
    require(True, bool(info["schemas"]))
    digest = fingerprint(venv)
    require(path_run.sha((source / MEMBER).read_bytes()), digest)
    return {"fingerprint": digest, "installed_member": str(installed_member(venv)), "report": str(report),
            "dependencies": json.loads(out), **info}



def create_venv(r, source, venv):
    env = dict(r.envs["bootstrap"])
    argv = [*r.interpreter, "-m", "venv", str(r.target(venv))]
    if not r.args.python and venv == source / ".venv":
        env["PATH"] = f"{Path(r.interpreter[0]).parent};{basic_env()['PATH']}"
        text = path_run.DOC["B00"][0].replace("3.13", r.args.minor)
        code, out, err = r.cmd(text, "README venv", env, cwd=source, limit=300)
    else:
        code, out, err = r.execute(argv, "venv", env, cwd=source, limit=300)
    if code:
        if re.search(r"no suitable python|no installed python", out + err, re.I):
            raise Blocked(f"the requested Python launcher runtime is missing: {err.strip() or out.strip()}")
        raise ProductFailure("working venv creation", {"exit": code, "stderr": err})
    code, out, err = r.execute([str(version_probe(venv)), "-I", "-S", "-B", "-X", "utf8", "-c",
                                "import sys; print(sys._base_executable)"],
                               "venv base runtime", env, cwd=r.neutral)
    if code or Path(out.strip()).resolve() != Path(r.launch_facts["runtime"]):
        raise BoundaryError(f"venv base runtime differs from selection: {out.strip()} {err.strip()}")


def make_venv(r, source, venv, label):
    create_venv(r, source, venv)
    return pip_install(r, source, venv, label)


def probe_pip(r, source, venv, *, upgrade=False):
    env = pip_environment(r)
    with package_source(r.wheelhouse, env, rehearsal=True):
        recipe = pip_command(source, venv, "config list", upgrade=upgrade)
        code, out, err = r.cmd(recipe, "seeded pip configuration", env, cwd=source)
    if code:
        raise Blocked(f"seeded pip configuration failed: {err.strip() or out.strip()}")
    # pip config list uses repr() for values. Compare the representation to
    # the environment so inherited config, including unexpected keys, fails.
    expected = {f":env:.{key[4:].lower().replace('_', '-')}={value!r}"
                for key, value in env.items() if key.startswith("PIP_")}
    if set(out.splitlines()) != expected:
        raise Blocked("seeded pip configuration differs from the isolated package source")


def probe_activation(r, source, venv):
    command, cwd = activation_command(r, source, venv, "where.exe python && where.exe pip && pip --version")
    code, out, err = r.cmd(command, "venv activation and PATH", pip_environment(r), cwd=cwd)
    locations = [Path(line) for line in out.splitlines() if Path(line).is_absolute()]
    python = next((p for p in locations if p.name.lower() == "python.exe"), None)
    pip = next((p for p in locations if p.name.lower() == "pip.exe"), None)
    if code or (python, pip) != (version_probe(venv), venv / "Scripts" / "pip.exe"):
        raise Blocked(f"cmd activation did not resolve venv Python and seeded pip: {err.strip() or out.strip()}")


def manifest(bundle):
    files = inspect_inventory(bundle)
    if not files or "cognia-backup.json" not in files:
        raise ProductFailure("backup manifest present", files)
    try:
        data = read_json(bundle / "cognia-backup.json")
    except ValueError as exc:
        raise ProductFailure("valid backup manifest", repr(exc)) from exc
    if not path_run.backup_manifest_matches(data, {key: item for key, item in files.items()
                                                   if key != "cognia-backup.json"}):
        raise ProductFailure("manifest matching the exact backup files", data)
    return files



def damaged_backup(r, source, copy, target, env="original"):
    verified = manifest(source)
    r.change("copytree", source, copy)
    payload = next((name for name in verified if name.endswith("/notes.txt")), None)
    if not payload:
        raise ProductFailure("bundle contains the fixture note", sorted(verified))
    with r.change("open", copy / payload, "r+b") as stream:
        first = stream.read(1)
        if not first:
            raise ProductFailure("nonempty backup payload", payload)
        stream.seek(0)
        stream.write(bytes([first[0] ^ 1]))
    watched = (target, source, copy, Path(r.envs[env]["HOME"]))
    before = [tree_state(path) for path in watched]
    seen = r.kb("restore", str(copy), str(target), env=env)
    observed = {"exit": seen["exit"], "status": seen["status"], "code": seen["code"],
                "message": bool(re.search(r"Backup is damaged", seen["says"])),
                "unchanged": [tree_state(path) for path in watched] == before,
                "original": manifest(source) == verified}
    require({"exit": 1, "status": "FAILED", "code": "PERMANENT_FAILURE", "message": True,
             "unchanged": True, "original": True}, observed)
    return observed



def graceful_web(r):
    tree = r.web
    if tree is None:
        raise Blocked("no web session was launched")
    # Observe the process and its Job Object before forced cleanup can mask either.
    clean = False
    try:
        require(None, tree.proc.poll())
        web_console()
        tree.proc.send_signal(signal.CTRL_BREAK_EVENT)
        tree.proc.wait(min(20, r.left()))
        require([], tree.pids())
        clean = True
    except subprocess.TimeoutExpired as exc:
        raise OverTime("web Ctrl+Break shutdown") from exc
    finally:
        r.stop(tree, "web shutdown", forced=not clean)
    return require({"survivors": [], "closed": True}, {"survivors": [], "closed": not path_run.connects(r.port)})



INSTALL_ROWS = {
    "B01": "P02", "I2-setup": "B01", "B02": "I2-setup", "B03": "I2-setup",
    "B04": "B02 B03", "B05": "B04", "B07": "B01", "C01": "I2-setup",
    "C02": "C01 B04",
    "C07": "C02", "C08": "C07", "C13": "C02 C08", "C14": "C13", "C15": "C13",
    "C16": "C13", "W00": "P02", "W01": "W00 B05", "W02": "W01 B05", "W06": "W00 B05",
    "M01": "B05", "M02": "M01 B05", "M03": "B05",
    "K01": "C16", "F01": "K01", "F02": "F01", "F03": "F01", "F04": "F01",
    "F05": "F04", "F06": "F04", "F07": "F06", "F08": "F07", "R01": "F07 K01",
    "I3-restored": "R01", "F09": "F07", "F10": "F07", "F11": "F10", "F12": "F11",
    "F13": "F11", "F14": "F11", "F15": "F14", "V01": "F14 K01", "F16": "F01",
    "I3-moved": "V01", "P04": "P02",
}


def legacy_check(r, step):
    try:
        seen = step.do(r)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        if step.id not in {"F01", "F04"}:
            raise
        raise ProductFailure("valid product artifact", str(exc)) from exc
    except tomllib.TOMLDecodeError as exc:
        if step.id not in {"F07", "F14"}:
            raise
        raise ProductFailure("valid rebound configuration", str(exc)) from exc
    if path_run.compare(step.expect, seen):
        raise ProductFailure(step.expect, {k: seen.get(k) for k in (*step.expect, "exit", "code", "says")})
    return seen



def config_entries(r, env):
    config = Path(r.envs[env]["LOCALAPPDATA"]) / "cognia" / "service.toml"
    if not r.target(config, folder=False).is_file():
        raise ProductFailure("synthetic service configuration", str(config))
    try:
        return tomllib.loads(config.read_text(encoding="utf-8")).get("evidence", [])
    except (ValueError, TypeError) as exc:
        raise ProductFailure("valid synthetic service TOML", str(exc)) from exc



def config_entry(service, docs):
    return {"service_root": str(service), "namespace": "local", "actor": "service-user",
            "scopes": ["local"], "role": "owner", "policy_epoch": 1, "policy": "local-evidence",
            "profile": "builtin-local", "root_id": "documents", "import_roots": {"documents": str(docs)}}



def setup_evidence(r):
    service = r.docs.parent / "service"
    require(b"cognia\n", path_run.content(r.target(r.docs / ".cognia-root", folder=False)))
    expected = config_entry(service, r.docs)
    require([expected], normalized_entries(config_entries(r, "original")))
    for folder in (service, r.docs):
        require("None", r.probe("original", "private", folder)["problem"])
    return expected



def normalized_entries(entries):
    try:
        return [entry | {"service_root": str(Path(entry["service_root"])),
                         "import_roots": {name: str(Path(value)) for name, value in entry["import_roots"].items()}}
                for entry in entries]
    except (KeyError, TypeError, AttributeError) as exc:
        raise ProductFailure("complete evidence configuration", entries) from exc



def note_interface(r, search, read):
    hit = exact_hits(search, "notes.txt", path_run.NOTE)
    require(r.kept["readme_note"], hit)
    read_span(read(hit["target"]), hit, path_run.NOTE)
    return hit



def replay_note_selector(r, step, key):
    seen = legacy_check(r, step)
    code, home = r.set_line(r.kept[key][0], "original", r.work / seen["home"])
    require((0, seen["home"]), (code, r.rel(home)))
    return seen



GPU_IMAGE = """
import ctypes, json, subprocess
from ctypes import wintypes

# Resolve exactly as the product does, and inspect the image before it runs.
with subprocess.Popen(["nvidia-smi"], creationflags=4) as child:  # CREATE_SUSPENDED
    try:
        query = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
        query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not query(int(child._handle), 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        print(json.dumps(path.value))
    finally:
        child.kill()
"""


def web_admission(r):
    runtime = Path(r.launch_facts["runtime"])
    try:
        seen = path_run.gpu_free(r, r.venv / "Scripts", runtime.parent)
    except OSError as exc:
        raise Blocked(f"cannot prepare GPU stand-in: {exc}") from exc
    if seen["first"] != seen["stand_in"]:
        raise Blocked(f'nvidia-smi.exe first: {seen["first"]}; stand-in: {seen["stand_in"]}')
    code, out, err = r.execute([str(runtime), "-I", "-B", "-c", GPU_IMAGE],
                               "Windows GPU tool lookup", path_run.web_env(r), cwd=r.webcwd, limit=10)
    if code is None:
        raise Blocked("Windows GPU tool lookup exceeded its short time limit")
    if code:
        raise Blocked(f"cannot resolve the GPU stand-in: {err.strip()}")
    actual = Path(json.loads(out))
    if actual != Path(seen["stand_in"]):
        raise Blocked(f'nvidia-smi.exe first: {actual}; stand-in: {seen["stand_in"]}')
    seen["first"] = str(actual)
    return seen


def web_console():
    pids = (wintypes.DWORD * 1)()
    if not ctypes.windll.kernel32.GetConsoleProcessList(pids, len(pids)):
        raise Blocked("run the WebUI checks from a Windows console for Ctrl+Break shutdown")
    return True


def web_port():
    try:
        return path_run.free_port()
    except OSError as exc:
        raise Blocked(f"cannot bind an OS-assigned loopback port: {exc}") from exc


def fresh_install(r):
    source = r.work / "src" / (r.args.candidate or "unadmitted")
    venv = source / ".venv"

    def install():
        r.archive(r.args.candidate)
        r.installed = make_venv(r, source, venv, "candidate")
        r.executable = str(venv / "Scripts" / "cognia.exe")
        r.kept["mcp"] = [r.executable, "--data-root", str(r.docs.parent / "service"), "kb", "mcp"]
        return r.installed | r.launch_facts

    def cli_note():
        reply = legacy_check(r, steps["B05"])
        r.kept["readme_note"] = exact_hits(reply, "notes.txt", path_run.NOTE)
        return r.kept["readme_note"]

    def edit_history():
        before = exact_hits(r.kb("search", "old bridge"), "to-edit.txt", path_run.FIXTURES["to-edit.txt"],
                            check_revision=1)
        source = before["anchors"][0]["source"]
        evidence = trace_source(r, "original", source)
        changed = legacy_check(r, steps["C13"])
        after = exact_hits(r.kb("search", "bridge reopens"), "to-edit.txt", path_run.EDITED,
                           check_revision=2)
        require(source["id"], after["anchors"][0]["source"]["id"])
        return changed | {"before_edit": evidence, "after_edit": after}

    def mcp_stop():
        tree = r.mcp
        if tree not in path_run.Tree.live:
            raise Blocked("no open MCP session")
        clean = False
        try:
            require(None, tree.proc.poll())
            tree.proc.stdin.close()
            require(0, tree.proc.wait(min(r.left(), 20)))
            require([], tree.pids())
            clean = True
            return {"exit": 0, "survivors": []}
        except subprocess.TimeoutExpired as exc:
            raise OverTime("MCP input close") from exc
        finally:
            r.stop(tree, "MCP input closed" if clean else "MCP forced cleanup", forced=not clean)

    def mcp_open():
        path_run.mcp_open(r)
        versions = path_run.ask(r, "server/discover", path_run.pinned()).get("result") or {}
        require([path_run.PROTOCOL], versions.get("supportedVersions"))
        result = path_run.ask(r, "tools/list", path_run.pinned()).get("result") or {}
        tools = result.get("tools")
        require(True, isinstance(tools, list) and all(isinstance(tool, dict) for tool in tools))
        seen = {"versions": versions["supportedVersions"], "tools": sorted(
            str(tool.get("name")) for tool in tools)}
        require(steps["M01"].expect, seen)
        return seen

    def web_start():
        r.creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            seen = path_run.web_start(r, port=web_port())
            require(steps["W01"].expect, seen)
            return seen
        finally:
            r.creationflags = 0

    r.row("B00", "README install, activation, dependency and schema checks", install, ("P03",), requirement="I1")
    r.row("P02", "installed package and private synthetic profile",
          lambda: installed_private(r, "original", r.p1), ("B00",), requirement="I1")
    steps = {step.id: step for step in path_run.STEPS}
    custom = {
        "I2-setup": lambda: setup_evidence(r), "B05": cli_note, "W01": web_start,
        "C13": edit_history,
        "W06": lambda: graceful_web(r), "M01": mcp_open, "M03": mcp_stop,
        "B07": lambda: replay_note_selector(r, steps["B07"], "next"),
        "F05": lambda: replay_note_selector(r, steps["F05"], "restore_next"),
        "W00": lambda: web_admission(r),
        "W02": lambda: note_interface(r, path_run.api(r, "search", q="watermark"),
                                      lambda ref: path_run.api(r, "passage", id=ref["id"], revision=ref["revision"])),
        "M02": lambda: note_interface(r, path_run.call(r, "kb_search", {
            "query": "watermark", "mode": "lexical", "top_k": 10, "views": ["evidence"], "strict": False}),
            lambda ref: path_run.call(r, "kb_read", {"ref": ref})),
        "F16": lambda: damaged_backup(r, r.p1 / "CogniaBackup", r.work / "damaged-bundle", r.p1 / "CogniaDamageTarget"),
        "I3-restored": lambda: legacy_add(r, "restored"), "I3-moved": lambda: legacy_add(r, "moved"),
        "P04": lambda: r.probe("original"),
    }
    for id_, deps in INSTALL_ROWS.items():
        if r.args.minor not in {None, "3.13"} and id_ not in {
                "B01", "I2-setup", "B02", "B03", "B04", "B05", "B07", "P04"}:
            continue
        r.recipes.update(path_run.DOC.get(id_, ()))
        if id_ in path_run.REFUSALS:
            r.recipes.add(path_run.REFUSALS[id_][0])
        step = steps.get(id_)
        req = "I1" if id_ == "P04" else "I2" if id_.startswith(("I2", "B", "W", "M")) else "I3"
        if id_ == "W06" and r.web is None:
            deps += " W01"
        if id_ == "M03" and r.mcp is None:
            deps += " M01"
        r.row(id_, step.title if step else id_, custom.get(id_, lambda: legacy_check(r, step)),
              deps.split(), requirement=req)



def legacy_add(r, env):
    selector = Path(r.envs[env]["COGNIA_HOME"])
    query = {"restored": "firefly", "moved": "turnstone"}[env]
    note = selector.parent / "documents" / (query + ".txt")
    r.change("write_bytes", note, f"The new {query} note survived.\n".encode())
    ok(r.kb("ingest", "--root-id", "documents", env=env))
    return exact_hits(r.kb("search", query, env=env), note.name, note.read_bytes())



def ok(reply, status="OK"):
    require((0, status), (reply["exit"], reply["status"]))
    return reply



def exact_hits(reply, name, data, *, check_revision=None, historical=False):
    # acc0569:src/cognia/application/evidence.py::_search and _target;
    # acc0569:src/cognia/domain/anchors.py::Anchor. The stored anchor has no origin.
    ok(reply)
    coverage = {"required": ["evidence"], "completed": ["evidence"], "missing": []}
    require(coverage, reply.get("data.coverage"))
    hits = reply.get("data.hits")
    require(True, isinstance(hits, list) and len(hits) == 1 and isinstance(hits[0], dict))
    hit = hits[0]
    anchors, target = hit.get("anchors"), hit.get("target")
    require(True, isinstance(anchors, list) and len(anchors) == 1 and isinstance(anchors[0], dict))
    ref = anchors[0].get("source")
    require(True, path_run.valid_ref(ref, "source_version") and path_run.valid_ref(target, "span"))
    if check_revision is not None:
        require(check_revision, ref["revision"])
    stored = {"source": ref, "start_byte": 0, "end_byte": len(data),
              "quote_hash": path_run.sha(data), "parser_fp": path_run.PARSER_FP}
    unit = f"{ref['id']}-{ref['revision']}-0"
    span = {"namespace": "local", "kind": "span", "revision": ref["revision"],
            "id": path_run.sha(json.dumps([unit, stored], sort_keys=True).encode())}
    anchor = stored if historical else stored | {"origin": dict(zip(path_run.ORIGIN, ("documents", name, 1, 1)))}
    require(([anchor], unit, span), (anchors, hit.get("unit_id"), target))
    if historical:
        require(("evidence", "lexical", 1, None),
                (hit.get("partition"), hit.get("channel"), hit.get("rank"), reply.get("data.next_cursor")))
    return {"target": target, "anchors": anchors, "coverage": coverage, "unit_id": unit}



def comparable(hit):
    return hit | {"anchors": [{k: v for k, v in anchor.items() if k != "origin"} for anchor in hit["anchors"]]}



def capture_facts(r, roots, expected, label):
    quiescent()
    source = roots["documents"] / "capture.sqlite"
    require(True, source.is_file())
    copy = copy_database(r, source, r.work / "inspections" / (label + "-" + uuid4().hex) / source.name)
    result = {}
    with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
        for key, (name, data) in {"first": ("notes.txt", SEED_ONE), "current": ("notes.txt", SEED_TWO),
                                  "second": ("second.txt", SECOND)}.items():
            ref = expected[key]["anchors"][0]["source"]
            rows = db.execute("""
                SELECT s.root_id, s.origin_key, s.origin_kind, v.raw_hash, r.content
                FROM source_version v JOIN source s USING(source_id, namespace, scope_ids)
                JOIN raw_object r ON r.sha256=v.raw_hash AND r.namespace=v.namespace AND r.scope_ids=v.scope_ids
                WHERE v.namespace=? AND v.source_id=? AND v.revision=? AND v.scope_ids='["local"]'
                """, (ref["namespace"], ref["id"], ref["revision"])).fetchall()
            require([("documents", name, "path", path_run.sha(data), data)], rows)
            result[key] = {"ref": ref, "root": rows[0][0], "path": rows[0][1],
                           "kind": rows[0][2], "sha256": rows[0][3], "raw_hex": rows[0][4].hex()}
    r.record("stopped capture revisions", "", source=source, copy=copy, revisions=result)
    return result



def no_hits(reply):
    ok(reply)
    require(True, path_run.complete(reply))
    return require([], reply.get("data.hits"))



def trace_source(r, env, ref):
    reply = ok(r.kb("trace", ref["id"], "--kind", "source_version", "--revision", str(ref["revision"]), env=env))
    require(ref, reply.get("data.root"))
    return {key: reply.get("data." + key) for key in ("root", "origin", "nodes", "edges")}



def read_span(reply, hit, data):
    span = hit["target"]
    ok(reply)
    require((span, hit["anchors"], data.decode()), (reply.get("data.ref"), reply.get("data.anchors"),
                                                reply.get("data.text")))
    return {"ref": reply["data.ref"], "text_sha256": path_run.sha(reply["data.text"].encode())}



def write_fixture(r, docs, name, data):
    path = docs / name
    r.change("write_bytes", path, data)
    r.record("fixture bytes", "", path=str(path), bytes=len(data), sha256=path_run.sha(data))



def case_env(r, name, service=None):
    if name not in r.envs:
        r.envs[name] = r.profile(r.work / "profiles" / name)
        r.probe(name)
    if service is not None:
        r.use(name, name, str(service))
    return r.envs[name]



def setup_case(r, env, base):
    case_env(r, env)
    reply = ok(r.kb("setup", str(base), env=env))
    service, docs = base / "service", base / "documents"
    require((r.rel(str(service)), r.rel(str(docs))), (reply.get("data.service_root"), reply.get("data.documents")))
    require(b"cognia\n", path_run.content(docs / ".cognia-root"))
    case_env(r, env, service)
    installed_private(r, env, service)
    return service, docs



def layout_config(r, env, service, documents):
    docs = documents
    for folder in (service, docs):
        r.change("mkdir", folder, parents=True)
    write_fixture(r, docs, ".cognia-root", b"cognia\n")
    case_env(r, env, service)
    config = Path(r.envs[env]["LOCALAPPDATA"]) / "cognia" / "service.toml"
    r.change("mkdir", config.parent, parents=True, exist_ok=True)
    entry = config_entry(service, docs)
    entry["import_roots"] = "{ documents = " + json.dumps(docs.as_posix(), ensure_ascii=False) + " }"
    entry["service_root"] = service.as_posix()
    text = "[[evidence]]\n" + "".join(
        f"{key} = {value if key == 'import_roots' else json.dumps(value, ensure_ascii=False)}\n"
        for key, value in entry.items()
    )
    r.change("write_text", config, text, encoding="utf-8")
    return service, docs



def ingest_one(r, env, name, key):
    reply = ok(r.kb("ingest", "--root-id", "documents", "--relative-path", name,
                    "--idempotency-key", key, env=env), "ACCEPTED")
    job = reply.get("data.job_id")
    if job is None and isinstance(reply.get("data.job"), dict):
        job = reply["data.job"].get("id")
    require(True, isinstance(job, str) and bool(re.fullmatch(r"[a-zA-Z0-9_-]+", job)))
    status = ok(r.kb("job", "status", job, env=env))
    old_api = getattr(r, "historical_schema", None) == 6
    require(True, status.get("data.state") in ({"PROJECTING", "SUCCEEDED"} if old_api else {"SUCCEEDED"}))
    return job



SEED_ONE = b"The watermark meadow opens Monday.\n"
SEED_TWO = b"The watermark meadow opens Friday.\n"
SECOND = b"The kestrel stays in the meadow.\n"
NEW = b"The new firefly note survived.\n"


def seed(r, env, docs, *, old_schema=7):
    write_fixture(r, docs, "notes.txt", SEED_ONE)
    if old_schema == 6:
        ingest_one(r, env, "notes.txt", "first-note")
    else:
        result = dict(ok(r.kb("ingest", "--root-id", "documents", env=env)))
        require(1, result.get("data.counts", {}).get("added"))
    def search(query, name, data, revision):
        return exact_hits(r.kb("search", query, env=env), name, data,
                          check_revision=revision, historical=old_schema == 6)

    first = search("watermark", "notes.txt", SEED_ONE, 1)
    first_ref = first["anchors"][0]["source"]
    first_trace = trace_source(r, env, first_ref)
    write_fixture(r, docs, "notes.txt", SEED_TWO)
    ingest_one(r, env, "notes.txt", "edited-note")
    write_fixture(r, docs, "second.txt", SECOND)
    ingest_one(r, env, "second.txt", "second-note")
    second = search("kestrel", "second.txt", SECOND, 1)
    current = search("watermark", "notes.txt", SEED_TWO, 2)
    require(first_ref["id"], current["anchors"][0]["source"]["id"])
    result = {"first": first, "first_trace": first_trace, "current": current, "second": second,
              "removed": old_schema != 6}
    if result["removed"]:
        parked = r.work / "unpublished"
        r.change("mkdir", parked, exist_ok=True)
        r.change("rename", docs / "second.txt", parked / (env + "-second.txt"))
        reply = ok(r.kb("remove", "--root-id", "documents", "--relative-path", "second.txt", env=env))
        require(True, reply.get("data.removed"))
    result["traces"] = {key: trace_source(r, env, result[key]["anchors"][0]["source"])
                        for key in ("current", "second")}
    if result["removed"]:
        no_hits(r.kb("search", "kestrel", env=env))
    return result



def verify_seed(r, env, expected, *, historical=False):
    current, data = expected["current"], SEED_TWO
    hit = exact_hits(r.kb("search", "watermark", env=env), "notes.txt", data, historical=historical)
    require(comparable(current), comparable(hit))
    result = {"current": hit}
    if not historical:
        span = hit["target"]
        result["read"] = read_span(r.on_span("read", span, env=env), hit, data)
    reply = r.kb("search", "kestrel", env=env)
    if expected["removed"]:
        no_hits(reply)
    else:
        require(comparable(expected["second"]),
                comparable(exact_hits(reply, "second.txt", SECOND, historical=historical)))
    for key, trace in expected["traces"].items():
        seen = trace_source(r, env, expected[key]["anchors"][0]["source"])
        keys = ("root", "nodes", "edges", "origin") if trace["origin"] is not None else ("root", "nodes", "edges")
        require({k: trace[k] for k in keys}, {k: seen[k] for k in keys})
    return result



def new_add(r, env, docs, *, key="new-note"):
    write_fixture(r, docs, "new-note.txt", NEW)
    ingest_one(r, env, "new-note.txt", key)
    return exact_hits(r.kb("search", "firefly", env=env), "new-note.txt", NEW, check_revision=1,
                      historical=getattr(r, "historical_schema", None) == 6)



def backup_case(r, env, bundle):
    reply = ok(r.kb("backup", str(bundle), env=env))
    require(r.rel(str(bundle)), reply.get("data.backup"))
    files = manifest(bundle)
    count = len(files) - 1
    size = sum(file["size"] for name, file in files.items() if name != "cognia-backup.json")
    require((count, size), (reply.get("data.files"), reply.get("data.bytes")))
    r.record("verified backup manifest", "", bundle=str(bundle), files=files)
    return files



def restore_case(r, env, bundle, dest, expected, captures):
    current = manifest(bundle)
    source_state = tree_state(bundle)
    case_env(r, env)
    reply = ok(r.kb("restore", str(bundle), str(dest), env=env))
    service, docs = dest / "service", dest / "documents"
    require((r.rel(str(service)), {"documents": r.rel(str(docs))}),
            (reply.get("data.service_root"), reply.get("data.import_roots")))
    bundle_entry = read_json(bundle / "cognia-backup.json")["entry"]
    files = {name.removeprefix("roots/"): item | {"path": name.removeprefix("roots/")}
             for name, item in current.items() if name != "cognia-backup.json"}
    actual = inspect_inventory(dest)
    sidecar = dest / "service/kb-entry.json" if actual.pop("service/kb-entry.json", None) else None
    try:
        copied = path_run.manifest_copy(actual, sidecar, list(files.values()), bundle_entry)
    except ValueError as exc:
        raise ProductFailure("valid restored manifest entry", str(exc)) from exc
    require(True, copied)
    case_env(r, env, service)
    reply = ok(r.kb("rebind", env=env))
    require((True, r.rel(str(service))), (reply.get("data.rebound"), reply.get("data.service_root")))
    verify_seed(r, env, expected)
    require(captures, capture_facts(r, {"documents": docs}, expected, "restored-raw"))
    result = new_add(r, env, docs)
    require(source_state, tree_state(bundle))
    return result



def copy_database(r, source, dest):
    r.change("mkdir", dest.parent, parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        member = source.with_name(source.name + suffix)
        if member.exists():
            r.change("copyfile", member, dest.with_name(dest.name + suffix))
    r.target(dest, folder=False)
    return dest



def db_evidence(r, roots, label):
    quiescent()
    dest = r.work / "inspections" / (label + "-" + uuid4().hex)
    r.change("mkdir", dest, parents=True)
    result = {}
    for key, root in roots.items():
        files = inspect_inventory(root) or {}
        dbs = {}
        for name in files:
            if not name.endswith((".sqlite", ".sqlite3")):
                continue
            copy = copy_database(r, root / name, dest / key / name)
            try:
                with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
                    quick = db.execute("PRAGMA quick_check").fetchall()
                    foreign = db.execute("PRAGMA foreign_key_check").fetchall()
                    require(([("ok",)], []), (quick, foreign))
                    tables = [name for schema, name, kind, *_ in db.execute("PRAGMA table_list")
                              if schema == "main" and kind == "table" and not name.startswith("sqlite_")]
                    ordered = {}
                    for table in tables:
                        sql_name = '"' + table.replace('"', '""') + '"'
                        data = sorted(repr(row) for row in db.execute("SELECT * FROM " + sql_name))
                        ordered[table] = {"count": len(data), "sha256": path_run.sha("\n".join(data).encode())}
                    ledger = ([list(row) for row in db.execute(
                        "SELECT version, digest FROM schema_migration ORDER BY version")]
                        if "schema_migration" in tables else [])
                    schema = db.execute("SELECT type, name, sql FROM sqlite_schema "
                                        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
                    user_version = db.execute("PRAGMA user_version").fetchone()[0]
                    dbs[name] = {"quick_check": "ok", "foreign_keys": foreign, "ledger": ledger,
                                 "tables": ordered, "schema": schema, "user_version": user_version}
            except sqlite3.DatabaseError as exc:
                raise ProductFailure("readable, intact SQLite copy", {name: str(exc)}) from exc
        result[key] = {"files": files, "db": dbs}
    r.record("quiesced SQLite and file inventory", "", inspection=str(dest), state=result)
    return result



def ledger(db_state):
    return db_state["service"]["db"].get("publication.sqlite", {}).get("ledger", [])



def verify_ledger(db_state, expected):
    return require(expected, ledger(db_state))



def schema_version(db_state):
    return (ledger(db_state) or [[None]])[-1][0]



def bindings(r, env, service, docs):
    registry = Path(r.envs[env]["USERPROFILE"]) / ".cognia" / "namespaces"
    forward = path_run.sha(b"local") + ".binding"
    entries = normalized_entries(config_entries(r, env))
    claims = inspect_inventory(registry)
    forward_bytes = path_run.content(registry / forward)
    reverse = path_run.content(service / ".namespace.binding")
    wanted = sha256(ntpath.normcase(str(service / "publication.sqlite")).encode()).digest()
    require((str(service), {"documents": str(docs)}),
            (entries[0].get("service_root"), entries[0].get("import_roots")) if len(entries) == 1 else entries)
    require((wanted, sha256(b"local").digest()), (forward_bytes, reverse))
    require([forward], [name for name, info in claims.items() if name.endswith(".binding")
                        and info["sha256"] == path_run.sha(wanted)])
    return {"entries": entries, "forward": forward_bytes.hex(), "reverse": reverse.hex(),
            "claims": {name: info for name, info in claims.items() if name.endswith(".binding")},
            "paths": [str(service.resolve()), str(docs.resolve())]}



def snapshot(r, live, label):
    quiescent()
    target = r.work / "checkpoints" / label
    state = inspect_inventory(live)
    r.change("copytree", live, target)
    require(state, inspect_inventory(target))
    return target, state



@contextmanager
def trial_tree(r, live, checkpoint, name):
    quiescent()
    home = r.work / "checkpoints"
    held = home / (name + "-original")
    trial = home / (name + "-trial")
    r.change("copytree", checkpoint, trial)
    r.change("rename", live, held)
    try:
        r.change("rename", trial, live)
        yield
    finally:
        quiescent()
        if live.exists():
            r.change("rename", live, trial)
        r.change("rename", held, live)



def trial_state(r, env, roots, label, version):
    """Everything a refused command must leave alone: committed rows, user files, layout and bindings."""
    db = db_evidence(r, roots, label)
    require(version, schema_version(db))
    profile = Path(r.envs[env]["HOME"])
    layout = tree_state(profile, ignore=TRANSIENT)
    # A checkpoint may rewrite the physical database while committed rows stay identical.
    for key, root in roots.items():
        for name in db[key]["db"]:
            layout["files"].pop((root / name).relative_to(profile).as_posix(), None)
    evidence = {"profile": layout, "databases": {key: data["db"] for key, data in db.items()},
                "neutral": tree_state(r.neutral, ignore=TRANSIENT)}
    r.record(label, "", state=evidence, ignored=TRANSIENT.pattern)
    return evidence


def check_old_read(reply):
    require((1, "FAILED"), (reply.get("exit"), reply.get("status")))
    if reply.get("code") == "SCHEMA_NEWER":
        return path_run.answer(reply)
    raise Inconclusive(f"old reader gave no storage-specific cause: {path_run.answer(reply)}")



def append_newer_row(r, database, known):
    """Commit the next contiguous ledger row, as a later Cognia would, and return its verified version."""
    newer = [known[-1][0] + 1, "invented-newer-migration"]
    path = r.target(database, folder=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO schema_migration (version, digest) VALUES (?, ?)", newer)
    # An ordinary connection removes the -wal and -shm files on close; a read-only one would leave them.
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall()
    require(known + [newer], [list(row) for row in rows])
    require([], sorted(member.name for member in path.parent.glob(path.name + "-*")))
    return newer[0]


def require_newer_refusal(reply):
    """Exit, status, code, retryability and text of the candidate's refusal; a wrong text is shown as observed."""
    says = reply["says"]
    require((1, "FAILED", "PERMANENT_FAILURE", True, True),
            (reply["exit"], reply["status"], reply["code"], reply.get("retryable") is False,
             NEWER_KB_REFUSAL.fullmatch(says) is not None or says))


def resolve_baseline(r):
    code, out, err = r.git("rev-parse", "--verify", f"{r.args.baseline}^{{commit}}")
    if code or not re.fullmatch(r"[0-9a-f]{40}", out.strip()):
        raise Blocked(f"historical baseline unavailable: {err.strip()}")
    baseline = out.strip()
    r.baseline = baseline
    return baseline


def require_ancestor(r, revision):
    code, _, err = r.git("merge-base", "--is-ancestor", revision, r.args.candidate)
    if code:
        raise Blocked(f"required historical source {revision} is outside candidate ancestry: {err.strip()}")
    return revision


def upgrade_sources(r, prefix="", target_commit=None):
    target_commit = target_commit or r.args.candidate
    baseline = resolve_baseline(r)
    for revision in (baseline, target_commit):
        require_ancestor(r, revision)
    source = r.archive(baseline, r.work / "src" / (prefix + baseline))
    candidate = r.archive(target_commit, r.work / "src" / (prefix + target_commit))
    return source, candidate


def reference_needed(r, source):
    if r.args.baseline == "6ed7e60" and source and r.args.candidate != REFERENCE:
        version = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        return version != "0.0.1"
    return False


def upgrade_case(r, prefix="", target_commit=None):
    target_commit = target_commit or r.args.candidate
    schema = BASELINES.get(r.args.baseline)
    env = "upgrade" if not prefix else "reference-upgrade"
    state = {}
    live = r.work / "profiles" / env
    root = live / "CogniaKB"
    roots = {"service": root / "service", "documents": root / "documents"}
    def row(id_, title, fn, deps=("P03",)):
        return r.row(prefix + id_, title, fn, tuple(prefix + item if item != "P03" else item for item in deps),
                     requirement=id_.split("-")[0])

    def build():
        source, candidate = upgrade_sources(r, prefix, target_commit)
        r.candidate_source = candidate
        primary, control = source / ".venv", source / ".old-control"
        state.update(candidate=candidate, primary=primary, control=control)
        state["old"] = make_venv(r, source, primary, prefix + "baseline")
        state["old_control"] = make_venv(r, source, control, prefix + "old-control")
        require(state["old"]["fingerprint"], state["old_control"]["fingerprint"])
        r.select_venv(primary)
        case_env(r, env)
        return {"baseline": r.baseline, "target": target_commit, "old": state["old"], "control": state["old_control"]}

    def seed_baseline():
        if schema == 7:
            layout = setup_case(r, env, root)
        else:
            layout = layout_config(r, env, **roots)
        r.historical_schema = schema
        try:
            state["seed"] = seed(r, env, layout[1], old_schema=schema)
        finally:
            r.historical_schema = None
        state["old_db"] = db_evidence(r, roots, prefix + "baseline")
        require(schema, schema_version(state["old_db"]))
        state["binding"] = bindings(r, env, roots["service"], roots["documents"])
        state["capture"] = capture_facts(r, roots, state["seed"], "baseline-raw")
        return state["seed"] | {"binding": state["binding"], "capture": state["capture"]}

    def checkpoint():
        state["checkpoint"], state["checkpoint_files"] = snapshot(r, live, prefix + "pre-update")
        return {"path": str(state["checkpoint"]), "inventory": state["checkpoint_files"]}

    def old_backup():
        bundle = r.work / (prefix + "pre-update-bundle")
        files = backup_case(r, env, bundle)
        recovery = restore_case(r, env + "-old-recovery", bundle, r.work / (prefix + "old-recovered"),
                                state["seed"], state["capture"])
        return {"backup": files, "recovery": recovery}

    def update():
        r.select_venv(state["primary"])
        quiescent()
        before = inspect_inventory(live)
        seen = pip_install(r, state["candidate"], state["primary"], prefix + "update", upgrade=True)
        require(True, seen["fingerprint"] != state["old"]["fingerprint"])
        require(before, inspect_inventory(live))
        state["ledger"] = r.probe(env, "ledger")["ledger"]
        require(list(range(1, SCHEMA + 1)), [version for version, _ in state["ledger"]])
        require(state["ledger"][:schema], ledger(state["old_db"]))
        require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
        before_open = db_evidence(r, roots, prefix + "before-open")
        verify_ledger(before_open, state["ledger"][:schema])
        state["schema"] = state["ledger"][-1][0]
        return seen | {"before_open_ledger": schema_version(before_open), "baseline_dist": state["old"]["distribution"],
                       "target_commit": target_commit}

    def search_upgraded():
        seen = verify_seed(r, env, state["seed"])
        require(state["capture"], capture_facts(r, roots, state["seed"], "after-upgrade-raw"))
        after = db_evidence(r, roots, prefix + "after-read")
        require(True, ledger(after) in (state["ledger"][:schema], state["ledger"]))
        require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
        return seen | {"ledger_after_read": ledger(after)}

    def write_upgraded():
        new = new_add(r, env, roots["documents"], key="candidate-add")
        edited = b"The new firefly note was edited.\n"
        write_fixture(r, roots["documents"], "new-note.txt", edited)
        ingest_one(r, env, "new-note.txt", "candidate-edit")
        repeat = ok(r.kb("ingest", "--root-id", "documents", env=env))
        counts = repeat.get("data.counts") or {}
        require((0, 0, 0, 0), tuple(counts.get(key) for key in ("added", "updated", "failed", "not_run")))
        latest = exact_hits(r.kb("search", "firefly", env=env), "new-note.txt", edited, check_revision=2)
        require(new["anchors"][0]["source"]["id"], latest["anchors"][0]["source"]["id"])
        verify_seed(r, env, state["seed"])
        first = db_evidence(r, roots, prefix + "after-write")
        verify_ledger(first, state["ledger"])
        require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
        backup_case(r, env, r.work / (prefix + "second-open-bundle"))
        second = db_evidence(r, roots, prefix + "second-open")
        verify_ledger(second, state["ledger"])
        require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
        state["upgraded"], state["upgraded_files"] = snapshot(r, live, prefix + "upgraded")
        state["edited"], state["latest"] = edited, latest
        return {"edited": latest, "checkpoint": str(state["upgraded"]), "after_write_ledger": schema_version(first)}

    def old_trial(label, copy, action):
        r.select_venv(state["control"])
        try:
            with trial_tree(r, live, state[copy], prefix + label):
                return action()
        finally:
            r.select_venv(state["primary"])

    def old_read():
        before = trial_state(r, env, roots, prefix + "old-read-before", state["schema"])
        reply = r.kb("search", "watermark", env=env)
        require(before, trial_state(r, env, roots, prefix + "old-read-after", state["schema"]))
        if reply.get("exit") == 0:
            hit = exact_hits(reply, "notes.txt", SEED_TWO, historical=True)
            require(comparable(state["seed"]["current"]), comparable(hit))
            require(state["capture"], capture_facts(r, roots, state["seed"], "old-read-raw"))
            return hit
        return check_old_read(reply)

    def trial_write(label, writer, version, name, data, key):
        """Ingest one staged file, keep the answer as evidence and require unchanged committed state."""
        write_fixture(r, roots["documents"], name, data)
        before = trial_state(r, env, roots, prefix + label + "-before", version)
        reply = r.kb("ingest", "--root-id", "documents", "--relative-path", name,
                     "--idempotency-key", key, env=env)
        r.record(writer + " writer answer", "",
                 **{field: reply.get(field) for field in ("exit", "status", "code", "retryable", "says")})
        require(before, trial_state(r, env, roots, prefix + label + "-after", version))
        return reply

    def old_write():
        # An older release need not name the cause; it must refuse and preserve.
        reply = trial_write("old-write", "historical", state["schema"], "old-write.txt",
                            b"An old writer trial.\n", "older-writer")
        require((1, "FAILED"), (reply["exit"], reply["status"]))
        return path_run.answer(reply)

    def candidate_newer_write():
        with trial_tree(r, live, state["upgraded"], prefix + "candidate-newer"):
            newer = append_newer_row(r, roots["service"] / "publication.sqlite", state["ledger"])
            reply = trial_write("candidate-newer", "candidate", newer, "newer-write.txt",
                                b"A write against a newer ledger.\n", "newer-ledger-writer")
            require_newer_refusal(reply)
            return {"injected_version": newer, "answer": path_run.answer(reply)}

    def old_checkpoint():
        require(schema, schema_version(db_evidence(r, roots, prefix + "rollback-before")))
        require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
        result = verify_seed(r, env, state["seed"], historical=schema == 6)
        require(state["capture"], capture_facts(r, roots, state["seed"], "rollback-raw"))
        r.historical_schema = schema
        try:
            return result | {"write": new_add(r, env, roots["documents"], key="rollback-add")}
        finally:
            r.historical_schema = None

    def rollback():
        require(state["upgraded_files"], inspect_inventory(live))
        result = old_trial("rollback", "checkpoint", old_checkpoint)
        require(state["checkpoint_files"], inspect_inventory(state["checkpoint"]))
        return result

    def reopen():
        require(state["upgraded_files"], inspect_inventory(state["upgraded"]))
        with trial_tree(r, live, state["upgraded"], prefix + "reopen"):
            r.probe(env)
            result = verify_seed(r, env, state["seed"])
            require(state["capture"], capture_facts(r, roots, state["seed"], "reopen-raw"))
            require(state["latest"], exact_hits(r.kb("search", "firefly", env=env), "new-note.txt", state["edited"]))
            verify_ledger(db_evidence(r, roots, prefix + "reopened"), state["ledger"])
            require(state["binding"], bindings(r, env, roots["service"], roots["documents"]))
            return result

    row("G03", "install historical and old control venvs", build)
    row("P02", "old installed package and private profile", lambda: installed_private(r, env, live), ("G03",))
    row("U2-seed", "seed with baseline public commands", seed_baseline, ("P02",))
    row("U3-checkpoint", "save quiesced pre-update profile and layout", checkpoint, ("U2-seed",))
    if schema != 6:
        row("U3-backup", "verify pre-update backup by restoring with the old code", old_backup, ("U3-checkpoint",))
    row("U1", "literal candidate source upgrade in the old activated venv", update, ("U3-checkpoint",))
    row("U2-read", "verify old hits and traces before candidate writes", search_upgraded, ("U1",))
    row("U2-write", "add, edit, repeat ingest and verify migration ledger", write_upgraded, ("U2-read",))
    if target_commit == r.args.candidate:  # the same-version reference predates the refusal
        row("U3-candidate-newer-write", "require the candidate to refuse newer data and preserve it",
            candidate_newer_write, ("U2-write",))
    # Rows follow U1; while the target is unverified the expected one still lists them as not run.
    if state.get("schema", SCHEMA) > schema:
        row("U3-old-read", "probe old reader on migrated disposable copy", lambda: old_trial("old-read", "upgraded", old_read), ("U2-write",))
        row("U3-old-write", "require the old writer's refusal and preserve committed data", lambda: old_trial("old-write", "upgraded", old_write), ("U2-write",))
    row("U3-rollback", "restore the old checkpoint in a disposable tree", rollback, ("U3-checkpoint", "U2-write"))
    row("U3-reopen", "reopen the preserved upgraded data with the candidate", reopen, ("U2-write",))



def upgrade(r):
    upgrade_case(r)
    source = getattr(r, "candidate_source", None)
    if reference_needed(r, source):
        upgrade_case(r, prefix="same-version-", target_commit=REFERENCE)


def rehearse_start(r, check, skip, *, python_ready, checkout_ready, source_ready):
    def archive(label, revision, prefix=""):
        if not revision:
            skip(f"{label} ancestry and archive", "needs a resolved revision")
            return None
        if not check(f"{label} ancestry", lambda: require_ancestor(r, revision)):
            skip(f"{label} archive", "needs verified ancestry")
            return None
        return check(f"{label} archive", lambda: r.archive(revision, r.work / "src" / (prefix + revision)))

    def build(label, source, name):
        if not source or not python_ready:
            skip(f"{label} venv, activation and pip", "needs archived source and selected Python")
            return None
        venv = source / name

        def create():
            create_venv(r, source, venv)
            return venv

        if not check(f"{label} venv and bundled pip seeding", create):
            skip(f"{label} activation and pip", "needs a seeded venv")
            return None
        check(f"{label} activation and PATH", lambda: probe_activation(r, source, venv))
        if source_ready:
            check(f"{label} pip configuration", lambda: probe_pip(r, source, venv))
        else:
            skip(f"{label} pip configuration", "needs an admitted package source")
        r.select_venv(venv)
        return venv

    def upgrade_build(label, source, target):
        primary = build(f"{label} primary", source, ".venv")
        build(f"{label} control", source, ".old-control")
        if primary:
            r.select_venv(primary)
        if primary and target and source_ready:
            check(f"{label} target pip configuration", lambda: probe_pip(r, target, primary, upgrade=True))
        else:
            skip(f"{label} target pip configuration", "needs seeded primary venv, archived target and package source")

    web = r.args.release_phase == "install" and r.args.minor == "3.13"
    if web:
        check("W01 loopback port", web_port)
        check("W06 Ctrl+Break console", web_console)
    if not checkout_ready:
        if web:
            skip("W00 GPU stand-in", "needs the seeded candidate venv")
        skip("source archives, venv, activation and pip", "needs pinned checkout")
        return
    if r.args.release_phase == "install":
        source = check("candidate archive", lambda: r.archive(r.args.candidate))
        venv = build("candidate", source, ".venv")
        if web:
            if venv:
                seen = check("W00 GPU stand-in", lambda: web_admission(r))
                if seen:
                    print(f'pass         W00 nvidia-smi.exe first: {seen["first"]}')
            else:
                skip("W00 GPU stand-in", "needs the seeded candidate venv")
        return

    if r.args.baseline in BASELINES:
        baseline = check("baseline resolution", lambda: resolve_baseline(r))
    else:
        skip("baseline resolution", "needs an approved baseline")
        baseline = None
    source = archive("baseline", baseline)
    target = archive("candidate", r.args.candidate)
    upgrade_build("upgrade", source, target)
    if not target or r.args.baseline not in BASELINES:
        skip("same-version reference selection", "needs candidate archive and an approved baseline")
        return
    needed = check("same-version reference selection", lambda: reference_needed(r, target))
    if needed is None:
        skip("same-version archives and venvs", "needs a successful reference selection")
    elif needed:
        reference = archive("same-version reference", REFERENCE, "same-version-")
        reference_base = archive("same-version baseline", baseline, "same-version-")
        upgrade_build("same-version upgrade", reference_base, reference)

