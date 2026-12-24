"""README examples parse and replay against the real CLI."""

import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from cognia.cli import main as cli
from cognia.storage import namespace


ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
FENCE = re.compile(r"^```(bat|json)[ \t]*$\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
OPERATIONS = [
    "setup", "capture", "search", "serve", "backup", "restore", "rebind",
    "search", "rebind", "search", "embed", "search",
]
SHELL_LINES = [
    r'py -3.13 -m venv .venv',
    r'".venv\Scripts\python.exe" -m pip install .',
    r'call ".venv\Scripts\activate.bat"',
    r'set "COGNIA_HOME=%USERPROFILE%\CogniaKB\service"',
    r'echo Check the watermark.>"%USERPROFILE%\CogniaKB\documents\notes.txt"',
    r'set "COGNIA_HOME=%USERPROFILE%\CogniaRestored\service"',
    r'ren "%USERPROFILE%\CogniaRestored" "CogniaMoved"',
    r'set "COGNIA_HOME=%USERPROFILE%\CogniaMoved\service"',
    'python -m pip install --upgrade .',
]
MCP_SERVICE = r"C:\Users\YourName\CogniaKB\service"
BACKUP_DISCLOSURE = (
    "Your documents and every captured version, also removed ones still in history. "
    "Not encrypted: anyone who can read this folder can read them."
)


def _workflow(readme):
    blocks = FENCE.findall(readme)
    bat = [body for kind, body in blocks if kind == "bat"]
    assert bat, "README has no bat block"
    mcp = [body for kind, body in blocks if kind == "json"]
    assert len(mcp) == 1, "README must have exactly one MCP json block"
    lines = [line.strip() for block in bat for line in block.splitlines() if line.strip()]
    return lines, json.loads(mcp[0])["mcpServers"]


def _expand(value, root):
    return value.replace("%USERPROFILE%", root.as_posix())


def _argv(line, root):
    expanded = _expand(line, root)
    executable, *args = shlex.split(expanded)
    assert executable == "cognia", line
    path_prefix = root.as_posix() + "\\"
    return [arg.replace("\\", "/") if arg.startswith(path_prefix) else arg for arg in args]


def _parse(parser, argv):
    args, leftovers = parser.parse_known_args(argv)
    if leftovers:
        raise AssertionError((argv, leftovers))
    return args


def _check_workflow(lines, mcp, root):
    commands = [line for line in lines if line.startswith("cognia ")]
    assert [line for line in lines if not line.startswith("cognia ")] == SHELL_LINES
    parser = cli.make_parser()
    parsed = [_parse(parser, _argv(line, root)) for line in commands]
    assert [args.operation if args.cmd == "kb" else args.cmd for args in parsed] == OPERATIONS
    setup, ingest, first, serve, backup, restore, rebind, restored, move, moved, _, meaning = parsed
    assert setup.folder == root / "CogniaKB"
    assert (ingest.root_id, ingest.relative_path, ingest.idempotency_key) == ("documents", None, None)
    assert [(args.query, args.mode, args.top_k) for args in (first, restored, moved)] == [
        ("watermark", "fts", 20),
    ] * 3
    assert (serve.fn, serve.port, serve.install_runtime) == (cli._cmd_web, 8765, False)
    assert backup.destination == restore.backup == root / "CogniaBackup"
    assert restore.destination == root / "CogniaRestored"
    assert rebind.old_service is None
    assert move.old_service == root / "CogniaRestored" / "service"
    assert (meaning.query, meaning.mode) == ("watermark", "meaning")

    assert set(mcp) == {"cognia"}
    entry = mcp["cognia"]
    assert entry["command"].endswith(r"\.venv\Scripts\cognia.exe")
    args = entry["args"]
    assert isinstance(args, list) and all(isinstance(arg, str) for arg in args)
    parsed_mcp = _parse(parser, args)
    assert args == ["--data-root", MCP_SERVICE, "kb", "mcp"]
    assert (parsed_mcp.operation, parsed_mcp.data_root) == ("mcp", MCP_SERVICE)


def test_readme_examples_parse_with_the_real_cli():
    lines, mcp = _workflow(README.read_text(encoding="utf-8"))
    _check_workflow(lines, mcp, ROOT)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["scripts"]["cognia"] == "cognia.cli.main:main"
    assert project["requires-python"] == ">=3.12,<3.15"


def test_readme_rejects_invalid_cli_examples():
    readme = README.read_text(encoding="utf-8")
    lines, mcp = _workflow(readme)
    _check_workflow(lines, mcp, ROOT)
    ingest = next(line for line in lines if line.startswith("cognia kb ingest "))
    bad_ingest = f"{ingest} --bogus-readme-option"
    args = mcp["cognia"]["args"]
    bad_mcp = args[2:] + args[:2]
    for example, command, leftovers in (
        (readme.replace(ingest + "\n", bad_ingest + "\n", 1),
         _argv(bad_ingest, ROOT), ["--bogus-readme-option"]),
        (readme.replace(json.dumps(args), json.dumps(bad_mcp), 1),
         bad_mcp, ["--data-root", MCP_SERVICE]),
    ):
        with pytest.raises(AssertionError) as rejected:
            _check_workflow(*_workflow(example), ROOT)
        assert rejected.value.args == ((command, leftovers),)


def test_readme_quickstart_finds_a_note_after_restore_and_move(monkeypatch, capsys, request):
    lines, mcp = _workflow(README.read_text(encoding="utf-8"))
    # Check the README before requesting a private filesystem fixture.
    root = request.getfixturevalue("publication_root")
    _check_workflow(lines, mcp, root)
    registry, operator = root / "registry", root / "operator"
    registry.mkdir()
    operator.mkdir()
    config = operator / "service.toml"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.delenv("COGNIA_HOME", raising=False)

    (
        setup, select_original, echo, ingest, first_search, _serve, backup, restore,
        select_restored, rebind, restored_search, rename, select_moved, move,
        moved_search, _embed, _meaning,
    ) = lines[3:-1]

    def run(line):
        code = cli.main(_argv(line, root))
        out = capsys.readouterr()
        assert (code, out.err) == (0, ""), (line, code, out)
        result = json.loads(out.out)
        assert (result["status"], result["error"]) == ("OK", None), (line, result)
        return result["data"]

    def select(line):
        prefix = 'set "COGNIA_HOME='
        assert line.startswith(prefix) and line.endswith('"'), line
        path = line.removeprefix(prefix).removesuffix('"')
        monkeypatch.setenv("COGNIA_HOME", str(host_path(path)))

    def host_path(path):
        return Path(_expand(path, root).replace("\\", "/"))

    def find(line):
        [hit] = run(line)["hits"]
        [anchor] = hit["anchors"]
        return hit["target"], anchor["source"]

    original = root / "CogniaKB"
    restored = root / "CogniaRestored"
    moved = root / "CogniaMoved"
    data = run(setup)
    assert Path(data["service_root"]) == original / "service"
    assert Path(data["documents"]) == original / "documents"
    select(select_original)
    message, destination = echo.removeprefix("echo ").split(">", 1)
    note = host_path(destination.strip('"'))
    assert note == original / "documents" / "notes.txt"
    content = message.encode("ascii") + b"\r\n"
    note.write_bytes(content)
    added = run(ingest)
    assert {"path": "notes.txt", "status": "added"} in added["files"]
    assert added["counts"]["added"] == 1
    expected_hit = find(first_search)
    span, source = expected_hit
    # A span trace links the source reference to its import origin.
    traced = run(f'cognia kb trace {span["id"]} --kind span --revision {span["revision"]}')
    assert traced["nodes"] == [span, source]
    origin = traced["origin"]
    assert (origin["root_id"], origin["relative_path"]) == ("documents", "notes.txt")

    copied = run(backup)
    archive = root / "CogniaBackup"
    assert Path(copied["backup"]) == archive
    manifest = json.loads((archive / "cognia-backup.json").read_bytes())
    assert copied["files"] == len(manifest["files"])
    assert copied["bytes"] == sum(row["size"] for row in manifest["files"])
    assert copied["contains"] == BACKUP_DISCLOSURE

    before = config.read_bytes()
    recovered = run(restore)
    assert Path(recovered["service_root"]) == restored / "service"
    assert Path(recovered["import_roots"]["documents"]) == restored / "documents"
    assert config.read_bytes() == before
    assert (restored / "documents" / note.name).read_bytes() == content
    select(select_restored)
    assert run(rebind) == {
        "service_root": str(restored / "service"), "rebound": True, "config_written": True,
    }
    assert find(restored_search) == expected_hit

    operation, old_name, new_name = shlex.split(rename)
    assert (operation, host_path(old_name), new_name) == ("ren", restored, moved.name)
    assert not moved.exists()
    restored.rename(restored.with_name(new_name))
    assert not restored.exists()
    select(select_moved)
    assert run(move) == {
        "service_root": str(moved / "service"), "rebound": True, "config_written": True,
    }
    assert find(moved_search) == expected_hit
    assert (moved / "documents" / note.name).read_bytes() == note.read_bytes() == content
