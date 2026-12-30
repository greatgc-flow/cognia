"""Reduced virtual-drive release check for the installed Windows candidate."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import tomllib


MARKER = ".cognia-rp2-owner"
MANIFEST = "cognia-backup.json"
NOTE = b"An invented turnstone rests here.\n"
PROBE = b"RP2 invented probe\n"
KINDS = {"repository": "REPOSITORY", "knowledge_base": "KB",
         "install": "INSTALL", "evidence": "EVIDENCE"}
LIMIT = 1024 * 1024
MAX_ENTRIES = 1024
UNCHECKED = ("unplugging", "replugging", "changing the drive letter", "NTFS behavior")
OUTSIDE_SCOPE = ("physical media", "other filesystem behavior", "remote sync completion",
                 "sync durability", "offline access", "live KB on a synced volume")


class Refused(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code


def require(condition, code):
    if not condition:
        raise Refused(code)


def component(name):
    device = name.split(".", 1)[0].rstrip(" ")
    return (bool(name) and not name.endswith((".", " ")) and not name.startswith(" ")
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and not re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³]",
                                 device, re.I))


def absolute(value):
    raw = os.fspath(value)
    normalized = raw.replace("\\", "/")
    require(not normalized.startswith("//"), "UNSAFE_PATH")
    path = Path(raw)
    require(path.is_absolute() and path != Path(path.anchor), "UNSAFE_PATH")
    if os.name == "nt":
        require(bool(re.match(r"^[A-Za-z]:/", normalized)), "UNSAFE_PATH")
        rest = normalized[3:]
    else:
        rest = normalized[1:]
    require(all(map(component, rest.split("/"))), "UNSAFE_PATH")
    return path


def path_key(path):
    return tuple(part.casefold() for part in path.parts)


def contains(parent, child):
    left, right = path_key(parent), path_key(child)
    return right[:len(left)] == left


def overlaps(left, right):
    return contains(left, right) or contains(right, left)


def protect(path, roots, prefix):
    for item in roots:
        if overlaps(path, absolute(item["path"])):
            raise Refused(f"{prefix}_{KINDS[item['kind']]}")


def identity(info, *, single_link=True):
    kind = stat.S_IFMT(info.st_mode)
    plain = (kind in {stat.S_IFDIR, stat.S_IFREG} and info.st_ino
             and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    if single_link:
        require(plain
                and (kind != stat.S_IFREG or info.st_nlink == 1), "UNSAFE_ENTRY")
    else:
        require(plain, "UNSAFE_ENTRY")
    return info.st_dev, info.st_ino, kind


def inspect(path, directory=None, *, single_link=True):
    info = os.lstat(path)
    key = identity(info, single_link=single_link)
    if directory is not None:
        require((key[2] == stat.S_IFDIR) == directory, "UNSAFE_ENTRY")
    return info


def inspect_path(path, directory=True, *, single_link=True):
    get_long_path = None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_long_path = kernel.GetLongPathNameW
        get_long_path.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        get_long_path.restype = wintypes.DWORD

    for entry in (*reversed(path.parents), path):
        info = (inspect(entry, directory, single_link=single_link)
                if entry == path else inspect(entry, True))
        if get_long_path is not None and entry != Path(entry.anchor):
            # An 8.3 alias can be a plain file or directory in lstat.
            buffer = ctypes.create_unicode_buffer(32768)
            span = get_long_path(str(entry), buffer, len(buffer))
            require(0 < span < len(buffer) and path_key(Path(buffer.value)) == path_key(entry),
                    "UNSAFE_PATH")
    return info


def missing(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    return False


def read_file(path, limit=LIMIT):
    before = inspect(path, False)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        require(identity(opened) == identity(before), "FILE_CHANGED")
        data = stream.read(limit + 1)
    after = inspect(path, False)
    require((identity(after), after.st_size, after.st_mtime_ns)
            == (identity(before), before.st_size, before.st_mtime_ns), "FILE_CHANGED")
    require(len(data) <= limit, "INPUT_TOO_LARGE")
    return data


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "DUPLICATE_JSON_KEY")
    return result


def json_object(raw):
    value = json.loads(raw, object_pairs_hook=unique_object)
    require(isinstance(value, dict), "INVALID_JSON_OBJECT")
    return value


@dataclass
class Owner:
    parent: Path
    folder: Path
    parent_id: tuple
    token: bytes
    folder_id: tuple | None = None
    marker_id: tuple | None = None
    marked: bool = False
    entries: dict = field(default_factory=dict)
    backup_id: tuple | None = None

    @property
    def marker(self):
        return self.folder / MARKER


def record(journal, event):
    if journal is not None:
        journal.write(json.dumps(event, ensure_ascii=True) + "\n")
        journal.flush()
        os.fsync(journal.fileno())


def create_file(owner, path, data, *, journal=None):
    check_owner(owner)
    if path.parent != owner.folder:
        verify_entry(owner, path.parent, owner.entries[path.parent])
    with path.open("xb") as stream:
        key = identity(os.fstat(stream.fileno()))
        if path == owner.marker:
            owner.marker_id = key
            record(journal, {"marker": str(path), "marker_id": key,
                             "token": owner.token.decode("ascii")})
        else:
            owner.entries[path] = key
        require(stream.write(data) == len(data), "SHORT_WRITE")
        stream.flush()
    require(read_file(path, len(data)) == data, "READ_BACK_MISMATCH")


def new_directory(path):
    path.mkdir(mode=0o700)
    return identity(inspect(path, True))


def allocate_run(parent, owners=None, journal=None, *, expected=None):
    parent = absolute(parent)
    parent_id = identity(inspect_path(parent))
    require(expected is None or expected == parent_id, "PARENT_CHANGED")
    run = Owner(parent, parent / f"cognia-rp2-{secrets.token_hex(16)}",
                parent_id, secrets.token_hex(32).encode("ascii"))
    run.folder.mkdir(mode=0o700)
    if owners is not None:
        owners.append(run)
    run.folder_id = identity(inspect(run.folder, True))
    record(journal, {"allocated": str(run.folder), "parent_id": parent_id,
                     "folder_id": run.folder_id})
    create_file(run, run.marker, run.token, journal=journal)
    run.marked = True
    check_owner(run)
    return run


def check_owner(owner):
    require(owner.folder.parent == owner.parent, "RUN_OUTSIDE_PARENT")
    require(identity(inspect_path(owner.parent)) == owner.parent_id, "PARENT_CHANGED")
    require(owner.folder_id is not None and identity(inspect(owner.folder, True)) == owner.folder_id,
            "RUN_CHANGED")
    if owner.marker_id is not None:
        require(identity(inspect(owner.marker, False)) == owner.marker_id, "MARKER_CHANGED")
        if owner.marked:
            require(read_file(owner.marker, len(owner.token)) == owner.token, "MARKER_CHANGED")


def allocate_backup(owner):
    target = owner.folder / "backup"
    check_owner(owner)
    require(owner.marked, "MARKER_REQUIRED")
    try:
        owner.backup_id = new_directory(target)
    except FileExistsError:
        raise Refused("TARGET_ALREADY_EXISTS") from None
    owner.entries[target] = owner.backup_id
    return target


def guard_backup(candidate, owner, protected):
    candidate = absolute(candidate)
    protect(candidate, protected, "TARGET")
    require(path_key(candidate) == path_key(owner.folder / "backup"), "TARGET_OUTSIDE_MARKER")
    try:
        check_owner(owner)
        require(owner.marked, "MARKER_REQUIRED")
        actual = identity(inspect(candidate, True))
        with os.scandir(candidate) as entries:
            require(next(entries, None) is None, "TARGET_NOT_EMPTY")
        require(actual == owner.backup_id, "TARGET_NOT_OWNED")
    except OSError as exc:
        raise Refused("TARGET_UNVERIFIED", str(exc)) from exc


def children(path, keep=lambda name: True):
    with os.scandir(path) as entries:
        for index, entry in enumerate(entries):
            require(index < MAX_ENTRIES, "INVENTORY_LIMIT")
            if keep(entry.name):
                require(component(entry.name), "UNSAFE_ENTRY")
                yield path / entry.name


def inventory(paths, observed=None):
    """Inventory only named stage namespaces, without following aliases."""
    found = {} if observed is None else observed
    pending = list(paths)
    while pending:
        require(len(found) + len(pending) <= MAX_ENTRIES, "INVENTORY_LIMIT")
        path = pending.pop()
        try:
            info = inspect(path)
        except FileNotFoundError:
            continue
        found[path] = identity(info)
        if stat.S_ISDIR(info.st_mode):
            pending.extend(children(path))
    return found


def verify_entry(owner, path, expected):
    check_owner(owner)
    require(path.is_absolute() and path != owner.folder and contains(owner.folder, path),
            "ENTRY_OUTSIDE_RUN")
    for parent in reversed(path.relative_to(owner.folder).parents):
        if parent != Path("."):
            ancestor = owner.folder / parent
            require(identity(inspect(ancestor, True)) == owner.entries.get(ancestor),
                    "ENTRY_CHANGED")
    require(identity(inspect(path)) == expected, "ENTRY_CHANGED")


def remove_entry(owner, path, expected, deadline):
    for attempt in range(2):
        require(time.monotonic() < deadline, "CLEANUP_DEADLINE")
        verify_entry(owner, path, expected)
        try:
            (path.rmdir if expected[2] == stat.S_IFDIR else path.unlink)()
            require(missing(path), "ENTRY_STILL_PRESENT")
            return
        except OSError as exc:
            if attempt or not transient_delete(exc):
                raise


def transient_delete(exc):
    return (exc.errno in {errno.EACCES, errno.EBUSY, errno.EINTR}
            or getattr(exc, "winerror", None) in {32, 33})


def probe_target(owner):
    check_owner(owner)
    path = owner.folder / "probe"
    require(missing(path), "PROBE_OCCUPIED")
    create_file(owner, path, PROBE)
    remove_entry(owner, path, owner.entries[path], time.monotonic() + 10)
    del owner.entries[path]


def cleanup(owner, deadline):
    errors = []
    try:
        check_owner(owner)
        for path, key in sorted(owner.entries.items(), key=lambda item: -len(item[0].parts)):
            try:
                # A child of a replaced directory cannot be attributed by its name.
                verify_entry(owner, path, key)
            except FileNotFoundError:
                continue
            except (OSError, Refused) as exc:
                errors.append(str(exc))
                continue
            try:
                remove_entry(owner, path, key, deadline)
            except (OSError, Refused) as exc:
                errors.append(str(exc))
        check_owner(owner)
        with os.scandir(owner.folder) as entries:
            for index, entry in enumerate(entries):
                require(index < MAX_ENTRIES, "INVENTORY_LIMIT")
                require(entry.name == MARKER and owner.marker_id is not None, "UNVERIFIED_ENTRY")
        require(not errors, "CLEANUP_ENTRY_FAILED")
        if owner.marker_id is not None:
            remove_entry(owner, owner.marker, owner.marker_id, deadline)
            owner.marker_id = None
        for attempt in range(2):
            require(time.monotonic() < deadline, "CLEANUP_DEADLINE")
            check_owner(owner)
            try:
                owner.folder.rmdir()
                break
            except OSError as exc:
                if attempt or not transient_delete(exc):
                    raise
        require(identity(inspect_path(owner.parent)) == owner.parent_id and missing(owner.folder),
                "CLEANUP_UNVERIFIED")
        return []
    except (OSError, Refused, KeyboardInterrupt) as exc:
        return [str(exc) or type(exc).__name__, *errors]


def base_env():
    root = os.environ.get("SystemRoot")
    env = {"NoDefaultCurrentDirectoryInExePath": "1", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1",
           "GIT_NO_REPLACE_OBJECTS": "1"}
    if root:
        system = absolute(root)
        env.update(SystemRoot=str(system), WINDIR=str(system), SystemDrive=system.drive,
                   ComSpec=str(system / "System32" / "cmd.exe"),
                   PATH=os.pathsep.join(map(str, (system / "System32", system))),
                   PATHEXT=".COM;.EXE;.BAT;.CMD")
    return env


def profile_env(owner, executable):
    home = owner.folder / "profile"
    appdata = home / "AppData"
    local, roaming, temp = appdata / "Local", appdata / "Roaming", home / "Temp"
    for folder in (home, appdata, local, roaming, temp):
        check_owner(owner)
        owner.entries[folder] = new_directory(folder)
    env = base_env()
    env.update(USERPROFILE=str(home), HOME=str(home), HOMEDRIVE=home.drive,
               HOMEPATH=str(home)[len(home.drive):], LOCALAPPDATA=str(local), APPDATA=str(roaming),
               TEMP=str(temp), TMP=str(temp), PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               PYTHONDONTWRITEBYTECODE="1", HF_HOME=str(home / "hf"), HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="", COGNIA_NAMESPACE="local",
               NO_PROXY="127.0.0.1", HTTP_PROXY="http://127.0.0.1:9",
               HTTPS_PROXY="http://127.0.0.1:9", ALL_PROXY="http://127.0.0.1:9")
    env["PATH"] = os.pathsep.join(filter(None, (str(executable.parent), env.get("PATH"))))
    return env


class ChildUnverified(Exception):
    pass


class WindowsJob:
    """Keep the launcher and its descendants in a job before any code runs."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll")
        handle, dword, pointer = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
        signatures = (
            (kernel.CreateJobObjectW, [pointer, wintypes.LPCWSTR], handle),
            (kernel.AssignProcessToJobObject, [handle, handle], wintypes.BOOL),
            (kernel.QueryInformationJobObject, [handle, ctypes.c_int, pointer, dword, pointer], wintypes.BOOL),
            (kernel.TerminateJobObject, [handle, wintypes.UINT], wintypes.BOOL),
            (kernel.CloseHandle, [handle], wintypes.BOOL),
            (ntdll.NtResumeProcess, [handle], ctypes.c_long),
        )
        for function, arguments, result in signatures:
            function.argtypes = arguments
            function.restype = result

        class Accounting(ctypes.Structure):
            _fields_ = [(name, ctypes.c_longlong) for name in
                        ("user", "kernel", "period_user", "period_kernel")]
            _fields_ += [(name, dword) for name in ("faults", "total", "active", "terminated")]

        self.kernel, self.ntdll, self.ctypes = kernel, ntdll, ctypes
        self.accounting = Accounting()
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def start(self, child):
        handle = int(child._handle)
        if not self.kernel.AssignProcessToJobObject(self.handle, handle):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        if self.ntdll.NtResumeProcess(handle):
            raise OSError("Could not resume the process in its Job Object")

    def active(self):
        if not self.kernel.QueryInformationJobObject(
                self.handle, 1, self.ctypes.byref(self.accounting),
                self.ctypes.sizeof(self.accounting), None):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        return self.accounting.active

    def stop(self, deadline):
        if self.active():
            if not self.kernel.TerminateJobObject(self.handle, 1) and self.active():
                raise self.ctypes.WinError(self.ctypes.get_last_error())
            while self.active():
                if time.monotonic() >= deadline:
                    raise ChildUnverified("Job Object still contains running processes")
                time.sleep(0.025)

    def close(self):
        self.kernel.CloseHandle(self.handle)


