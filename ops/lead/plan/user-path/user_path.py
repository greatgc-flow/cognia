"""Cognia user-path runner. See PLAN.md for invocation, oracles and exit codes."""
import argparse, ctypes, hashlib, http.client, importlib.util, json, os, re, shutil, socket, stat, subprocess, sys, threading, time
import sqlite3, tomllib
from collections import namedtuple
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

HERE = Path(__file__).resolve().parent
WORKSPACE = next((folder.parent for folder in HERE.parents if folder.name == "_pkg"), HERE)
REPO = WORKSPACE / "cognia"
COMMIT = "6ed7e605b79369b8633878c2d1d06b005f692b34"
RECORDS = WORKSPACE / "_pkg" / "tmp" / "user-path"
SCRIPTS = REPO / ".venv" / "Scripts"
COGNIA, PYTHON = str(SCRIPTS / "cognia.exe"), str(SCRIPTS / "python.exe")
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows"))
CMD = SYSTEM / "System32" / "cmd.exe"
RUN_SECONDS, CLEANUP_SECONDS, STEP_SECONDS = 600, 40, 120
PROTOCOL = "2026-07-28"
READ_TOOLS = ["kb_capabilities", "kb_context", "kb_evidence", "kb_read", "kb_search"]
PUBLIC = "setup ingest search read context trace job remove reindex doctor capabilities embed mcp backup restore rebind help"
MCP_ENTRY = {"command": r"C:\src\cognia\.venv\Scripts\cognia.exe",
    "args": ["--data-root", r"C:\Users\YourName\CogniaKB\service", "kb", "mcp"]}

SEARCH, HOME = "cognia kb search watermark", 'set "COGNIA_HOME=%USERPROFILE%\\'
DOC = {
    "B00": ("py -3.13 -m venv .venv", '".venv\\Scripts\\python.exe" -m pip install .',
        'call ".venv\\Scripts\\activate.bat"'),
    "B01": ('cognia kb setup "%USERPROFILE%\\CogniaKB"',), "B02": (HOME + 'CogniaKB\\service"',),
    "B03": ('echo Check the watermark.>"%USERPROFILE%\\CogniaKB\\documents\\notes.txt"',),
    "B04": ("cognia kb ingest --root-id documents",), "B05": (SEARCH,), "W01": ("cognia serve",),
    "F01": ('cognia kb backup "%USERPROFILE%\\CogniaBackup"',),
    "F04": ('cognia kb restore "%USERPROFILE%\\CogniaBackup" "%USERPROFILE%\\CogniaRestored"',),
    "F06": (HOME + 'CogniaRestored\\service"',), "F07": ("cognia kb rebind",), "F08": (SEARCH,),
    "F10": ('ren "%USERPROFILE%\\CogniaRestored" "CogniaMoved"',), "F11": (HOME + 'CogniaMoved\\service"',),
    "F14": ('cognia kb rebind --from "%USERPROFILE%\\CogniaRestored\\service"',), "F15": (SEARCH,),
    "G01": ("cognia kb embed",), "G02": (SEARCH + " --mode meaning",), "G03": ("python -m pip install --upgrade .",),
    "H02": ("set COGNIA_HOME=D:\\Cognia\\service", "echo cognia> D:\\Cognia\\documents\\.cognia-root"),
    "H03": ('cognia kb ingest --root-id documents --relative-path "회의 자료/notes.txt" --idempotency-key first',),
    "H04": (SEARCH + " --mode fts",), "H05": ("cognia kb job status <job_id>",),
    "H06": ("cognia kb trace <source_id> --kind source_version --revision <revision>",),
    "H07": ('cognia kb remove --root-id documents --relative-path "회의 자료/notes.txt"',)}
L_HELP = "cognia kb --help"

MEETING = "회의 자료/분기 회의록.txt"
LANTERN = "project files/lantern plan.txt"
JEJU = "한글 폴더 이름/여행 메모 (제주).txt"
MIXED = "mixed 혼합.txt"
CP949 = "레거시 cp949.txt"
RENAMED = "renamed 바뀐 이름.txt"
ADDED = "회의 자료/추가 안건.txt"
MANUAL = "회의 자료/notes.txt"
FIXTURES = {
    MEETING: "분기 회의에서 등대 보수 예산을 확정했다.\n".encode(),
    LANTERN: b"The lantern festival starts at dusk.\r\nVolunteers bring spare lanterns.\r\n",
    JEJU: "제주 여행에서 감귤 농장을 방문했다.\r\n".encode(),
    MIXED: "The 천문대 telescope was recalibrated. 망원경 보정 완료.\n".encode(),
    CP949: "옛날 장부에는 석탄 재고가 적혀 있다.\r\n".encode("cp949"),
    "utf16 memo.txt": "harpsichord tuning\r\n".encode("utf-16"),
    "empty.txt": b"",
    "too large.txt": b"filler line for the size limit\n" * 40000,
    "scan.pdf": b"%PDF-1.7\n\xe2\xe3\xcf\xd3\n" + bytes(range(256)),
    "slides.docx": b"PK\x03\x04" + bytes(range(256)),
    ".hidden.txt": b"hidden marmot note\n",
    "to-edit.txt": b"The old bridge closes on Monday.\n",
    "to-rename.txt": b"Saffron shipment arrived at warehouse seven.\n",
    "to-delete.txt": b"The walrus exhibit closes soon.\n",
}
NOTE = b"Check the watermark.\r\n"
MANUAL_NOTE = b"The watermark is checked on Monday.\n"
EDITED = b"The old bridge reopens Friday near the harbor.\n"
ADDED_BYTES = "추가 안건: 주차장 도색.\n".encode()
CONTENT = {**FIXTURES, "notes.txt": NOTE, "to-edit.txt": EDITED, ADDED: ADDED_BYTES,
    RENAMED: FIXTURES["to-rename.txt"], MANUAL: MANUAL_NOTE, CP949: FIXTURES[CP949].decode("cp949").encode()}


def sha(data):
    return hashlib.sha256(data).hexdigest()


AT_BACKUP = {name: sha(data) for name, data in {**FIXTURES, "notes.txt": NOTE, ".cognia-root": b"cognia\n",
    ADDED: ADDED_BYTES, "to-edit.txt": EDITED, RENAMED: FIXTURES["to-rename.txt"]}.items()
    if name not in ("to-rename.txt", "to-delete.txt")}


def at(path, first=1):
    return [("documents", path, first, first, CONTENT[path].decode().splitlines()[first - 1].strip())]


COMMON = {"watermark": at("notes.txt"), "festival dusk": at(LANTERN), "volunteers spare": at(LANTERN, 2),
    "telescope recalibrated": at(MIXED), "등대를 보수": at(MEETING), "예산": at(MEETING),
    "감귤 농장": at(JEJU), "망원경": at(MIXED), "harpsichord": []}
FIRST = {**COMMON, "석탄": []}
AFTER = {**COMMON, "Friday harbor": at("to-edit.txt"), "Monday": [], "saffron": at(RENAMED), "walrus": []}
SKIPPED = {name: f"skipped:{reason}" for name, reason in (
    (".hidden.txt", "hidden"), ("empty.txt", "empty"), ("too large.txt", "too_large"), (CP949, "not_utf8"),
    ("utf16 memo.txt", "not_utf8"), ("scan.pdf", "not_utf8"), ("slides.docx", "not_utf8"))}
INDEXED = dict.fromkeys(FIXTURES.keys() - SKIPPED.keys(), "added") | {"notes.txt": "unchanged"}
CHANGED = {**{name: "unchanged" for name in ("notes.txt", MEETING, LANTERN, JEJU, MIXED, ADDED)}, **SKIPPED,
    "to-edit.txt": "updated", "to-rename.txt": "missing", RENAMED: "added", "to-delete.txt": "missing"}


def counts(**given):
    return {key: given.get(key, 0) for key in "added updated unchanged skipped failed missing not_run".split()}


k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
for function, arguments, result in (
        (k32.CreateJobObjectW, [P, wintypes.LPCWSTR], H), (k32.SetInformationJobObject, [H, ctypes.c_int, P, D], B),
        (k32.QueryInformationJobObject, [H, ctypes.c_int, P, D, P], B), (k32.AssignProcessToJobObject, [H, H], B),
        (k32.TerminateJobObject, [H, ctypes.c_uint], B), (k32.CloseHandle, [H], B),
        (ntdll.NtResumeProcess, [H], ctypes.c_long)):
    function.argtypes, function.restype = arguments, result


