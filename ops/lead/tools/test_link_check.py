import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import link_check


def checkout(tmp_path, monkeypatch, tracked, ignored=(), *, ignore_in=None):
    for tree in tracked:
        tree.mkdir(parents=True, exist_ok=True)

    def ls_files(args, **kwargs):
        tree = Path(args[2])
        names = tracked.get(tree, [])
        if args[3] == "check-ignore":
            return SimpleNamespace(returncode=0 if args[-1] in ignored and ignore_in in (None, tree) else 1)
        if args[4] == "--error-unmatch":
            return SimpleNamespace(returncode=0 if args[-1] in names else 1)
        assert args[:6] == ["git", "-C", args[2], "ls-files", "-z", "--"]
        if args[6:]:
            names = [name for name in names if Path(name).suffix in (".md", ".txt")]
        return SimpleNamespace(stdout="\0".join(names) + "\0")

    monkeypatch.setattr(subprocess, "run", ls_files)
    monkeypatch.setattr(link_check, "WORK", tmp_path / "live")


def test_uppercase_document_extensions(tmp_path, monkeypatch, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    new.mkdir()
    (new / "guide.MD").write_text("[Guide](absent.md)", encoding="utf-8")
    (new / "notes.TXT").write_text("docs/absent.txt", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {old: [], new: ["guide.MD", "notes.TXT"]})

    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "guide.MD: absent.md", "notes.TXT: docs/absent.txt", "2 newly missing"]
    assert set(link_check.files([new])) == {new / "guide.MD", new / "notes.TXT"}


def test_repository_reference_uses_each_checkout(tmp_path, monkeypatch, capsys):
    old, new, live = tmp_path / "old", tmp_path / "new", tmp_path / "live"
    refs = ["cognia/docs/deleted.md", "docs/deleted.md"]
    absolute = (live / "cognia/docs/deleted.md").as_posix()
    for tree in (old, new):
        (tree / "docs").mkdir(parents=True)
        (tree / "docs/guide.md").write_text("\n".join(f"See {ref}" for ref in refs), encoding="utf-8")
    (old / "docs/deleted.md").touch()
    (live / "cognia/docs").mkdir(parents=True)
    (live / "cognia/docs/deleted.md").touch()
    checkout(tmp_path, monkeypatch, {old: ["docs/guide.md", "docs/deleted.md"], new: ["docs/guide.md"]})

    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        *(f"docs/guide.md: {ref}" for ref in sorted(refs)), "2 newly missing"]
    # Asked directly: the scanner skips a path with a placeholder-like segment, which a temporary folder's name can be.
    assert link_check.checkout_exists(old.resolve(), old / "docs", absolute)
    assert not link_check.checkout_exists(new.resolve(), new / "docs", absolute)


def test_handoff_ops_citation_is_newly_missing_after_rename(tmp_path, monkeypatch, capsys):
    old, new, live = tmp_path / "old", tmp_path / "new", tmp_path / "live" / "cognia"
    document, ref = "docs/HANDOFF.md", "ops/lead/plan/w/PLAN.md"
    for tree in (old, new, live):
        (tree / ref).parent.mkdir(parents=True)
        (tree / ref).touch()
    for tree in (old, new):
        (tree / document).parent.mkdir()
        (tree / document).write_text(f"Next, read `{ref}`.\n", encoding="utf-8")
    tracked = {tree: [document, ref] for tree in (old, new, live)}
    checkout(tmp_path, monkeypatch, tracked)
    monkeypatch.setattr(link_check, "BASES", (live,))
    args = ["--tree", str(new), "--against", str(old)]

    assert link_check.main(args) == 0
    assert capsys.readouterr().out.splitlines() == ["0 newly missing"]
    renamed = (new / ref).with_name("OUTLINE.md")
    (new / ref).rename(renamed)
    tracked[new] = [document, renamed.relative_to(new).as_posix()]
    assert link_check.main(args) == 1
    assert capsys.readouterr().out.splitlines() == [f"{document}: {ref}", "1 newly missing"]
    assert list(link_check.missing(new / document)) == []
    monkeypatch.setattr(link_check, "BASES", ())
    assert list(link_check.missing(new / document)) == [(1, ref)]