def launch(argv, *, env, timeout, observe=None):
    """Drain both pipes with a hard capture cap, retaining the child handle."""
    output = [bytearray(), bytearray()]
    overflow = threading.Event()
    reader_errors = []

    def drain(pipe, buffer):
        try:
            while chunk := pipe.read1(8192):
                room = LIMIT - len(buffer)
                buffer.extend(chunk[:room])
                if len(chunk) > room:
                    overflow.set()
                    break
        except OSError as exc:
            reader_errors.append(exc)

    end = time.monotonic() + timeout
    cwd = env.get("TEMP") or str(Path(argv[0]).parent)
    job = WindowsJob() if os.name == "nt" else None
    child = None
    readers = []
    capped = False
    with ExitStack() as stack:
        if job:
            stack.callback(job.close)
        try:
            child = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     shell=False, creationflags=0x4 if job else 0)
            if job:
                job.start(child)
            readers = [threading.Thread(target=drain, args=(pipe, buffer), daemon=True)
                       for pipe, buffer in zip((child.stdout, child.stderr), output)]
            for reader in readers:
                reader.start()
            while child.poll() is None or (job and job.active()):
                if observe is not None:
                    observe()
                if overflow.is_set() or time.monotonic() >= end:
                    capped = True
                    break
                time.sleep(min(0.05, max(0, end - time.monotonic())))
        finally:
            if child is not None:
                try:
                    if job:
                        job.stop(time.monotonic() + 5)
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=5)
                    for reader in readers:
                        if reader.ident is not None:
                            reader.join(timeout=2)
                    if any(reader.is_alive() for reader in readers):
                        raise ChildUnverified("child pipes did not close after exit")
                    child.stdout.close()
                    child.stderr.close()
                except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                    raise ChildUnverified("child exit could not be verified") from exc
    stdout, stderr = (data.decode("utf-8", errors="replace") for data in output)
    if capped or overflow.is_set() or reader_errors:
        stderr += "\nRP2 capture limit, read error or deadline reached"
        return child.returncode or 1, stdout, stderr
    return child.returncode, stdout, stderr


