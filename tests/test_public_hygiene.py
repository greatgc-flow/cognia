"""The public-text scanner: invented values only, and no private deny list is ever read.

Forbidden shapes are assembled at run time so that this file stays clean under its own scan.
"""
import gzip
import importlib.util
import io
import json
import re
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
                  "prefix": "tool/", **self.values, **changes}
        return [part for key, value in values.items() if value is not None
                for part in (f"--{key}", str(value))]

    def run(self, **changes):
        status = hygiene.main(self.args(**changes))
        return status, json.loads(self.receipt.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    repo = tmp_path_factory.mktemp("hygiene_template")
    run_git(repo, "init", "-q")
    for key, value in (("name", "Invented Writer"), ("email", "writer@example.invalid")):
        run_git(repo, "config", f"user.{key}", value)  # the tagger the scan reads
    commit(repo, "base", README_dot_md="Invented tool.\n", src__tool_dot_py="VALUE = 1\n")
    run_git(repo, "tag", "base")
    commit(repo, "add a comment", src__tool_dot_py="VALUE = 2  # plain\n")
    return repo


@pytest.fixture
def release(tmp_path, template, monkeypatch):
    for name in ("GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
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
        release.archive.write_bytes(zipped({"tool/inner.zip": zipped({NAME + ".txt": "plain\n"}),
                                            "tool/README.md": "x\n"}))
    elif surface == "archive_text":
        release.archive.write_bytes(zipped({"tool/inner.zip": zipped({"a.txt": text}), "tool/README.md": "x\n"}))
    elif surface == "release_body":
        release.body.write_text(text, encoding="utf-8")
    elif surface == "readme":
        commit(release.repo, "x", README_dot_md=text + "\n")
    elif surface == "tag_tagger":
        run_git(release.repo, "config", "user.name", text)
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
             "sha256": hygiene.text_digest(HOST_PATH), "reason": "invented"}

    def run(**changes):
        monkeypatch.setattr(hygiene, "load_scope", lambda: scope_with(reviewed=[{**entry, **changes}]))
        return release.run()[1]["findings"]

    assert run() == {}
    for change in ({"sha256": "0" * 64}, {"line": 2}, {"file": "data/other.json"}):
        assert run(**change) == {"drive_path": 2, "stale_scope_entry": 1}


def test_no_syntax_excuses_a_figure():
    def found(text):
        return categories([hygiene.Item("tracked_text", "#1", text, "a/app.css")])

    assert found(".toast{bottom:1rem;" + "left:" + "50%;}") == {"quota_figure"}
    assert found(".toast{left:calc(50%);}") == set()  # how a style sheet says it


def test_a_reviewed_value_leaves_every_other_rule_in_place(release):
    line = f"{HOST_PATH} {NAME} " + "Q:" + "/invented-host/other.txt"
    entry = {"file": "a.json", "line": 2, "category": "drive_path",
             "sha256": hygiene.text_digest(HOST_PATH), "reason": "invented"}
    deny = [("deny:person (deny list line 1)", re.compile(NAME))]

    def found(text):
        items = [hygiene.Item("tracked_text", "#1", "[\u2028\n" + text, "a.json")]
        return {f.category for f in hygiene.scan(items, scope=scope_with(reviewed=[entry]), deny=deny)}

    assert found(f"{HOST_PATH} {NAME}") == {"drive_path", "deny:line 1"}  # U+2028 counts as a line break
    entry["line"] = 3
    assert found(f"{HOST_PATH} {NAME}") == {"deny:line 1"}
    assert found(line) == {"drive_path", "deny:line 1"}


def test_an_archive_copy_does_not_keep_a_reviewed_entry_current():
    entry = {"file": "a.json", "line": 1, "category": "drive_path",
             "sha256": hygiene.text_digest(HOST_PATH), "reason": "invented"}
    items = [hygiene.Item("archive_text", "archive 1 member #1", HOST_PATH, "a.json")]
    found = hygiene.scan(items, scope=scope_with(reviewed=[entry]), expect=("reviewed",))
    assert [f.category for f in found] == ["stale_scope_entry"]


def test_diff_settings_of_the_repository_do_not_change_what_is_read(release):
    lines = [f"line {number}\n" for number in range(12)]
    commit(release.repo, "long", src__long_dot_py="".join(lines))
    run_git(release.repo, "tag", "-f", "base")
    changed = list(lines)
    changed[0] = changed[6] = f"# {HOST_PATH}\n"
    commit(release.repo, "add", src__long_dot_py="".join(changed), src__tail_dot_py=f"# {HOST_PATH}\n")
    commit(release.repo, "clean", src__long_dot_py="".join(lines), src__tail_dot_py="# plain\n")
    expected = release.run()[1]
    for key, value in (("diff.interHunkContext", "20"), ("diff.noprefix", "true"),
                       ("diff.external", "false"), ("diff.renames", "copies"), ("color.ui", "always")):
        run_git(release.repo, "config", key, value)
    assert release.run()[1] == expected
    assert expected["findings"] == {"drive_path": 6}


@pytest.mark.parametrize("patch", [b"@@ -1 +1 @@\n-a\n x\n+b", b"@@ -1,2 +1 @@\n-a\n+b", b"surprise",
                                   b"@@ -a +b @@"])
def test_a_diff_that_is_not_fully_accounted_for_refuses(patch):
    with pytest.raises(hygiene.Refused):
        hygiene.patch_lines(b"\x01abc\n" + patch, {b"abc"})


def test_a_commit_with_an_unscanned_header_refuses(release, capsys):
    raw = subprocess.check_output(["git", "-C", str(release.repo), "cat-file", "commit", "HEAD"])
    head, _, message = raw.partition(b"\n\n")
    made = subprocess.run(["git", "-C", str(release.repo), "hash-object", "-w", "-t", "commit", "--stdin"],
                          input=head + b"\nmergetag object 0\n " + NAME.encode() + b"\n\n" + message,
                          check=True, capture_output=True).stdout.decode().strip()
    run_git(release.repo, "update-ref", "HEAD", made)
    assert release.run()[0] == 2
    assert "unscanned header" in capsys.readouterr().out


def test_the_created_tag_must_be_what_was_scanned(release, capsys):
    status, receipt = release.run()
    assert status == 0
    title = release.values["title"]

    def check(*tag_args):
        subprocess.run(["git", "-C", str(release.repo), "-c", "tag.gpgSign=false", "tag", "-f", *tag_args],
                       check=True, capture_output=True)  # the repository's own tagger, as in a release
        return hygiene.main(["--repo", str(release.repo), "--tag", "v1.2.0",
                             "--verify-tag", str(release.receipt)])

    assert check("-a", "v1.2.0", "-m", title) == 0
    assert check("-a", "v1.2.0", "-m", title + "\n\nmore") == 1
    assert "tag_annotation" in capsys.readouterr().out
    run_git(release.repo, "config", "user.name", "Someone Else")
    assert check("-a", "v1.2.0", "-m", title) == 1
    assert "tagger" in capsys.readouterr().out
    assert check("v1.2.0") == 2  # lightweight


def test_the_receipt_is_checked_by_digest(release):
    _, receipt = release.run()
    args = ["--verify-receipt", str(release.receipt), "--candidate", receipt["candidate"],
            "--tag", "v1.2.0", "--title"]
    assert hygiene.main([*args, release.values["title"]]) == 0
    assert hygiene.main([*args, "another"]) == 1


def test_no_matched_value_reaches_the_receipt_or_the_output(release, capsys, monkeypatch):
    release.values = {"title": f"{NAME} {HOST_PATH}", "tag": NAME.replace(" ", "-"),
                      "annotation": HOST_PATH}
    run_git(release.repo, "config", "user.name", NAME)
    status, receipt = release.run()
    shown = capsys.readouterr().out + json.dumps(receipt)
    assert status == 1
    assert "tag_tagger" in shown
    for secret in ("invented-host", "Placeholder", "person"):
        assert secret not in shown


def packed(*members, pax=None):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT, pax_headers=pax) as archive:
        for name, content, headers in members:
            info = tarfile.TarInfo(name)
            info.size, info.pax_headers = len(content), headers
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def gzipped(content, **field):
    name, comment = field.get("name"), field.get("comment")
    head = bytearray(gzip.compress(content, mtime=0))
    head[3] = (8 if name else 0) | (16 if comment else 0)
    extra = b"".join(value.encode() + b"\0" for value in (name, comment) if value)
    return bytes(head[:10]) + extra + bytes(head[10:])


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("data", [
    gzipped(packed(("a", b"x", {})), name=HOST_PATH),
    gzipped(packed(("a", b"x", {})), comment=HOST_PATH),
    packed(("a", b"x", {"comment": HOST_PATH})),
    packed(("a", b"x", {}), pax={"comment": HOST_PATH}),
    zipped({HOST_PATH + "/": ""}),
], ids=["gzip-name", "gzip-comment", "pax", "global-pax", "zip-directory"])
def test_archive_metadata_is_read(data, nested):
    if nested:
        data = zipped({"inner.bin": data})
    assert HOST_PATH in "".join(item.text for item in hygiene.archive_items(data, []))


