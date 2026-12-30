import runpy
import sys
from fnmatch import fnmatchcase
from pathlib import Path
from shutil import copyfile

import pytest

import closed_folders


@pytest.fixture
def policies(tmp_path, monkeypatch):
    public = tmp_path / "closed_folders.txt"
    public.write_text("# Invented folder policy\n", encoding="utf-8")
    monkeypatch.setattr(closed_folders, "CONFIG", public)
    return public, public.with_name("closed_folders.local.txt")


def test_local_entry_and_public_entry_both_prune_descendants(tmp_path, policies):
    public, local = policies
    root = tmp_path / "scan"
    local_folder = root / "local"
    public_folder = root / "public"
    visible_folder = root / "local-neighbor"
    for folder in (local_folder, public_folder, visible_folder):
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "guide.md").touch()
    public.write_text(f"{public_folder}\n", encoding="utf-8")
    local.write_text(f"# Invented local policy\n\n {local_folder} \n", encoding="utf-8")

    for folder in (local_folder, public_folder):
        assert closed_folders.is_closed(folder)
        assert closed_folders.is_closed(folder / "nested" / "guide.md", explicit_file=True)
    assert [Path(here) for here, _, _ in closed_folders.walk(root)] == [
        root, visible_folder, visible_folder / "nested",
    ]


def test_local_walk_only_allows_only_explicit_immediate_files(tmp_path, policies):
    _, local = policies
    root = tmp_path / "scan"
    folder = root / "local"
    nested = folder / "nested"
    nested.mkdir(parents=True)
    direct = folder / "guide.md"
    descendant = nested / "guide.md"
    direct.touch()
    descendant.touch()
    local.write_text(f"walk-only\t{folder}\n", encoding="utf-8")

    assert closed_folders.is_closed(folder, explicit_file=True)
    assert closed_folders.is_closed(direct)
    assert not closed_folders.is_closed(direct, explicit_file=True)
    assert closed_folders.is_closed(descendant, explicit_file=True)
    assert [(Path(here), dirs, files) for here, dirs, files in closed_folders.walk(root)] == [
        (root, [], []),
    ]


def test_missing_local_file_keeps_public_policy(tmp_path, policies):
    public, local = policies
    folder = tmp_path / "public"
    public.write_text(f"{folder}\n", encoding="utf-8")

    assert not local.exists()
    assert closed_folders.is_closed(folder)
    assert not closed_folders.is_closed(tmp_path / "visible")


def test_invalid_local_line_reports_its_file_and_line(policies):
    _, local = policies
    local.write_text("# Invented local policy\n\nwalk-only\trelative\n", encoding="utf-8")

    with pytest.raises(ValueError) as error:
        closed_folders.is_closed(local.parent)
    assert str(error.value) == "closed_folders.local.txt:3: expected an absolute folder"


def test_non_ascii_local_names_are_compared_case_insensitively(tmp_path, policies):
    _, local = policies
    folder = tmp_path / "Straße"
    folder.mkdir()
    local.write_text(f"{folder}\n", encoding="utf-8")

    assert closed_folders.is_closed(tmp_path / "STRASSE" / "guide.md")
    assert not closed_folders.is_closed(tmp_path / "STRASE" / "guide.md")


@pytest.mark.parametrize("policy_index", [0, 1], ids=["public", "local"])
@pytest.mark.parametrize(
    "policy_name, disk_name",
    [("Caf\u00e9", "Cafe\u0301"), ("Cafe\u0301", "Caf\u00e9")],
    ids=["composed-policy", "decomposed-policy"],
)
def test_canonically_equivalent_names_are_closed(tmp_path, policies, policy_index, policy_name, disk_name):
    root = tmp_path / "scan"
    folder = root / disk_name
    folder.mkdir(parents=True)
    file = folder / "guide.md"
    file.touch()
    policies[policy_index].write_text(f"{root / policy_name}\n", encoding="utf-8")

    assert closed_folders.is_closed(file, explicit_file=True)
    assert [(Path(here), dirs, files) for here, dirs, files in closed_folders.walk(root)] == [
        (root, [], []),
    ]


@pytest.mark.parametrize("policy_index", [0, 1], ids=["public", "local"])
@pytest.mark.parametrize("header", ["", "# Invented folder policy\n"], ids=["entry", "comment"])
def test_policy_accepts_utf8_bom(tmp_path, policies, policy_index, header):
    folder = tmp_path / "closed"
    policies[policy_index].write_text(f"{header}{folder}\n", encoding="utf-8-sig")

    assert closed_folders.is_closed(folder)


def test_git_copy_list_excludes_local_policy():
    here = Path(__file__).resolve().parent
    manifest = here / "git_copy.list"
    if not manifest.is_file():
        candidates = (parent / "tools" / manifest.name for parent in here.parents)
        manifest = next((path for path in candidates if path.is_file()), None)
    assert manifest is not None, "git_copy.list not found"
    copied = {
        line.casefold()
        for line in map(str.strip, manifest.read_text(encoding="utf-8-sig").splitlines())
        if line and not line.startswith(("#", "local ", "repo-only ", "workspace "))
    }
    assert "tools/closed_folders.txt" in copied, "git_copy.list must copy the public policy"
    local = f"tools/{closed_folders.LOCAL_CONFIG_NAME}".casefold()
    assert not any(fnmatchcase(local, pattern) for pattern in copied), "git_copy.list copies the local policy"


@pytest.fixture
def installed_copy(tmp_path, monkeypatch):
    tools = tmp_path / "_pkg" / "tools"
    tools.mkdir(parents=True)
    source = Path(__file__).resolve().parent
    for name in ("closed_folders.py", "closed_folders.txt", Path(__file__).name):
        copyfile(source / name, tools / name)

    monkeypatch.syspath_prepend(str(tools))
    monkeypatch.delitem(sys.modules, "closed_folders")
    return tools


def test_git_copy_list_excludes_local_policy_when_installed(installed_copy):
    tools = installed_copy
    (tools / "git_copy.list").write_text(
        "tools/closed_folders.txt\n"
        "local tools/closed_folders.local.txt | machine-specific policy\n",
        encoding="utf-8",
    )

    installed = runpy.run_path(str(tools / Path(__file__).name))
    assert installed["closed_folders"].CONFIG.parent == tools
    installed["test_git_copy_list_excludes_local_policy"]()


@pytest.mark.parametrize(
    "entries, message",
    [
        ("tools/closed_folders.txt\nTOOLS/CLOSED_FOLDERS.*.TXT\n", "copies the local policy"),
        (
            "archive/closed_folders.txt\n"
            "repo-only tools/closed_folders.txt | maintained in the clone\n"
            "workspace closed_folders.txt\n",
            "must copy the public policy",
        ),
    ],
    ids=["local-glob", "public-not-copied"],
)
def test_git_copy_list_rejects_wrong_policy_entries(installed_copy, entries, message):
    tools = installed_copy
    (tools / "git_copy.list").write_text(entries, encoding="utf-8")

    installed = runpy.run_path(str(tools / Path(__file__).name))
    with pytest.raises(AssertionError, match=message):
        installed["test_git_copy_list_excludes_local_policy"]()