def inspect_release_file(path, unsafe_code, *, single_link=True):
    # Executable inputs may have multiple names. Owned files and trusted data
    # keep the single-link check so an unchecked name cannot modify them.
    try:
        info = inspect_path(absolute(path), False, single_link=single_link)
        return identity(info, single_link=single_link)
    except (OSError, Refused) as exc:
        raise Refused(unsafe_code, str(exc)) from exc


def checkout(repo):
    metadata = repo / ".git"
    inspect_path(metadata)
    inspect_path(metadata / "objects" / "info")
    require(missing(metadata / "commondir") and missing(metadata / "objects" / "info" / "alternates"),
            "CHECKOUT_NOT_DEDICATED")
    git = shutil.which("git.exe")
    require(git is not None, "GIT_UNAVAILABLE")
    inspect_release_file(git, "GIT_UNSAFE", single_link=False)
    state = {}
    for key, args in (
        ("top", ("rev-parse", "--show-toplevel")),
        ("head", ("rev-parse", "HEAD")),
        ("tracked", ("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")),
    ):
        code, out, err = launch(
            [str(git), "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=NUL", "-C", str(repo), *args], env=base_env(), timeout=8)
        if code:
            raise Refused("GIT_CHECK_FAILED", err)
        state[key] = out.strip()
    return state


