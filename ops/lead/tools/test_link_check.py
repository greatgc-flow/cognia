import subprocess
from pathlib import Path
from types import SimpleNamespace

import link_check


def checkout(tmp_path, monkeypatch, tracked, ignored=()):
    def ls_files(args, **kwargs):
        names = tracked.get(Path(args[2]), [])
        if args[3] == "check-ignore":
            return SimpleNamespace(returncode=0 if args[-1] in ignored else 1)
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