class Tree:
    live = set()
    lost = []

    def __init__(self, argv, env, cwd, deadline, creationflags=0):
        self.job, self.started, proc = k32.CreateJobObjectW(None, None), time.monotonic(), None
        self.out, self.err, self.readers = [], [], []
        limits = (ctypes.c_uint32 * 36)()  # extended limit information, x64
        limits[4] = 0x2000  # LimitFlags: kill on job close
        try:
            if not self.job or not k32.SetInformationJobObject(
                    self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise OSError("no Job Object")
            proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=0x4 | creationflags)  # CREATE_SUSPENDED
            handle = int(proc._handle)
            if not k32.AssignProcessToJobObject(self.job, handle):
                raise OSError(f"process {proc.pid} could not join its Job Object")
        except BaseException:
            try:
                if proc:
                    try:
                        proc.kill()
                        proc.wait(max(0, min(5, deadline - time.monotonic())))
                    except (OSError, subprocess.TimeoutExpired):
                        Tree.lost.append(proc)  # retry by handle in final cleanup
            finally:
                if self.job:
                    k32.CloseHandle(self.job)
            raise
        self.proc = proc
        Tree.live.add(self)
        if ntdll.NtResumeProcess(handle):
            raise OSError(f"process {proc.pid} could not be resumed, surviving PIDs {self.end(deadline)}")
        self.readers = [threading.Thread(target=self._drain, args=pair, daemon=True)
            for pair in ((proc.stdout, self.out), (proc.stderr, self.err))]
        for reader in self.readers:
            reader.start()

    @staticmethod
    def _drain(pipe, sink):
        for line in iter(pipe.readline, b""):
            sink.append(line)

    def text(self, codec="utf-8"):
        return b"".join(self.out).decode(codec, "replace"), b"".join(self.err).decode(codec, "replace")

    def pids(self):
        info = (ctypes.c_size_t * 65)()  # x64: two DWORD counts (assigned, listed), then the ids
        if not k32.QueryInformationJobObject(self.job, 3, ctypes.byref(info), ctypes.sizeof(info), None):
            return [self.proc.pid]  # unknown counts as alive
        return list(info[1:1 + (info[0] >> 32)])

    def end(self, deadline):
        if self not in Tree.live:
            return []
        if self.pids():
            k32.TerminateJobObject(self.job, 1)
        limit = min(deadline, time.monotonic() + 10)
        while (left := self.pids()) and time.monotonic() < limit:
            time.sleep(max(0, min(0.05, limit - time.monotonic())))
        if not left:
            try:
                self.proc.wait(max(0, min(2, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                left = [self.proc.pid]
        for reader in self.readers:
            reader.join(max(0, min(2, deadline - time.monotonic())))
        if not left:
            k32.CloseHandle(self.job)
            Tree.live.discard(self)
        return left


def cleanup(r):
    survivors, errors = [], []
    for tree in list(Tree.live):
        try:
            survivors += r.stop(tree, "cleanup")[2]
        except Exception as exc:
            errors.append(f"PID {tree.proc.pid}: {exc!r}")
            survivors.extend(tree.pids())
    for proc in Tree.lost[:]:
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(max(0, min(5, r.outer - time.monotonic())))
            Tree.lost.remove(proc)
        except (OSError, subprocess.TimeoutExpired) as exc:
            survivors.append(proc.pid)
            errors.append(f"PID {proc.pid}: {exc!r}")
    return survivors, errors


class Blocked(Exception):
    pass


class OverTime(Exception):
    pass


def since(start):
    return round(time.monotonic() - start, 2)


def complete(reply):
    coverage = reply.get("data.coverage") or {}
    return (reply["exit"] == 0 and reply["status"] == "OK" and coverage.get("completed") == ["evidence"]
        and coverage.get("missing") == [])


def answer(reply):
    return f"exit {reply['exit']} {reply['status']} {reply['code']} {reply['says'][:200]}"


ORIGIN = ("root_id", "relative_path", "line_start", "line_end")
PARSER_FP = sha(b"builtin-local: UTF-8 line spans with endings, v1")


def valid_ref(ref, kind):
    width = 64 if kind == "span" else 32
    return (isinstance(ref, dict) and ref.keys() == {"namespace", "kind", "id", "revision"}
        and (ref["namespace"], ref["kind"]) == ("local", kind)
        and isinstance(ref["id"], str) and re.fullmatch(r"[0-9a-f]{%d}" % width, ref["id"])
        and type(ref["revision"]) is int and ref["revision"] > 0)


def evidence(hit):
    anchors, target = hit.get("anchors"), hit.get("target")
    if not isinstance(anchors, list) or len(anchors) != 1 or not valid_ref(target, "span"):
        return
    anchor = anchors[0]
    origin, source = anchor.get("origin") or {}, anchor.get("source")
    root, path, first, last = (origin.get(key) for key in ORIGIN)
    if (root != "documents" or path not in CONTENT or type(first) is not int or type(last) is not int
            or first != last or not valid_ref(source, "source_version")):
        return
    lines = CONTENT[path].splitlines(keepends=True)
    if not 1 <= first <= len(lines):
        return
    raw, start = lines[first - 1], sum(map(len, lines[:first - 1]))
    stored = {"source": source, "start_byte": start, "end_byte": start + len(raw),
        "quote_hash": sha(raw), "parser_fp": PARSER_FP}
    unit = f"{source['id']}-{source['revision']}-{start}"
    if (anchor == {**stored, "origin": dict(zip(ORIGIN, (root, path, first, last)))}
            and type(anchor["start_byte"]) is int and type(anchor["end_byte"]) is int
            and hit.get("unit_id") == unit and target["revision"] == source["revision"]
            and target["id"] == sha(json.dumps([unit, stored], sort_keys=True).encode())):
        return (root, path, first, last, raw.decode().strip()), raw.decode(), stored


def found(reply):
    hits = reply.get("data.hits")
    if not complete(reply) or not isinstance(hits, list):
        return "no complete answer: " + answer(reply)
    return sorted((checked[0] if (checked := evidence(hit)) else "invalid hit evidence" for hit in hits), key=str)


def passage(reply, hit):
    if (reply["exit"] == 0 and reply["status"] == "OK" and (checked := evidence(hit))
            and reply.get("data.ref") == hit["target"] and reply.get("data.anchors") == hit["anchors"]
            and reply.get("data.text") == checked[1]):
        return checked[0][-1]
    return "invalid passage: " + answer(reply)


def grouped(reply, search, expected):
    groups = reply.get("data.groups")
    if (found(search) != expected or not complete(reply) or reply.get("data.omitted_refs") != []
            or not isinstance(groups, list)):
        return "no complete context: " + answer(reply)
    hits = {hit["target"]["id"]: hit for hit in search["data.hits"]}
    seen = []
    for group in groups:
        ref = group.get("canonical_ref") or {}
        hit = hits.get(ref.get("id"), {})
        checked = evidence(hit)
        seen.append(checked[0] if checked and valid_ref(ref, "span") and ref == hit["target"]
            and group.get("evidence") == [checked[2]]
            and group.get("text") == checked[1] else "invalid context group")
    return sorted(seen, key=str)


def traced(reply, hit):
    if not evidence(hit) or reply["exit"] != 0 or reply["status"] != "OK":
        return False
    return (reply.get("data.root"), reply.get("data.origin")) == (hit["target"], hit["anchors"][0]["origin"])


def compare(expect, seen):
    return [key for key, want in expect.items()
        if not (want.search(str(seen.get(key))) if isinstance(want, re.Pattern) else seen.get(key) == want)]


def differ(actual, expected):
    return sorted(name for name in actual.keys() | expected.keys() if actual.get(name) != expected.get(name))


def linked(path):
    return bool(os.lstat(path).st_file_attributes & 0x400)  # reparse point


def walk(folder, prefix=""):
    listed = {}
    for entry in os.scandir(folder):
        path, name = Path(entry.path), prefix + entry.name
        info = os.lstat(path)
        if not linked(path) and stat.S_ISDIR(info.st_mode):
            listed.update(walk(path, name + "/"))
        else:
            listed[name] = path if not linked(path) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else None
    return listed


def hashes(folder):
    if not folder.is_dir() or linked(folder):
        return None
    return {name: sha(path.read_bytes()) if path else "unsafe" for name, path in walk(folder).items()
        if not re.search(r"(?:^|/)(?:\.namespace\.lock(?:\.new)?|\.claims\.lock|[a-f0-9]{64}\.lock|"
            r"(?:capture|publication|lexical(?:-catalogue)?|jobs|lease)\.sqlite3?-shm)$", name)}


GEN = r"projections/[0-9a-f]{64}/"
MANAGED = re.compile(
    rf"(?:capture\.sqlite|publication\.sqlite|projections/(?:lexical-catalogue|lexical)\.sqlite|"
    rf"{GEN}lexical\.sqlite)(?:-wal|-shm|-journal)?|{GEN}(?:wiki\.md|dense\.bin)")


def connects(port):
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def profile_env(profile):
    env = {k: v for k, v in os.environ.items()
        if not k.upper().startswith(("COGNIA_", "PYTHON", "HF_", "TRANSFORMERS_", "VIRTUAL_ENV"))
        and k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    local, roaming, temp = profile / "AppData" / "Local", profile / "AppData" / "Roaming", profile / "Temp"
    for folder in (local, roaming, temp):
        folder.mkdir(parents=True, exist_ok=True)
    env.update(USERPROFILE=str(profile), HOME=str(profile), HOMEDRIVE=profile.drive,
        HOMEPATH=str(profile)[len(profile.drive):], LOCALAPPDATA=str(local), APPDATA=str(roaming),
        TEMP=str(temp), TMP=str(temp), PATH=f"{SCRIPTS};{SYSTEM / 'System32'};{SYSTEM}",
        PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", HF_HOME=str(profile / "hf"),
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="", NO_PROXY="127.0.0.1",
        **dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), "http://127.0.0.1:9"))
    return env


class Run:
    def __init__(self, work, records, deadline, reserve=CLEANUP_SECONDS):
        self.work, self.records, self.outer = work, records, deadline
        self.deadline = deadline - reserve
        self.flags, self.kept, self.events, self.envs = set(), {}, [], {}
        self.step, self.number = "start", 0
        self.p1, self.p2 = work / "p1", work / "p2"
        self.docs = self.p1 / "CogniaKB" / "documents"
        self.webcwd = self.p1 / "webcwd"
        self.web = self.mcp = None
        self.cookie, self.port = "", 0

    def prepare(self):
        self.work.mkdir(parents=True)
        original = profile_env(self.p1)
        self.envs = {"original": original, "bare": dict(original), "manual": profile_env(self.p2),
            "refused": profile_env(self.work / "p3")}

    def left(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise OverTime("run deadline passed")
        return min(left, STEP_SECONDS)

    def record(self, label, text, **facts):
        self.number += 1
        name = f"{self.number:03}-{self.step}.txt"
        line = json.dumps(facts, ensure_ascii=False, default=str)
        with self.change("open", self.records / "raw" / name, "x", encoding="utf-8") as stream:
            stream.write(f"{label}\n{line}\n{text}")
        self.events.append({"what": label, **facts, "record": name})

    def change(self, operation, path, *args, **kwargs):
        return getattr(path, operation)(*args, **kwargs)

    def launch(self, argv, label, env, cwd=None):
        start = time.monotonic()
        facts = {"argv": argv, "selector": env.get("COGNIA_HOME")}
        try:
            self.left()
            tree = Tree(argv, env, cwd or env["USERPROFILE"], self.outer,
                getattr(self, "creationflags", 0))
        except (OSError, OverTime) as exc:
            self.record(label + " launch", str(exc), **facts, exit=None, seconds=since(start))
            raise
        self.record(label + " launch", "", **facts, pid=tree.proc.pid, exit=tree.proc.poll(), seconds=since(start))
        return tree

    def stop(self, tree, label, codec="utf-8", **facts):
        survivors = tree.end(self.outer)
        out, err = tree.text(codec)
        facts.update(argv=tree.proc.args, exit=tree.proc.poll(), seconds=since(tree.started))
        self.record(label, f"--- stdout\n{out}\n--- stderr\n{err}", **facts,
            **({"survivors": survivors} if survivors else {}))
        return out, err, survivors

    def execute(self, argv, label, env, cwd=None, codec="utf-8", limit=STEP_SECONDS):
        until, code, timed_out = min(self.deadline, time.monotonic() + limit), None, False
        tree = self.launch(argv, label, env, cwd)
        try:
            tree.proc.stdin.close()
            code = tree.proc.wait(max(0, until - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            out, err, _ = self.stop(tree, label, codec, timed_out=timed_out, limit=limit)
        if time.monotonic() >= self.deadline or code is None and limit >= STEP_SECONDS:
            raise OverTime(label)
        return code, out, err

    def rel(self, value):
        if isinstance(value, dict):
            return {key: self.rel(item) for key, item in value.items()}
        if isinstance(value, str) and os.path.isabs(value):
            try:
                return Path(value).relative_to(self.work).as_posix()
            except ValueError:
                return value
        return value

    def envelope(self, code, out, err):
        seen = {"exit": code, "status": None, "code": None, "says": (err or out).strip(), "out": out, "warnings": []}
        try:
            body = json.loads(out.strip().splitlines()[-1])
            error = body.get("error") or {}
            seen.update(status=body["status"], code=error.get("code"), says=error.get("safe_message", ""),
                warnings=body.get("warnings") or [])
            seen.update({f"data.{k}": self.rel(v) for k, v in (body.get("data") or {}).items()})
        except (ValueError, LookupError, AttributeError, TypeError):
            pass
        return seen

    def kb(self, *words, env="original"):
        return self.envelope(*self.execute([COGNIA, "kb", *words], "kb " + words[0], self.envs[env]))

    def on_span(self, verb, span, *more, env="original"):
        return self.kb(verb, span["id"], *more, "--revision", str(span["revision"]), env=env)

    def line(self, text, env="original"):
        return self.envelope(*self.execute(f'"{CMD}" /d /s /c "{text}"', text, self.envs[env]))

    def set_line(self, text, env):
        code, out, _ = self.execute(f'"{CMD}" /d /u /s /c "{text}&& set COGNIA_HOME"', text, self.envs[env],
            codec="utf-16-le")
        match = re.search(r"(?m)^COGNIA_HOME=(.*?)\r?$", out)
        return code, match.group(1) if match else ""

    def use(self, name, base, home):
        self.envs[name] = {**self.envs[base], "COGNIA_HOME": home}

    def wait(self, tree, ready, limit=60):
        end = time.monotonic() + min(limit, self.left())
        while time.monotonic() < end and tree.proc.poll() is None:
            if (value := ready()) is not None:
                return value
            time.sleep(max(0, min(0.1, end - time.monotonic())))
        return ready()


def commit(r):
    seen = {}
    for key, args in (("head", ["rev-parse", "HEAD"]), ("dirty", ["status", "--porcelain", "--", "src", "README.md"])):
        code, out, err = r.execute(["git", "--no-optional-locks", "-C", str(REPO), *args], "git " + " ".join(args),
            dict(os.environ), cwd=r.work)
        seen[key] = out.strip() if code == 0 else f"git failed: {err}"
    return seen


PROBE = """
import json, sys
from pathlib import Path
import cognia
from cognia.application import kb_setup, private_folders
from cognia.storage import namespace
print(json.dumps({"home": str(Path.home()), "registry": str(namespace._REGISTRY),
                  "config": str(kb_setup.service_config_path()), "package": str(Path(cognia.__file__).parent),
                  "problem": str(private_folders.problem(Path.home()))}))
"""


def python(code, *args):
    return [PYTHON, "-I", "-B", "-X", "utf8", "-c", code, *args]


def isolation(r):
    code, out, err = r.execute(python(PROBE), "isolation probe", r.envs["original"])
    if code != 0:
        return {"package": f"probe failed: {err[-800:]}"}
    info = json.loads(out)
    return r.rel(info) | {"package": info["package"].lower()}


def readme(r, repo=None, executable=None):
    text = ((repo or REPO) / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"(?ms)^```(\w*)\n(.*?)^```", text)
    written = [l.strip() for kind, block in blocks if kind != "json" for l in block.splitlines() if l.strip()]
    entries = [json.loads(block) for kind, block in blocks if kind == "json"]
    matched = entries == [{"mcpServers": {"cognia": MCP_ENTRY}}]
    if matched:
        entry = entries[0]["mcpServers"]["cognia"]
        substitutions = {MCP_ENTRY["command"]: executable or COGNIA, MCP_ENTRY["args"][1]: str(r.docs.parent / "service")}
        r.kept["mcp"] = [substitutions.get(arg, arg) for arg in [entry["command"], *entry["args"]]]
    return {"ordered": written == [line for step in STEPS for line in DOC.get(step.id, ())], "help": L_HELP in text,
        "mcp": matched}


def setup(r):
    seen = r.line(DOC["B01"][0])
    r.kept["next"] = seen.get("data.next") or []
    seen["folders"] = all((r.p1 / "CogniaKB" / n).is_dir() for n in ("service", "documents"))
    return seen


def readme_search(text, env="original"):
    def do(r):
        reply = r.line(text, env=env)
        return {**reply, "hits": found(reply)}
    return do


FTS = readme_search(DOC["H04"][0], "manual")


def readme_set(text, env, base):
    def do(r):
        code, home = r.set_line(text, base)
        r.use(env, base, home)
        return {"exit": code, "home": r.rel(home), "folder": Path(home).is_dir()}
    return do


def content(path):
    return path.read_bytes() if path.is_file() else None


def sample_note(r):
    seen = r.line(DOC["B03"][0])
    seen["bytes"] = content(r.docs / "notes.txt")
    return seen


def help_text(r):
    seen = r.line(L_HELP)
    r.kept["help"] = seen["out"]
    return {**seen, "lists_setup": "setup" in seen["out"]}


def printed_set(r, lines):
    first = lines[0] if lines else ""
    match = re.fullmatch(r'set "COGNIA_HOME=([^"&|<>^]+)"|set COGNIA_HOME=([^"&|<>^]+)', first)
    home = (match.group(1) or match.group(2)) if match else ""
    r.record("printed line", first)
    return {"cmd_set": bool(match), "home": r.rel(home) if home else first[:200]}


NEXT_COMMANDS = ["cognia kb ingest --root-id documents --relative-path notes.txt --idempotency-key first", SEARCH]


def next_commands(r):
    printed = [l for l in r.kept["next"] if l.startswith("cognia ")]
    known = printed == NEXT_COMMANDS
    return {"known": known, "printed": printed,
        "exits": [r.kb(*command.split()[2:])["exit"] for command in NEXT_COMMANDS] if known else []}


def second_setup(r):
    before = inventory(r, USED)
    seen = r.line(DOC["B01"][0])
    seen["unchanged"] = inventory(r, USED) == before
    seen["names_next"] = [l for l in seen.get("data.next") or [] if l.startswith("cognia ")] == NEXT_COMMANDS
    return seen


def occupy(r):
    (r.p1 / "occupied").mkdir()
    (r.p1 / "occupied" / "keep.txt").write_bytes(b"keep me\n")


def put(r, name, data):
    path = r.docs / name
    r.change("mkdir", path.parent, parents=True, exist_ok=True)
    r.change("write_bytes", path, data)


def fixtures(r):
    for name, data in FIXTURES.items():
        put(r, name, data)
    return {"written": len(FIXTURES)}


def folder_ingest(r):
    r.kept["ingest"] = seen = r.line(DOC["B04"][0])
    files = seen.get("data.files")
    if not isinstance(files, list):
        return seen
    rows = {row["path"]: row["status"] + (f":{row['reason']}" if "reason" in row else "")
        for row in files}
    seen.update(rows=rows, exact_rows=list(rows) == sorted(rows) and len(rows) == len(files)
        and all(row.keys() == ({"path", "status", "reason"} if row["status"] == "skipped"
            else {"path", "status"}) for row in files), skipped={
        k: v for k, v in rows.items() if v.startswith("skipped")})
    return seen


def answers(questions, env="original", trace=False):
    def do(r):
        seen = {query: found(r.kb("search", query, env=env)) for query in questions}
        if trace:
            hit = r.kept.get("walrus")
            seen["removed source"] = bool(hit and traced(r.on_span("trace", hit["target"],
                "--kind", "span", env=env), hit))
        return seen
    return do


def open_source(query):
    def do(r):
        reply = r.kb("search", query)
        seen = {"hits": found(reply)}
        if seen["hits"] == FIRST[query]:
            hit = reply["data.hits"][0]
            seen["text"] = passage(r.on_span("read", hit["target"]), hit)
            seen["trace"] = traced(r.on_span("trace", hit["target"], "--kind", "span"), hit)
        return seen
    return do


CONTEXT_QUERY = "festival dusk"


def context(r):
    search = r.kb("search", CONTEXT_QUERY)
    return {"groups": grouped(r.kb("context", CONTEXT_QUERY), search, at(LANTERN))}


def single_ingest(name, key):
    return ["ingest", "--root-id", "documents", "--relative-path", name, "--idempotency-key", key]


def add_single(r):
    put(r, ADDED, ADDED_BYTES)
    seen = r.kb(*single_ingest(ADDED.replace("/", "\\"), "c07"))
    r.kept["job"] = seen.get("data.job_id")
    seen["job"] = bool(r.kept["job"])
    return seen


def cp949(r):
    reply = r.kb(*single_ingest(CP949, "c09"))
    return {**reply, "warned": [(w.get("code"), w.get("safe_message")) for w in reply["warnings"]],
        "hits": found(r.kb("search", "석탄"))}


def changed_ingest(r):
    put(r, "to-edit.txt", EDITED)
    r.change("rename", r.docs / "to-rename.txt", r.docs / RENAMED)
    r.change("unlink", r.docs / "to-delete.txt")
    return folder_ingest(r)


def deleted_hit(r):
    reply = r.kb("search", "walrus")
    hits = reply.get("data.hits") or []
    source = (hits[0].get("anchors") or [{}])[0].get("source") if hits else None
    if found(reply) == at("to-delete.txt"):
        r.kept["walrus"] = hits[0]
    warned = bool(source) and any(w.get("code") == "SOURCE_FILE_MISSING" and w.get("ref") == source["id"]
        for w in reply["warnings"])
    return {"exit": reply["exit"], "status": reply["status"], "hits": found(reply), "warned": warned}


def remove_old(r):
    replies = [r.kb("remove", "--root-id", "documents", "--relative-path", n) for n in
        ("to-rename.txt", "to-delete.txt")]
    return {"removed": [x.get("data.removed") for x in replies],
        "walrus": found(r.kb("search", "walrus")), "saffron": found(r.kb("search", "saffron"))}


def help_forms(r):
    seen = r.line("cognia kb help")
    out = seen["out"]
    def commands(help_text):
        help_text = help_text.replace("\r\n", "\n")
        usage = help_text.split("\n\n", 1)[0]
        choices = re.findall(r"\{([^{}]+)\}", usage)
        rows = help_text.partition("\npositional arguments:\n")[2].split("\n\n", 1)[0]
        names = re.findall(r"^ {4}([^\s{}]+)(?: {2,}.*)?$", rows, re.M)
        return (usage.startswith("usage:") and len(choices) == 1
            and [name.strip() for name in choices[0].split(",")] == names
            and sorted(names) == sorted(PUBLIC.split()))
    return {"exit": seen["exit"], "same": out == r.kept["help"],
        "public": commands(out) and commands(r.kept["help"])}


def simple(*words):
    def do(r):
        seen = r.kb(*words)
        seen["fts"] = next((c.get("state") for c in seen.get("data.checks") or [] if c.get("check") == "fts"), None)
        seen["checks"] = [(c.get("check"), c.get("state")) for c in seen.get("data.checks") or []]
        return seen
    return do


def gpu_free(r, scripts=SCRIPTS, base=None):
    if base is None:
        config = (scripts.parent / "pyvenv.cfg").read_text(encoding="utf-8")
        home = re.search(r"(?m)^home\s*=\s*(.+?)\s*$", config)
        base = Path(home.group(1)) if home else None
    # For shell=False and a bare name, CreateProcess searches the application
    # directory, then the caller's current directory, ahead of System32 and PATH.
    # The native lookup from the actual server interpreter is authoritative.
    ahead = (base,) if base else ()
    r.change("mkdir", r.webcwd, exist_ok=True)
    stand_in = r.webcwd / "nvidia-smi.exe"
    # Windows services this system binary through hard links. Only the new
    # private copy is a write target.
    r.change("write_bytes", stand_in, (SYSTEM / "System32" / "where.exe").read_bytes())
    earlier = [folder / stand_in.name for folder in ahead if (folder / stand_in.name).exists()]
    return {"real_first": [str(path.parent) for path in earlier], "base_known": base is not None,
            "first": str(earlier[0] if earlier else stand_in), "stand_in": str(stand_in)}


def get(r, path):
    if transport := getattr(r, "release_http", None):
        return transport(path)
    start, status, body = time.monotonic(), 0, ""
    link = http.client.HTTPConnection("127.0.0.1", r.port, timeout=min(r.left(), 30))
    try:
        link.request("GET", path, headers={"Cookie": r.cookie})
        response = link.getresponse()
        status, body = response.status, response.read().decode("utf-8", "replace")
        return status, body, response.getheader("Set-Cookie") or ""
    except (OSError, http.client.HTTPException) as exc:
        body = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, TimeoutError) and getattr(r, "strict_wait", False):
            raise OverTime(f"GET {path}") from exc
        return 0, body, ""
    finally:
        link.close()
        r.record(f"GET {path}", body, http=status, seconds=since(start))
        r.left()


def serve(port, executable=None):
    return [executable or COGNIA, *DOC["W01"][0].split()[1:], "--port", str(port), "--no-browser"]


def web_env(r):
    return {key: value for key, value in r.envs["original"].items()
            if key.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}


def web_start(r, *, port=None):
    r.port = free_port() if port is None else port
    r.web = r.launch(serve(r.port, getattr(r, "executable", None)), "cognia serve", web_env(r), r.webcwd)
    r.flags.add("web_started")
    listening = bool(r.wait(r.web, lambda: True if connects(r.port) else None))
    out = r.web.text()[0]
    r.left()
    seen = {"listening": listening, "printed": f"Cognia WebUI: http://127.0.0.1:{r.port}/" in out}
    if listening:
        status, body, cookie = get(r, "/")
        r.cookie = cookie.split(";")[0]
        seen.update(home=status, link='href="/knowledge"' in body, knowledge=get(r, "/knowledge")[0])
    return seen


def api(r, name, **params):
    status, body, _ = get(r, f"/api/knowledge/{name}?{urlencode(params, quote_via=quote)}")
    return r.envelope(0 if status == 200 else status, body, "")


WEB = {q: FIRST[q] for q in ("watermark", "festival dusk", "등대를 보수", "harpsichord")}


def web_passage(r):
    search = api(r, "search", q=CONTEXT_QUERY)
    if found(search) != at(LANTERN):
        return {"hits": found(search)}
    hit = search["data.hits"][0]
    span = hit["target"]
    read = api(r, "passage", id=span["id"], revision=span["revision"])
    return {"text": passage(read, hit),
        "groups": grouped(api(r, "context", q=CONTEXT_QUERY, max_tokens=2000), search, at(LANTERN))}


def refused_serve(r, port, label, env):
    code, out, err = r.execute(serve(port), label, env, cwd=r.webcwd, limit=30)
    report = err or out
    alternate = re.search(r'(?m)^(?:\s*->\s*)?cognia(?: --data-root ("[^"]+"|\S+))? serve --port ([0-9]{1,5})\s*$',
        report)
    advice = label == "W04" and bool(re.search(r"(?m)^error BUSY: [^\n]*\. Close it, then retry\.\r?$", report))
    if alternate:
        selector, number = alternate.groups()
        advice |= (1 <= int(number) <= 65535 and int(number) != port and
            (not selector if label == "W05" else bool(selector and
                Path(selector.strip('"')) == r.p1 / "port-check")))
    return {"exit": code, "says": report.strip(), "next": advice}


def port_root(r):
    r.envs["port"] = profile_env(r.work / "port-profile")
    fresh = r.p1 / "port-check"
    fresh.mkdir()
    r.use("port", "port", str(fresh))


def hold_port():
    holder = socket.socket()
    try:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
    except BaseException:
        holder.close()
        raise
    return holder


def port_taken(r):
    with hold_port() as holder:
        port = holder.getsockname()[1]
        seen = refused_serve(r, port, "W05", r.envs["port"])
    bind = rf"error while attempting to bind on address \('127\.0\.0\.1', {port}\)"
    return {**seen, "refused": seen["exit"] == 3 and bool(re.search(bind, seen["says"]))}


def web_stop(r):
    survivors = r.stop(r.web, "web server output, then job terminated")[2]
    r.left()
    return {"survivors": survivors, "closed": not connects(r.port)}


def mcp_open(r):
    env = {k: v for k, v in r.envs["original"].items() if k not in ("PYTHONIOENCODING", "COGNIA_HOME")}
    r.mcp = r.launch(r.kept["mcp"], "cognia kb mcp", env, r.p1)
    r.flags.add("mcp_started")


def ask(r, method, params):
    if transport := getattr(r, "release_mcp", None):
        return transport(method, params)
    r.left()
    r.kept["id"] = number = r.kept.get("id", 0) + 1
    message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
    start, reply = time.monotonic(), None
    try:
        r.mcp.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        r.mcp.proc.stdin.flush()

        def ready():
            for line in list(r.mcp.out):
                try:
                    body = json.loads(line)
                except ValueError:
                    continue
                if isinstance(body, dict) and body.get("id") == number:
                    return body
            return None

        reply = r.wait(r.mcp, ready, 30, **({"label": f"MCP {method}"} if getattr(r, "strict_wait", False) else {}))
    except OSError:
        if getattr(r, "strict_wait", False) and r.mcp.proc.poll() is None:
            raise
    r.record(f"MCP {method}", f">> {json.dumps(message, ensure_ascii=False)}\n<< " + "".join(r.mcp.text()),
        protocol="reply" if reply else "no reply", error=(reply or {}).get("error"), exit=r.mcp.proc.poll(),
        seconds=since(start))
    r.left()
    return reply or {}


def pinned(**params):
    return {**params, "_meta": {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
        "io.modelcontextprotocol/clientCapabilities": {}}}


def mcp_tools(r):
    mcp_open(r)
    ready = False
    try:
        versions = (ask(r, "server/discover", pinned()).get("result") or {}).get("supportedVersions")
        if versions != [PROTOCOL]:
            return {"versions": versions}
        tools = sorted(t.get("name") for t in ask(r, "tools/list", pinned()).get("result", {}).get("tools", []))
        ready = True
        return {"versions": versions, "tools": tools}
    finally:
        if not ready:
            mcp_stop(r)
            r.flags.discard("mcp_started")


def call(r, tool, payload):
    arguments = {"version": "1.0", "request_id": f"user-path-{tool}", "trace_id": "user-path", "namespace": "local",
        "scope_ids": ["local"], "snapshot": "latest", "payload": payload,
        "budget": {"max_items": 200, "max_bytes": 1048576, "max_tokens": 2000, "max_fanout": 8}}
    result = ask(r, "tools/call", pinned(name=tool, arguments=arguments)).get("result") or {}
    return r.envelope(0 if result.get("isError") is False else 1, json.dumps(result.get("structuredContent")), "")


def mcp_search(r):
    reply = call(r, "kb_search", {"query": "festival dusk", "mode": "lexical", "top_k": 10, "views": ["evidence"],
        "strict": False})
    hits = found(reply)
    hit = reply["data.hits"][0] if hits == at(LANTERN) else None
    return {"hits": hits, "text": passage(call(r, "kb_read", {"ref": hit["target"]}), hit) if hit else ""}


def mcp_stop(r):
    code = None
    try:
        r.mcp.proc.stdin.close()
        code = r.mcp.proc.wait(min(r.left(), 20))
        if getattr(r, "strict_wait", False) and r.mcp.pids():
            code = None
    except subprocess.TimeoutExpired as exc:
        if getattr(r, "strict_wait", False):
            raise OverTime("MCP input close") from exc
    finally:
        survivors = r.stop(r.mcp, "MCP input closed", timed_out=code is None)[2]
    r.left()
    return {"exit": code, "survivors": survivors}


def mcp_legacy(r):
    mcp_open(r)
    try:
        reply = ask(r, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "user-path", "version": "1"}})
        return {"initialized": "protocolVersion" in reply.get("result", {}), "says": str(reply.get("error"))}
    finally:
        mcp_stop(r)


CONTAINS = ("Your documents and every captured version, also removed ones still in history. Not encrypted: "
    "anyone who can read this folder can read them.")


def backup(r):
    seen = r.line(DOC["F01"][0])
    bundle = r.p1 / "CogniaBackup"
    files = walk(bundle) if bundle.is_dir() and not linked(bundle) else {}
    manifest = files.pop("cognia-backup.json", None)
    info = json.loads(manifest.read_text(encoding="utf-8")) if manifest else {}
    listed, entry = info.get("files") or [], info.get("entry") or {}
    seen["listed"] = bool(listed) and [f["path"] for f in listed] == sorted(files) and None not in files.values()
    actual = file_records(files)
    seen["manifest"] = seen["listed"] and backup_manifest_matches(info, actual)
    seen["totals"] = (seen.get("data.files"), seen.get("data.bytes")) == (
        len(actual), sum(row["size"] for row in actual.values() if row))
    prefix = "roots/documents/"
    seen["documents_differ"] = document_diff(actual, prefix)
    if seen["manifest"]:
        r.kept["bundle"] = [{**row, "path": row["path"].removeprefix("roots/")} for row in listed]
        r.kept["bundle_entry"] = entry
        seen["captured"] = captured(files.get(prefix + "capture.sqlite"), r.kept.get("walrus"))
    return seen


def backup_manifest_matches(info, actual):
    if not isinstance(info, dict):
        return False
    entry = info.get("entry")
    return (type(info.get("format")) is int and info["format"] == 1
        and isinstance(entry, dict) and entry.get("root_names") == ["documents"]
        and bool(actual) and None not in actual.values() and info.get("files") == list(actual.values()))


def document_diff(records, prefix):
    return differ({name: row["sha256"] if row else "unsafe" for key, row in records.items()
        if key.startswith(prefix) and not MANAGED.fullmatch(name := key[len(prefix):])}, AT_BACKUP)


def file_records(files):
    records = {}
    for name, path in sorted(files.items()):
        if path is None:
            records[name] = None
        else:
            with path.open("rb") as stream:
                records[name] = {"path": name, "size": os.fstat(stream.fileno()).st_size,
                    "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
    return records


def captured(path, removed):
    if path is None or not removed:
        return False
    source = removed["anchors"][0]["source"]
    with sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        rows = db.execute("""
            SELECT s.origin_key, v.source_id, v.revision, r.content FROM source_version v
            JOIN source s USING (source_id, namespace, scope_ids)
            JOIN raw_object r ON r.sha256=v.raw_hash AND r.namespace=v.namespace AND r.scope_ids=v.scope_ids
            WHERE s.origin_kind='path' AND s.root_id='documents' AND s.namespace='local'
                AND s.scope_ids='["local"]' AND s.origin_key IN ('to-edit.txt', 'to-delete.txt')
        """).fetchall()
    edits = [(ref, revision, raw) for name, ref, revision, raw in rows if name == "to-edit.txt"]
    return (("to-delete.txt", source["id"], 1, FIXTURES["to-delete.txt"]) in rows and source["revision"] == 1
        and any(revision == 1 and raw == FIXTURES["to-edit.txt"] and (ref, 2, EDITED) in edits
            for ref, revision, raw in edits))


def restore(r):
    seen = r.line(DOC["F04"][0])
    r.kept["restore_next"] = seen.get("data.next") or []
    root = r.p1 / "CogniaRestored"
    files = walk(root) if root.is_dir() and not linked(root) else {}
    sidecar = files.pop("service/kb-entry.json", None)
    actual = file_records(files)
    seen["documents_differ"] = document_diff(actual, "documents/")
    seen["manifest_copy"] = manifest_copy(actual, sidecar, r.kept["bundle"], r.kept["bundle_entry"])
    return seen


def manifest_copy(actual, sidecar, expected, entry):
    return (list(actual.values()) == expected and sidecar is not None
        and json.loads(sidecar.read_bytes()) == entry)


def rebind(text, env):
    def do(r):
        seen = r.line(text, env=env)
        path = r.p1 / "AppData" / "Local" / "cognia" / "service.toml"
        entries = tomllib.loads(path.read_text(encoding="utf-8")).get("evidence", []) if path.is_file() else []
        seen["configured"] = r.rel(str(Path(r.envs[env]["COGNIA_HOME"]))) in [
            r.rel(str(Path(entry.get("service_root", "")))) for entry in entries]
        return seen
    return do


def rename(r):
    alive = [proc.pid for proc in Tree.lost if proc.poll() is None]
    for tree in list(Tree.live):
        pids = tree.pids()
        if pids:
            alive.extend(pids)
        else:
            r.stop(tree, "completed before move")
    if alive:
        raise Blocked(f"processes still alive: {alive}")
    seen = r.line(DOC["F10"][0], env="restored")
    seen["moved"] = (r.p1 / "CogniaMoved").is_dir() and not (r.p1 / "CogniaRestored").exists()
    return seen


def manual_config(r):
    example = (REPO / "src" / "cognia" / "application" / "service.example.toml").read_text(encoding="utf-8")
    block = re.search(r"(?m)^# \[\[evidence\]\]\n(?:# .*\n)+", example)
    if block:
        text = example.replace(block.group(0), re.sub(r"(?m)^# ", "", block.group(0)))
        folder = r.p2 / "AppData" / "Local" / "cognia"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "service.toml").write_text(text.replace("D:/Cognia", (r.p2 / "Cognia").as_posix()), encoding="utf-8")
    return {"block": bool(block)}


def manual_folders(r):
    root = r.p2 / "Cognia"
    for folder in (root / "service", root / "documents" / "회의 자료"):
        folder.mkdir(parents=True, exist_ok=True)
    (root / "documents" / MANUAL).write_bytes(MANUAL_NOTE)
    code, home = r.set_line(HOME + 'Cognia\\service"', "manual")
    r.use("manual", "manual", home)
    marker = root / "documents" / ".cognia-root"
    r.line(r'echo cognia>"%USERPROFILE%\Cognia\documents\.cognia-root"', env="manual")
    return {"exit": code, "home": r.rel(home), "marker": marker.is_file()}


def manual_ingest(r, key="first"):
    seen = r.line(DOC["H03"][0].replace("key first", "key " + key), env="manual")
    r.kept["manual"] = (seen.get("data.job_id"), seen.get("data.source_ref"))
    job, ref = r.kept["manual"]
    seen["refs"] = bool(valid_ref(ref, "source_version") and isinstance(job, str)
        and job == f"capture-{ref['id']}-{ref['revision']}")
    return seen


def manual_trace(r):
    ref = r.kept["manual"][1]
    substitutions = {"<source_id>": ref["id"], "<revision>": str(ref["revision"])}
    seen = r.kb(*(substitutions.get(arg, arg) for arg in DOC["H06"][0].split()[2:]), env="manual")
    seen["root_is_ref"] = seen.get("data.root") == ref
    return seen


def manual_remove(r):
    seen = r.line(DOC["H07"][0], env="manual")
    seen["hits"] = FTS(r)["hits"]
    seen["kept"] = content(r.p2 / "Cognia" / "documents" / MANUAL) == MANUAL_NOTE
    return seen


Step = namedtuple("Step", "id title expect do needs gives gate kind optional",
    defaults=("", "", (), "product", False))

OK = {"exit": 0, "status": "OK"}
UNSUPPORTED = {"exit": 1, "status": "FAILED", "code": "UNSUPPORTED_CAPABILITY"}
PHRASE = "The lantern festival starts at dusk."
NOTE_HIT = {**OK, "hits": at("notes.txt")}
KEPT = {**AFTER, "removed source": True}

CONFIG, BINDINGS = "p1/AppData/Local/cognia/service.toml", "p1/.cognia"
KB, DOCS = "p1/CogniaKB", "p1/CogniaKB/documents"
USED = (CONFIG, BINDINGS, KB)
MOVED = (*USED, "p1/CogniaMoved", "p1/CogniaRestored")
SETUP_KB = r'cognia kb setup "%USERPROFILE%\\CogniaKB"'
NOT_SET_UP = r"^Knowledge base not set up for data root "
UNSET = ("UNAVAILABLE", NOT_SET_UP, SETUP_KB)
ADD = "cognia kb ingest --root-id "
INGEST = (r'cognia kb ingest --root-id documents(?: --relative-path (?:"notes\.txt"|notes\.txt)'
    r' --idempotency-key (?:<fresh-key>|(?!(?:first|c0[79]|c1[012])\b)[\w-]+))?')
RESTORE = (r'cognia kb restore "(?:%USERPROFILE%\\CogniaBackup|<backup-folder>)" '
    r'"(?:%USERPROFILE%\\CogniaOther|(?:%USERPROFILE%\\)?<new-folder>)"')
LOST = ("moved", "UNAVAILABLE", NOT_SET_UP + r".*CogniaMoved",
    r'cognia kb rebind --from "(?:%USERPROFILE%\\CogniaRestored\\service|<previous-service>)"', MOVED)
REFUSALS = {
    "A01": (SEARCH, "bare", *UNSET, USED),
    "A02": (ADD + "documents", "bare", *UNSET, USED),
    "A03": ('cognia kb backup "%USERPROFILE%\\early-backup"', "bare", *UNSET, (*USED, "p1/early-backup")),
    "L01": ('cognia kb setup "{refused}"', "refused", "INVALID_REQUEST", r"does not have verifiably private permissions\. ",
        SETUP_KB + r" If that folder is already in use, choose another name under %USERPROFILE%\.",
        ("{refused}", "p3")),
    "B10": ('cognia kb setup "%USERPROFILE%\\occupied"', "original", "INVALID_REQUEST", r"^Choose a new folder\.",
        r'cognia kb setup "(?:%USERPROFILE%\\)?(?:CogniaOther|<new-folder>)"',
        (*USED, "p1/occupied")),
    "B11": (SEARCH, "bare", "UNAVAILABLE", NOT_SET_UP,
        r'(?:set "COGNIA_HOME=%USERPROFILE%\\CogniaKB\\service"|'
        r'cognia --data-root "%USERPROFILE%\\CogniaKB\\service" kb search watermark)', USED),
    "C10": (ADD + 'documents --relative-path "회의 자료/없는 파일.txt" --idempotency-key c10', "original", "NOT_FOUND",
        r"^No file at that path under import root 'documents'\. Check spelling and folders\.", INGEST, USED),
    "C11": (ADD + 'documents --relative-path "%USERPROFILE%\\CogniaKB\\documents\\notes.txt" --idempotency-key c11',
        "original", "INVALID_REQUEST",
        r"^Give the path relative to the import root \(for example 회의 자료/notes\.txt\), not a full path\.", INGEST, USED),
    "C12": (ADD + "docs --relative-path notes.txt --idempotency-key c12", "original", "NOT_FOUND",
        r"^Not found\.", INGEST, USED),
    "F02": ('cognia kb restore "%USERPROFILE%\\NoSuchBackup" "%USERPROFILE%\\CogniaOther"', "original",
        "INVALID_REQUEST", r"^Choose plain, separate folders for the knowledge base and backup\.", RESTORE,
        (*USED, "p1/CogniaOther", "p1/CogniaBackup")),
    "F03": ('cognia kb restore "%USERPROFILE%\\CogniaBackup" "%USERPROFILE%\\CogniaKB"', "original",
        "INVALID_REQUEST", r"^Choose an absent or empty destination folder\.", RESTORE, (*USED, "p1/CogniaBackup")),
    "F09": (ADD + "documents --relative-path after-switch.txt --idempotency-key f09", "original", "CONFLICT",
        r"^This folder is not the current knowledge base of this account\.",
        r'cognia kb rebind', (*USED, "p1/CogniaRestored")),
    "F12": (SEARCH, *LOST),
    "F13": ("cognia kb rebind", *LOST),
    "W04": ("cognia serve", "original", None, r"(?m)^error BUSY: Cognia is already running on this data root "
        r"\(another cognia command or cognia web\)\.", True, USED),
    "W05": ("cognia serve", "port", None, None, True, (*USED, "port-profile/AppData/Local/cognia/service.toml",
        "p1/port-check/capture.sqlite", "p1/port-check/publication.sqlite", "p1/port-check/projections",
        "p1/port-check/evidence-receipts")),
}


def inventory(r, kept):
    paths = [r.work / name.replace("{refused}", str(r.records / "refused-kb")) for name in kept]
    if inspect := getattr(r, "refusal_inventory", None):
        return inspect(paths)
    return [sha(p.read_bytes()) if p.is_file() else hashes(p) for p in paths]


def mistake(step, title, needs="", prepare=None, run=None, **more):
    command, env, code, sentence, following, kept = REFUSALS[step]
    want = {"next": following if run else re.compile(
        rf"(?m)(?<![\w-])(?:{following})(?=$|[ \t]*[.\x60'\"\)][ \t]*$)"), "unchanged": True, **more}
    if code:
        want.update(status="FAILED", code=code)
    if sentence:
        want.update(exit=1, says=re.compile(sentence))

    def do(r):
        if prepare:
            prepare(r)
        before = inventory(r, kept)
        seen = run(r) if run else r.line(command.replace("{refused}", str(r.records / "refused-kb")), env=env)
        seen.setdefault("next", seen["says"].replace("/", "\\").replace(str(r.p1), "%USERPROFILE%"))
        seen["unchanged"] = inventory(r, kept) == before
        return seen
    return Step(step, title, want, do, needs)


def set_home(step, title, folder, env, base, needs, gives):
    return Step(step, title, {"exit": 0, "home": folder, "folder": True}, readme_set(DOC[step][0], env, base),
        needs, gives, kind="readme_gap")


def rebound(step, title, folder, env, needs, gives):
    return Step(step, title, {**OK, "data.rebound": True, "data.service_root": folder, "configured": True},
        rebind(DOC[step][0], env), needs, gives)


def without_model(step):
    def do(r):
        for flag, env in (("moved", "moved"), ("restored_home", "restored"), ("home", "original")):
            if flag in r.flags and Path(r.envs[env]["COGNIA_HOME"]).is_dir():
                checked = r.kb("capabilities", env=env)
                if not compare({**OK, "data.service_mode": "evidence_only"}, checked):
                    return r.line(DOC[step][0], env=env)
        raise Blocked("no verified evidence-only selector")
    return do


STEPS = [
    Step("P01", "dev commit", {"head": COMMIT, "dirty": ""}, commit, kind="runner"),
    Step("P02", "isolation",
        {"home": "p1", "registry": "p1/.cognia/namespaces", "config": CONFIG,
            "package": str(REPO / "src" / "cognia").lower(), "problem": "None"}, isolation, kind="runner"),
    Step("P03", "README lines", {"ordered": True, "help": True, "mcp": True}, readme, kind="runner"),
    mistake("A01", "search before setup"),
    mistake("A02", "ingest before setup"),
    mistake("A03", "backup before setup"),
    mistake("L01", "shared folder"),
    Step("B00", "install", {}, None, optional=True),
    Step("B01", "setup", {**OK, "data.service_root": "p1/CogniaKB/service", "data.documents": DOCS, "folders": True},
        setup, gives="setup"),
    set_home("B02", "set home", "p1/CogniaKB/service", "original", "original", "setup", "home"),
    Step("B03", "sample note", {"exit": 0, "bytes": NOTE}, sample_note, "setup", "note", kind="readme_gap"),
    Step("B04", "first ingest", {**OK, "rows": {"notes.txt": "added"}, "exact_rows": True, "data.counts": counts(added=1)},
        folder_ingest, "home note", "ingested", ("exit",)),
    Step("B05", "first search", NOTE_HIT, readme_search(DOC["B05"][0]), "ingested"),
    Step("B06", "help", {"exit": 0, "lists_setup": True}, help_text, gives="help"),
    Step("B07", "printed set line", {"cmd_set": True, "home": "p1/CogniaKB/service"},
        lambda r: printed_set(r, r.kept["next"]), "setup"),
    Step("B08", "printed commands", {"known": True, "exits": [0, 0]}, next_commands, "ingested"),
    Step("B09", "second setup", {**OK, "data.config_written": False, "unchanged": True, "names_next": True},
        second_setup, "home"),
    mistake("B10", "non-empty folder", "setup", prepare=occupy),
    mistake("B11", "window without set", "ingested"),
    Step("C01", "mixed files", {"written": len(FIXTURES)}, fixtures, "setup", "files", kind="runner"),
    Step("C02", "folder ingest", {**OK, "rows": INDEXED | SKIPPED, "exact_rows": True,
        "data.counts": counts(added=7, unchanged=1, skipped=7)},
        folder_ingest, "files ingested", "corpus", ("exit",)),
    Step("C03", "skip reasons", {"skipped": SKIPPED}, lambda r: r.kept["ingest"], "corpus"),
    Step("Q01", "known answers", FIRST, answers(FIRST), "corpus"),
    Step("C04", "English source", {"hits": at(LANTERN), "text": PHRASE, "trace": True},
        open_source("festival dusk"), "corpus"),
    Step("C05", "Korean source",
        {"hits": at(MEETING), "text": "분기 회의에서 등대 보수 예산을 확정했다.", "trace": True},
        open_source("등대를 보수"), "corpus"),
    Step("C06", "context", {"groups": at(LANTERN)}, context, "corpus"),
    Step("C07", "single ingest", {"exit": 0, "job": True}, add_single, "corpus", "added"),
    Step("C08", "job status", {**OK, "data.state": "SUCCEEDED"},
        lambda r: r.kb("job", "status", r.kept["job"]), "added"),
    Step("C09", "single CP949", {"exit": 0, "status": "ACCEPTED", "warned": [("LINES_NOT_SEARCHABLE", f"1 of 1 lines ({len(FIXTURES[CP949])} bytes) are not valid UTF-8 and are not searchable; save the file as UTF-8.")], "hits": []}, cp949, "corpus"),
    mistake("C10", "wrong path", "corpus"),
    mistake("C11", "full path", "corpus"),
    mistake("C12", "wrong root id", "corpus"),
    Step("C13", "edit, rename, delete",
        {**OK, "rows": CHANGED, "exact_rows": True,
            "data.counts": counts(added=1, updated=1, unchanged=6, skipped=7, missing=2)},
        changed_ingest, "corpus", "changed", ("exit",)),
    Step("C14", "both names", {"saffron": sorted(at("to-rename.txt") + at(RENAMED), key=str)},
        answers({"saffron": None}), "changed"),
    Step("C15", "deleted warning", {**OK, "hits": at("to-delete.txt"), "warned": True}, deleted_hit, "changed"),
    Step("C16", "remove old names", {"removed": [True, True], "walrus": [], "saffron": at(RENAMED)},
        remove_old, "changed"),
    Step("D01", "kb help", {"exit": 0, "same": True, "public": True}, help_forms, "help"),
    Step("D02", "doctor", {**OK, "checks": [("fts", "PASS"), ("sqlite_integrity", "PASS")]}, simple("doctor"), "ingested"),
    Step("D03", "capabilities", {**OK, "data.service_mode": "evidence_only"}, simple("capabilities"), "ingested"),
    Step("D04", "reindex", {**OK, "data.failed": [], "data.remaining": 0}, simple("reindex"), "ingested"),
    Step("W00", "no GPU", {"real_first": [], "base_known": True}, gpu_free, gives="gpu_free", kind="runner"),
    Step("W01", "web start", {"listening": True, "printed": True, "home": 200, "link": True, "knowledge": 200},
        web_start, "gpu_free corpus", "web", ("listening", "home")),
    Step("W02", "web search", WEB, lambda r: {q: found(api(r, "search", q=q)) for q in WEB}, "web"),
    Step("W03", "web passage", {"text": PHRASE, "groups": at(LANTERN)}, web_passage, "web"),
    mistake("W04", "second web start", "web",
        run=lambda r: refused_serve(r, r.port, "W04", r.envs["original"])),
    mistake("W05", "port taken", "gpu_free", prepare=port_root, run=port_taken, refused=True),
    Step("W06", "web stop", {"survivors": [], "closed": True}, web_stop, "web_started", kind="runner"),
    Step("M01", "MCP tools", {"versions": [PROTOCOL], "tools": READ_TOOLS}, mcp_tools, "corpus", "mcp", ("versions",)),
    Step("M02", "MCP search, read", {"hits": at(LANTERN), "text": PHRASE}, mcp_search, "mcp"),
    Step("M03", "MCP stop", {"exit": 0, "survivors": []}, mcp_stop, "mcp_started"),
    Step("M04", "MCP old handshake", {"initialized": True}, mcp_legacy, "corpus", optional=True),
    Step("K01", "before backup", KEPT, answers(AFTER, trace=True), "changed"),
    Step("F01", "backup",
        {**OK, "data.contains": CONTAINS, "data.backup": "p1/CogniaBackup", "listed": True, "manifest": True,
            "totals": True, "documents_differ": [], "captured": True},
        backup, "changed", "backup", ("exit", "manifest")),
    mistake("F02", "wrong backup path", "backup"),
    mistake("F03", "restore onto in-use", "backup"),
    Step("F04", "restore elsewhere",
        {**OK, "data.service_root": "p1/CogniaRestored/service",
            "data.import_roots": {"documents": "p1/CogniaRestored/documents"}, "documents_differ": [],
            "manifest_copy": True},
        restore, "backup", "restored_tree", ("exit", "data.service_root", "data.import_roots")),
    Step("F05", "restore lines",
        {"cmd_set": True, "home": "p1/CogniaRestored/service", "then": ["cognia kb rebind"]},
        lambda r: {**printed_set(r, r.kept["restore_next"]), "then": r.kept["restore_next"][1:]}, "restored_tree"),
    set_home("F06", "set restored", "p1/CogniaRestored/service", "restored", "original", "restored_tree",
        "restored_home"),
    rebound("F07", "rebind", "p1/CogniaRestored/service", "restored", "restored_home", "restored"),
    Step("F08", "restored search", NOTE_HIT, readme_search(DOC["F08"][0], "restored"), "restored"),
    Step("R01", "restored answers", KEPT, answers(AFTER, "restored", trace=True), "restored"),
    mistake("F09", "write to old copy", "restored",
        prepare=lambda r: put(r, "after-switch.txt", b"A note written to the old copy.\n")),
    Step("F10", "move", {"exit": 0, "moved": True}, rename, "restored", "renamed", kind="readme_gap"),
    set_home("F11", "set moved", "p1/CogniaMoved/service", "moved", "restored", "renamed", "moved_home"),
    mistake("F12", "search before rebind", "moved_home"),
    mistake("F13", "rebind without --from", "moved_home"),
    rebound("F14", "rebind --from", "p1/CogniaMoved/service", "moved", "moved_home", "moved"),
    Step("F15", "moved search", NOTE_HIT, readme_search(DOC["F15"][0], "moved"), "moved"),
    Step("V01", "moved answers", KEPT, answers(AFTER, "moved", trace=True), "moved"),
    Step("G01", "embed, no profile", UNSUPPORTED, without_model("G01")),
    Step("G02", "meaning, no profile", UNSUPPORTED, without_model("G02")),
    Step("G03", "upgrade", {}, None, optional=True),
    Step("G04", "external drive", {}, None, optional=True),
    Step("H01", "manual config", {"block": True}, manual_config, gives="m_config"),
    Step("H02", "manual folders", {"exit": 0, "home": "p2/Cognia/service", "marker": True},
        manual_folders, "m_config", "m_folders", kind="readme_gap"),
    Step("H03", "manual ingest", {"exit": 0, "refs": True}, manual_ingest, "m_folders", "m_added"),
    Step("H04", "manual search", {"hits": at(MANUAL)}, FTS, "m_added"),
    Step("H05", "manual job", {**OK, "data.state": "SUCCEEDED"},
        lambda r: r.kb(*DOC["H05"][0].split()[2:-1], r.kept["manual"][0], env="manual"), "m_added"),
    Step("H06", "manual trace", {**OK, "root_is_ref": True}, manual_trace, "m_added"),
    Step("H07", "manual remove", {**OK, "data.removed": True, "hits": [], "kept": True}, manual_remove, "m_added",
        "m_removed", ("exit", "data.removed")),
    Step("H08", "removed still traces", {**OK, "root_is_ref": True}, manual_trace, "m_removed"),
    Step("H09", "add again", {"exit": 0, "refs": True}, lambda r: manual_ingest(r, "second"), "m_removed", "m_again"),
    Step("H10", "found again", {"hits": at(MANUAL)}, FTS, "m_again"),
]


def run_step(r, step):
    r.step, r.events, start = step.id, [], time.monotonic()
    missing = [flag for flag in step.needs.split() if flag not in r.flags]
    if not step.id.startswith("P") and "preflight" not in r.flags:
        missing.insert(0, "preflight")
    observed, mismatches = {}, []
    if step.do is None:
        status, observed = "not_run", {"reason": "not part of this run (optional)"}
    elif missing:
        status, observed = "not_run", {"reason": f"needs {', '.join(missing)}"}
    else:
        try:
            r.left()
            seen = step.do(r)
            mismatches = compare(step.expect, seen)
            observed = {k: seen.get(k) for k in step.expect}
            observed.update({k: seen[k] for k in ("exit", "code", "says", "printed") if k in seen})
            status = "pass" if not mismatches else "blocked" if step.id.startswith("P") else "fail"
            if step.gives and not set(step.gate or step.expect) & set(mismatches):
                r.flags.add(step.gives)
        except Blocked as exc:
            status, observed = "blocked", {"reason": str(exc)}
        except OverTime as exc:
            status, observed = "over_time", {"reason": str(exc)}
        except Exception as exc:
            status, observed = "runner_error", {"reason": repr(exc)}
    return {"id": step.id, "title": step.title, "status": status, "kind": step.kind,
        "optional": step.optional, "expected": step.expect, "observed": observed, "mismatches": mismatches,
        "seconds": since(start), "commands": r.events}


def location_problem(r, work=None):
    code = ("import sys\nfrom pathlib import Path\nfrom cognia.application import private_folders as p\n"
        "print(p.problem(Path(sys.argv[1]), allow_missing=True))")
    try:
        status, out, err = r.execute(python(code, str(work or r.work)), "location check",
            {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            cwd=str(SYSTEM), limit=60)
    except (OSError, OverTime) as exc:
        return repr(exc)
    if status is None:
        return "location check timed out"
    if Tree.live or Tree.lost:
        return "location check left a process"
    result = out.strip()
    return None if status == 0 and result == "None" else result or err.strip()[-600:] or f"exit {status}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", help="existing private internal parent for release checks, or a new folder for the default run")
    parser.add_argument("--release-phase", choices=("install", "upgrade"))
    parser.add_argument("--start-only", action="store_true", help="rehearse release startup without installing Cognia")
    for name in ("repo", "candidate", "minor", "python", "baseline", "wheelhouse"):
        parser.add_argument("--" + name)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.release_phase:
        sys.dont_write_bytecode = True  # Admission precedes runner-owned writes.
        spec = importlib.util.spec_from_file_location("release_runner", Path(__file__).with_name("release_runner.py"))
        release = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = release
        sys.modules["user_path"] = sys.modules[__name__]
        spec.loader.exec_module(release)
        return release.main(args)
    if args.start_only or any(value is not None for key, value in vars(args).items()
                              if key not in ("work", "release_phase", "start_only")):
        print("Release options require --release-phase.")
        return 3
    if WORKSPACE == HERE or not (REPO / "README.md").is_file():
        print("Default user path requires the workspace Cognia checkout.")
        return 3
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = Path(os.path.abspath(args.work or Path.home() / f"cognia-user-path-{stamp}"))
    start = time.monotonic()
    records = RECORDS / stamp
    (records / "raw").mkdir(parents=True)
    r = Run(work, records, start + RUN_SECONDS)
    rows, aborted, problem = [], "", None
    try:
        with (records / "results.jsonl").open("x", encoding="utf-8") as stream:
            r.step = "P00"
            problem = "work folder already exists" if work.exists() else location_problem(r)
            stream.write(json.dumps({"id": "P00", "title": "work location", "kind": "runner",
                "status": "pass" if problem is None else "blocked", "expected": {"problem": None},
                "observed": {"problem": problem}, "seconds": since(start), "commands": r.events},
                ensure_ascii=False) + "\n")
            stream.flush()
            if problem is None:
                r.prepare()
            for step in STEPS if problem is None else ():
                row = run_step(r, step)
                rows.append(row)
                stream.write(json.dumps(row, ensure_ascii=False, default=lambda v: getattr(v, "pattern", repr(v)))
                    + "\n")
                stream.flush()
                print(f"{row['status']:12} {row['id']} {row['title']}", flush=True)
                if step.id == "P03" and all(x["status"] == "pass" for x in rows):
                    r.flags.add("preflight")
    except (Exception, KeyboardInterrupt) as exc:
        aborted = repr(exc)
    finally:
        survivors, errors = cleanup(r)
    states = "pass fail not_run blocked over_time runner_error".split()
    required = [x for x in rows if not x["optional"]]
    incomplete = [x for x in required if x["status"] in states[2:]]
    failed = [x for x in required if x["status"] == "fail"]
    code = 1 if survivors or errors else 3 if problem is not None else (
        2 if aborted or incomplete or len(rows) < len(STEPS) else int(bool(failed)))
    lines = [f"{('PASS', 'FAIL', 'INCOMPLETE', 'NOT STARTED')[code]}: installed product, install not shown",
        f"commit {COMMIT}; {round(since(start))} s; work {work}; records {records}",
        "  ".join(f"{s}={sum(x['status'] == s for x in rows)}" for s in states)]
    if aborted:
        lines.append(f"run stopped early: {aborted}")
    if problem is not None:
        lines.append(f"{problem}. Give --work a new folder under a private parent.")
    if survivors or errors:
        lines.append(f"FAIL cleanup: still alive {survivors}; errors {errors}")
    for x in rows:
        if x["status"] != "pass":
            label = "diagnostic" if x["optional"] and x["status"] == "fail" else x["status"]
            why = x["observed"].get("reason") or ", ".join(x["mismatches"])
            lines.append(f"{label} [{x['kind']}] {x['id']} {x['title']}: {why}")
    (records / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