def package_fingerprint(venv):
    member = venv / "Lib" / "site-packages" / "cognia" / "storage" / "publish.py"
    inspect_path(member, False)
    return hashlib.sha256(read_file(member)).hexdigest()


def matches(value, expected):
    return isinstance(value, str) and path_key(absolute(value)) == path_key(expected)


def read_policy(path):
    inspect_release_file(path, "POLICY_UNSAFE")
    policy = json_object(read_file(path))
    roots = policy.get("protected_roots")
    require(isinstance(roots, list) and all(
        isinstance(item, dict) and item.get("kind") in KINDS
        and isinstance(item.get("path"), str) for item in roots), "INVALID_POLICY")
    for item in roots:
        absolute(item["path"])
    require(all(isinstance(policy.get(key), str)
                for key in ("approved_target_parent", "approved_local_parent")), "INVALID_POLICY")
    absolute(policy["approved_target_parent"])
    absolute(policy["approved_local_parent"])
    return policy, roots


def under_kind(path, roots, kind):
    return any(item["kind"] == kind and contains(absolute(item["path"]), path) for item in roots)


def install_binding(args, roots, checkout_state, fingerprint):
    repo, receipt_path = absolute(args.repo), absolute(args.install_receipt)
    require(under_kind(repo, roots, "repository") and under_kind(receipt_path, roots, "evidence"),
            "RELEASE_PATH_UNAPPROVED")
    kb_roots = [item for item in roots if item["kind"] == "knowledge_base"]
    protect(repo, kb_roots, "RELEASE")
    protect(receipt_path, kb_roots, "RELEASE")
    inspect_path(repo)
    inspect_release_file(receipt_path, "RECEIPT_UNSAFE")
    receipt = json_object(read_file(receipt_path))
    require(receipt.get("status") == "pass" and receipt.get("candidate") == args.candidate
            and receipt.get("minor") == "3.13" and receipt.get("readme_launcher") is True
            and re.fullmatch(r"(?:cpython|Python) 3\.13\.\S+", receipt.get("version", ""))
            and re.fullmatch(r"[0-9a-f]{64}", receipt.get("fingerprint", "")), "INVALID_INSTALL_RECEIPT")
    venv, runtime = absolute(receipt["venv"]), absolute(receipt["runtime"])
    require(under_kind(venv, roots, "install"), "INSTALL_PATH_UNAPPROVED")
    protect(venv, kb_roots, "RELEASE")
    protect(runtime, kb_roots, "RELEASE")
    executable = venv / "Scripts" / "cognia.exe"
    exe_id = inspect_release_file(executable, "EXECUTABLE_UNSAFE", single_link=False)
    inspect_release_file(runtime, "RUNTIME_UNSAFE", single_link=False)
    state = checkout_state(repo)
    require(matches(state["top"], repo) and state["head"] == args.candidate and state["tracked"] == "",
            "CHECKOUT_MISMATCH")
    require(fingerprint(venv) == receipt["fingerprint"], "INSTALL_FINGERPRINT_MISMATCH")
    return executable, exe_id, receipt, state