def shifted(data):
    """A zip whose first member is preceded by bytes that nothing refers to."""
    return data[:4] + b"hidden" + data


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("data", [
    zipped({"a": "x"}) + b"hidden",
    shifted(zipped({"a": "x"})),
    zipped({"a/": "hidden"}),
    gzipped(packed(("a", b"x", {}))) + b"hidden",
    gzip.compress(b"x") + gzip.compress(b"y"),
    packed(("a", b"x", {})) + b"hidden",
    packed(("a", b"x", {}))[:513] + b"hidden" + packed(("a", b"x", {}))[519:],
    packed(("a", b"x", {}))[:1024],
], ids=["zip-tail", "zip-gap", "zip-directory-data", "gzip-tail", "gzip-members", "tar-tail",
        "tar-padding", "tar-cut"])
def test_bytes_an_archive_does_not_account_for_refuse(data, nested):
    if nested:
        data = zipped({"inner.bin": data})
    with pytest.raises(hygiene.Refused):
        list(hygiene.archive_items(data, []))


@pytest.mark.parametrize("name", ["./top/README.md", "top\\README.md"])
def test_member_spellings_still_name_the_readme(name):
    items = hygiene.archive_items(packed((name, b"x", {})), ["README.md"], prefix="top/")
    assert [item.name for item in items if item.surface == "readme"] == ["README.md"]


