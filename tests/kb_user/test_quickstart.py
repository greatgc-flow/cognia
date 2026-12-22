"""Every `cognia` command in the README quickstart runs through main()."""

import re
import shlex
from pathlib import Path

README = Path(__file__).resolve().parents[2] / "README.md"
FENCE = re.compile(r"^```console\n(.*?)^```", re.DOTALL | re.MULTILINE)


def readme_commands():
    blocks = FENCE.findall(README.read_text(encoding="utf-8"))
    assert blocks, "README has no console block"
    return [line.strip() for block in blocks for line in block.splitlines() if line.strip().startswith("cognia ")]


def test_readme_commands_run(home, capsys):
    commands = readme_commands()
    assert [shlex.split(c)[1:3] for c in commands][:2] == [["kb", "ingest"], ["kb", "search"]]
    (home.documents / ".cognia-root").write_bytes(b"cognia\n")
    folder = home.documents / "회의 자료"
    folder.mkdir()
    (folder / "notes.txt").write_bytes("첫 줄\r\n검토 watermark\r\n".encode())
    facts = {}
    for command in commands:
        tokens = [facts.get(t, t) for t in shlex.split(command)]
        assert tokens[0] == "cognia" and tokens[1] == "kb", command
        code, result = home.kb(tokens[2:], capsys)
        assert (code, result["error"]) == (0, None), (command, result)
        data = result["data"]
        if "source_ref" in data:
            facts["<job_id>"] = data["job_id"]
            ref = data["source_ref"]
            facts["<source_id>"] = ref["id"]
            facts["<revision>"] = str(ref["revision"])
        if "hits" in data:
            assert len(data["hits"]) == 1, command