def check_observation(owner, found):
    for path, key in found.items():
        require(owner.entries.get(path) == key, "UNVERIFIED_STAGE_ENTRY")


def observe_stage(owner, name, paths, invoke, exits, stage):
    """Attribute changes only in stage paths checked immediately before launch."""
    check_owner(owner)
    check_observation(owner, inventory(paths))
    kind = {"backup": "output", "restore": "restore"}.get(name)
    seen = {}
    preexisting = set()

    def candidates():
        return children(owner.folder, lambda key: bool(
            re.fullmatch(rf"\.kb-{kind}-[0-9a-f]{{32}}", key)))

    if kind:
        preexisting.update(candidates())

    def observe():
        if kind:
            check_owner(owner)
            for path in candidates():
                if path not in preexisting and path not in seen:
                    try:
                        seen[path] = identity(inspect(path, True))
                    except FileNotFoundError:
                        continue

    safe = True
    try:
        return invoke(observe if kind else None)
    except ChildUnverified:
        safe = False
        raise
    finally:
        if safe and stage in exits:
            check_owner(owner)
            output = {}
            try:
                for path in seen:
                    if not missing(path) and identity(inspect(path, True)) == seen[path]:
                        inventory((path,), output)
                for path in paths:
                    if path == owner.folder / "backup" and not missing(path):
                        key = identity(inspect(path, True))
                        # The product can publish by replacing the owned empty target.
                        if key != owner.backup_id and not (exits[stage] == 0 or key in seen.values()):
                            continue
                    inventory((path,), output)
            finally:
                owner.entries.update(output)


def verify_layout(root, data, *, setup=False):
    docs = data.get("documents") if setup else data.get("import_roots", {}).get("documents")
    require(matches(data.get("service_root"), root / "service") and matches(docs, root / "documents"),
            "LAYOUT_PATH_MISMATCH")
    inspect_path(root / "service")
    inspect_path(root / "documents")


def check_bind(root, data, env):
    require(data.get("rebound") is True and data.get("config_written") is True
            and matches(data.get("service_root"), root / "service"), "REBIND_MISMATCH")
    config = Path(env["LOCALAPPDATA"]) / "cognia" / "service.toml"
    inspect_path(config, False)
    entries = tomllib.loads(read_file(config).decode("utf-8")).get("evidence", [])
    matching = [entry for entry in entries if matches(entry.get("service_root"), root / "service")]
    require(len(matching) == 1 and set(matching[0].get("import_roots", {})) == {"documents"}
            and matches(matching[0]["import_roots"]["documents"], root / "documents"),
            "CONFIG_BINDING_MISMATCH")
    verify_layout(root, matching[0])


