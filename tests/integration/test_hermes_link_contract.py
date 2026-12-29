"""HL0: the Hermes link contract, its reply oracle and the wheel exclusion (invented data only)."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import shutil
import tomllib
import zipfile
from pathlib import Path

import pytest

from cognia.retrieval.canon_snapshot import SnapshotRefused, load_allowlist, load_snapshot

_ROOT = Path(__file__).resolve().parents[2]
_LINK_PREFIX = "hermes_link"
_LINK_FILES = (
    "cognia/retrieval/hermes_link_probe.py",
    "cognia/system/hermes_link/__init__.py",
    "cognia/system/hermes_link/launcher.py",
    "cognia/system/hermes_link/setup.ps1",
)
_NORMAL_FILE = "cognia/retrieval/normal.py"
_HANGUL = re.compile("[\uac00-\ud7a3]")
_LATIN = re.compile("[A-Za-z]")
_DOTTED_NAME = re.compile(r"[\w.]*\.[\w.]*")
_HUGE = "9" * 5_000  # more digits than Python converts to `int` by default


def _contract():
    # Imported per test, so that every test reports its own cause.
    from tests.fixtures.hermes_link import contract

    return contract


# ---- HL0-1 ----------------------------------------------------------------


def _wheel_names(tree: Path, config: dict, out: Path) -> set[str]:
    from hatchling.builders.wheel import WheelBuilder

    builder = WheelBuilder(str(tree), config=config)
    wheel = next(builder.build(directory=str(out), versions=["standard"]))
    with zipfile.ZipFile(wheel) as archive:
        return set(archive.namelist())


def test_wheel_excludes_link_files(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    modules = ("cognia/__init__.py", "cognia/retrieval/__init__.py", "cognia/system/__init__.py")
    for name in (*modules, *_LINK_FILES, _NORMAL_FILE):
        path = tree / "src" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    (tree / "contracts").mkdir()
    (tree / "contracts" / "demo.json").write_text("{}", encoding="utf-8")
    (tree / ".gitignore").write_text("", encoding="utf-8")  # no search above the invented tree
    shutil.copyfile(_ROOT / "pyproject.toml", tree / "pyproject.toml")
    shutil.copyfile(_ROOT / "README.md", tree / "README.md")
    config = tomllib.loads((tree / "pyproject.toml").read_text(encoding="utf-8"))
    without = copy.deepcopy(config)
    without["tool"]["hatch"]["build"]["targets"]["wheel"].pop("exclude", None)

    control = _wheel_names(tree, without, tmp_path / "control")
    assert {*_LINK_FILES, _NORMAL_FILE} <= control

    names = _wheel_names(tree, config, tmp_path / "project")
    assert sorted(names.intersection(_LINK_FILES)) == []
    assert _NORMAL_FILE in names


# ---- HL0-2 ----------------------------------------------------------------


def _is_link(name: str) -> bool:
    return any(part.startswith(_LINK_PREFIX) for part in name.split("."))


def _link_imports(package: Path) -> tuple[int, list[str]]:
    """Scan every module outside the pattern: (modules scanned, link modules it names)."""
    scanned, found = 0, []
    for path in sorted(package.rglob("*.py")):
        relative = path.relative_to(package)
        if any(part.startswith(_LINK_PREFIX) for part in relative.parts):
            continue
        scanned += 1
        for node in ast.walk(ast.parse(path.read_bytes())):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                # A dynamic import takes a dotted module name, however the call is spelled.
                names = [node.value] if _DOTTED_NAME.fullmatch(node.value) else []
            found.extend(f"{relative.as_posix()}: {name}" for name in names if _is_link(name))
    return scanned, found


def test_shipped_modules_import_no_link_module(tmp_path: Path) -> None:
    scanned, found = _link_imports(_ROOT / "src" / "cognia")
    assert scanned and found == []

    bad = {
        "plain.py": "import cognia.system.hermes_link.launcher\n",
        "from_module.py": "from cognia.application.hermes_link import serve\n",
        "from_name.py": "from cognia.retrieval import hermes_link_spans\n",
        "relative.py": "def late():\n    from .hermes_link import guard\n",
        "dynamic.py": "import importlib\nimportlib.import_module('cognia.mcp.hermes_link')\n",
        "keyword.py": "import importlib\nimportlib.import_module(name='cognia.mcp.hermes_link')\n",
        "aliased.py": (
            "from importlib import import_module as load_module\n"
            "load_module('cognia.system.hermes_link.launcher')\n"
        ),
        "assigned.py": "import importlib\nload = importlib.import_module\nload('cognia.mcp.hermes_link')\n",
        "anchored.py": (
            "import importlib\n"
            "importlib.import_module('.launcher', package='cognia.system.hermes_link')\n"
        ),
    }
    clean = {
        "clean.py": "from cognia.system import host\n",
        "clean_dynamic.py": (
            "from importlib import import_module as load_module\n"
            "load_module(name='cognia.system.host')\n"
            "note = 'the hermes_link modules stay out of the wheel.'\n"
        ),
        "hermes_link/inside.py": bad["plain.py"],
    }
    for name, source in {**bad, **clean}.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(source, encoding="utf-8")
    scanned, found = _link_imports(tmp_path)
    assert scanned == len(bad) + len(clean) - 1
    assert {line.split(":")[0] for line in found} == set(bad)


# ---- HL0-3 and HL0-4 ------------------------------------------------------


def _evidence(event: str, returned: list | None = None, code: str | None = None) -> dict:
    return {
        "event": event,
        "code": code,
        "returned": returned or [],
        "seconds": 0.1,
        "guard_seconds": 0.01,
    }


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param("The key is in the shed. [demo-omega:2]", id="absent-label"),
        pytest.param("The key is in the shed. [demo-alpha:9]", id="absent-line"),
        pytest.param("The key is in the shed. [demo-alpha:1]", id="one-line-before"),
        pytest.param("The key is in the shed. [demo-alpha:4]", id="one-line-after"),
        pytest.param("The key is in the shed. [demo-alpha:2-4]", id="range-one-line-too-long"),
        pytest.param("The key is in the shed. [demo-alpha:2] [demo-alpha:4]", id="one-of-two"),
        pytest.param("The key is in the shed.", id="missing"),
        pytest.param(f"The key is in the shed. [demo-alpha:{_HUGE}]", id="huge-line"),
        pytest.param(f"The key is in the shed. [demo-alpha:2-{_HUGE}]", id="huge-range-end"),
        pytest.param(f"The key is in the shed. [demo-alpha:2] [demo-alpha:{_HUGE}]", id="one-huge"),
    ],
)
def test_oracle_rejects_wrong_citation(reply: str) -> None:
    evidence = [_evidence("start"), _evidence("search", [["demo-alpha", 2, 3]])]

    assert _contract().check_answer(reply, evidence) == "REJECTED"


def _cites(reply: str) -> list[tuple[str, int, int]]:
    found = re.findall(r"\[([^\[\]:]+):(\d+)(?:-(\d+))?\]", reply)
    return [(label, int(first), int(last or first)) for label, first, last in found]


def _one_line_off(reply: str, evidence: list[dict]) -> bool:
    returned = [r for line in evidence for r in line["returned"]]
    return any(
        label == other and (first == last == low - 1 or first == last == high + 1)
        for label, first, last in _cites(reply)
        for other, low, high in returned
    )


def test_oracle_outcomes() -> None:
    contract = _contract()
    cases = contract.REPLY_CASES

    # The required cases exist, so that a contract missing one of them fails.
    assert len({name for name, *_ in cases}) == len(cases)
    assert set(contract.OUTCOMES) == {"Answer", "NOT FOUND", "REJECTED", "LINK ERROR"}
    assert {outcome for *_, outcome in cases} == set(contract.OUTCOMES)
    assert any(
        outcome == "REJECTED" and _one_line_off(reply, evidence)
        for _, reply, evidence, outcome in cases
    )
    assert any(
        outcome == "Answer"
        and any(line["code"] in contract.CODES["call"] for line in evidence)
        and any(line["event"] == "search" and line["code"] is None for line in evidence)
        for _, _, evidence, outcome in cases
    )
    assert any(
        reply == "NOT FOUND"
        and outcome == "LINK ERROR"
        and [(line["event"], line["code"]) for line in evidence] == [("start", None)]
        for _, reply, evidence, outcome in cases
    )
    fields = set(contract.FILES["work/<session>/evidence.jsonl"])
    assert all(set(line) == fields for _, _, evidence, _ in cases for line in evidence)

    got = {name: contract.check_answer(reply, evidence) for name, reply, evidence, _ in cases}
    assert got == {name: outcome for name, _, _, outcome in cases}


# ---- HL0-5 ----------------------------------------------------------------


def _has_words(line: str, query: str) -> bool:
    """Every query word starts a word of the line (a Korean particle may follow it)."""
    tokens = re.findall(r"\w+", line.casefold())
    return all(any(t.startswith(w) for t in tokens) for w in query.casefold().split())


def _could_match(line: str, query: str) -> bool:
    """The wider test for the other lines: every query word occurs anywhere."""
    return all(word in line.casefold() for word in query.casefold().split())


def test_exports_fit_the_current_reader(tmp_path: Path) -> None:
    contract = _contract()
    snapshots = {}
    for name in ("A", "B"):
        folder = contract.build_export(tmp_path / name, name, True)
        with pytest.raises(SnapshotRefused) as refused:
            load_allowlist(folder / "allowlist.json", recipient="cloud")
        assert refused.value.code == "RECIPIENT_NOT_ALLOWED"
        allowlist = load_allowlist(folder / "allowlist.json", recipient="local")
        snapshot = snapshots[name] = load_snapshot(folder / "export.jsonl", allowlist)
        assert set(snapshot.entries) == allowlist.ids and allowlist.recipient == "local"

        real = contract.build_export(tmp_path / f"{name}-real", name, False)
        with pytest.raises(SnapshotRefused) as refused:
            load_snapshot(
                real / "export.jsonl", load_allowlist(real / "allowlist.json", recipient="local")
            )
        assert refused.value.code == "NOT_SYNTHETIC"

        handoff = json.loads((folder / "handoff.json").read_bytes())
        assert set(handoff) == set(contract.FILES["export/handoff.json"])
        assert handoff["commit"] == snapshot.commit
        for field, file in (("snapshot_sha256", "export.jsonl"), ("allowlist_sha256", "allowlist.json")):
            assert handoff[field] == hashlib.sha256((folder / file).read_bytes()).hexdigest()

        for given, expected in (({}, False), ({"real": True}, True)):
            record = contract.build_record(folder, **given)
            assert set(record) == set(contract.FILES["control/record.json"])
            assert {key: record[key] for key in handoff} == handoff
            assert record["enabled"] is True and record["real"] is expected
            assert record["floor"] == record["export_number"]

    # B is a later export that withdraws one entry of A.
    first, second = snapshots["A"], snapshots["B"]
    withdrawn = set(first.entries) - set(second.entries)
    assert withdrawn == {contract.WITHDRAWN_LABEL}
    assert set(second.entries) < set(first.entries)
    assert second.hidden == {contract.WITHDRAWN_LABEL: "withheld"}
    numbers = [contract.build_record(tmp_path / n)["export_number"] for n in ("A", "B")]
    assert numbers[0] < numbers[1]

    lines = {
        (label, number): entry.raw[start:end].decode("utf-8")
        for label, entry in first.entries.items()
        for number, (start, end) in enumerate(entry.spans, 1)
    }
    queries = contract.QUERIES
    # The required kinds of query and line exist, so that a contract missing one fails.
    scripts = {(bool(_HANGUL.search(q)), bool(_LATIN.search(q))) for q, _, _ in queries}
    assert scripts >= {(False, True), (True, False), (True, True)}
    blank = [(label, n) for (label, n), text in lines.items() if not text]
    crlf = [
        (label, number)
        for label, entry in first.entries.items()
        for number, (_, end) in enumerate(entry.spans, 1)
        if entry.raw[end : end + 2] == b"\r\n"
    ]
    for breaks in (blank, crlf):
        for side in (1, -1):  # a queried line after, and one before, such a line
            assert any(
                label == other and (line - number) * side > 0
                for _, label, line in queries
                for other, number in breaks
            )

    for query, label, line in queries:
        assert _has_words(lines[label, line], query), query
        assert [key for key, text in lines.items() if _could_match(text, query)] == [(label, line)]


def test_profile_digest_hashes_the_three_files_in_order(tmp_path: Path) -> None:
    contract = _contract()
    expected = ""
    for name in ("config.yaml", "instruction.txt", "launch.json"):
        data = f"invented {name}\n".encode()
        (tmp_path / name).write_bytes(data)
        expected += f"{hashlib.sha256(data).hexdigest()} {name}\n"

    assert contract.profile_digest(tmp_path) == hashlib.sha256(expected.encode()).hexdigest()
