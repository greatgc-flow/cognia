"""Windows release runner for source install and upgrade checks."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import importlib.util
import http.client
import json
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import tomllib
from uuid import uuid4
import zipfile

import user_path as path_run

Blocked = path_run.Blocked
OverTime = path_run.OverTime
SYSTEM = path_run.SYSTEM
BASELINES = {"acc0569": 6, "6ed7e60": 7}
MINORS = {"3.12", "3.13", "3.14"}
MEMBER = Path("src/cognia/storage/publish.py")
MARKER = ".release-check-owner"
DEADLINES = {"install": 15 * 60, "upgrade": 18 * 60}
START_SECONDS = 60
OUTSIDE_SCOPE = ("G04", "E1", "E2", "E3a", "E3b", "E4")
class ProductFailure(Exception):
    """The check ran against its subject and the observed result missed its oracle."""

    def __init__(self, expected, observed):
        super().__init__(str(observed))
        self.expected, self.observed = expected, observed



class BoundaryError(RuntimeError):
    """A runner invariant failed. Stop launching product children."""


class Inconclusive(Exception):
    """The observed refusal does not establish its cause."""



def require(expected, observed):
    if expected != observed:
        raise ProductFailure(expected, observed)
    return observed



def outcome(rows, *, stopped=False, cleanup=([], [])):
    if any(cleanup):
        return 1
    if stopped:
        return 3
    statuses = {row["status"] for row in rows if row["status"] != "not_in_scope"}
    if not statuses or statuses - {"pass", "fail"}:
        return 2
    return int("fail" in statuses)



def safe_path(value, *, exists=None, folder=True, parent=False, allow_hardlinks=False):
    path = Path(value)
    if (not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:\\", path.anchor)
            or any(part in (".", "..") or re.search(r'[%!&|<>"^:\x00-\x1f]', part)
                   or part.endswith((" ", ".")) or re.fullmatch(
                       r"(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?",
                       part) for part in path.parts[1:])):
        raise Blocked("use an absolute, plain local Windows path")
    if not parent and path == Path(path.anchor):
        raise Blocked("a volume root is forbidden")
    info = None
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            info = None
            break
        if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or stat.S_ISLNK(info.st_mode)):
            raise Blocked(f"reparse point: {part}")
        if part != path and not stat.S_ISDIR(info.st_mode):
            raise Blocked(f"non-directory ancestor: {part}")
    if info is not None and not (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)):
        raise Blocked(f"unexpected path type: {path}")
    if not allow_hardlinks and info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise Blocked(f"hard-linked file: {path}")
    if exists is not None and (info is not None) != exists:
        raise Blocked(f"expected {'existing' if exists else 'new'} path: {path}")
    return path


def installed_executable(value):
    path = safe_path(value, exists=True, folder=False, allow_hardlinks=True)
    if path.suffix.lower() != ".exe":
        raise Blocked(f"expected an installed executable: {path}")
    return path



def overlaps(left, right):
    return any(a.is_relative_to(b) or b.is_relative_to(a)
               for a, b in ((left, right), (left.resolve(), right.resolve())))



def disjoint(path, protected):
    for other in protected:
        if overlaps(path, other):
            raise Blocked(f"overlapping roots: {path} and {other}")



def add_owned(path, token):
    safe_path(path.parent, exists=True, parent=True)
    safe_path(path, exists=False)
    path.mkdir()
    marker = path / MARKER
    try:
        with marker.open("x", encoding="ascii") as stream:
            stream.write(token)
    except BaseException:
        safe_path(marker, folder=False).unlink(missing_ok=True)
        path.rmdir()
        raise
    return path



def check_owned(path, token):
    safe_path(path, exists=True)
    if path.resolve(strict=True) != path or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise BoundaryError(f"invalid owned root: {path}")
    marker = safe_path(path / MARKER, exists=True, folder=False)
    if marker.read_text(encoding="ascii") != token:
        raise BoundaryError(f"wrong ownership marker: {path}")
    return path



def qualified(root, token, path, *, folder=True):
    try:
        check_owned(root, token)
        path = Path(path)
        if not path.is_relative_to(root) or path == root / MARKER:
            raise BoundaryError(f"path outside writable fixture: {path}")
        path = safe_path(path, folder=folder)
        if path.resolve() != path:
            raise BoundaryError(f"resolved path differs: {path}")
        return path
    except Blocked as exc:
        raise BoundaryError(str(exc)) from exc



def write_json(path, data, change=None):
    with (change or (lambda op, target, *a, **kw: target.open(*a, **kw)))(
            "open", path, "x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, default=str)
        stream.write("\n")



def basic_env():
    return {
        "SystemRoot": str(SYSTEM), "WINDIR": str(SYSTEM), "SystemDrive": SYSTEM.drive,
        "ComSpec": str(path_run.CMD), "PATH": f"{SYSTEM / 'System32'};{SYSTEM}",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD", "NoDefaultCurrentDirectoryInExePath": "1",
    }



def child_env(profile, scripts=None, *, change=None):
    env = basic_env()
    local, roaming, temp = (profile / item for item in ("AppData/Local", "AppData/Roaming", "Temp"))
    for folder in (local, roaming, temp):
        if change:
            change("mkdir", folder, parents=True, exist_ok=True)
        safe_path(folder, exists=True)
    env.update(USERPROFILE=str(profile), HOME=str(profile), HOMEDRIVE=profile.drive,
               HOMEPATH=str(profile)[len(profile.drive):], LOCALAPPDATA=str(local), APPDATA=str(roaming),
               TEMP=str(temp), TMP=str(temp), PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               HF_HOME=str(profile / "hf"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="",
               NO_PROXY="127.0.0.1", HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9",
               ALL_PROXY="http://127.0.0.1:9", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_SYSTEM="NUL", GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
    if scripts:
        env["PATH"] = f"{scripts};{env['PATH']}"
    return env



def python_command(args):
    if args.python:
        exe = installed_executable(args.python)
        reject_venv(exe)
        argv = [str(exe)]
    else:
        launcher = shutil.which("py.exe")
        if not launcher:
            raise Blocked("Windows Python launcher unavailable")
        argv = [str(installed_executable(Path(launcher).absolute())), f"-{args.minor}"]
    return argv


def interpreter(args, execute):
    argv = python_command(args)
    code, out, err = execute([*argv, "-I", "-S", "-B", "-X", "utf8", "-c",
        "import sys; print(sys.implementation.name, sys.version.split()[0]); print(sys._base_executable)"])
    version_line, _, base = out.strip().partition("\n")
    version = re.fullmatch(r"(\w+) (\d+\.\d+)\.[^\s]+", version_line.rstrip())
    if code and (args.python or not re.search(r"no suitable|not installed|no installed", err + out, re.I)):
        raise BoundaryError(f"Python version probe exited {code}: {err.strip()}")
    if code or version and version.groups() != ("cpython", args.minor):
        raise Blocked(f"CPython {args.minor} required; launcher reported {out.strip() or err.strip()}")
    if not version:
        raise BoundaryError(f"unrecognized Python version probe output: {out.strip()}")
    if not base.strip():
        raise BoundaryError("Python version probe omitted its base executable")
    runtime = installed_executable(base.strip())
    if not str(runtime).isascii() or not str(Path(argv[0])).isascii():
        raise Blocked("Release checks require ASCII-only work, repository, and interpreter paths.")
    reject_venv(runtime)
    if args.python and runtime != Path(argv[0]):
        raise Blocked("selected Python is a shim for another runtime")
    return argv, {"version": version_line.rstrip(), "readme_launcher": not bool(args.python),
                  "runtime": str(runtime)}



def reject_venv(exe):
    if exe.suffix.lower() != ".exe" or exe.parent.name.lower() == "scripts" or any(
            (parent / "pyvenv.cfg").exists() for parent in exe.parents):
        raise Blocked("select a base Python runtime outside a virtual environment")
    active = os.environ.get("VIRTUAL_ENV")
    if active and exe.is_relative_to(Path(active).resolve()):
        raise Blocked("selected interpreter belongs to the active virtual environment")
    if sys.prefix != sys.base_prefix and exe.is_relative_to(Path(sys.prefix).resolve()):
        raise Blocked("selected interpreter belongs to the runner virtual environment")



def absolute_env_paths():
    keys = ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "COGNIA_HOME",
            "COGNIA_SERVICE_CONFIG", "VIRTUAL_ENV")
    return [Path(os.environ[key]) for key in keys if os.environ.get(key) and Path(os.environ[key]).is_absolute()]



def private_parent(parent):
    """Read the owner and DACL without starting a process or writing a profile."""
    ptr = ctypes.c_void_p
    out = ctypes.POINTER(ptr)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ptr]
    kernel.LocalFree.restype = ptr
    adv.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ptr, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    adv.ConvertSidToStringSidW.argtypes = [ptr, ctypes.POINTER(wintypes.LPWSTR)]
    adv.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, out, out, out, out, out,
    ]
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.IsValidAcl.argtypes = [ptr]
    adv.GetAce.argtypes = [ptr, wintypes.DWORD, out]

    def refuse(reason):
        raise Blocked(f"cannot admit private internal parent {parent}: {reason}")

    def sid(address):
        value = wintypes.LPWSTR()
        if not address or not adv.ConvertSidToStringSidW(address, ctypes.byref(value)):
            refuse("cannot read SID")
        try:
            return value.value
        finally:
            kernel.LocalFree(value)

    # GetCurrentProcessToken pseudo-handle, TokenUser.
    user = ctypes.create_string_buffer(128)
    size = wintypes.DWORD()
    if not adv.GetTokenInformation(wintypes.HANDLE(-4), 1, user, len(user), ctypes.byref(size)):
        refuse(f"cannot read process user: WinError {ctypes.get_last_error()}")
    trusted = {sid(ptr.from_buffer(user).value), "S-1-5-18", "S-1-5-32-544",
               "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"}
    for path in (parent, *parent.parents):
        owner, acl, descriptor = ptr(), ptr(), ptr()
        # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        status = adv.GetNamedSecurityInfoW(str(path), 1, 5, ctypes.byref(owner), None,
                                          ctypes.byref(acl), None, ctypes.byref(descriptor))
        try:
            if status:
                refuse(f"cannot read ACL at {path}: WinError {status}")
            if sid(owner.value) not in trusted:
                refuse(f"untrusted owner at {path}")
            if not acl.value or not adv.IsValidAcl(acl):
                refuse(f"missing or invalid DACL at {path}")
            ancestor = path != parent
            allowed = 0xA01200A9 | (0x06 if ancestor else 0)
            count = wintypes.WORD.from_address(acl.value + 4).value
            for index in range(count):
                ace = ptr()
                if not adv.GetAce(acl, index, ctypes.byref(ace)) or not ace.value:
                    refuse(f"cannot read ACE at {path}")
                kind, flags = (ctypes.c_ubyte * 2).from_address(ace.value)
                length = wintypes.WORD.from_address(ace.value + 2).value
                if kind == 1:  # ACCESS_DENIED_ACE_TYPE
                    continue
                if kind != 0 or length < 16:
                    refuse(f"unsupported ACE at {path}")
                principal = sid(ace.value + 8)
                if principal in trusted or principal == "S-1-3-4" or (flags & 8 and
                        (ancestor or principal == "S-1-3-0")):
                    continue
                if wintypes.DWORD.from_address(ace.value + 4).value & ~allowed:
                    refuse(f"access granted to an untrusted principal at {path}")
        finally:
            if descriptor.value:
                kernel.LocalFree(descriptor)



def version_probe(venv):
    return venv / "Scripts" / "python.exe"



def installed_member(venv):
    return venv / "Lib" / "site-packages" / MEMBER.relative_to("src")



def fingerprint(venv):
    path = safe_path(installed_member(venv), exists=True, folder=False)
    if not path.resolve(strict=True).is_relative_to(venv.resolve(strict=True)):
        raise BoundaryError("installed wheel member escapes the venv")
    return path_run.sha(path.read_bytes())



def git_command(git, repo, *args):
    return [git, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL",
            "-C", str(repo), *args]



def git_state(git, repo, execute):
    state = {}
    for key, args in (
        ("top", ("rev-parse", "--show-toplevel")),
        ("head", ("rev-parse", "HEAD")),
        ("tracked", ("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all")),
    ):
        code, out, err = execute(git_command(git, repo, *args))
        if code:
            raise Blocked(f"Git checkout check failed: {err.strip()}")
        state[key] = out.strip()
    return state



def pinned_commit(state, repo, candidate):
    if Path(state["top"]) != repo or state["head"] != candidate or state["tracked"]:
        raise Blocked("repository root, clean tracked status or frozen HEAD does not match the candidate")



PROBE = """
import importlib.metadata, json, shutil, sqlite3, sys
from pathlib import Path
import cognia
from cognia.application import policy_config
from cognia.storage import namespace
action = sys.argv[1]
result = dict(python=sys.executable, prefix=sys.prefix, version=sys.version.split()[0],
              pip=importlib.metadata.version('pip'), sqlite=sqlite3.sqlite_version,
              distribution=importlib.metadata.version('cognia'), launcher=shutil.which('cognia'),
              module=cognia.__file__, home=str(Path.home()),
              config=str(policy_config.service_config_path()), registry=str(namespace._REGISTRY))