def hit_reference(data):
    hits = data.get("hits")
    require(isinstance(hits, list) and len(hits) == 1 and isinstance(hits[0], dict),
            "SEARCH_HIT_COUNT")
    target, anchors = hits[0].get("target"), hits[0].get("anchors")
    require(isinstance(anchors, list) and len(anchors) == 1 and isinstance(anchors[0], dict),
            "SEARCH_ANCHOR_MISSING")
    anchor = anchors[0]
    for ref in (target, anchor.get("source")):
        require(isinstance(ref, dict) and isinstance(ref.get("kind"), str)
                and isinstance(ref.get("id"), str) and bool(ref["id"])
                and type(ref.get("revision")) is int and ref["revision"] > 0,
                "SEARCH_REFERENCE_MISSING")
    # The stored span has byte offsets and the CLI enriches it with its origin.
    origin, location = anchor.get("origin"), anchor.get("location")
    if isinstance(origin, dict):
        require(origin.get("root_id") == "documents" and origin.get("relative_path") == "notes.txt",
                "SEARCH_LOCATION_MISMATCH")
        start, end = anchor.get("start_byte"), anchor.get("end_byte")
    else:
        require(isinstance(location, dict) and location.get("path") == "notes.txt",
                "SEARCH_LOCATION_MISMATCH")
        start, end = location.get("start"), location.get("end")
    require(target["kind"] == "span" and type(start) is int and type(end) is int
            and 0 <= start < end <= len(NOTE), "SEARCH_SPAN_INVALID")
    return target, anchor


def check_bundle(owner, target, data):
    require(matches(data.get("backup"), target), "BACKUP_PATH_MISMATCH")
    check_owner(owner)
    contents = inventory((target,))
    check_observation(owner, contents)
    require(contents.get(target, (None, None, None))[2] == stat.S_IFDIR, "BACKUP_MISSING")
    manifest = target / MANIFEST
    rows = json_object(read_file(manifest)).get("files")
    require(isinstance(rows, list) and bool(rows) and len(rows) <= MAX_ENTRIES, "MANIFEST_EMPTY")
    expected = {}
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("path"), str)
                and type(row.get("size")) is int and row["size"] >= 0, "MANIFEST_ROW_INVALID")
        parts = row["path"].split("/")
        require(all(map(component, parts)), "MANIFEST_PATH_INVALID")
        path = target.joinpath(*parts)
        key = path_key(path)
        require(key not in expected and key != path_key(manifest), "MANIFEST_PATH_INVALID")
        expected[key] = row["size"]
    actual = {}
    for path, key in contents.items():
        if key[2] == stat.S_IFREG and path != manifest:
            if path_key(path) not in expected:
                # A file outside a published manifest is not attributable to the bundle.
                owner.entries.pop(path, None)
            actual[path_key(path)] = inspect(path, False).st_size
    require(expected == actual, "MANIFEST_INVENTORY_MISMATCH")
    require(type(data.get("files")) is int and type(data.get("bytes")) is int
            and data["files"] == len(rows) and data["bytes"] == sum(expected.values()),
            "MANIFEST_TOTAL_MISMATCH")
    require(inventory((target,)) == contents, "BUNDLE_CHANGED")
    return contents


def move_layout(owner, restored, moved):
    check_owner(owner)
    contents = inventory((restored,))
    check_observation(owner, contents)
    require(restored in contents and missing(moved), "MOVE_PATH_OCCUPIED")
    restored.rename(moved)
    for path, key in contents.items():
        owner.entries[moved / path.relative_to(restored)] = key
        del owner.entries[path]
    require(missing(restored) and inventory((moved,)) == {
        moved / path.relative_to(restored): key for path, key in contents.items()
    }, "MOVE_IDENTITY_MISMATCH")