def test_implied_paths_are_skipped(tmp_path, monkeypatch):
    document = "docs/HANDOFF.md"
    guide = tmp_path / document
    guide.parent.mkdir()
    guide.write_text("See `application/evidence.py`, `wave-1239/ANALYSIS.md` and x/ops/lead/a.md.\n", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {tmp_path: [document]})

    assert link_check.broken(tmp_path) == set()
    assert list(link_check.missing(guide)) == []


def test_new_tracked_root_is_checked_after_its_last_file_is_deleted(tmp_path, monkeypatch, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    document, ref = "docs/HANDOFF.md", "release+notes/guide.txt"
    for tree in (old, new):
        (tree / document).parent.mkdir(parents=True)
        (tree / document).write_text(f"See `{ref}:12` and `releasesnotes/guide.txt`.\n", encoding="utf-8")
    (old / ref).parent.mkdir()
    (old / ref).touch()
    checkout(tmp_path, monkeypatch, {old: [document, ref], new: [document]})

    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 1
    assert capsys.readouterr().out.splitlines() == [f"{document}: {ref}", "1 newly missing"]


def test_ignored_path_is_checked_in_the_working_checkout(tmp_path, monkeypatch):
    old, new, live = tmp_path / "old", tmp_path / "new", tmp_path / "live"
    kept, gone = (live / "cognia/.venv/python.exe").as_posix(), (live / "cognia/.venv/absent.exe").as_posix()
    for tree in (old, new):
        (tree / "docs").mkdir(parents=True)
    (live / "cognia/.venv").mkdir(parents=True)
    (live / "cognia/.venv/python.exe").touch()
    (live / "cognia/docs").mkdir()
    (live / "cognia/docs/tracked.md").touch()
    (live / "cognia/build").mkdir()
    (live / "cognia/build/kept.md").touch()
    # build/kept.md: tracked in the working checkout, deleted in the lane and matched by an ignore rule there.
    checkout(tmp_path, monkeypatch, {old: [], new: [], live / "cognia": ["build/kept.md", "docs/tracked.md"]},
             ignored={".venv/python.exe", ".venv/absent.exe", "build/kept.md"})

    # Ignored and present in the working checkout: found from a lane checkout that has no copy of it.
    assert link_check.checkout_exists(new.resolve(), new / "docs", kept)
    assert link_check.checkout_exists(new.resolve(), new / "docs", "cognia/.venv/python.exe")
    # Ignored but absent everywhere, and a tracked path that only the working checkout still has: both missing.
    assert not link_check.checkout_exists(new.resolve(), new / "docs", gone)
    assert not link_check.checkout_exists(new.resolve(), new / "docs", (live / "cognia/docs/tracked.md").as_posix())
    assert not link_check.checkout_exists(new.resolve(), new / "docs", (live / "cognia/build/kept.md").as_posix())
    assert not link_check.checkout_exists(new.resolve(), new / "docs", "cognia/build/kept.md")


@pytest.mark.parametrize("absolute", [False, True], ids=["repository-root", "absolute-workspace"])
def test_interpreter_typo_is_newly_missing(tmp_path, monkeypatch, capsys, absolute):
    workspace = tmp_path / "LABS"
    old, new = workspace / "cognia", tmp_path / "lane"
    document = "docs/MEASUREMENTS.md" if absolute else "ops/lead/README.md"
    interpreter = ".venv/Scripts/python.exe"
    ref = (old / interpreter).as_posix() if absolute else interpreter
    typo = ref.replace("python.exe", "pyhton.exe")
    (old / interpreter).parent.mkdir(parents=True)
    (old / interpreter).touch()
    for tree in (old, new):
        (tree / document).parent.mkdir(parents=True)
        (tree / document).write_text(f"Run `{ref}`.\n", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {old: [document], new: [document]}, ignored={".venv/"}, ignore_in=old)
    # Exercise tree mode before a configured workspace path is available in the lane copy.
    monkeypatch.setattr(link_check, "WORK", Path("unexpanded-workspace"))
    args = ["--tree", str(new), "--against", str(old)]

    assert link_check.checkout_exists(new, (new / document).parent, ref, live_repo=old)
    assert link_check.main(args) == 0
    assert capsys.readouterr().out.splitlines() == ["0 newly missing"]

    # Even if a local file in the lane happens to match the typo, only the working checkout counts.
    lane_decoy = new / ".venv/Scripts/pyhton.exe"
    lane_decoy.parent.mkdir(parents=True)
    lane_decoy.touch()
    (new / document).write_text(f"Run `{typo}`.\n", encoding="utf-8")
    assert link_check.main(args) == 1
    assert capsys.readouterr().out.splitlines() == [f"{document}: {typo}", "1 newly missing"]


def test_tree_discovers_ignored_roots_and_preserves_tracked_deletions(tmp_path, monkeypatch, capsys):
    old, new = tmp_path / "live" / "cognia", tmp_path / "lane"
    folders = {"runtime-env", ".worktrees", ".git", ".pytest_cache", "__pycache__", "sample.egg-info", "unignored"}
    for folder in folders:
        (old / folder).mkdir(parents=True)
    tracked_ref = "runtime-env/tracked.txt"
    (old / tracked_ref).touch()
    new.mkdir()
    (old / "guide.md").write_text(f"`{tracked_ref}` and `.worktrees/merge-train`", encoding="utf-8")
    (new / "guide.md").write_text(
        f"`{tracked_ref}` and `.worktrees/merge-train`\n"
        + " ".join(f"`{folder}/absent.txt`" for folder in sorted(folders)), encoding="utf-8")
    checkout(tmp_path, monkeypatch, {old: ["guide.md", tracked_ref], new: ["guide.md"]},
             ignored={f"{folder}/" for folder in folders - {"unignored"}}, ignore_in=old)

    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "guide.md: .worktrees/absent.txt", "guide.md: runtime-env/absent.txt", f"guide.md: {tracked_ref}", "3 newly missing"]


