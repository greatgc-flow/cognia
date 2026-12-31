"""The public-text scanner: invented values only, and no private deny list is ever read.

Forbidden shapes are assembled at run time so that this file stays clean under its own scan.
"""
import gzip
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import zipfile

import pytest

from tests import public_hygiene as hygiene

pytestmark = pytest.mark.skipif(not (hygiene.TOOLS / "git_copy.py").is_file(),
                                reason="the shared rules are not part of the source archive")

SCOPE = hygiene.load_scope()
HOST_PATH = "Q:" + "/invented-host/notes.txt"
NAME = "Zed " + "Placeholder"
LABEL = "ZZ7"


def scope_with(**changes):
    """The real scope without the entries that name this repository's files and commits."""
    return {**SCOPE, "reviewed": [], "history": [], **changes}


def run_git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Invented Writer",
                    "-c", "user.email=writer@example.invalid", "-c", "core.autocrlf=false",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def put(repo, name, content):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))


def commit(repo, message, **files):
    for name, content in files.items():
        put(repo, name.replace("__", "/").replace("_dot_", "."), content)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", message)


def zipped(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class Release:
    """A clean invented release; each test spoils one surface."""

    def __init__(self, folder, template):
        self.repo = folder / "repo"
        shutil.copytree(template, self.repo)
        self.body = folder / "body.md"
        self.body.write_text("An invented release.\n", encoding="utf-8")
        self.archive = folder / "tool.zip"
        self.archive.write_bytes(zipped({"tool/README.md": "Invented tool.\n",
                                         "tool/inner.zip": zipped({"a.txt": "plain\n"})}))
        self.deny = folder / "invented.deny"
        self.deny.write_text(f"person = {NAME}\n", encoding="utf-8")
        self.receipt = folder / "receipt.json"
        self.values = {"title": "Tool v1.2.0", "tag": "v1.2.0", "annotation": "Tool v1.2.0"}

    def args(self, **changes):
        values = {"repo": self.repo, "base": "base", "candidate": "HEAD", "deny": self.deny,
                  "body": self.body, "archive": self.archive, "receipt": self.receipt,
                  **self.values, **changes}
        return [part for key, value in values.items() if value is not None
                for part in (f"--{key}", str(value))]

    def run(self, **changes):
        status = hygiene.main(self.args(**changes))
        return status, json.loads(self.receipt.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    repo = tmp_path_factory.mktemp("hygiene_template")
    run_git(repo, "init", "-q")
    commit(repo, "base", README_dot_md="Invented tool.\n", src__tool_dot_py="VALUE = 1\n")
    run_git(repo, "tag", "base")
    commit(repo, "add a comment", src__tool_dot_py="VALUE = 2  # plain\n")
    return repo


@pytest.fixture
def release(tmp_path, template, monkeypatch):
    monkeypatch.setattr(hygiene, "load_scope", scope_with)
    return Release(tmp_path, template)


def categories(items, deny=()):
    return {finding.category for finding in hygiene.scan(items, deny=deny)}


def test_clean_release_passes_and_binds_its_inputs(release, capsys):
    status, receipt = release.run()
    assert (status, receipt["verdict"]) == (0, "PASS")
    assert set(SCOPE["surfaces"]) - {"commit_removed", "commit_added"} <= set(receipt["scanned"])
    assert {"candidate", "tree", "body", "tag_title", "archives", "rules_sha256"} <= set(receipt)
    assert str(release.deny) not in release.receipt.read_text(encoding="utf-8") + capsys.readouterr().out


def test_old_gate_misses_what_the_scanner_catches(release, capsys):
    commit(release.repo, "note", src__tool_dot_py=f"VALUE = 3  # copied from {HOST_PATH}\n")
    release.body.write_text(f"Ships step {LABEL}.\n", encoding="utf-8")
    old = hygiene.shared()
    rules = old.privacy_rules(hygiene.TOOLS / "git_copy.privacy.toml", public_paths=True)
    assert old.check_public(release.repo, rules) == 0  # neither case is seen
    capsys.readouterr()
    status, receipt = release.run()
    output = capsys.readouterr().out
    assert status == 1
    assert receipt["findings"]["drive_path"] and receipt["findings"]["work_step_label"] == 1
    assert "invented-host" not in output and LABEL not in output


@pytest.mark.parametrize("surface", SCOPE["surfaces"])
def test_every_scope_row_is_scanned(surface, release, capsys):
    private = SCOPE["surfaces"][surface]["private"]
    text = HOST_PATH if private else f"See {LABEL}."
    if surface == "tracked_text":
        commit(release.repo, "x", src__tool_dot_py=f"# {text}\n")
    elif surface == "tracked_names":
        commit(release.repo, "x", **{NAME.replace(" ", "_"): "plain\n"})
    elif surface == "commit_text":
        commit(release.repo, f"copied {text}", src__tool_dot_py="VALUE = 3\n")
    elif surface in ("commit_added", "commit_removed"):
        commit(release.repo, "x", src__tool_dot_py=f"# {text}\n")
        commit(release.repo, "y", src__tool_dot_py="VALUE = 4\n")
    elif surface == "archive_names":
        release.archive.write_bytes(zipped({"a/inner.zip": zipped({NAME + ".txt": "plain\n"}),
                                            "README.md": "x\n"}))
    elif surface == "archive_text":
        release.archive.write_bytes(zipped({"a/inner.zip": zipped({"a.txt": text}), "README.md": "x\n"}))
    elif surface == "release_body":
        release.body.write_text(text, encoding="utf-8")
    elif surface == "readme":
        commit(release.repo, "x", README_dot_md=text + "\n")
    else:
        release.values[{"tag_name": "tag", "tag_annotation": "annotation", "tag_title": "title"}[surface]] = text
    status, _ = release.run()
    output = capsys.readouterr().out
    assert status == 1
    assert f"  {surface} " in output
    assert "invented-host" not in output and "Placeholder" not in output


def test_labels_are_free_in_source_comments_test_names_and_unlisted_readmes(release):
    commit(release.repo, f"test {LABEL}", docs__design__README_dot_md=f"Gate {LABEL}.\n",
           tests__test_tool_dot_py=f"def test_{LABEL}():\n    pass  # {LABEL}\n")
    assert release.run()[0] == 0
    release.values["title"] = f"Tool {LABEL}"
    assert release.run()[1]["findings"] == {"work_step_label": 1}


def test_a_removed_line_that_the_base_holds_is_already_public(release):
    commit(release.repo, "old", src__old_dot_py=f"# {HOST_PATH}\n")
    run_git(release.repo, "tag", "-f", "base")
    commit(release.repo, "clean", src__old_dot_py="# plain\n")
    status, receipt = release.run()
    assert (status, receipt["findings"]) == (0, {})


def test_a_line_added_and_removed_inside_the_range_is_reported(release, capsys):
    commit(release.repo, "add", src__old_dot_py=f"# {HOST_PATH}\n")
    commit(release.repo, "clean", src__old_dot_py="# plain\n")
    status, receipt = release.run()
    assert (status, receipt["findings"]) == (1, {"drive_path": 2})
    output = capsys.readouterr().out
    assert "commit_added" in output and "commit_removed" in output


def test_a_history_entry_accepts_only_its_commit_and_category(release, monkeypatch, capsys):
    commit(release.repo, "add", src__old_dot_py="# first\n# " + HOST_PATH + "\n")
    added = subprocess.check_output(["git", "-C", str(release.repo), "rev-parse", "HEAD"], text=True).strip()
    run_git(release.repo, "tag", "-f", "base", "HEAD~1")
    commit(release.repo, "clean", src__old_dot_py="# plain\n")
    entry = {"commit": added, "category": "drive_path", "reason": "invented"}

    def run(history):
        monkeypatch.setattr(hygiene, "load_scope", lambda: scope_with(history=history))
        return release.run()[1]["findings"]

    # The named commit's line is accepted when it is added and when the same line is taken out again.
    assert run([entry]) == {}
    assert run([{**entry, "category": "unc_path"}]) == {"drive_path": 2, "stale_scope_entry": 1}
    assert run([{**entry, "commit": "0" * 40}]) == {"drive_path": 2, "stale_scope_entry": 1}


def test_a_history_entry_does_not_cover_another_line_with_the_same_category(release, monkeypatch):
    commit(release.repo, "add", src__old_dot_py=f"# {HOST_PATH}\n")
    added = subprocess.check_output(["git", "-C", str(release.repo), "rev-parse", "HEAD"], text=True).strip()
    commit(release.repo, "change", src__old_dot_py=f"# changed {HOST_PATH}\n")
    commit(release.repo, "clean", src__old_dot_py="# plain\n")
    monkeypatch.setattr(hygiene, "load_scope", lambda: scope_with(
        history=[{"commit": added, "category": "drive_path", "reason": "invented"}]))
    assert release.run()[1]["findings"] == {"drive_path": 2}  # the changed line, added and removed


def test_a_reviewed_value_is_accepted_on_its_file_line_and_digest_only(release, monkeypatch):
    commit(release.repo, "vector", data__vector_dot_json=f'["{HOST_PATH}"]\n')
    run_git(release.repo, "tag", "-f", "base")
    commit(release.repo, "later", src__tool_dot_py="VALUE = 5\n")
    release.archive.write_bytes(zipped({"tool/data/vector.json": f'["{HOST_PATH}"]\n',
                                        "tool/README.md": "Invented tool.\n"}))
    entry = {"file": "data/vector.json", "line": 1, "category": "drive_path",
             "sha256": hashlib.sha256(HOST_PATH.encode()).hexdigest(), "reason": "invented"}

    def run(**changes):
        monkeypatch.setattr(hygiene, "load_scope", lambda: scope_with(reviewed=[{**entry, **changes}]))
        return release.run()[1]["findings"]

    assert run() == {}
    for change in ({"sha256": "0" * 64}, {"line": 2}, {"file": "data/other.json"}):
        assert run(**change) == {"drive_path": 2, "stale_scope_entry": 1}


def test_style_position_is_not_a_usage_figure():
    def found(text):
        return categories([hygiene.Item("tracked_text", "#1", text)])

    position = "left:" + "50%"
    assert found(f".toast{{bottom:1rem;{position};color:red}}") == set()
    assert found(f"quota {position} today") == {"quota_figure"}


@pytest.mark.parametrize("setting", [False, True])
def test_loading_the_shared_rules_writes_no_bytecode(setting, monkeypatch, tmp_path):
    shutil.copy(hygiene.TOOLS / "git_copy.py", tmp_path / "git_copy.py")
    monkeypatch.setattr(hygiene, "TOOLS", tmp_path)
    monkeypatch.setattr(sys, "dont_write_bytecode", setting)
    hygiene.shared.__wrapped__()
    assert not (tmp_path / "__pycache__").exists()
    assert sys.dont_write_bytecode is setting


def test_deny_list_reports_its_label_and_line_only(release, capsys):
    release.body.write_text(f"Thanks to {NAME.lower()}.\n", encoding="utf-8")
    status, receipt = release.run()
    assert status == 1
    assert receipt["findings"] == {"deny:person (deny list line 1)": 1}
    assert "placeholder" not in capsys.readouterr().out.lower()


@pytest.mark.parametrize("content", [None, "", "person = Alex Invented\n", "not a rule\n"])
def test_an_unusable_deny_list_refuses(content, release, capsys):
    path = release.deny.with_name("other.deny")
    if content is not None:
        path.write_text(content, encoding="utf-8")
    status, receipt = release.run(deny=path)
    assert (status, receipt["verdict"]) == (2, "REFUSED")
    assert "other.deny" not in capsys.readouterr().out


@pytest.mark.parametrize("change", [{"body": None}, {"archive": None}, {"title": None}, {"tag": None},
                                    {"annotation": None}, {"base": "HEAD"}])
def test_a_missing_surface_refuses(change, release, capsys):
    assert release.run(**change)[0] == 2
    assert "missing required surface" in capsys.readouterr().out


@pytest.mark.parametrize("where", ["tracked", "archive", "body"])
def test_unsupported_decoding_refuses(where, release, capsys):
    binary = "plain".encode("utf-16")
    if where == "tracked":
        commit(release.repo, "x", blob_dot_txt=binary)
    elif where == "archive":
        release.archive.write_bytes(zipped({"blob.txt": binary}))
    else:
        release.body.write_bytes(binary)
    assert release.run()[0] == 2
    assert "unsupported text decoding" in capsys.readouterr().out


def test_tar_gzip_members_and_their_headers_are_read():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("a.txt")
        info.size, info.uname = len(HOST_PATH), NAME
        archive.addfile(info, io.BytesIO(HOST_PATH.encode()))
    data = zipped({"a.tar.gz": gzip.compress(buffer.getvalue())})
    items = list(hygiene.archive_items(data, ["README.md"]))
    assert {HOST_PATH, NAME, "a.txt", "a.tar.gz"} <= {item.text for item in items}


def test_diagnostics_are_capped():
    items = [hygiene.Item("release_body", "release body", f"{HOST_PATH}\n" * (hygiene.SHOWN + 5))]
    lines = []
    assert hygiene.report(hygiene.scan(items), out=lines.append) == {"drive_path": hygiene.SHOWN + 5}
    assert len(lines) == hygiene.SHOWN + 2 and "invented-host" not in "".join(lines)


def test_tracked_tree_is_clean():
    repo = hygiene.HERE.parent
    if not (repo / ".git").exists():
        pytest.skip("not a git checkout")
    readmes = [entry["path"] for entry in SCOPE["labels"]["readme"]]
    findings = hygiene.scan(hygiene.working_tree_items(repo, readmes), expect=("reviewed",))
    failed = [f"{f.category} {f.name if f.surface == 'tracked_text' else f.where}:{f.line}" for f in findings]
    assert not failed, failed[:hygiene.SHOWN]