def workflow(local, drive, backup, protected, exe, exe_id, execute, shared, private, journal):
    execute = launch if execute is None else execute
    env = profile_env(local, exe)
    profile = Path(env["USERPROFILE"])
    original, restored, moved = (local.folder / name for name in ("original", "restored", "moved"))
    workflow_end = time.monotonic() + 210

    def command(stage, name, *args, layout=None, on_drive=False, bundle=None):
        shared["stage"] = stage
        argv = [str(exe), "kb", name, *map(str, args)]
        selector = Path(env["COGNIA_HOME"]).parent if "COGNIA_HOME" in env else None
        paths = tuple(dict.fromkeys(path for path in (profile, layout, selector) if path is not None))
        check_owner(local)
        check_observation(local, inventory((profile,)))
        require(inspect_release_file(exe, "EXECUTABLE_UNSAFE", single_link=False) == exe_id,
                "EXECUTABLE_CHANGED")
        record(journal, {"stage_started": stage, "argv": argv, "selector": env.get("COGNIA_HOME"),
                         "owned": {str(path): key for scope in (local, drive)
                                   for path, key in scope.entries.items()}})

        def invoke(observe):
            if on_drive:
                guard_backup(backup, drive, protected)
            if bundle is not None:
                check_owner(drive)
                require(inventory((backup,)) == bundle and missing(layout), "RESTORE_INPUT_CHANGED")
            timeout = min(30, workflow_end - time.monotonic())
            require(timeout > 0, "WORKFLOW_DEADLINE")
            shared["exits"][stage] = None
            reply = execute(argv, env=env.copy(), timeout=timeout, observe=observe)
            code, out, err = reply
            shared["exits"][stage] = code
            event = {"stage": stage, "exit": code, "stdout": out, "stderr": err}
            private["commands"].append(event)
            record(journal, event)
            return reply

        if on_drive:
            def backup_command(_):
                return observe_stage(drive, name, (backup,), invoke, shared["exits"], stage)

            reply = observe_stage(local, None, paths, backup_command, shared["exits"], stage)
        else:
            reply = observe_stage(local, name, paths, invoke, shared["exits"], stage)
        code, out, _ = reply
        require(code == 0, "PRODUCT_EXIT")
        value = json_object(out)
        require(value.get("status") == "OK" and "error" in value and value["error"] is None
                and isinstance(value.get("data"), dict), "PRODUCT_RESPONSE")
        return value["data"]

    # Both guard calls use the same path and ownership check as the refusal controls.
    shared["stage"] = "backup_admission"
    guard_backup(backup, drive, protected)
    require(missing(original), "SETUP_PATH_OCCUPIED")
    verify_layout(original, command("setup", "setup", original, layout=original), setup=True)
    env["COGNIA_HOME"] = str(original / "service")
    create_file(local, original / "documents" / "notes.txt", NOTE)
    added = command("ingest", "ingest", "--root-id", "documents", layout=original)
    require(type(added.get("counts", {}).get("added")) is int and added["counts"]["added"] == 1
            and [item.get("path") for item in added.get("files", []) if item.get("status") == "added"]
            == ["notes.txt"], "INGEST_COUNT_MISMATCH")
    original_hit = hit_reference(command("search_original", "search", "turnstone", layout=original))
    shared["stage"] = "backup_guard"
    guard_backup(backup, drive, protected)
    copied = command("backup", "backup", backup, on_drive=True)
    shared["stage"] = "backup_manifest"
    bundle = check_bundle(drive, backup, copied)
    verify_layout(restored, command("restore", "restore", backup, restored,
                                    layout=restored, bundle=bundle))
    env["COGNIA_HOME"] = str(restored / "service")
    check_bind(restored, command("rebind_restored", "rebind", layout=restored), env)
    require(hit_reference(command("search_restored", "search", "turnstone", layout=restored))
            == original_hit, "RESTORED_HIT_CHANGED")
    note = restored / "documents" / "notes.txt"
    inspect_path(note, False)
    require(read_file(note, len(NOTE)) == NOTE, "RESTORED_NOTE_CHANGED")

    shared["stage"] = "move"
    move_layout(local, restored, moved)
    env["COGNIA_HOME"] = str(moved / "service")
    check_bind(moved, command("rebind_moved", "rebind", "--from", restored / "service", layout=moved), env)
    require(hit_reference(command("search_moved", "search", "turnstone", layout=moved))
            == original_hit, "MOVED_HIT_CHANGED")
    note = moved / "documents" / "notes.txt"
    inspect_path(note, False)
    require(read_file(note, len(NOTE)) == NOTE, "MOVED_NOTE_CHANGED")


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("INVALID_ARGUMENTS", message)


def arguments(argv):
    parser = Arguments(allow_abbrev=False)
    for name in ("repo", "candidate", "install-receipt", "local-parent", "target-parent", "private-policy"):
        parser.add_argument("--" + name, required=True)
    return parser.parse_args(argv)


