"""The link server started as a program (hermes-serve HR2), invented text only.

Every child runs inside a kill-on-close Windows job. Product names are imported inside test
bodies, so a missing one fails its own test.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tomllib
from types import SimpleNamespace

import psutil
import pytest
from mcp import types
from mcp.client.stdio import get_default_environment

from tests.fixtures.hermes_link.contract import build_export
from tests.mcp.test_hermes_link import (
    _ALPHA_TEXT,
    _HEX32,
    _KEY_LINE,
    _WITHDRAWN,
    PROTOCOL_VERSION,
    _outcome,
)
from tests.retrieval.canon_fixtures import entry, write_allowlist, write_export

_ROOT = Path(__file__).resolve().parents[2]
_MODULE = "cognia.mcp.hermes_link"
_BLANKET_KO = "겨울 담요는 파란 상자에 보관한다."
_USAGE = "error INVALID_REQUEST: Usage: python -m cognia.mcp.hermes_link FOLDER"
_MISMATCH = "error EXPORT_MISMATCH: The folder does not hold an admitted invented export."
_INTERNAL = "error INTERNAL: Unexpected internal error."
_OUTPUT_CAP = 1_048_576
_CLEANUP_SECONDS = 5.0
_RESULTS = {"server/discover": types.DiscoverResult, "tools/call": types.CallToolResult}

_on_windows = pytest.mark.skipif(sys.platform != "win32", reason="the process helper uses a Windows job")


def _unique(pairs: list) -> dict:
    """An object's members as a dict; a repeated name fails before the last value can hide it."""
    found = dict(pairs)
    assert len(found) == len(pairs), f"a member twice: {[key for key, _ in pairs]}"
    return found


# ---- the one process helper -----------------------------------------------