if action == 'private':
    folder = Path(sys.argv[2])
    try:
        from cognia.application import private_folders
    except ImportError:
        from cognia.storage import publish
        problem = next((str(path) for path in (folder, *folder.parents)
                        if not publish._private(path, directory=True, ancestor=path not in {folder, folder.parent})),
                       None)
    else:
        problem = private_folders.problem(folder)
    result['problem'] = str(problem)
if action == 'ledger':
    from cognia.storage.migrations import MIGRATIONS
    result['ledger'] = [[n, digest] for n, digest, _ in MIGRATIONS]
if action == 'schemas':
    from cognia.contracts import cks
    contracts = cks.Contracts()
    names = contracts.schema_names()
    for name in names:
        contracts.schema(name)
    result['schemas'] = list(names)
    sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE smoke USING fts5(text)')
print(json.dumps(result))
"""


class ReleaseRun(path_run.Run):
    def __init__(self, args, work, records, outer):
        super().__init__(work, records, outer)
        self.args = args
        self.rows = []
        self.halted = False
        self.venv = None
        self.baseline = args.baseline
        self.process_errors = []
        self.sink_errors = []
        self.recipes = set()
        self.launch_facts = {}

    @property
    def phase_passes(self):
        return {row["id"] for row in self.rows if row["status"] == "pass"}

    def system_row(self, id_, title, status, observed):
        self.append(dict(id=id_, title=title, status=status, expected="completed",
                         observed=observed, seconds=0, commands=[],
                         requirement=id_ if status == "not_in_scope" else "isolation"))

    def left(self):
        return min(60, super().left())

    def execute(self, argv, label, env, cwd=None, codec="utf-8", limit=None):
        result = super().execute(argv, label, env, cwd, codec, limit or 60)
        if result[0] is None and (limit is None or limit >= 60):
            raise OverTime(label)
        if path_run.Tree.lost:
            raise BoundaryError("a child could not join or leave its Job Object")
        return result

    def launch(self, argv, label, env, cwd=None):
        profile = self.target(env["USERPROFILE"])
        cwd = self.target(cwd or profile)
        safe_path(cwd, exists=True)
        for key in ("HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HF_HOME"):
            if not self.target(env[key]).is_relative_to(profile):
                raise BoundaryError(f"{key} escaped the synthetic profile")
        if "COGNIA_SERVICE_CONFIG" in env:
            raise BoundaryError("unexpected service-config override")
        self.check_profile_paths(env)
        qualify_tree(profile)
        return super().launch(argv, label, env, cwd)

    def check_profile_paths(self, env):
        roots = {env["COGNIA_HOME"]} if env.get("COGNIA_HOME") else set()
        config = self.target(Path(env["LOCALAPPDATA"]) / "cognia" / "service.toml", folder=False)
        if config.is_file():
            try:
                for entry in tomllib.loads(config.read_text(encoding="utf-8")).get("evidence", []):
                    roots.add(entry["service_root"])
                    roots.update(entry.get("import_roots", {}).values())
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise BoundaryError("cannot qualify the synthetic configuration paths") from exc
        for path in roots:
            qualify_tree(self.path_arg(path))

    def stop(self, tree, label, codec="utf-8", **facts):
        result = super().stop(tree, label, codec, **facts)
        if result[2]:
            message = f"owned child survived: {result[2]}"
            self.process_errors.append(message)
            raise BoundaryError(message)
        for pipe in (tree.proc.stdin, tree.proc.stdout, tree.proc.stderr):
            if pipe is not None:
                pipe.close()
        return result

    def wait(self, tree, ready, limit=60, *, label="web listen"):
        end = time.monotonic() + min(limit, self.left())
        while (value := ready()) is None and tree.proc.poll() is None:
            left = end - time.monotonic()
            if left <= 0:
                self.record(label, "", timed_out=True)
                raise OverTime(label)
            time.sleep(min(0.1, left))
        return value

    def release_http(self, path):
        return http_get(self, path)

    def release_mcp(self, method, params):
        return mcp_request(self, method, params)

    def target(self, path, *, folder=True):
        return qualified(self.work, self.token, path, folder=folder)

    def change(self, operation, path, *args, **kwargs):
        if operation == "copytree":
            source = qualify_tree(path)
            return shutil.copytree(source, self.target(args[0]))
        if operation == "copyfile":
            source = safe_path(path, exists=True, folder=False)
            return shutil.copyfile(source, self.target(args[0], folder=False))
        if operation == "rename":
            folder = path.is_dir()
            if folder:
                qualify_tree(path)
            args = (self.target(args[0], folder=folder),)
        else:
            folder = operation == "mkdir"
        return getattr(self.target(path, folder=folder), operation)(*args, **kwargs)

    def prepare(self):
        self.neutral = self.work / "neutral"
        self.change("mkdir", self.neutral, exist_ok=True)
        if self.args.release_phase == "install":
            self.envs["original"] = self.profile(self.p1)
            self.change("mkdir", self.webcwd, exist_ok=True)

    def profile(self, profile):
        return child_env(profile, self.venv / "Scripts" if self.venv else None, change=self.change)

    def select_venv(self, venv):
        self.venv = venv
        for env in self.envs.values():
            env["PATH"] = f"{venv / 'Scripts'};{basic_env()['PATH']}"

    def path_arg(self, value):
        path = Path(value)
        return self.target(path, folder=not path.is_file())

    def git(self, *words):
        return self.execute(git_command(self.git_exe, self.repo, *words), "git " + words[0],
                            self.envs["bootstrap"], cwd=self.neutral)

    def archive(self, commit, dest=None):
        dest = dest or self.work / "src" / commit
        archive = self.work / f"src-{dest.name}-{uuid4().hex}.zip"
        code, _, err = self.git("archive", "--format=zip", f"--output={self.target(archive, folder=False)}", commit)
        if code:
            raise BoundaryError(f"git archive failed: {err.strip()}")
        self.change("mkdir", dest, parents=True)
        rehearsal = getattr(self.args, "start_only", False)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                if rehearsal:
                    self.left()
                name = dest / member.filename
                self.path_arg(name)
                if not name.is_relative_to(dest) or stat.S_ISLNK(member.external_attr >> 16):
                    raise BoundaryError(f"unsafe Git archive member: {member.filename}")
            for member in bundle.infolist():
                if rehearsal:
                    self.left()
                target = dest / member.filename
                if member.is_dir():
                    self.change("mkdir", target, parents=True, exist_ok=True)
                else:
                    self.change("mkdir", target.parent, parents=True, exist_ok=True)
                    with bundle.open(member) as source, self.change("open", target, "xb") as stream:
                        shutil.copyfileobj(source, stream)
        self.change("unlink", archive)
        return dest

    def cmd(self, text, label, env, *, cwd=None, limit=None, wide=False):
        switches = "/d /u /s /c" if wide else "/d /s /c"
        return self.execute(f'"{path_run.CMD}" {switches} "{text}"', label, env, cwd=cwd or self.neutral,
                            limit=limit, codec="utf-16-le" if wide else "utf-8")

    def line(self, text, env="original"):
        if text not in self.recipes:
            raise BoundaryError(f"unapproved README command: {text}")
        profile = self.envs[env]["USERPROFILE"]
        paths = re.findall(r'"(%USERPROFILE%\\[^"]+)"', text)
        if text.startswith("echo "):
            self.target(Path(paths[0].replace("%USERPROFILE%", profile)), folder=False)
        elif text.startswith("ren "):
            source = self.target(Path(paths[0].replace("%USERPROFILE%", profile)))
            qualify_tree(source)
            self.target(source.with_name("CogniaMoved"))
        else:
            for path in paths:
                self.path_arg(path.replace("%USERPROFILE%", profile))
        parse = self.envelope if text.startswith("cognia kb ") else super().envelope
        return parse(*self.cmd(text, text, self.envs[env]))

    def set_line(self, text, env, expected=None):
        profile = self.envs[env]["USERPROFILE"]
        if expected is None:
            if text not in self.recipes:
                raise BoundaryError("unapproved selector command")
            expected = Path(profile + text.split("%USERPROFILE%", 1)[1].rstrip('"'))
        match = re.fullmatch(r'(?i)set (?:"COGNIA_HOME=([^"]+)"|COGNIA_HOME=(.+))', text)
        require(True, bool(match))
        value = next(part for part in match.groups() if part is not None)
        expanded = value.replace("%USERPROFILE%", profile)
        require(str(expected).casefold(), expanded.replace("/", "\\").casefold())
        # Only the exact synthetic path (or its approved expansion) reaches cmd.
        self.path_arg(expanded)
        fresh = {key: value for key, value in self.envs[env].items() if key != "COGNIA_HOME"}
        code, out, _ = self.cmd(text + "&& set COGNIA_HOME", text, fresh, wide=True)
        match = re.search(r"(?m)^COGNIA_HOME=(.*?)\r?$", out)
        home = match[1] if match else ""
        if home:
            self.path_arg(home)
        return code, home

    def use(self, name, base, home):
        if home:
            self.path_arg(home)
        super().use(name, base, home)

    def kb(self, *words, env="original"):
        if not words or words[0] not in {"setup", "ingest", "search", "read", "trace", "context", "job",
                                         "remove", "backup", "restore", "rebind", "doctor", "capabilities"}:
            raise BoundaryError(f"unapproved knowledge command: {words}")
        verb = words[0]
        if verb in {"setup", "backup", "restore"} or verb == "rebind" and len(words) > 1:
            values = words[2:] if verb == "rebind" else words[1:]
            if len(values) != (2 if verb == "restore" else 1) or verb == "rebind" and words[1] != "--from":
                raise BoundaryError("invalid path argument arity")
            for value in values:
                self.path_arg(value)
        else:
            for value in words[1:]:
                if Path(value).is_absolute() or ".." in Path(value).parts or re.match(r"^[A-Za-z]:", value):
                    raise BoundaryError("unexpected path in knowledge command")
        exe = self.venv / "Scripts" / "cognia.exe"
        safe_path(exe, exists=True, folder=False)
        reply = self.envelope(*self.execute([str(exe), "kb", *words], "kb " + verb, self.envs[env], cwd=self.neutral))
        return reply

    def probe(self, env, action="identity", target=None):
        args = [str(version_probe(self.venv)), "-I", "-B", "-X", "utf8", "-c", PROBE, action]
        if target is not None:
            args.append(str(self.path_arg(target)))
        code, out, err = self.execute(args, f"installed probe {env} {action}", self.envs[env], cwd=self.neutral)
        if code:
            raise ProductFailure("successful installed Python probe", {"exit": code, "stderr": err.strip()})
        seen = json.loads(out)
        profile = Path(self.envs[env]["USERPROFILE"])
        expected = {"python": version_probe(self.venv), "prefix": self.venv,
                    "launcher": self.venv / "Scripts" / "cognia.exe", "home": profile,
                    "config": Path(self.envs[env]["LOCALAPPDATA"]) / "cognia" / "service.toml",
                    "registry": profile / ".cognia" / "namespaces"}
        for key, path in expected.items():
            if not isinstance(seen.get(key), str) or Path(seen[key]).resolve() != path.resolve():
                raise BoundaryError(f"installed probe {key} outside its approved location")
        module = safe_path(seen["module"], exists=True, folder=False)
        if not module.resolve().is_relative_to(self.venv / "Lib" / "site-packages" / "cognia"):
            raise BoundaryError("Python imported Cognia outside the installed package")
        require(self.args.minor, ".".join(seen["version"].split(".")[:2]))
        self.record("installed provenance", "", **seen, selector=self.envs[env].get("COGNIA_HOME"))
        return seen

    def envelope(self, code, out, err):
        try:
            body = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise ProductFailure("JSON product envelope", {"exit": code, "message": (err or out)[:300]}) from exc
        require(True, isinstance(body, dict))
        for key, kind in (("data", dict), ("error", dict), ("warnings", list)):
            require(True, body.get(key) is None or isinstance(body[key], kind))
        status, error = body.get("status"), body.get("error") or {}
        if (not isinstance(status, str) or status not in {"OK", "FAILED", "ACCEPTED", "CANCELLED", "PARTIAL"}
                or status == "FAILED" and not isinstance(error.get("code"), str)):
            raise ProductFailure("a recognizable product envelope", body)
        return {"exit": code, "status": status, "code": error.get("code"), "retryable": error.get("retryable"),
                "out": out,
                "says": error.get("safe_message") or "", "warnings": body.get("warnings") or [],
                **{f"data.{key}": self.rel(value) for key, value in (body.get("data") or {}).items()}}

    def refusal_inventory(self, paths):
        return [tree_state(path, ignore_locks=True) for path in paths]

    def row(self, id_, title, check, needs=(), *, requirement=None):
        self.step, self.events = id_, []
        start = time.monotonic()
        expected, observed = "check oracle", {}
        missing = set(needs) - self.phase_passes
        if missing or self.halted:
            status = "not_run"
            observed = {"reason": f"needs {', '.join(sorted(missing))}" if missing else "phase stopped"}
        else:
            try:
                self.left()
                observed = check()
                status = "pass"
            except Inconclusive as exc:
                status, observed = "inconclusive", {"reason": str(exc)}
            except ProductFailure as exc:
                status, expected, observed = "fail", exc.expected, exc.observed
            except Blocked as exc:
                status, observed = "blocked", {"reason": str(exc)}
            except OverTime as exc:
                status, observed, self.halted = "over_time", {"reason": str(exc)}, True
            except Exception as exc:
                status, observed, self.halted = "runner_error", {"reason": repr(exc)}, True
        self.append(dict(id=id_, title=title, status=status, expected=expected,
                         observed=observed, seconds=path_run.since(start), commands=self.events,
                         requirement=requirement or id_))
        return status

    def append(self, row):
        row.update(candidate=self.args.candidate, baseline=self.baseline, timestamp=datetime.now().astimezone().isoformat())
        self.rows.append(row)
        try:
            with self.change("open", self.records / "results.jsonl", "a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except (OSError, BoundaryError) as exc:
            self.sink_errors.append(f"{row['id']}: {exc}")
            self.halted = True
        print(f"{row['status']:12} {row['id']} {row['title']}", flush=True)



def quiescent():
    if path_run.Tree.live or path_run.Tree.lost:
        raise BoundaryError("test children are still open")



def installed_private(r, env, target):
    seen = r.probe(env, "private", target)
    if seen["problem"] != "None":
        raise Blocked(seen["problem"])
    return seen



def plain_entries(root, *, skip=()):
    try:
        if not safe_path(root, folder=not root.is_file()).exists():
            return
        pending = [root]
        while pending:
            path = pending.pop()
            if path in skip:
                continue
            info = path.lstat()
            directory = stat.S_ISDIR(info.st_mode)
            if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or not (directory or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                raise BoundaryError(f"non-plain fixture entry: {path}")
            safe_path(path, folder=directory)
            yield path, info, directory
            if directory:
                pending.extend(path.iterdir())
    except Blocked as exc:
        raise BoundaryError(str(exc)) from exc



def qualify_tree(root):
    for _ in plain_entries(root):
        pass
    return root



def inspect_inventory(root):
    return path_run.file_records({path.relative_to(root).as_posix(): path
                                  for path, _, folder in plain_entries(root) if not folder})



def permissions(path):
    # Include the owner, group and DACL on Windows filesystems that expose them.
    get = ctypes.WinDLL("advapi32", use_last_error=True).GetFileSecurityW
    size = wintypes.DWORD()
    args = (ctypes.c_wchar_p(str(path)), 7)
    get(*args, None, 0, ctypes.byref(size))
    if not size.value and ctypes.get_last_error() in {1, 50}:
        return None
    data = ctypes.create_string_buffer(size.value)
    if not size.value or not get(*args, data, len(data), ctypes.byref(size)):
        raise BoundaryError(f"cannot inventory permissions: {path}")
    return path_run.sha(data.raw)



# SQLite sidecars and lock files come and go without any committed change.
TRANSIENT = re.compile(r".+\.sqlite3?-(?:wal|shm|journal)|.*\.lock(?:\.new)?")


# The attributes these checks care about lie below bit 23; NTFS sets and clears the undocumented 0x10000000 on its own.
ATTRIBUTES = 0x007FFFFF


def tree_state(root, *, skip=(), ignore_locks=False, ignore=None):
    files, layout = {}, {}
    for path, info, folder in plain_entries(root, skip=skip):
        if ignore and not folder and ignore.fullmatch(path.name):
            continue
        name = path.relative_to(root).as_posix()
        layout[name] = (folder, stat.S_IMODE(info.st_mode), info.st_file_attributes & ATTRIBUTES, permissions(path))
        if not folder and not (ignore_locks and re.fullmatch(
                r"(?:\.namespace\.lock(?:\.new)?|\.claims\.lock|[a-f0-9]{64}\.lock|"
                r"(?:capture|publication|lexical(?:-catalogue)?|jobs|lease)\.sqlite3?-shm)", path.name)):
            files[name] = path
    return {"layout": layout, "files": path_run.file_records(files)}


def remaining(end, label):
    left = end - time.monotonic()
    if left <= 0:
        raise OverTime(label)
    return left


def bounded_io(end, label, operation):
    replies = queue.Queue(1)

    def work():
        try:
            replies.put((operation(), None))
        except Exception as exc:
            replies.put((None, exc))

    threading.Thread(target=work, daemon=True).start()
    try:
        value, error = replies.get(timeout=remaining(end, label))
    except queue.Empty as exc:
        raise OverTime(label) from exc
    remaining(end, label)
    if error:
        raise error
    return value


def http_get(r, path):
    label = f"GET {path}"
    start = time.monotonic()
    end = start + min(r.left(), 30)
    code, body, timed_out = 0, "", False
    sock = None
    link = http.client.HTTPConnection("127.0.0.1", r.port)

    def exchange():
        link.request("GET", path, headers={"Cookie": r.cookie})
        with link.getresponse() as response:
            data = response.read(2**20 + 1)
            require(True, len(data) <= 2**20)
            return response.status, data.decode("utf-8", "replace"), response.getheader("Set-Cookie", "")

    try:
        sock = socket.create_connection(("127.0.0.1", r.port), timeout=remaining(end, label))
        link.sock = sock
        code, body, cookie = bounded_io(end, label, exchange)
        return code, body, cookie
    except (OverTime, TimeoutError) as exc:
        timed_out = True
        raise OverTime(label) from exc
    except (OSError, http.client.HTTPException) as exc:
        body = repr(exc)
        return 0, body, ""
    finally:
        if timed_out and sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if sock:
            sock.close()
        if not timed_out:
            link.close()
        r.record(label, body, http=code, timed_out=timed_out, seconds=path_run.since(start))


def mcp_request(r, method, params):
    label = f"MCP {method}"
    start, reply, timed_out = time.monotonic(), None, False
    end = start + min(r.left(), 30)
    r.kept["id"] = number = r.kept.get("id", 0) + 1
    message = json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
    tree = r.mcp

    def send():
        tree.proc.stdin.write(message.encode() + b"\n")
        tree.proc.stdin.flush()

    try:
        bounded_io(end, label + " send", send)
        cursor = 0
        while reply is None:
            left = remaining(end, label + " response")
            for line in tree.out[cursor:]:
                cursor += 1
                try:
                    body = json.loads(line)
                except ValueError:
                    continue
                if isinstance(body, dict) and body.get("id") == number:
                    reply = body
                    break
            if reply is not None or tree.proc.poll() is not None:
                break
            time.sleep(min(0.02, left))
        remaining(end, label + " response")
        return reply or {}
    except OverTime:
        timed_out = True
        r.stop(tree, "MCP timeout cleanup", timed_out=True, forced=True)
        raise
    except OSError:
        if tree.proc.poll() is None:
            raise
        return {}
    finally:
        r.record(label, f">> {message}\n<< " + "".join(tree.text()),
                 timed_out=timed_out, protocol="reply" if reply else "no reply",
                 error=(reply or {}).get("error"), seconds=path_run.since(start))


def options(args):
    errors = []
    if any(path and not str(path).isascii() for path in (args.work, args.repo, args.python)):
        errors.append("Release checks require ASCII-only work, repository, and interpreter paths.")
    required = ("work", "repo", "candidate", "minor" if args.release_phase == "install" else "baseline")
    if missing := [key for key in required if not getattr(args, key)]:
        errors.append(f"missing options: {', '.join(missing)}")
    if args.python and not args.minor:
        errors.append("--python requires an explicit --minor")
    if not args.minor and args.release_phase == "upgrade" and not args.python:
        args.minor = "3.13"
    if args.minor and args.minor not in MINORS:
        errors.append("choose Python 3.12, 3.13 or 3.14")
    if args.candidate:
        args.candidate = args.candidate.lower()
        if not re.fullmatch(r"[0-9a-f]{40}", args.candidate):
            errors.append("--candidate must be a full Git commit")
    if args.release_phase == "upgrade" and args.baseline and args.baseline not in BASELINES:
        errors.append("choose the approved baseline 6ed7e60 or acc0569")
    if args.release_phase == "install" and args.baseline:
        errors.append("--baseline applies to upgrade")
    if errors:
        raise Blocked("\n  ".join(errors))


def volume(parent):
    safe_path(parent, exists=True)
    if parent.resolve(strict=True) != parent:
        raise Blocked("use the resolved path of the internal parent")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    anchor = ctypes.c_wchar_p(parent.anchor)
    fs, guid = ctypes.create_unicode_buffer(32), ctypes.create_unicode_buffer(128)
    fixed = kernel.GetDriveTypeW(anchor) == 3
    ntfs = kernel.GetVolumeInformationW(anchor, None, 0, None, None, None, fs, len(fs)) and fs.value == "NTFS"
    if not fixed or not ntfs or not kernel.GetVolumeNameForVolumeMountPointW(anchor, guid, len(guid)):
        raise Blocked("use a private internal NTFS parent")
    info = parent.stat()
    return guid.value, info.st_dev, info.st_ino


def disk_bus(parent):
    # Query the mounted volume's STORAGE_DEVICE_DESCRIPTOR with zero requested
    # access. The PowerShell Storage provider can require elevated access.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
                                       wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW("\\\\.\\" + parent.drive, 0, 7, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise Blocked(f"cannot open volume for storage query: WinError {ctypes.get_last_error()}")
    try:
        query = (wintypes.DWORD * 3)()  # StorageDeviceProperty, PropertyStandardQuery
        descriptor = ctypes.create_string_buffer(4096)
        count = wintypes.DWORD()
        if not kernel.DeviceIoControl(handle, 0x2D1400, query, ctypes.sizeof(query), descriptor,
                                      len(descriptor), ctypes.byref(count), None):
            raise Blocked(f"cannot query storage device: WinError {ctypes.get_last_error()}")
    finally:
        kernel.CloseHandle(handle)
    # RemovableMedia is byte 10. BusType is the DWORD at offset 28.
    buses = {1: "SCSI", 3: "ATA", 8: "RAID", 10: "SAS", 11: "SATA", 13: "MMC", 17: "NVME", 19: "UFS"}
    bus = buses.get(int.from_bytes(descriptor[28:32], "little"))
    if count.value < 36 or descriptor[10] != b"\0" or not bus:
        raise Blocked("cannot verify an internal disk bus")
    return bus


def disk_space(parent):
    if shutil.disk_usage(parent).free < 8192 * 1024**2:
        raise Blocked("the internal parent needs 8 GiB free")


def admit_parent(parent, check):
    identity = check("fixed NTFS volume and canonical parent", lambda: volume(parent))
    bus = check("internal disk bus", lambda: disk_bus(parent)) if identity else None
    check("8 GiB free", lambda: disk_space(parent))
    check("private parent ACL", lambda: private_parent(parent))
    return identity, bus


def bootstrap_command(argv, env, cwd, deadline, outer, events, process_errors):
    quiescent()
    label = f"admission {Path(argv[0]).name}"
    end = min(deadline, time.monotonic() + 60)
    remaining(end, label)
    tree = path_run.Tree(argv, env, cwd, outer)
    code = None
    try:
        tree.proc.stdin.close()
        code = tree.proc.wait(max(0, end - time.monotonic()))
    except subprocess.TimeoutExpired as exc:
        raise OverTime(label) from exc
    finally:
        try:
            survivors = tree.end(outer)
        except Exception as exc:
            process_errors.append(f"admission child cleanup: {exc}")
            raise
        out, err = tree.text()
        events.append((label, f"--- stdout\n{out}\n--- stderr\n{err}",
                       {"argv": argv, "exit": code, "timed_out": code is None, "survivors": survivors}))
        if survivors:
            message = f"admission children survived: {survivors}"
            process_errors.append(message)
            raise BoundaryError(message)
        for pipe in (tree.proc.stdout, tree.proc.stderr):
            pipe.close()
    return code, out, err


def checkout_location(args):
    repo = safe_path(args.repo, exists=True)
    if not str(repo).isascii():
        raise Blocked("Release checks require ASCII-only work, repository, and interpreter paths.")
    git = shutil.which("git.exe")
    if not git:
        raise Blocked("Git executable unavailable")
    return repo, str(installed_executable(Path(git).absolute()))


def checkout_input(args, execute):
    repo, git = checkout_location(args)
    state = git_state(git, repo, execute)
    pinned_commit(state, repo, args.candidate)
    return repo, git, state


def readme_bindings(r, repo):
    try:
        seen = path_run.readme(r, repo)
    except (FileNotFoundError, ValueError) as exc:
        raise Blocked(f"candidate README bindings: {exc}") from exc
    if seen != {"ordered": True, "help": True, "mcp": True}:
        raise Blocked(f"candidate README bindings differ: {seen}")
    return seen


def load_checks():
    spec = importlib.util.spec_from_file_location("release_checks", Path(__file__).with_name("release_checks.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def local_wheels(value):
    wheelhouse = qualify_tree(safe_path(value, exists=True))
    wheels = [path for path in wheelhouse.glob("*.whl") if path.is_file()]
    if not wheels:
        raise Blocked("wheelhouse has no wheels")
    for path in wheels:
        if not zipfile.is_zipfile(path):
            raise Blocked(f"invalid wheel archive: {path.name}")
    return wheelhouse


def long_paths(r, *, python_ready=False):
    parent = r.work / "long-path-probe"
    while len(str(parent)) < 260:
        parent /= "x" * 40
    r.change("mkdir", parent, parents=True)
    probe = r.target(parent / "probe.txt", folder=False)
    with r.change("open", probe, "xb") as stream:
        stream.write(b"long path")
    if probe.read_bytes() != b"long path":
        raise BoundaryError("long-path write did not round-trip")
    if python_ready:
        code, out, err = r.execute([*r.interpreter, "-I", "-B", "-c",
                                   "from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text())",
                                   str(probe)], "selected Python long-path read", r.envs["bootstrap"], cwd=r.neutral)
        if code or out.strip() != "long path":
            raise BoundaryError(f"selected Python could not read a long path: {err.strip() or out.strip()}")
    r.change("unlink", probe)


def remove_root(root, token):
    check_owned(root, token)
    qualify_tree(root)
    shutil.rmtree(root)


def bootstrap_stop(tree, label, outer):
    return "", "", tree.end(outer)


def finish(r, start, process, boundary):
    stopped = [row["id"] for row in r.rows if row["status"] == "blocked" and
               row["id"].rsplit("/", 1)[-1] in {"P00", "P02", "P03"}]
    code = outcome(r.rows, stopped=bool(stopped), cleanup=(*process, boundary))
    r.system_row("PROCESS", "owned process cleanup", "runner_error" if any(process) else "pass", process)
    r.system_row("BOUNDARY", "postflight verification",
                 "not_run" if boundary is None else "runner_error" if boundary else "pass", boundary)
    def render(exit_code):
        repeat = " offline repeat" if r.wheelhouse else ""
        case = r.args.minor if r.args.release_phase == "install" else r.args.baseline
        lines = [f"{('PASS', 'FAIL', 'INCOMPLETE', 'NOT STARTED')[exit_code]} "
                 f"{r.args.release_phase} {case or ''}{repeat} (exit {exit_code})",
                 f"Candidate {r.args.candidate}. Elapsed {path_run.since(start)} s. Records {r.records}"]
        lines.extend(f"{row['status']} {row['id']} {row['title']}: {str(row['observed'])[:400]}"
                     for row in r.rows if row["status"] != "pass")
        lines.extend(f"Evidence write failed: {error}" for error in r.sink_errors)
        return "\n".join(lines)

    if r.sink_errors and code == 0:
        code = 2
    try:
        r.change("write_text", r.records / "summary.txt", render(code) + "\n", encoding="utf-8")
        if (code == 0 and r.args.release_phase == "install" and r.args.minor == "3.13"
                and not r.wheelhouse and r.launch_facts["readme_launcher"]):
            write_json(r.records / "install-receipt.json",
                       {"status": "pass", "minor": r.args.minor, "candidate": r.args.candidate,
                        "venv": r.venv, "fingerprint": r.installed["fingerprint"], **r.launch_facts}, r.change)
    except (OSError, BoundaryError) as exc:
        r.sink_errors.append(str(exc))
        if code == 0:
            code = 2
        try:
            r.change("write_text", r.records / "summary.txt", render(code) + "\n", encoding="utf-8")
        except (OSError, BoundaryError):
            pass
    print(render(code))
    return code


def startup_rows(r, admission, *, rehearsal=False, checkout_ready=False):
    r.row("P00", "private internal work parent, Python and pinned Git checkout", admission)
    if rehearsal and not checkout_ready:
        r.system_row("P03", "candidate README command bindings", "not_run", "needs pinned checkout")
    else:
        r.row("P03", "candidate README command bindings", lambda: readme_bindings(r, r.repo),
              () if rehearsal else ("P00",))


def run_phase(r, admission, start, caller):
    boundary = None
    try:
        startup_rows(r, admission)
        checks = load_checks()
        (checks.fresh_install if r.args.release_phase == "install" else checks.upgrade)(r)
    except (Exception, KeyboardInterrupt) as exc:
        r.system_row("RUN", "phase stopped", "runner_error", repr(exc))
    finally:
        process = path_run.cleanup(r)
        if "P00" in r.phase_passes and not any(process):
            try:
                execute = lambda argv: r.execute(argv, "postflight Git", r.envs["bootstrap"], cwd=r.neutral)
                r.deadline = r.outer
                if git_state(r.git_exe, r.repo, execute) != r.checkout or dict(os.environ) != caller:
                    raise BoundaryError("tracked checkout or caller environment changed")
                check_owned(r.work, r.token)
                boundary = []
            except Exception as exc:
                boundary = [repr(exc)]
            extra = path_run.cleanup(r)
            process = tuple(a + b for a, b in zip(process, extra))
        process[1].extend(r.process_errors)
    for id_ in OUTSIDE_SCOPE:
        r.system_row(id_, "external-drive plan row", "not_in_scope", "outside install and upgrade")
    return finish(r, start, process, boundary)


def protected_parent(args):
    if not args.work:
        raise Blocked("missing options: work")
    parent = safe_path(args.work, exists=True)
    if not str(parent).isascii():
        raise Blocked("Release checks require ASCII-only work, repository, and interpreter paths.")
    protected = [Path.home(), Path(__file__).absolute(), Path(path_run.__file__).absolute(),
                 Path(__file__).with_name("release_checks.py").absolute(), *absolute_env_paths(),
                 *(Path(path) for path in (args.repo, args.python, args.wheelhouse) if path)]
    if lead := shutil.which("cognia.exe"):
        protected.append(Path(lead).parent)
    disjoint(parent, protected)
    return parent


def main(args):
    caller, start = dict(os.environ), time.monotonic()
    start_only = getattr(args, "start_only", False)
    outer = start + (START_SECONDS + path_run.CLEANUP_SECONDS if start_only else DEADLINES[args.release_phase])
    bootstrap_logs, token, problems = [], uuid4().hex, []
    cleanup_errors, bootstrap_errors = [], []
    work = r = None
    owned = False
    result = None

    def check(label, operation):
        try:
            return operation()
        except Exception as exc:
            problems.append((label, exc))
            return None

    def skip(label, reason):
        if start_only:
            print(f"NOT_RUN {label}: {reason}")

    def execute(argv):
        return bootstrap_command(argv, r.envs["bootstrap"], r.neutral, r.deadline,
                                 outer, bootstrap_logs, bootstrap_errors)

    try:
        parent = check("work parent and protected paths", lambda: protected_parent(args))
        check("phase options", lambda: options(args))
        wheelhouse = check("offline wheelhouse", lambda: local_wheels(args.wheelhouse)) if args.wheelhouse else None
        source_ready = not args.wheelhouse or wheelhouse is not None

        if parent:
            count = len(problems)
            identity, bus = admit_parent(parent, check)
            if len(problems) == count:
                def create_work():
                    nonlocal work, owned
                    if identity != volume(parent):
                        raise Blocked("internal work parent changed before creation")
                    work = parent / f"release-{args.release_phase}-{token[:12]}"
                    add_owned(work, token)
                    owned = True
                    run = ReleaseRun(args, work, work / "evidence", outer)
                    run.token, run.wheelhouse = token, wheelhouse
                    run.change("mkdir", run.records / "raw", parents=True)
                    return run
                r = check("fresh owned run root and evidence sink", create_work)
        prepared = False
        if r:
            def prepare():
                r.envs["bootstrap"] = r.profile(work / "bootstrap")
                r.prepare()
                return True
            prepared = check("synthetic profile, environment and working directories", prepare)

        selected = checkout = None
        valid_checkout_args = args.repo and re.fullmatch(r"[0-9a-f]{40}", args.candidate or "")
        if args.minor in MINORS:
            if prepared:
                selected = check("launcher or selected CPython", lambda: interpreter(args, execute))
            else:
                check("launcher or selected CPython", lambda: python_command(args))
                skip("CPython runtime probe", "needs an admitted and prepared run root")
        else:
            skip("CPython runtime probe", "needs a supported Python minor")
        if valid_checkout_args:
            if prepared:
                checkout = check("Git and pinned clean checkout", lambda: checkout_input(args, execute))
            else:
                check("Git and pinned clean checkout", lambda: checkout_location(args))
                skip("Git checkout probe", "needs an admitted and prepared run root")
        else:
            skip("Git checkout probe", "needs a repository and full candidate commit")
        if r:
            if selected:
                r.interpreter, r.launch_facts = selected
            if checkout:
                r.repo, r.git_exe, r.checkout = checkout
            if start_only and prepared:
                check("private synthetic profile ACL", lambda: private_parent(
                    r.p1 if args.release_phase == "install" else work / "bootstrap"))
                if selected:
                    def sqlite_fts():
                        code, _, err = execute([*r.interpreter, "-I", "-B", "-c",
                            "import sqlite3; sqlite3.connect(':memory:').execute("
                            "'CREATE VIRTUAL TABLE smoke USING fts5(text)')"])
                        if code:
                            raise Blocked(f"selected Python needs SQLite with FTS5: {err.strip()}")
                    check("selected Python SQLite FTS5", sqlite_fts)
                else:
                    skip("selected Python SQLite FTS5", "needs the selected Python runtime")

            def admission():
                for label, body, fields in bootstrap_logs:
                    r.record(label, body, **fields)
                if problems:
                    message = "\n".join(f"{label}: {exc}" for label, exc in problems)
                    if all(isinstance(exc, Blocked) for _, exc in problems):
                        raise Blocked(message)
                    raise Inconclusive(message) if start_only else BoundaryError(message)
                return {"work": work, "filesystem": "NTFS", "bus": bus, "volume": identity[0],
                        "checkout": r.checkout, "wheelhouse": wheelhouse,
                        "mode": "offline repeat" if wheelhouse else "online release check", **r.launch_facts}

            if start_only:
                startup_rows(r, admission, rehearsal=True, checkout_ready=bool(checkout))
                for row in r.rows:
                    reported = (row["id"] == "P00" and problems and row["status"] in {"blocked", "inconclusive"})
                    if row["status"] not in {"pass", "not_run"} and not reported:
                        error = Blocked if row["status"] == "blocked" else BoundaryError
                        problems.append((row["title"], error(row["observed"]["reason"])))
                if r.sink_errors:
                    problems.append(("startup results sink", BoundaryError("; ".join(r.sink_errors))))
                r.step, r.events = "start", []
                if not r.halted:
                    check("long paths", lambda: long_paths(r, python_ready=bool(selected)))
                    checks = check("release checks module", load_checks)
                    if checks:
                        checks.rehearse_start(r, check, skip, python_ready=bool(selected),
                                              checkout_ready=bool(checkout), source_ready=source_ready)
                else:
                    skip("long paths and source rehearsal", "startup rows stopped the run")
                if checkout and not r.halted:
                    def verify_checkout():
                        probe = lambda argv: r.execute(argv, "postflight Git", r.envs["bootstrap"], cwd=r.neutral)
                        if git_state(r.git_exe, r.repo, probe) != r.checkout:
                            raise BoundaryError("tracked checkout changed")
                    check("postflight checkout", verify_checkout)
                else:
                    skip("postflight checkout", "needs pinned checkout and a working results sink")
            else:
                print(f"Records {r.records}", flush=True)
                r.process_errors.extend(bootstrap_errors)
                bootstrap_errors.clear()
                result = run_phase(r, admission, start, caller)
        else:
            skip("P00, P03, long paths and source rehearsal", "needs an admitted run root and evidence sink")
    except (Exception, KeyboardInterrupt) as exc:
        problems.append(("runner startup", exc))
    finally:
        cleanup = r if r else type("Admission", (), {
            "outer": outer, "stop": staticmethod(lambda tree, label: bootstrap_stop(tree, label, outer))})()
        survivors, errors = path_run.cleanup(cleanup)
        process_errors = bootstrap_errors + (r.process_errors if r and result is None else []) + errors
        if survivors or process_errors:
            cleanup_errors.append(f"owned process cleanup: {survivors} {process_errors}")
        if owned and (start_only or r is None):
            if survivors or path_run.Tree.live or path_run.Tree.lost:
                cleanup_errors.append(f"owned run root retained because child exit could not be verified: {work}")
            else:
                try:
                    remove_root(work, token)
                except Exception as exc:
                    cleanup_errors.append(f"owned run root cleanup: {exc}")
                    try:
                        remove_root(work, token)
                    except Exception as retry:
                        cleanup_errors.append(f"owned run root cleanup retry: {retry}")

    if result is not None and not cleanup_errors:
        return result
    if start_only and dict(os.environ) != caller:
        problems.append(("caller environment", BoundaryError("changed during startup")))
    if problems or cleanup_errors:
        code = 1 if cleanup_errors else 3 if all(isinstance(exc, Blocked) for _, exc in problems) else 2
        for error in cleanup_errors:
            print(f"FAIL {error}")
        for label, exc in problems:
            print(f"FAIL {label}: {exc}")
        print(f"{'FAIL' if cleanup_errors else 'NOT STARTED'} {'start-only' if start_only else 'P00'} (exit {code})")
        if not start_only:
            print(f"not_in_scope {' '.join(OUTSIDE_SCOPE)}")
        return code
    print(f"PASS start-only {args.release_phase} {args.baseline or args.minor} (exit 0). Removed {work}")
    return 0