def test_leading_dot_root_matches_only_a_whole_first_segment(tmp_path):
    document = tmp_path / "guide.md"
    document.write_text(
        r"`.venv/x.txt` `a.venv/x.txt` `x/.venv/y.txt` `..venv/x.txt` `a+.venv/x.txt` "
        r"`.venv\Scripts\python.exe` `.venv/Scripts\python.exe` `./lost.txt` `../lost.txt` `lost.txt` `docs/...`",
        encoding="utf-8")
    expected = [(1, ".venv/x.txt"), (1, "./lost.txt"), (1, "../lost.txt")]

    assert list(link_check.missing(document, lambda ref, markdown: False)) == expected
    refs = link_check.compile_ref({".venv"}, workspace=tmp_path)
    assert list(link_check.missing(document, lambda ref, markdown: False, refs=refs)) == expected


def test_dot_relative_link_resolves_from_its_document_only(tmp_path, monkeypatch, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    for tree in (old, new):
        (tree / "docs/sub").mkdir(parents=True)
        (tree / "README.md").touch()
        (tree / "docs/guide.md").write_text("[Near](./README.md) [Up](../README.md)", encoding="utf-8")
        (tree / "docs/sub/deep.md").write_text("[Up](../README.md)", encoding="utf-8")
    (old / "docs/README.md").touch()
    checkout(tmp_path, monkeypatch, {old: ["docs/guide.md", "docs/sub/deep.md"], new: ["docs/guide.md", "docs/sub/deep.md"]})

    # ./README.md has no sibling target in the new checkout; the root README.md must not stand in for it.
    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 1
    assert capsys.readouterr().out.splitlines() == ["docs/guide.md: ./README.md", "docs/sub/deep.md: ../README.md", "2 newly missing"]
    monkeypatch.setattr(link_check, "BASES", (new,))
    assert [ref for _, ref in link_check.missing(new / "docs/guide.md")] == ["./README.md"]


def test_dot_relative_checkout_alias_is_document_relative(tmp_path, monkeypatch):
    tree = tmp_path / "cognia"
    (tree / "docs").mkdir(parents=True)
    (tree / "README.md").touch()
    guide = tree / "docs/guide.md"
    ref = "./cognia/README.md"
    guide.write_text(f"[Guide]({ref})", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {tree: ["docs/guide.md", "README.md"]})
    monkeypatch.setattr(link_check, "BASES", (tmp_path, tree))

    assert not link_check.checkout_exists(tree.resolve(), guide.parent, ref)
    assert link_check.broken(tree) == {("docs/guide.md", ref)}
    assert list(link_check.missing(guide)) == [(1, ref)]


def test_markdown_destination_does_not_use_prose_lookup(tmp_path, monkeypatch):
    tree = tmp_path / "cognia"
    (tree / "docs").mkdir(parents=True)
    (tree / "README.md").touch()
    guide = tree / "docs/guide.md"
    guide.write_text("[Root](README.md) [Alias](cognia/README.md)\nSee cognia/README.md\n", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {tree: ["docs/guide.md", "README.md"]})
    monkeypatch.setattr(link_check, "BASES", (tmp_path, tree))

    assert link_check.broken(tree) == {("docs/guide.md", "README.md"), ("docs/guide.md", "cognia/README.md")}
    assert list(link_check.missing(guide)) == [(1, "README.md"), (1, "cognia/README.md")]


@pytest.mark.parametrize(
    ("text", "ref", "target"),
    [
        pytest.param("See `../records/vanished.txt:12-20`.", "../records/vanished.txt",
                     "manual/records/vanished.txt", id="dot-relative-citation"),
        pytest.param('[Details][d]\n   [d]: docs/vanished.txt "Details"', "docs/vanished.txt",
                     "manual/topic/docs/vanished.txt", id="markdown-definition"),
    ],
)
def test_deleted_document_reference_is_newly_missing(tmp_path, monkeypatch, text, ref, target):
    old, new, live = tmp_path / "old", tmp_path / "new", tmp_path / "live" / "cognia"
    document = "manual/topic/overview.md"
    tracked = {}
    for tree in (old, new, live):
        (tree / document).parent.mkdir(parents=True)
        (tree / document).write_text(text, encoding="utf-8")
        (tree / target).parent.mkdir(parents=True, exist_ok=True)
        (tree / target).touch()
        decoy = "docs/vanished.txt"
        (tree / decoy).parent.mkdir()
        (tree / decoy).touch()
        tracked[tree] = [document, target, decoy]
    checkout(tmp_path, monkeypatch, tracked)

    assert link_check.broken(old) == link_check.broken(new) == set()
    (new / target).unlink()
    tracked[new].remove(target)
    assert link_check.broken(new) - link_check.broken(old) == {(document, ref)}


def test_missing_normalizes_local_references_and_skips_urls(tmp_path):
    document = tmp_path / "topic/overview.md"
    document.parent.mkdir()
    cited = tmp_path / "records/retained.txt"
    cited.parent.mkdir()
    titled = document.parent / "details.txt"
    document.write_text(
        "See `../records/retained.txt:12`.\n"
        '[details]: <details.txt:12-20#summary> "Details"\n'
        "See https://example.org/../lost.txt and https://example.org/?file=../lost.txt\n"
        "[outside]: https://example.org/../lost.txt\n"
        "[anchor]: #summary\n"
        "Also see ./, .. and a.b/../lost.txt.\n",
        encoding="utf-8",
    )
    cited.touch()
    titled.touch()

    assert list(link_check.missing(document)) == []
    cited.unlink()
    titled.unlink()
    assert list(link_check.missing(document)) == [
        (1, "../records/retained.txt"), (2, "details.txt"),
    ]


def test_missing_reports_a_reference_once_per_line(tmp_path):
    document = tmp_path / "overview.md"
    document.write_text(
        "See [notes](./notes.md#intro) and ./notes.md.\n"
        "See ./notes.md, ./notes.md) and ./notes.md;\n",
        encoding="utf-8",
    )

    assert list(link_check.missing(document)) == [(1, "./notes.md"), (2, "./notes.md")]


@pytest.fixture(autouse=True)
def folder_policy(tmp_path, monkeypatch):
    config = tmp_path / "closed_folders.txt"
    config.write_text("# Invented folder policy\n", encoding="utf-8")
    module = sys.modules.get("closed_folders")
    if module is not None:  # Also run the regression cases against the old tool.
        monkeypatch.setattr(module, "CONFIG", config)
    return config


@pytest.mark.parametrize("invalid", ["--root", "-x", "absent.txt", "tree-option", "missing-tree"])
def test_invalid_arguments_stop_before_input_reads(tmp_path, monkeypatch, capsys, invalid):
    guide = tmp_path / "guide.md"
    guide.touch()
    absent = tmp_path / "absent.txt"
    args = {
        "tree-option": ["--tree", str(tmp_path), "--against", "--root"],
        "missing-tree": ["--tree", str(tmp_path), "--against", str(absent)],
    }.get(invalid, [str(guide), str(absent) if invalid == "absent.txt" else invalid])

    def unexpected(*args, **kwargs):
        pytest.fail("invalid arguments reached input processing")

    monkeypatch.setattr(link_check, "files", unexpected)
    monkeypatch.setattr(link_check, "tracked_files", unexpected)
    assert link_check.main(args) == 2
    out, err = capsys.readouterr()
    assert len((out + err).splitlines()) == 1


def test_walk_prunes_closed_paths_before_listing(tmp_path, folder_policy, monkeypatch, capsys):
    root = tmp_path / "scan"
    closed, open_folder = root / "Vault", root / "other" / "Vault"
    for folder in (closed, open_folder):
        folder.mkdir(parents=True)
        (folder / "guide.md").touch()
    folder_policy.write_text(f"{closed.with_name('vAuLt')}\n", encoding="utf-8")
    scandir = os.scandir

    def guarded(path):
        assert Path(path) != closed, "listed a closed directory"
        return scandir(path)

    monkeypatch.setattr(os, "scandir", guarded)
    assert link_check.main([str(root)]) == 0
    assert capsys.readouterr().out == "0 missing in 1 files\n"


@pytest.mark.parametrize("form", ["folder", "file", "dot-dot", "extended"])
def test_closed_arguments_are_refused(tmp_path, folder_policy, form):
    if form == "extended" and os.name != "nt":
        pytest.skip("Windows extended path")
    closed = tmp_path / "Vault"
    closed.mkdir()
    guide = closed / "guide.md"
    guide.touch()
    sibling = tmp_path / "open"
    sibling.mkdir()
    folder_policy.write_text(f"{closed}\n", encoding="utf-8")
    paths = {"folder": closed, "file": guide, "dot-dot": sibling / ".." / "VAULT" / guide.name,
             "extended": "\\\\?\\" + str(guide)}
    if os.name != "nt":
        paths["dot-dot"] = sibling / ".." / closed.name / guide.name
    assert link_check.main([str(paths[form])]) == 2


def test_walk_only_allows_exactly_a_direct_file(tmp_path, folder_policy, capsys):
    closed = tmp_path / "handoffs"
    nested = closed / "nested"
    nested.mkdir(parents=True)
    allowed, blocked = closed / "handoff.md", nested / "handoff.md"
    for path in (allowed, blocked, tmp_path / "visible.md"):
        path.touch()
    folder_policy.write_text(f"walk-only\t{closed}\n", encoding="utf-8")

    assert link_check.main([str(allowed)]) == 0
    assert capsys.readouterr().out == "0 missing in 1 files\n"
    assert link_check.main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == "0 missing in 2 files\n"  # Policy file and visible.md.
    for path in (closed, nested, blocked):
        assert link_check.main([str(path)]) == 2


@pytest.mark.parametrize("state", ["missing", "unreadable"])
def test_unavailable_policy_fails_closed(tmp_path, folder_policy, state, capsys):
    folder_policy.unlink()
    if state == "unreadable":
        folder_policy.mkdir()  # A directory cannot be read as a policy file.
    guide = tmp_path / "guide.md"
    guide.touch()
    assert link_check.main([str(guide)]) == 2
    out, err = capsys.readouterr()
    assert len((out + err).splitlines()) == 1


def test_junction_is_not_walked_or_a_closed_path_bypass(tmp_path, folder_policy, capsys):
    if os.name != "nt":
        pytest.skip("Windows junction")
    scan, target = tmp_path / "scan", tmp_path / "target"
    scan.mkdir()
    target.mkdir()
    (scan / "visible.md").touch()
    (target / "guide.md").touch()
    alias = scan / "alias"
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(target)],
                   check=True, capture_output=True)
    try:
        assert alias.is_junction()
        assert link_check.main([str(alias)]) == 2
        assert link_check.main([str(scan)]) == 0
        assert capsys.readouterr().out.splitlines()[-1] == "0 missing in 1 files"
        folder_policy.write_text(f"{target}\n", encoding="utf-8")
        assert link_check.main([str(alias / "guide.md")]) == 2
    finally:
        alias.rmdir()


def test_tree_skips_tracked_documents_in_closed_folders(tmp_path, folder_policy, monkeypatch, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    hidden = "restricted/guide.md"
    (new / hidden).parent.mkdir(parents=True)
    old.mkdir()
    (new / hidden).write_text("[Link](absent.md)", encoding="utf-8")
    folder_policy.write_text(f"{new / 'restricted'}\n", encoding="utf-8")
    checkout(tmp_path, monkeypatch, {old: [], new: [hidden]})

    assert link_check.main(["--tree", str(new), "--against", str(old)]) == 0
    assert capsys.readouterr().out == "0 newly missing\n"
