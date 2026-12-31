"""H1 and H2 cover the public knowledge-base help and its working examples."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import pytest

from cognia.application import evidence
from cognia.cli import main as cli, product
from cognia.contracts import cks
from cognia.storage import namespace
from cognia.testing.semantic import LEXICON, FakeEmbedder


_HIDDEN = {"init", "compile", "proposal", "approve", "wiki", "correct", "audit", "relocate"}
_RECEIPTS = "Store the receipts in the blue folder."
_LANTERN = "Check the lantern."


def _listed_commands(help_text):
    usage = help_text.split("\n\n", 1)[0]
    assert usage.startswith("usage:")
    [choices] = re.findall(r"\{([^{}]+)\}", usage)
    usage_names = [name.strip() for name in choices.split(",")]

    _, heading, remainder = help_text.partition("\npositional arguments:\n")
    assert heading, help_text
    positional_rows = remainder.split("\n\n", 1)[0]
    row_names = re.findall(r"^ {4}([^\s{}]+)(?: {2,}.*)?$", positional_rows, re.MULTILINE)

    assert len(usage_names) == len(set(usage_names)), usage_names
    assert len(row_names) == len(set(row_names)), row_names
    assert usage_names == row_names
    return usage_names


def _check_sample_keys(names, samples):
    missing = sorted(set(names) - samples.keys())
    surplus = sorted(samples.keys() - set(names))
    problems = []
    if missing:
        problems.append(f"missing samples: {', '.join(missing)}")
    if surplus:
        problems.append(f"surplus samples: {', '.join(surplus)}")
    if problems:
        raise AssertionError("; ".join(problems))


def _bare_help(capsys):
    assert cli.main(["kb", "help"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    return output.out


def test_kb_help_forms_show_only_working_commands(tmp_path, monkeypatch, capsys):
    config = tmp_path / "unconfigured" / "service.toml"
    data_root = tmp_path / "absent-service"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.setenv("COGNIA_HOME", str(data_root))

    with pytest.raises(SystemExit) as stopped:
        cli.main(["kb", "--help"])
    assert stopped.value.code == 0
    option_help = capsys.readouterr()
    assert option_help.err == ""
    assert not config.exists() and not data_root.exists()

    names = _listed_commands(option_help.out)
    assert _HIDDEN.isdisjoint(names)
    assert _bare_help(capsys) == option_help.out
    assert not config.exists() and not data_root.exists()

    text = " ".join(option_help.out.split())
    assert "prepare search by meaning (requires optional configuration and a pinned model)" in text
    assert "search by words (default), exact unit ID or meaning (optional model configuration)" in text
    assert "trace a captured source or span with --kind source_version or --kind span" in text


def _sample_factory(publication_root, monkeypatch, capsys):
    config = publication_root / "service.toml"
    layout = publication_root / "original"
    service, documents = layout / "service", layout / "documents"
    registry, child_home = publication_root / "registry", publication_root / "child-home"
    registry.mkdir()
    child_home.mkdir()
    backup, restored = publication_root / "backup", publication_root / "restored"
    restored_service = restored / "service"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(config))
    monkeypatch.setenv("COGNIA_HOME", str(publication_root / "unselected"))

    def kb(*command, status="OK", data_root=None):
        selector = [] if data_root is None else ["--data-root", str(data_root)]
        code = cli.main([*selector, "kb", *(str(arg) for arg in command)])
        output = capsys.readouterr()
        assert (code, output.err) == (0, ""), output
        result = json.loads(output.out)
        assert (result["status"], result["error"]) == (status, None), result
        cks.validate("envelope.result", result)
        return result["data"]

    def samples(help_text):
        job_id: str
        source_ref: dict
        span: dict
        receipts_source_id: str

        def help_again():
            assert _bare_help(capsys) == help_text

        def setup():
            data = kb("setup", layout)
            assert Path(data["service_root"]) == service and service.is_dir()
            assert Path(data["documents"]) == documents and documents.is_dir()
            assert (documents / ".cognia-root").is_file()
            monkeypatch.setenv("COGNIA_HOME", str(service))

        def ingest():
            nonlocal job_id, source_ref
            (documents / "notes.txt").write_text(_RECEIPTS, encoding="utf-8")
            folder = kb("ingest", "--root-id", "documents")
            assert folder["counts"]["added"] == 1
            assert folder["files"] == [{"path": "notes.txt", "status": "added"}]
            (documents / "single.txt").write_text(_LANTERN, encoding="utf-8")
            single = kb("ingest", "--root-id", "documents", "--relative-path", "single.txt",
                        "--idempotency-key", "help-single", status="ACCEPTED")
            job_id, source_ref = single["job_id"], single["source_ref"]

        def search():
            nonlocal span, receipts_source_id
            [hit] = kb("search", "lantern")["hits"]
            assert hit["anchors"][0]["source"] == source_ref
            span = hit["target"]
            assert span["kind"] == "span"
            [note] = kb("search", "receipts")["hits"]
            receipts_source_id = note["anchors"][0]["source"]["id"]

        def job():
            data = kb("job", "status", job_id)
            assert (data["job_id"], data["state"]) == (job_id, "SUCCEEDED")

        def trace():
            data = kb("trace", span["id"], "--kind", "span", "--revision", span["revision"])
            assert data["root"] == span and source_ref in data["nodes"]
            assert any(edge["relation"] == "parsed_from" and edge["from"] == span and edge["to"] == source_ref
                       for edge in data["edges"])

        def read():
            data = kb("read", span["id"], "--revision", span["revision"])
            assert data["ref"] == span and _LANTERN in data["text"]

        def context():
            groups = kb("context", "lantern")["groups"]
            assert any(group["canonical_ref"] == span and _LANTERN in group["text"] for group in groups)

        def capabilities():
            assert kb("capabilities")["service_mode"] == "evidence_only"

        def doctor():
            data = kb("doctor")
            assert data["service_mode"] == "evidence_only"
            assert any(check["check"] == "fts" and check["state"] == "PASS" for check in data["checks"])

        def reindex():
            data = kb("reindex")
            assert (data["reindexed"], data["failed"], data["remaining"]) == ([], [], 0)

        def embed():
            with config.open("a", encoding="utf-8") as stream:
                stream.write('\nsemantic_profile = "e5-small"\n')
            with monkeypatch.context() as patch:
                patch.setattr(evidence.LocalEvidence, "_open_embedder", lambda _facade: FakeEmbedder(LEXICON))
                data = kb("embed")
            assert receipts_source_id in data["embedded"]
            assert (data["failed"], data["remaining"]) == ([], 0)

        def mcp():
            env = os.environ.copy()
            env.update(
                PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"),
                COGNIA_SERVICE_CONFIG=str(config),
                HOME=str(child_home), USERPROFILE=str(child_home), LOCALAPPDATA=str(child_home),
            )
            child = subprocess.run(
                [sys.executable, "-B", "-m", "cognia.cli.main", "--data-root", str(service), "kb", "mcp"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=15, env=env,
            )
            assert (child.returncode, child.stdout, child.stderr) == (0, b"", b"")

        def remove():
            data = kb("remove", "--root-id", "documents", "--relative-path", "single.txt")
            assert data["removed"] is True
            assert kb("search", "lantern")["hits"] == []

        def back_up():
            data = kb("backup", backup)
            assert Path(data["backup"]) == backup and data["files"] > 0
            assert (backup / "cognia-backup.json").is_file()

        def restore():
            data = kb("restore", backup, restored)
            assert Path(data["service_root"]) == restored_service and restored_service.is_dir()
            restored_documents = restored / "documents"
            assert Path(data["import_roots"]["documents"]) == restored_documents and restored_documents.is_dir()

        def rebind():
            assert kb("rebind", data_root=restored_service)["rebound"] is True
            [hit] = kb("search", "receipts", data_root=restored_service)["hits"]
            assert hit["anchors"][0]["source"]["id"] == receipts_source_id

        return {
            "help": help_again, "setup": setup, "ingest": ingest, "search": search, "job": job,
            "trace": trace, "read": read, "context": context, "capabilities": capabilities, "doctor": doctor,
            "reindex": reindex, "embed": embed, "mcp": mcp, "remove": remove, "backup": back_up,
            "restore": restore, "rebind": rebind,
        }

    return samples


def test_each_helped_command_has_a_working_sample(publication_root, monkeypatch, capsys):
    help_samples = _sample_factory(publication_root, monkeypatch, capsys)
    help_text = _bare_help(capsys)
    samples = help_samples(help_text)
    _check_sample_keys(_listed_commands(help_text), samples)
    _run_samples(samples)


def _run_samples(samples):
    elapsed = []
    for name, sample in samples.items():
        start = perf_counter()
        try:
            sample()
        except Exception as error:
            previous = ", ".join(elapsed) or "none"
            error.add_note(f"Sample {name} failed after {perf_counter() - start:.3f} s. Previous samples: {previous}.")
            raise
        elapsed.append(f"{name} {perf_counter() - start:.3f} s")


def test_help_sample_failure_names_the_sample_and_elapsed_times(monkeypatch, capsys):
    ticks = iter((0.0, 0.25, 1.0, 16.0))
    monkeypatch.setitem(globals(), "perf_counter", lambda: next(ticks))

    def slow():
        raise subprocess.TimeoutExpired("invented child", 15)

    with pytest.raises(subprocess.TimeoutExpired) as failure:
        _run_samples({"first": lambda: None, "slow": slow})
    assert failure.value.__notes__ == [
        "Sample slow failed after 15.000 s. Previous samples: first 0.250 s."
    ]
    assert capsys.readouterr() == ("", "")


def test_help_rejects_a_newly_advertised_command_without_a_sample(tmp_path, monkeypatch, capsys):
    help_samples = _sample_factory(tmp_path, monkeypatch, capsys)
    register = product.register

    def register_with_future(commands):
        register(commands)
        commands.add_parser("future", help="synthetic command").set_defaults(_kb_public=True)

    monkeypatch.setattr(product, "register", register_with_future)
    help_text = _bare_help(capsys)
    names = _listed_commands(help_text)
    assert "future" in names
    with pytest.raises(AssertionError, match=r"^missing samples: future$"):
        _check_sample_keys(names, help_samples(help_text))