class _Child:
    """A process tree in its own job; every wait for a line or an exit has one deadline."""

    def __init__(self, folder: Path, arguments: list[str], limit: float, paths: tuple[Path, ...]) -> None:
        import win32job

        self._win32job = win32job
        self.process = None
        self._assigned = False
        self._readers: list[threading.Thread] = []  # those that started
        self._failure: str | None = None
        self._job = win32job.CreateJobObject(None, "")  # not inherited
        try:
            self._start(folder, arguments, limit, paths)
        except BaseException as error:
            self.end(error)
            raise

    def _start(self, folder: Path, arguments: list[str], limit: float, paths: tuple[Path, ...]) -> None:
        win32job, job = self._win32job, self._job
        information = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        flags = information["BasicLimitInformation"]["LimitFlags"]
        flags |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        flags &= ~(win32job.JOB_OBJECT_LIMIT_BREAKAWAY_OK | win32job.JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK)
        information["BasicLimitInformation"]["LimitFlags"] = flags
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, information)
        environment = get_default_environment() | {
            "PYTHONPATH": os.pathsep.join(map(str, (_ROOT / "src", *paths))),
            "PYTHONIOENCODING": "ascii",
        }
        process = self.process = subprocess.Popen(
            [sys.executable, *arguments], cwd=folder, env=environment, bufsize=0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW | 0x00000004,  # CREATE_SUSPENDED
        )
        win32job.AssignProcessToJobObject(job, int(process._handle))
        self._assigned = True
        self._deadline = time.monotonic() + limit
        self._changed = threading.Condition()
        self._output = {"stdout": bytearray(), "stderr": bytearray()}
        self._ended: set[str] = set()
        self._consumed = 0
        self._sent = 0
        for name in self._output:
            reader = threading.Thread(target=self._drain, args=(name, getattr(process, name)), daemon=True)
            reader.start()
            self._readers.append(reader)
        psutil.Process(process.pid).resume()

    def _drain(self, name: str, pipe) -> None:
        data = self._output[name]
        try:
            while chunk := pipe.read(65_536):
                with self._changed:
                    if len(data) + len(chunk) > _OUTPUT_CAP:
                        self._failure = f"more than 1 MiB on {name}"
                        return
                    data += chunk
                    self._changed.notify_all()
        except (OSError, ValueError) as error:
            self._failure = f"reading {name}: {error!r}"
        finally:
            with self._changed:
                self._ended.add(name)
                self._changed.notify_all()

    def _remaining(self) -> float:
        return max(0.0, self._deadline - time.monotonic())

    def limit(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def send(self, frame: bytes) -> None:
        try:
            assert self.process.stdin.write(frame) == len(frame)
        except OSError:  # the child is gone; the missing answer reports it
            pass

    def line(self) -> bytes | None:
        """The next whole output line with its LF, or None when the output has ended."""
        data = self._output["stdout"]
        with self._changed:
            while True:
                assert self._failure is None, self._failure
                end = data.find(b"\n", self._consumed)
                if end >= 0:
                    found = bytes(data[self._consumed:end + 1])
                    self._consumed = end + 1
                    return found
                if "stdout" in self._ended:
                    return None
                if not self._remaining():
                    raise TimeoutError("no output line in time")
                self._changed.wait(self._remaining())

    def request(self, method: str, *, answer: str = "result", **params) -> tuple[bytes, dict]:
        """One request; the envelope, the ID and the answer are checked."""
        self._sent += 1
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        frame = {"jsonrpc": "2.0", "id": self._sent, "method": method, "params": params}
        self.send((json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8"))
        line = self.line()
        if line is None:
            code = self.exit_code()
            self._join()
            raise AssertionError(
                f"output ended without a {method} result: exit {code}, "
                f"stdout {bytes(self._output['stdout'][:200])!r}, "
                f"stderr {bytes(self._output['stderr'][-600:])!r}"
            )
        try:
            message = json.loads(line.decode("utf-8"), object_pairs_hook=_unique)
        except ValueError as error:
            raise AssertionError(f"not a {method} answer: {line[:200]!r}") from error
        assert type(message) is dict, message
        assert set(message) == {"jsonrpc", "id", answer}, message
        assert message["jsonrpc"] == "2.0", message
        assert type(message["id"]) is int and message["id"] == self._sent, message
        value = message[answer]
        if answer == "error":
            assert type(value) is dict, message
            assert type(value.get("code")) is int and type(value.get("message")) is str, message
        else:
            try:
                _RESULTS[method].model_validate(value)
            except ValueError as error:
                raise AssertionError(f"not a {method} result: {message}") from error
        return line, message

    def close_input(self) -> None:
        self.process.stdin.close()

    def exit_code(self) -> int:
        try:
            return self.process.wait(self._remaining())
        except subprocess.TimeoutExpired:
            raise TimeoutError("no exit in time") from None

    def pids(self) -> set[int]:
        return set(self._win32job.QueryInformationJobObject(self._job, self._win32job.JobObjectBasicProcessIdList))

    def active(self) -> int:
        kind = self._win32job.JobObjectBasicAccountingInformation
        return self._win32job.QueryInformationJobObject(self._job, kind)["ActiveProcesses"]

    def _await_empty(self) -> None:
        deadline = time.monotonic() + _CLEANUP_SECONDS
        while count := self.active():
            assert time.monotonic() < deadline, f"{count} processes still active in the job"
            time.sleep(0.02)

    def _join(self) -> None:
        """Every reader, within one budget; the first failure is raised after the last one."""
        deadline = time.monotonic() + _CLEANUP_SECONDS
        errors: list[BaseException] = []
        for reader in self._readers:
            try:
                reader.join(max(0.0, deadline - time.monotonic()))
                assert not reader.is_alive(), "a reader thread did not end"
            except BaseException as error:  # noqa: BLE001 - raised after the last reader
                errors.append(error)
        if errors:
            raise errors[0]

    def _close_job(self) -> None:
        """Close the job handle, once."""
        if self._job is not None:
            self._job.Close()
            self._job = None

    def natural_end(self) -> tuple[int, bytes, bytes]:
        """Exit code, the output after the last line read and the errors; the job is not terminated."""
        code = self.exit_code()
        self._await_empty()
        self._join()
        assert self._failure is None, self._failure
        return code, bytes(self._output["stdout"][self._consumed:]), bytes(self._output["stderr"])

    def end(self, primary: BaseException | None = None) -> None:
        """End the whole tree and release what was acquired, each step whatever the others do.

        With `primary` on its way out, the first clean-up error becomes a note on it; without,
        that error is raised.
        """
        errors: list[BaseException] = []

        def attempt(step) -> bool:
            try:
                step()
            except BaseException as error:  # noqa: BLE001 - reported after the last step
                errors.append(error)
                return False
            return True

        process = self.process
        if self._assigned:
            emptied = attempt(lambda: self._win32job.TerminateJobObject(self._job, 1))
            if not (emptied and attempt(self._await_empty)):
                attempt(self._close_job)  # kill-on-close ends the tree before the waits below
        elif process is not None:
            attempt(process.kill)  # suspended, and in no job
        if process is not None:
            attempt(lambda: process.wait(_CLEANUP_SECONDS))
            attempt(self._join)
        attempt(self._close_job)
        if process is not None:
            for pipe in (process.stdin, process.stdout, process.stderr):
                attempt(pipe.close)
            attempt(process._handle.Close)
        if errors:
            if primary is None:
                raise errors[0]
            primary.add_note(f"first cleanup error: {errors[0]!r}")
        elif primary is None:
            assert self._failure is None, self._failure


@contextmanager
def _child(folder: Path, *arguments: str, limit: float = 60.0, paths: tuple[Path, ...] = ()):
    child = _Child(folder, list(arguments), limit, paths)
    try:
        yield child
    except BaseException as error:
        child.end(error)
        raise
    child.end()


def _served(folder: Path, *arguments: str):
    """The command of the module docstring, from an empty working folder."""
    return _child(folder, "-P", "-B", "-m", _MODULE, *arguments)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def _script(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / "harness" / f"{name}.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _call(child: _Child, name: str, **arguments) -> tuple[bool, dict]:
    result = child.request("tools/call", name=name, arguments=arguments)[1]["result"]
    return _outcome(types.CallToolResult.model_validate(result))


def _hit(target: str, label: str, line: int, excerpt: str) -> tuple[bool, dict]:
    assert _HEX32.fullmatch(target)
    return False, {"hits": [{"target": target, "label": label, "line": line, "excerpt": excerpt}]}


_ALPHA_READ = (False, {"label": "demo-alpha", "first": 1, "last": 5, "text": _ALPHA_TEXT})


def _spare_key(child: _Child) -> str:
    """One exact "spare key" search; its target."""
    error, found = _call(child, "kb_search", query="spare key")
    target = found["hits"][0]["target"]
    assert (error, found) == _hit(target, "demo-alpha", 2, _KEY_LINE)
    return target


# ---- HR2-1 ----------------------------------------------------------------


_CLIENT = f"""\
import json, os, sys

import anyio
import mcp.client.session as session_module
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

session_module.DISCOVER_TIMEOUT_SECONDS = 60


def report(key, value):
    print(json.dumps({{key: value.model_dump(mode="json", by_alias=True, exclude_none=True)}}), flush=True)


async def main():
    server = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-B", "-m", "{_MODULE}", sys.argv[1]],
        env={{name: os.environ[name] for name in ("PYTHONPATH", "PYTHONIOENCODING")}},
    )
    async with stdio_client(server, errlog=sys.stderr) as streams:
        async with ClientSession(*streams, read_timeout_seconds=60) as session:
            report("discovery", await session.discover())
            report("listing", await session.list_tools())
            targets = []
            for query in ("spare key", "\\uaca8\\uc6b8 \\ub2f4\\uc694", "winter sail cover"):
                result = await session.call_tool("kb_search", {{"query": query}})
                report(query, result)
                targets += [hit["target"] for hit in result.structured_content["hits"]]
            report("read", await session.call_tool("kb_read", {{"target": targets[0]}}))


anyio.run(main)
"""
_REPORTS = ("discovery", "listing", "spare key", "겨울 담요", "winter sail cover", "read")


def _reports(output: bytes, expected: tuple[str, ...]) -> dict:
    """One JSON object with one member per line, the keys in order exactly `expected`."""
    keys: list[str] = []
    reports: dict = {}
    for line in output.splitlines():
        try:
            report = json.loads(line, object_pairs_hook=_unique)
        except ValueError as error:
            raise AssertionError(f"not a report: {line[:200]!r}") from error
        assert type(report) is dict and len(report) == 1, line[:200]
        keys += report
        reports |= report
    assert keys == list(expected), keys
    return reports


@_on_windows
def test_client_lists_and_calls(tmp_path: Path, work: Path) -> None:
    client = _script(tmp_path, "client", _CLIENT)
    for name in ("A", "B"):
        export = build_export(tmp_path / name, name, True)
        with _child(work, "-P", "-B", str(client), str(export), limit=90) as child:
            code, output, errors = child.natural_end()
        assert output.startswith(b'{"discovery":'), f"no discovery result: client exit {code}, {[line for line in errors.splitlines() if b'Error' in line][-1:]}"
        assert (code, errors) == (0, b"")
        seen = _reports(output, _REPORTS)

        discovery = seen["discovery"]
        assert discovery["supportedVersions"] == [PROTOCOL_VERSION]
        assert "tools" in discovery["capabilities"]
        assert not {"prompts", "resources"} & set(discovery["capabilities"])
        listing = seen["listing"]
        assert "nextCursor" not in listing
        assert [(tool["name"], tool["inputSchema"]) for tool in listing["tools"]] == [
            (tool, {
                "type": "object",
                "properties": {field: {"type": "string"}},
                "required": [field],
                "additionalProperties": False,
            })
            for tool, field in (("kb_search", "query"), ("kb_read", "target"))
        ]

        def outcome(key: str) -> tuple[bool, dict]:
            return _outcome(types.CallToolResult.model_validate(seen[key]))

        for query, label, line, excerpt in (
            ("spare key", "demo-alpha", 2, _KEY_LINE),
            ("겨울 담요", "demo-beta", 2, _BLANKET_KO),
            ("winter sail cover", "demo-delta", 1, "The winter sail cover is stored in the loft."),
        ):
            if (name, label) == ("B", "demo-delta"):
                assert outcome(query) == (False, {"hits": []})
                continue
            error, found = outcome(query)
            assert (error, found) == _hit(found["hits"][0]["target"], label, line, excerpt)
        assert outcome("read") == _ALPHA_READ


# ---- HR2-2 ----------------------------------------------------------------


def _changed_byte(folder: Path, name: str) -> Path:
    path = build_export(folder, "A", True) / name
    data = bytearray(path.read_bytes())
    data[-2] ^= 1
    path.write_bytes(bytes(data))
    return folder


def _foreign(folder: Path) -> Path:
    write_export(folder, [entry("demo-alpha", "An invented sentence about a pier.\n")], ())
    write_allowlist(folder, ["demo-alpha"], recipient="local")
    return folder


_REFUSED = {
    "help": lambda folder: "--help",
    "export": lambda folder: str(_changed_byte(folder, "export.jsonl")),
    "allowlist": lambda folder: str(_changed_byte(folder, "allowlist.json")),
    "foreign": lambda folder: str(_foreign(folder)),
}


@_on_windows
@pytest.mark.parametrize("case", _REFUSED)
def test_refused_folder_ends_the_process(tmp_path: Path, work: Path, case: str) -> None:
    argument = _REFUSED[case](tmp_path / "refused")
    with _served(work, argument) as child:  # standard input stays open and silent
        assert child.natural_end() == (1, b"", (_MISMATCH + "\r\n").encode("ascii"))


class _Context:
    """A replaced `stdio_server()` that records its entry and its end."""

    def __init__(self, events: list, streams: tuple) -> None:
        self._events, self._streams = events, streams

    async def __aenter__(self):
        self._events.append(("enter",))
        return self._streams

    async def __aexit__(self, *exc) -> None:
        self._events.append(("exit",))


def test_admission_comes_before_the_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cognia.mcp.hermes_link import main

    from mcp.server.lowlevel import Server

    from cognia.application.hermes_link import Refused
    from cognia.mcp import hermes_link

    events: list = []
    snapshot, streams = object(), (object(), object())
    refusal = [Refused("EXPORT_MISMATCH")]

    def admit(folder):
        events.append(("admit", folder))
        if refusal:
            raise refusal.pop()
        return snapshot

    def stdio_server():
        events.append(("factory",))
        return _Context(events, streams)

    class Session:
        def __init__(self, given) -> None:
            events.append(("session", given))

        def close(self) -> None:
            pass

    async def run(self, read_stream, write_stream, *args, **kwargs) -> None:
        events.append(("run", read_stream, write_stream))

    monkeypatch.setattr(hermes_link, "admit", admit)
    monkeypatch.setattr(hermes_link, "stdio_server", stdio_server)
    monkeypatch.setattr(hermes_link, "Session", Session)
    monkeypatch.setattr(Server, "run", run)

    assert main([str(tmp_path)]) == 1
    assert events == [("admit", tmp_path)]
    assert capsys.readouterr() == ("", _MISMATCH + "\n")

    events.clear()
    assert main([str(tmp_path)]) == 0
    assert events == [
        ("admit", tmp_path), ("factory",), ("enter",), ("session", snapshot), ("run", *streams), ("exit",),
    ]
    assert events[3][1] is snapshot
    assert events[4][1] is streams[0] and events[4][2] is streams[1]
    assert capsys.readouterr() == ("", "")


# ---- HR2-3 ----------------------------------------------------------------


@_on_windows
@pytest.mark.parametrize("arguments", [(), ("missing", "second")], ids=["none", "two"])
def test_wrong_arguments_end_the_process(work: Path, arguments: tuple[str, ...]) -> None:
    with _served(work, *arguments) as child:  # standard input stays open and silent
        assert child.natural_end() == (2, b"", (_USAGE + "\r\n").encode("ascii"))


# ---- HR2-4 ----------------------------------------------------------------


@_on_windows
def test_session_ends_with_its_input(tmp_path: Path, work: Path) -> None:
    export = build_export(tmp_path / "a", "A", True)
    with _served(work, str(export)) as child:
        discovery, _ = child.request("server/discover")
        search, _ = child.request("tools/call", name="kb_search", arguments={"query": "겨울 담요"})
        for line in (discovery, search):
            assert line.endswith(b"\n") and b"\r" not in line
        assert _BLANKET_KO.encode("utf-8") in search
        assert child.process.poll() is None
        child.close_input()
        assert child.natural_end() == (0, b"", b"")


# ---- HR2-5 ----------------------------------------------------------------


@_on_windows
def test_each_start_has_its_own_session(tmp_path: Path, work: Path) -> None:
    export = build_export(tmp_path / "a", "A", True)
    with _served(work, str(export)) as child:
        child.request("server/discover")
        refused = child.request(
            "tools/call", answer="error", name="kb_search", arguments={"query": "spare key", "extra": "x"}
        )[1]["error"]
        assert (refused["code"], refused["message"]) == (types.INVALID_PARAMS, "Invalid link request.")
        first = _spare_key(child)
        for _ in range(2):
            _spare_key(child)
        assert _call(child, "kb_search", query="spare key") == (
            True, {"code": "SEARCH_LIMIT", "message": "This session has used its searches."},
        )
        assert _call(child, "kb_read", target=first) == _ALPHA_READ

    with _served(work, str(export)) as child:
        child.request("server/discover")
        assert _call(child, "kb_read", target=first) == (
            True, {"code": "UNKNOWN_TARGET", "message": "The target is not known in this session."},
        )
        assert _call(child, "kb_read", target=_spare_key(child)) == _ALPHA_READ


# ---- HR2-6 ----------------------------------------------------------------


# Runs one module as `__main__` under an audit hook and prints what the hook saw.
_OBSERVER = """\
import json, os, runpy, sys

record = {
    "writes": [], "copies": [], "changes": [], "processes": [], "databases": [], "addresses": [],
    "cognia": None,
}
CHANGES = {
    "os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.link", "os.symlink", "os.truncate",
    "shutil.rmtree", "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.make_archive",
    "shutil.unpack_archive", "tempfile.mkstemp", "tempfile.mkdtemp", "_winapi.CreateFile",
    "_winapi.CreateJunction", "_winapi.CopyFile2",
}
PROCESSES = {
    "subprocess.Popen", "_winapi.CreateProcess", "os.system", "os.spawn", "os.exec",
    "os.startfile", "os.startfile/2", "os.posix_spawn",
}
WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
watching = True


def hook(event, args):
    if not watching:
        return
    if event == "open":
        path, mode, flags = args
        if set(mode or "") & set("wax+") or (flags or 0) & WRITING:
            record["writes"].append([isinstance(path, int), str(path)])
    elif event in CHANGES:
        record["changes"].append([event, str(args[0])])
    elif event in PROCESSES:
        record["processes"].append(event)
    elif event == "sqlite3.connect":
        record["databases"].append(str(args[0]))
    elif event in ("socket.bind", "socket.connect"):
        record["addresses"].append([event, args[1][0]])


real_dup = os.dup


def dup(fd):
    copy = real_dup(fd)
    if watching and fd == 1:
        record["copies"].append(copy)
    return copy


os.dup = dup
sys.addaudithook(hook)
import cognia

record["cognia"] = cognia.__file__
module = sys.argv.pop(1)
try:
    runpy.run_module(module, run_name="__main__", alter_sys=True)
finally:
    watching = False
    print(json.dumps(record), file=sys.stderr)
"""


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every name under `folder`, with the bytes of each file."""
    return {
        path.relative_to(folder).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in folder.rglob("*")
    }


def _record(errors: bytes) -> dict:
    lines = errors.splitlines()
    assert len(lines) == 1, errors[-600:]
    return json.loads(lines[0])


def _only_stdout_copy(record: dict) -> None:
    """One copy of standard output was made, and the one writing open is of that very copy.

    A number names a descriptor only while it is open; the SDK never closes its copy.
    """
    copies, writes = record["copies"], record["writes"]
    assert len(copies) == 1 and writes == [[True, str(copies[0])]], (copies, writes)


@_on_windows
def test_process_opens_nothing_for_writing(tmp_path: Path, work: Path) -> None:
    observer = _script(tmp_path, "observer", _OBSERVER)
    export = build_export(tmp_path / "a", "A", True)
    before = _tree(export), _tree(work)
    with _child(work, "-P", "-B", str(observer), _MODULE, str(export)) as child:
        child.request("server/discover")
        assert _call(child, "kb_read", target=_spare_key(child)) == _ALPHA_READ
        child.close_input()
        code, output, errors = child.natural_end()
    assert (code, output) == (0, b"")
    record = _record(errors)
    assert Path(record["cognia"]).is_relative_to(_ROOT / "src")
    # The one writing open: the SDK's wrap of its copy of standard output.
    _only_stdout_copy(record)
    assert record["changes"] == []
    assert record["processes"] == []
    assert record["databases"] and set(record["databases"]) == {":memory:"}
    assert record["addresses"] and {host for _, host in record["addresses"]} == {"127.0.0.1"}
    assert (_tree(export), _tree(work)) == before


@_on_windows
def test_observer_reports_writes(tmp_path: Path, work: Path) -> None:
    observer = _script(tmp_path, "observer", _OBSERVER)
    _script(tmp_path, "planted", (
        "import os, subprocess, sys\n"
        "with open('written.txt', 'w') as handle:\n"
        "    handle.write('invented')\n"
        "os.mkdir('made')\n"
        "subprocess.run([sys.executable, '-B', '-c', 'pass'], check=True)\n"
    ))
    before = _tree(work)
    with _child(work, "-P", "-B", str(observer), "planted", paths=(tmp_path / "harness",)) as child:
        code, _, errors = child.natural_end()
    assert code == 0, errors[-600:]
    record = _record(errors)
    assert [False, "written.txt"] in record["writes"]
    assert ["os.mkdir", "made"] in record["changes"]
    assert "subprocess.Popen" in record["processes"]
    assert _tree(work) == before | {"written.txt": b"invented", "made": None}


# ---- HR2-7 ----------------------------------------------------------------


@_on_windows
def test_process_leaves_nothing_running(tmp_path: Path, work: Path) -> None:
    export = build_export(tmp_path / "a", "A", True)
    with _served(work, str(export)) as child:
        child.request("server/discover")
        _spare_key(child)
        assert child.process.poll() is None

        pids = child.pids()
        assert pids and len(pids) == child.active()
        processes = {pid: psutil.Process(pid) for pid in pids}
        sockets = {pid: process.net_connections(kind="inet") for pid, process in processes.items()}
        assert child.pids() == pids  # the inspected tree is still the whole tree

        # The product interpreter: the innermost process that runs the module.
        running = [
            process for process in processes.values()
            if process.name().lower().startswith("python") and _MODULE in process.cmdline()
        ]
        parents = {process.ppid() for process in running}
        (product,) = [process.pid for process in running if process.pid not in parents]

        for pid, connections in sockets.items():
            for connection in connections:
                assert connection.status != psutil.CONN_LISTEN, (pid, connection)
                assert connection.raddr, (pid, connection)
                assert (connection.laddr.ip, connection.raddr.ip) == ("127.0.0.1", "127.0.0.1")
        if pair := sockets[product]:
            assert [connection.status for connection in pair] == [psutil.CONN_ESTABLISHED] * 2
            assert pair[0].laddr == pair[1].raddr and pair[1].laddr == pair[0].raddr

        child.close_input()
        assert child.natural_end() == (0, b"", b"")


_STUCK = """\
import os, subprocess, sys, time

nested = subprocess.Popen(
    [sys.executable, "-B", "-c", "import time; time.sleep(600)"], stdin=subprocess.PIPE
)
print(os.getpid(), nested.pid, flush=True)
time.sleep(600)
"""


@_on_windows
def test_helper_ends_a_stuck_tree(tmp_path: Path, work: Path) -> None:
    stuck = _script(tmp_path, "stuck", _STUCK)
    with _child(work, "-P", "-B", str(stuck)) as child:
        found = [psutil.Process(int(pid)) for pid in child.line().split()]
        recorded = [(process.pid, process.create_time()) for process in found]
        assert len({pid for pid, _ in recorded}) == 2
        child.limit(3)
        with pytest.raises(TimeoutError):
            child.exit_code()
        assert [(process.pid, process.create_time()) for process in found if process.is_running()] == recorded
    _, alive = psutil.wait_procs(found, timeout=_CLEANUP_SECONDS)
    assert alive == []


# ---- HR2-8 ----------------------------------------------------------------


def test_unexpected_error_is_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cognia.mcp.hermes_link import main

    from mcp.server.lowlevel import Server

    from cognia.mcp import hermes_link

    export = build_export(tmp_path / "a", "A", True)
    marker = "quillmarker"

    def fail(folder):
        raise RuntimeError(marker)

    with monkeypatch.context() as patch:
        patch.setattr(hermes_link, "admit", fail)
        assert main([str(export)]) == 1
    assert capsys.readouterr() == ("", _INTERNAL + "\n")

    events: list = []

    async def run(self, *args, **kwargs):
        events.append(("run",))
        raise RuntimeError(marker)

    monkeypatch.setattr(hermes_link, "stdio_server", lambda: _Context(events, (object(), object())))
    monkeypatch.setattr(Server, "run", run)
    assert main([str(export)]) == 1
    assert events == [("enter",), ("run",), ("exit",)]
    assert capsys.readouterr() == ("", _INTERNAL + "\n")


# ---- HR2-9 ----------------------------------------------------------------


def test_no_other_command_is_shipped() -> None:
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["scripts"] == {"cognia": "cognia.cli.main:main"}


# ---- HR3-6 ----------------------------------------------------------------


_WINTER = "The winter sail cover is stored in the loft."
_UNKNOWN = (True, {"code": "UNKNOWN_TARGET", "message": "The target is not known in this session."})


def _winter(child: _Child) -> str:
    """Discovery, the exact "winter sail cover" hit and the exact read of its target."""
    child.request("server/discover")
    error, found = _call(child, "kb_search", query="winter sail cover")
    target = found["hits"][0]["target"]
    assert (error, found) == _hit(target, "demo-delta", 1, _WINTER)
    assert _call(child, "kb_read", target=target) == (
        False, {"label": "demo-delta", "first": 1, "last": 1, "text": _WINTER},
    )
    return target


@_on_windows
@pytest.mark.parametrize("act", ["renamed", "replaced"])
def test_running_process_stops_after_withdrawal(tmp_path: Path, work: Path, act: str) -> None:
    export = build_export(tmp_path / "a", "A", True)
    other = build_export(tmp_path / "b", "B", True)
    before = _tree(export)
    with _served(work, str(export)) as child:
        target = _winter(child)
        assert child.process.poll() is None
        if act == "renamed":
            renamed = export.with_name("a-renamed")
            export.rename(renamed)
            assert not export.exists() and renamed.is_dir()
            assert _call(child, "kb_read", target=target) == _WITHDRAWN
            assert _call(child, "kb_search", query="winter sail cover") == _WITHDRAWN
            renamed.rename(export)
            assert _tree(export) == before
            assert _call(child, "kb_read", target=target) == _WITHDRAWN
        else:
            for name in ("export.jsonl", "allowlist.json"):
                (export / name).write_bytes((other / name).read_bytes())
                assert (export / name).read_bytes() == (other / name).read_bytes()
            assert _call(child, "kb_read", target=target) == _WITHDRAWN
            assert _call(child, "kb_search", query="spare key") == _WITHDRAWN
        assert child.process.poll() is None
        child.close_input()
        assert child.natural_end() == (0, b"", b"")

    if act == "replaced":
        with _served(work, str(export)) as child:
            child.request("server/discover")
            assert _call(child, "kb_search", query="winter sail cover") == (False, {"hits": []})
            assert _call(child, "kb_read", target=target) == _UNKNOWN
            _spare_key(child)
            child.close_input()
            assert child.natural_end() == (0, b"", b"")


# ---- HR3-8 ----------------------------------------------------------------


class _CloseFails:
    """Standard input whose close raises once, after the real close."""

    def __init__(self, pipe, error: BaseException, events: list) -> None:
        self._pipe, self._error, self._events = pipe, error, events

    def __getattr__(self, name):
        return getattr(self._pipe, name)

    def close(self) -> None:
        self._pipe.close()
        if "stdin close" not in self._events:
            assert self._pipe.closed
            self._events.append("stdin close")
            raise self._error


def _attempt(step) -> None:
    """Test recovery: one release, whatever the others do."""
    try:
        step()
    except Exception:  # noqa: BLE001 - recovery only, after the clause's assertions
        pass


@_on_windows
@pytest.mark.parametrize("plant", ["configuration", "assignment", "termination", "query", "join"])
def test_cleanup_tries_every_release(
    tmp_path: Path, work: Path, monkeypatch: pytest.MonkeyPatch, plant: str
) -> None:
    import win32job

    stuck = _script(tmp_path, "stuck", _STUCK)
    planted = RuntimeError(f"planted {plant}")
    stdin_error = OSError("planted stdin close")
    exercise = RuntimeError("planted exercise")
    jobs: list = []
    processes: list = []
    pipes: list = []
    started: list = []
    joins: list = []  # (thread, the deadline it was given)
    waits: list = []  # per final wait: was the job closed
    queries: list = []  # accounting queries after the plant
    events: list = []
    found: list = []
    first_reader: list = []
    skew = [0.0]
    caught = None
    monotonic = time.monotonic

    def job_closed() -> bool:
        return bool(jobs) and all(int(job) == 0 for job in jobs)

    def fail(*args, **kwargs):
        raise planted

    try:
        with monkeypatch.context() as patch:
            create_job = win32job.CreateJobObject
            popen = subprocess.Popen
            start, join = threading.Thread.start, threading.Thread.join

            def recorded_job(*args):
                jobs.append(create_job(*args))
                return jobs[-1]

            def recorded_popen(*args, **kwargs):
                process = popen(*args, **kwargs)
                processes.append(process)
                pipes.extend((process.stdin, process.stdout, process.stderr))
                real_wait = process.wait

                def wait(timeout=None):
                    waits.append(job_closed())
                    return real_wait(timeout)

                patch.setattr(process, "wait", wait)
                patch.setattr(process, "stdin", _CloseFails(process.stdin, stdin_error, events))
                return process

            def recorded_start(thread):
                start(thread)
                started.append(thread)

            def recorded_join(thread, timeout=None):
                joins.append((thread, time.monotonic() + timeout))
                events.append("join")
                if first_reader == [thread]:
                    skew[0] += 2.0  # so a budget of its own for the next join would show
                    raise planted
                join(thread, timeout)

            patch.setattr(win32job, "CreateJobObject", recorded_job)
            patch.setattr(subprocess, "Popen", recorded_popen)
            patch.setattr(threading.Thread, "start", recorded_start)
            patch.setattr(threading.Thread, "join", recorded_join)
            patch.setitem(
                globals(), "time",
                SimpleNamespace(monotonic=lambda: monotonic() + skew[0], sleep=time.sleep),
            )
            if plant == "configuration":
                patch.setattr(win32job, "SetInformationJobObject", fail)
            elif plant == "assignment":
                patch.setattr(win32job, "AssignProcessToJobObject", fail)
            try:
                with _child(work, "-P", "-B", str(stuck)) as child:
                    found.extend(psutil.Process(int(pid)) for pid in child.line().split())
                    assert len({(process.pid, process.create_time()) for process in found}) == 2
                    query = win32job.QueryInformationJobObject
                    accounting = win32job.JobObjectBasicAccountingInformation

                    def counted_query(job, kind):
                        if kind == accounting:
                            queries.append(kind)
                            if plant == "query":
                                raise planted
                        return query(job, kind)

                    patch.setattr(win32job, "QueryInformationJobObject", counted_query)
                    if plant == "termination":
                        patch.setattr(win32job, "TerminateJobObject", fail)
                    elif plant == "join":
                        first_reader.append(child._readers[0])
                        raise exercise
            except Exception as error:  # noqa: BLE001 - which error left the helper is asserted below
                caught = error

        names = {id(planted): "plant", id(stdin_error): "stdin close", id(exercise): "exercise"}
        notes = getattr(caught, "__notes__", [])
        seen = {
            "raised": names.get(id(caught), repr(caught)),
            "first cleanup note": [
                name for error, name in ((planted, "plant"), (stdin_error, "stdin close"))
                if notes and repr(error) in notes[0]
            ],
            "job closed": job_closed(),
            "processes": len(processes),
            "readers started": len(started),
        }
        expected = {
            "raised": {"assignment": "plant", "join": "exercise"}.get(plant, "plant"),
            "first cleanup note": {"assignment": ["stdin close"], "join": ["plant"]}.get(plant, []),
            "job closed": True,
            "processes": 0 if plant == "configuration" else 1,
            "readers started": 0 if plant in ("configuration", "assignment") else 2,
        }
        if processes:
            (process,) = processes
            seen |= {
                "child reaped": process.returncode is not None,
                "pipes closed": [pipe.closed for pipe in pipes],
                "process handle closed": process._handle.closed,
                "stdin close fired": events.count("stdin close"),
            }
            expected |= {
                "child reaped": True,
                "pipes closed": [True] * 3,
                "process handle closed": True,
                "stdin close fired": 1,
            }
        if plant in ("configuration", "assignment"):
            seen["joins"] = len(joins)
            expected["joins"] = 0
        else:
            deadlines = [deadline for _, deadline in joins]
            _, alive = psutil.wait_procs(found, timeout=_CLEANUP_SECONDS)
            seen |= {
                "readers joined": [thread for thread, _ in joins] == started,
                "one join budget": len(deadlines) == 2 and abs(deadlines[1] - deadlines[0]) < 0.5,
                "stdin closed after the joins": events[-1:] == ["stdin close"],
                "still alive": alive,
            }
            expected |= {
                "readers joined": True,
                "one join budget": True,
                "stdin closed after the joins": True,
                "still alive": [],
            }
        if plant in ("termination", "query"):
            seen["job closed before the final wait"] = waits[-1:] == [True]
            expected["job closed before the final wait"] = True
        if plant == "termination":
            seen["emptiness queries"] = len(queries)
            expected["emptiness queries"] = 0
        assert seen == expected
    finally:
        for job in jobs:
            if int(job):
                _attempt(lambda: win32job.TerminateJobObject(job, 1))
                _attempt(job.Close)
        for process in processes:
            _attempt(process.kill)  # nothing to do for a reaped child
            _attempt(lambda: process.wait(_CLEANUP_SECONDS))
            for pipe in pipes:
                _attempt(pipe.close)
            _attempt(process._handle.Close)
        for thread in started:
            _attempt(lambda: thread.join(_CLEANUP_SECONDS))
        _attempt(lambda: psutil.wait_procs(found, timeout=_CLEANUP_SECONDS))


# ---- HR3-9 ----------------------------------------------------------------


def _answered(method: str, answer: str, line: bytes) -> tuple[bytes, dict]:
    """The real `request` on a helper without a process, which reads `line`."""
    child = object.__new__(_Child)
    child._sent = 0
    child.send = lambda frame: None
    child.line = lambda: line
    return child.request(method, answer=answer)


def _line_of(message) -> bytes:
    return (json.dumps(message) + "\n").encode("utf-8")


def test_wire_helper_rejects_malformed_answers() -> None:
    def envelope(**members) -> dict:
        return {"jsonrpc": "2.0", "id": 1} | members

    discovery = {
        "supportedVersions": [PROTOCOL_VERSION], "capabilities": {"tools": {}},
        "resultType": "complete", "ttlMs": 0, "cacheScope": "private",
    }
    called = {"content": [{"type": "text", "text": "{}"}], "structuredContent": {}, "isError": False}
    refused = {"code": -32602, "message": "Invalid link request."}
    for method, answer, value in (
        ("server/discover", "result", discovery),
        ("tools/call", "result", called),
        ("tools/call", "error", refused),
    ):
        line = _line_of(envelope(**{answer: value}))
        assert _answered(method, answer, line) == (line, json.loads(line))

    bad = {
        "discovery null": ("server/discover", "result", envelope(result=None)),
        "discovery empty": ("server/discover", "result", envelope(result={})),
        "call null": ("tools/call", "result", envelope(result=None)),
        "call without content": ("tools/call", "result", envelope(result={"isError": False})),
        "not an object": ("tools/call", "result", [envelope(result=called)]),
        "wrong id": ("tools/call", "result", envelope(result=called) | {"id": 2}),
        "wrong version": ("tools/call", "result", envelope(result=called) | {"jsonrpc": "1.0"}),
        "extra key": ("tools/call", "result", envelope(result=called, extra=1)),
        "missing key": ("tools/call", "result", envelope()),
        "error 5": ("tools/call", "error", envelope(error=5)),
        "error code true": ("tools/call", "error", envelope(error=refused | {"code": True})),
        "error without message": ("tools/call", "error", envelope(error={"code": -32602})),
        "id true": ("tools/call", "result", envelope(result=called) | {"id": True}),
        "id 1.0": ("tools/call", "result", envelope(result=called) | {"id": 1.0}),
    }
    lines = {name: (method, answer, _line_of(message)) for name, (method, answer, message) in bad.items()}
    # Lines no message serialises to; each repeated member ends in the value that would pass.
    good = _line_of(envelope(result=called))
    lines |= {
        "truncated": ("tools/call", "result", good[:-3] + b"\n"),
        "not UTF-8": ("tools/call", "error", _line_of(envelope(error=refused)).replace(b"link", b"li\xffnk")),
        "id twice": ("tools/call", "result", good.replace(b'"id":', b'"id": 2, "id":')),
        "result twice": ("tools/call", "result", good.replace(b'"result":', b'"result": null, "result":')),
    }
    seen = {}
    for name, (method, answer, line) in lines.items():
        try:
            _answered(method, answer, line)
        except Exception as error:  # noqa: BLE001 - its type is asserted below
            seen[name] = type(error).__name__
        else:
            seen[name] = "accepted"
    assert seen == dict.fromkeys(lines, "AssertionError")


# ---- HR3-10 ---------------------------------------------------------------


def test_client_reports_are_exact() -> None:
    keys = ("discovery", "listing", "spare key", "겨울 담요", "winter sail cover", "read")
    assert _REPORTS == keys
    values = {key: {"number": number} for number, key in enumerate(keys)}
    lines = [json.dumps({key: value}).encode("ascii") for key, value in values.items()]

    def output(chosen: list[bytes]) -> bytes:
        return b"".join(line + b"\r\n" for line in chosen)

    assert _reports(output(lines), keys) == values

    def second(line: bytes) -> list[bytes]:
        return [lines[0], line, *lines[2:]]

    bad = {
        "a second discovery line": [lines[0], *lines],
        "an unexpected key": second(b'{"other": 1}'),
        "an extra report": [*lines, b'{"other": 1}'],
        "without its last line": lines[:-1],
        "two lines exchanged": [lines[1], lines[0], *lines[2:]],
        "malformed JSON": second(b'{"listing": '),
        "not an object": second(b'["listing"]'),
        "two keys": second(b'{"listing": 1, "extra": 2}'),
        "the same member twice": second(b'{"listing": 1, "listing": 2}'),
    }
    seen = {}
    for name, chosen in bad.items():
        try:
            _reports(output(chosen), keys)
        except Exception as error:  # noqa: BLE001 - its type is asserted below
            seen[name] = type(error).__name__
        else:
            seen[name] = "accepted"
    assert seen == dict.fromkeys(bad, "AssertionError")


# ---- HR3-11 ---------------------------------------------------------------


@_on_windows
def test_observer_names_the_stdout_copy(tmp_path: Path, work: Path) -> None:
    observer = _script(tmp_path, "observer", _OBSERVER)
    _script(tmp_path, "foreign", (
        "import os\n"
        "kept = os.dup(1)\n"
        "handle = os.fdopen(os.dup(2), 'w')\n"
    ))
    with _child(work, "-P", "-B", str(observer), "foreign", paths=(tmp_path / "harness",)) as child:
        code, output, errors = child.natural_end()
    assert (code, output) == (0, b""), errors[-600:]
    record = _record(errors)
    # What the old predicate asked for: one writing open, of some integer descriptor.
    assert [from_descriptor for from_descriptor, _ in record["writes"]] == [True], record["writes"]
    assert len(record["copies"]) == 1
    assert int(record["writes"][0][1]) != record["copies"][0]
    with pytest.raises(AssertionError):
        _only_stdout_copy(record)