def staged(repo, mode, name, content):
    sha = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=content.encode(),
                         check=True, capture_output=True).stdout.decode().strip()
    run_git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{name}")


def test_tracked_links_are_read_as_text_and_never_followed(release):
    staged(release.repo, "120000", "link", "src/tool.py")

    def read():
        items = hygiene.working_tree_items(release.repo, ["README.md"])
        return [i.text for i in items if i.name == "link" and i.surface == "tracked_text"]

    with pytest.raises(hygiene.Refused):
        read()  # deleted
    (release.repo / "link").write_text(HOST_PATH, encoding="utf-8", newline="")  # as without symlinks
    assert read() == [HOST_PATH]
    (release.repo / "link").unlink()
    try:
        (release.repo / "link").symlink_to("invented-target")
    except OSError:
        return  # this account cannot create links
    assert read() == ["invented-target"]


@pytest.mark.parametrize("fault", ["gitlink", "missing", "readme"])
def test_a_tracked_entry_the_suite_cannot_read_refuses(fault, release):
    readmes = ["README.md"]
    if fault == "gitlink":
        run_git(release.repo, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub")
    elif fault == "missing":
        (release.repo / "src/tool.py").unlink()
    else:
        readmes.append("docs/README.md")
    with pytest.raises(hygiene.Refused):
        hygiene.working_tree_items(release.repo, readmes)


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
    assert receipt["findings"] == {"deny:line 1": 1}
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
        release.archive.write_bytes(zipped({"tool/blob.txt": binary}))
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
    failed = [f"{f.category} {f.surface} {f.where}:{f.line}" for f in findings]
    assert not failed, failed[:hygiene.SHOWN]


def test_distant_hunks_are_never_joined(release):
    lines = [f"line {number}\n" for number in range(12)]
    commit(release.repo, "long", src__long_dot_py="".join(lines))
    run_git(release.repo, "tag", "-f", "base")
    lines[0], lines[6] = "# Zed\n", "Placeholder = 1\n"
    commit(release.repo, "add", src__long_dot_py="".join(lines))
    deny = [("deny:x (deny list line 1)", re.compile(r"Zed\s+Placeholder"))]
    items = hygiene.commit_items(release.repo, "base", "HEAD")
    assert not hygiene.scan(items, scope=scope_with(), deny=deny)


@pytest.mark.parametrize("field", ["name", "linkname", "uname", "gname", "prefix"])
def test_raw_tar_fields_under_a_pax_override_are_read(field):
    info = tarfile.TarInfo("safe")
    pax = {"name": "path", "linkname": "linkpath", "uname": "uname", "gname": "gname", "prefix": "path"}[field]
    if field == "linkname":
        info.type = tarfile.SYMTYPE
    info.pax_headers = {pax: "safe"}
    setattr(info, "name" if field == "prefix" else field,
            "zz-hidden/" + "a" * 99 if field == "prefix" else "zz-hidden")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        archive.addfile(info)
    data = buffer.getvalue()
    if field == "prefix":  # the writer moves long names to pax only; put the prefix there by hand
        at = 1024
        block = bytearray(data[at:at + 512])
        block[345:354] = b"zz-hidden"
        block[148:156] = b" " * 8
        block[148:156] = b"%06o\0 " % sum(block)
        data = data[:at] + bytes(block) + data[at + 512:]
    assert "zz-hidden" in "".join(item.text for item in hygiene.archive_items(data, []))


def test_bytes_after_a_tar_field_end_refuse():
    data = bytearray(packed(("a", b"x", {})))
    at = data.find(b"ustar") - 257
    data[at + 2:at + 8] = b"hidden"
    data[at + 148:at + 156] = b" " * 8
    data[at + 148:at + 156] = b"%06o\0 " % sum(data[at:at + 512])
    with pytest.raises(hygiene.Refused):
        list(hygiene.archive_items(bytes(data), []))


def test_a_percent_encoded_home_path_is_found_by_the_scan():
    text = "file://" + "/%68ome/" + "%C3%A9mile"
    assert categories([hygiene.Item("tracked_text", "#1", text, "a.md")]) == {"home_path"}


@pytest.mark.parametrize(("names", "prefix", "found"), [
    (["README.md", "src/a"], "", True), (["top/README.md", "top/src/a"], "top/", True),
    (["docs/README.md", "src/a"], "", False), (["top/docs/README.md", "top/src/a"], "top/", False),
])
def test_only_the_root_readme_of_an_archive_is_the_readme(names, prefix, found):
    data = zipped({name: "x" for name in names})
    for archive in (data, gzip.compress(packed(*((name, b"x", {}) for name in names)))):
        items = hygiene.archive_items(archive, ["README.md"], prefix=prefix)
        assert any(item.surface == "readme" for item in items) is found
    nested = zipped({"top/inner.zip": zipped({"README.md": "x"}), "top/a": "x"})
    items = hygiene.archive_items(nested, ["README.md"], prefix="top/")
    assert not any(item.surface == "readme" for item in items)


@pytest.mark.parametrize("ending", ["\r", "\u2028tail", ""])
def test_only_the_very_line_that_was_accepted_may_be_removed(ending):
    entry = {"commit": "a" * 40, "category": "drive_path", "reason": "invented"}
    items = [hygiene.Item("commit_added", "added", HOST_PATH + " " + ending, "a" * 40),
             hygiene.Item("commit_removed", "removed", HOST_PATH + " ", "b" * 40)]
    found = hygiene.scan(items, scope=scope_with(history=[entry]))
    assert [f.surface for f in found] == (["commit_removed"] if ending else [])


@pytest.mark.parametrize("form", ["tar", "tar.gz", "zip"])
def test_archives_that_git_writes_are_accounted_for_with_long_names(release, form):
    long = ["f" * 110 + ".py", "d" * 90 + "/" + "e" * 90 + "/g.py", "h" * 80 + "/" + "i" * 180]
    for name in long:  # through the index: the paths need not fit the file system
        staged(release.repo, "100644", name, "plain")
    run_git(release.repo, "commit", "-qm", "long names")
    data = subprocess.check_output(["git", "-C", str(release.repo), "archive", f"--format={form}",
                                    "--prefix=tool-1.2.0/", "HEAD"])
    names = {item.text for item in hygiene.archive_items(data, ["README.md"])
             if item.surface == "archive_names"}
    assert {f"tool-1.2.0/{name}" for name in long} <= names


def test_padding_after_an_extension_record_is_zero():
    data = bytearray(packed(("a", b"x", {"comment": "c"})))
    data[1000:1006] = b"hidden"
    with pytest.raises(hygiene.Refused):
        list(hygiene.archive_items(bytes(data), []))


def tool_table():
    path = hygiene.TOOLS / "test_git_copy.py"
    spec = importlib.util.spec_from_file_location("git_copy_table", path)
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
        sys.dont_write_bytecode = previous
    return module


def test_the_release_scan_agrees_with_the_table_and_finds_a_denied_name_in_every_spelling():
    table = tool_table()
    deny = [("deny:x (deny list line 1)", re.compile(r"Zed[\s._-]*Placeholder"))]

    def found(text):
        return categories([hygiene.Item("tracked_text", "#1", text, "a.md")], deny)

    missed = [(name, text) for kind, path in table.POSITIVE_PATHS
              for name, text in table.spellings(path).items() if kind not in found(text)]
    reported = [(name, text) for path in table.ALLOWED_PATHS
                for name, text in table.spellings(path).items() if found(text)]
    named = ["/tmp/Zed Placeholder/n.txt", table.DRIVE + "example/Zed Placeholder",
             "/home/you/Zed Placeholder", "//inv" + "ented/Zed Placeholder"]
    unnamed = [(name, text) for path in named for name, text in table.spellings(path).items()
               if name not in ("plain", "punctuated", "bracketed", "linked", "quoted") or " " in text
               if "deny:line 1" not in found(text)]
    assert (missed, reported, unnamed) == ([], [], [])


@pytest.mark.parametrize("pack", [zipped, lambda members: gzip.compress(
    packed(*((name, text.encode(), {}) for name, text in members.items())))], ids=["zip", "tar.gz"])
def test_the_archive_prefix_is_given_and_never_guessed(pack):
    def readmes(members, prefix):
        items = hygiene.archive_items(pack(members), ["README.md"], prefix=prefix)
        return [item.where for item in items if item.surface == "readme"]

    assert readmes({"src/README.md": "x", "src/src/a": "x"}, "src/")  # a folder of the candidate too
    assert not readmes({"tool-1/docs/README.md": "x", "tool-1/docs/guide.md": "x"}, "tool-1/")
    for members in ({"docs/README.md": "x", "docs/guide.md": "x"}, {"tool-1/a": "x", "b": "x"}):
        with pytest.raises(hygiene.Refused, match="prefix"):
            readmes(members, "tool-1/")


def test_an_explicit_empty_prefix_reads_an_unwrapped_archive(release):
    release.archive.write_bytes(zipped({"README.md": f"Ships step {LABEL}.\n", "src/tool.py": "x\n"}))
    status, receipt = release.run(prefix="")
    assert (status, receipt["findings"]) == (1, {"work_step_label": 1})  # the root README of the archive
