import subprocess
from pathlib import Path
from types import SimpleNamespace

import link_check


def checkout(tmp_path, monkeypatch, tracked, ignored=()):
    def ls_files(args, **kwargs):
        assert args[:6] == ["git", "-C", args[2], "ls-files", "-z", "--"]
        names = tracked[Path(args[2])]
        if args[6:]:
            names = [name for name in names if Path(name).suffix in (".md", ".txt")]
        return SimpleNamespace(stdout="\0".join(names) + "\0")

    monkeypatch.setattr(subprocess, "run", ls_files)
    monkeypatch.setattr(link_check, "WORK", tmp_path / "live")
    monkeypatch.setattr(link_check, "ignored", lambda tree, relative: relative.as_posix() in ignored)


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
        (tree / "docs/guide.md").write_text("\n".join(f"[Guide]({ref})" for ref in refs), encoding="utf-8")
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
    checkout(tmp_path, monkeypatch, {old: [], new: []}, ignored={".venv/python.exe", ".venv/absent.exe"})

    # Ignored and present in the working checkout: found from a lane checkout that has no copy of it.
    assert link_check.checkout_exists(new.resolve(), new / "docs", kept)
    assert link_check.checkout_exists(new.resolve(), new / "docs", "cognia/.venv/python.exe")
    # Ignored but absent everywhere, and a tracked path that only the working checkout still has: both missing.
    assert not link_check.checkout_exists(new.resolve(), new / "docs", gone)
    assert not link_check.checkout_exists(new.resolve(), new / "docs", (live / "cognia/docs/tracked.md").as_posix())
