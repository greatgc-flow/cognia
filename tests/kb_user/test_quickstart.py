"""The README quickstart: its folders are those of the example config, and every `cognia` command runs as written."""

import json
import re
import shlex
import tomllib
from pathlib import Path

from cognia.cli.main import main

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
EXAMPLE = ROOT / "src/cognia/application/service.example.toml"
FENCE = re.compile(r"^```console\n(.*?)^```", re.DOTALL | re.MULTILINE)


def readme_commands():
    blocks = FENCE.findall(README.read_text(encoding="utf-8"))
    assert blocks, "README has no console block"
    return [line.strip() for block in blocks for line in block.splitlines() if line.strip().startswith("cognia ")]


def test_readme_folders_are_those_of_the_example_config():
    text = EXAMPLE.read_text(encoding="utf-8")
    block = text[text.index("# [[evidence]]") : text.index("[policy]")]
    entry = tomllib.loads(re.sub(r"^# ", "", block, flags=re.MULTILINE))["evidence"][0]
    lines = "".join(FENCE.findall(README.read_text(encoding="utf-8"))).splitlines()
    assert lines[0] == "set COGNIA_HOME=" + entry["service_root"].replace("/", "\\")
    assert lines[1] == "echo cognia> " + entry["import_roots"]["documents"].replace("/", "\\") + "\\.cognia-root"


def test_readme_commands_run(home, monkeypatch, capsys):
    monkeypatch.setenv("COGNIA_HOME", str(home.service))
    commands = readme_commands()
    kinds = [shlex.split(c)[1:3] for c in commands]
    assert kinds[:2] == [["kb", "ingest"], ["kb", "search"]]
    assert ["kb", "job"] in kinds and ["kb", "remove"] in kinds
    (home.documents / ".cognia-root").write_bytes(b"cognia\n")
    folder = home.documents / "회의 자료"
    folder.mkdir()
    (folder / "notes.txt").write_bytes("첫 줄\r\n검토 watermark\r\n".encode())
    facts = {}
    for command in commands:
        tokens = [facts.get(t, t) for t in shlex.split(command)]
        assert tokens[0] == "cognia" and tokens[1] == "kb", command
        code = main(tokens[1:])
        out = capsys.readouterr()
        result = json.loads(out.out)
        assert (code, out.err, result["error"]) == (0, "", None), (command, result)
        data = result["data"]
        if "source_ref" in data and "job_id" in data:  # `remove` names a source but starts no job
            facts["<job_id>"] = data["job_id"]
            ref = data["source_ref"]
            facts["<source_id>"] = ref["id"]
            facts["<revision>"] = str(ref["revision"])
        if "hits" in data:
            assert len(data["hits"]) == 1, command