def run(argv, *, execute=None, checkout_state=checkout, fingerprint=package_fingerprint):
    shared = {"status": "FAIL", "stage": "release_binding", "reason": "INCOMPLETE",
              "candidate": None, "tool_revision": None, "exits": {}, "cleanup_verified": False,
              "not_checked": UNCHECKED, "outside_scope": OUTSIDE_SCOPE}
    private = {"commands": [], "observation": None, "cleanup": {}}
    owners = []
    journal = None
    quiescent = True
    with ExitStack() as stack:
        try:
            shared["tool_revision"] = hashlib.sha256(read_file(Path(__file__).absolute())).hexdigest()
            args = arguments(argv)
            require(bool(re.fullmatch(r"[0-9a-f]{40}", args.candidate)), "INVALID_CANDIDATE")
            shared["candidate"] = args.candidate
            policy_path = absolute(args.private_policy)
            policy, protected = read_policy(policy_path)
            require(under_kind(policy_path, protected, "evidence"), "POLICY_PATH_UNAPPROVED")
            kb_roots = [item for item in protected if item["kind"] == "knowledge_base"]
            protect(policy_path, kb_roots, "POLICY")
            local = absolute(args.local_parent)
            approved_local = absolute(policy["approved_local_parent"])
            approved_target = absolute(policy["approved_target_parent"])
            require(not overlaps(policy_path.parent, approved_target), "EVIDENCE_OVERLAPS_TARGET")
            try:
                proposed_target = absolute(args.target_parent)
            except Refused:
                proposed_target = None
            require(proposed_target is None or not overlaps(policy_path.parent, proposed_target),
                    "EVIDENCE_OVERLAPS_TARGET")
            require(not overlaps(policy_path.parent, approved_local) and
                    not overlaps(policy_path.parent, local), "EVIDENCE_OVERLAPS_LOCAL")

            # Reject unapproved local and overlapping work paths before opening the journal.
            shared["stage"] = "local_admission"
            require(path_key(local) == path_key(approved_local), "LOCAL_UNAPPROVED")
            if proposed_target is not None and path_key(proposed_target) == path_key(approved_target):
                shared["stage"] = "target_admission"
                require(not overlaps(proposed_target, local), "TARGET_OVERLAPS_LOCAL")
            shared["stage"] = "release_binding"

            evidence = policy_path.parent / f"rp2-{secrets.token_hex(16)}.jsonl"
            journal = stack.enter_context(evidence.open("x", encoding="utf-8"))
            private["evidence"] = str(evidence)
            record(journal, {"candidate": args.candidate, "tool_revision": shared["tool_revision"],
                             "policy": str(policy_path), "repo": args.repo,
                             "install_receipt": args.install_receipt, "local_parent": args.local_parent,
                             "target_parent": args.target_parent})
            exe, exe_id, install, state = install_binding(args, protected, checkout_state, fingerprint)
            record(journal, {"install": install, "checkout": state, "executable": str(exe),
                             "executable_id": exe_id})
            shared["stage"] = "local_admission"
            protect(local, protected, "LOCAL")
            local_id = identity(inspect_path(local))
            shared["stage"] = "target_admission"
            target = absolute(args.target_parent)
            require(path_key(target) == path_key(approved_target), "TARGET_UNAPPROVED")
            protect(target, protected, "TARGET")
            drive_id = identity(inspect_path(target))
            shared["stage"] = "allocate_local"
            local_run = allocate_run(local, owners, journal, expected=local_id)
            shared["stage"] = "allocate_target"
            drive_run = allocate_run(target, owners, journal, expected=drive_id)
            shared["stage"] = "drive_probe"
            probe_target(drive_run)
            record(journal, {"drive_probe": "exclusive write, reopen, byte comparison and verified removal"})
            shared["stage"] = "allocate_backup"
            backup = allocate_backup(drive_run)
            workflow(local_run, drive_run, backup, protected, exe, exe_id, execute, shared, private, journal)
            shared.update(status="PASS", stage="complete", reason="OK")
        except ChildUnverified as exc:
            quiescent = False
            shared["reason"] = "CHILD_EXIT_UNVERIFIED"
            private["observation"] = {"type": type(exc).__name__, "message": str(exc)}
        except (Exception, KeyboardInterrupt) as exc:
            code = exc.code if isinstance(exc, Refused) else (
                "INTERRUPTED" if isinstance(exc, KeyboardInterrupt) else "OPERATION_FAILED")
            if shared["stage"] in {"target_admission", "drive_probe"} and isinstance(exc, (OSError, Refused)):
                shared["status"] = "NOT_RUN"
                if isinstance(exc, OSError):
                    code = "DRIVE_PROBE_ERROR" if shared["stage"] == "drive_probe" else "TARGET_UNAVAILABLE"
            shared["reason"] = code
            private["observation"] = {"type": type(exc).__name__, "message": str(exc),
                                      "errno": getattr(exc, "errno", None),
                                      "winerror": getattr(exc, "winerror", None)}
        finally:
            if owners:
                deadline = time.monotonic() + 90
                for owner in reversed(owners):
                    errors = cleanup(owner, deadline) if quiescent else ["child exit unverified"]
                    private["cleanup"][str(owner.folder)] = errors
            verified = all(not errors for errors in private["cleanup"].values())
            shared["cleanup_verified"] = private["cleanup_verified"] = verified
            if not verified:
                private["workflow_result"] = shared.copy()
                shared.update(status="FAIL", stage="cleanup", reason="CLEANUP_UNVERIFIED")
            try:
                record(journal, {"result": shared, "observation": private["observation"],
                                 "cleanup": private["cleanup"]})
            except OSError as exc:
                private["evidence_error"] = str(exc)
                shared.update(status="FAIL", stage="evidence", reason="EVIDENCE_WRITE_FAILED")
    return {"exit_code": {"PASS": 0, "FAIL": 1, "NOT_RUN": 2}[shared["status"]],
            "shared": shared, "private": private}


if __name__ == "__main__":
    import sys

    result = run(sys.argv[1:])
    print(json.dumps(result["shared"]))
    raise SystemExit(result["exit_code"])
