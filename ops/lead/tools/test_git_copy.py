"""Offline tests for copying, privacy validation and portable restore."""
from pathlib import Path

import pytest

import git_copy as copy


HERE = Path(__file__).resolve().parent


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def sample(tmp_path):
    workspace = tmp_path / "original"
    pkg = workspace / "_pkg"
    lead = tmp_path / "repo" / "ops" / "lead"
    manifest = copy.Manifest(write(pkg / "tools" / "manifest",
                                   "tools/manifest\ntools/tool.py\nworkspace AGENTS.md\n"
                                   "local tools/notes.txt | local notes\n"))
    workspace_root = workspace.as_posix()
    windows = "J" + ":/sample/resource"
    literal = copy.styled(windows, "backslash")
    escaped = copy.styled(windows, "escaped")
    slash = chr(92)
    body = f"open {workspace_root}/present\n{literal}{slash}file\n{escaped}{slash * 2}file\n"
    write(pkg / "tools" / "tool.py", body)
    write(workspace / "AGENTS.md", workspace_root + "/present\n")
    return pkg, lead, manifest, {"WORKSPACE": workspace_root, "SYSTEM": windows}


def test_manifest_roundtrip(sample, tmp_path, capsys):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    write(pkg / "tools" / "notes.txt", "local")
    assert copy.mirror(pkg, lead, manifest, roots, rules, False) == 0
    tracked = (lead / "tools" / "tool.py").read_text(encoding="utf-8")
    token = lambda name: "{" * 2 + name + "}" * 2
    assert tracked.splitlines() == [
        "open " + token("WORKSPACE") + "/present",
        token("SYSTEM:backslash") + "\\file",
        token("SYSTEM:escaped") + "\\\\file",
    ]
    destination = tmp_path / "target with spaces" / "_pkg"
    new_roots = {"WORKSPACE": destination.parent.as_posix(),
                 "SYSTEM": (tmp_path / "another system").as_posix()}
    assert copy.restore(destination, lead, manifest, new_roots, rules) == 0
    assert (destination.parent / "AGENTS.md").read_text(encoding="utf-8") == (
        new_roots["WORKSPACE"] + "/present\n"
    )
    assert copy.mirror(destination, lead, manifest, new_roots, rules, True) == 0
    assert not (lead / "tools" / "notes.txt").exists()
    write(destination.parent / "AGENTS.md", "local edits")
    assert copy.restore(destination, lead, manifest, new_roots, rules) == 0
    assert "KEPT workspace/AGENTS.md" in capsys.readouterr().out


def test_copy_preflight_blocks_unlisted_and_private_data(sample, capsys):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    write(pkg / "tools" / "unlisted.py", "unknown tool")
    sensitive = ["Q" + ":/unmapped", "synthetic" + "@" + "made-up-mail.com",
                 "session" + "_" + "a" * 18]
    write(pkg.parent / "AGENTS.md", "\n".join(sensitive) + "\n")
    assert copy.mirror(pkg, lead, manifest, roots, rules, False) == 1
    output = capsys.readouterr().out
    assert "UNLISTED tools/unlisted.py" in output
    for number, (kind, value) in enumerate(zip(("drive_path", "email", "session"), sensitive), 1):
        assert f"PRIVATE_DATA workspace/AGENTS.md:{number} {kind} {value}" in output
    assert not lead.exists()


def test_email_allow_rules_and_decorators():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    allowed_domains = ("example.com", "EXAMPLE.ORG", "example.net", "sample.invalid",
                       "sample.example", "sample.test", "users.noreply.github.com")
    allowed = ["demo" + "@" + domain for domain in allowed_domains]
    allowed.append("noreply" + "@" + "anthropic.com")
    non_addresses = ["@pytest.mark.live", "`@pytest.mark.live`", "**@someone.team**",
                     "demo" + "@" + "sample.c", "demo" + "@" + "sample.c0m"]
    assert not list(copy.findings("sample", " ".join(allowed + non_addresses), rules))

    blocked = ["first.last+tag" + "@" + "example.com.au", "demo" + "@" + "anthropic.com"]
    line = f"{blocked[0]}, {allowed[0]}, {blocked[1]}."
    assert list(copy.findings("sample", line, rules)) == [
        f"PRIVATE_DATA sample:1 email {address}" for address in blocked
    ]


def test_drive_path_allow_rules_apply_to_exact_prefix_components():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    examples = ("Users/you", "Users/YourName", "src/cognia", "Cognia",
                "cognia-backup-1", "path/to", "...")
    for example in examples:
        allowed = "Q" + ":/" + example + "/file"
        for style in (None, "backslash", "escaped"):
            assert not list(copy.findings("sample", copy.styled(allowed, style), rules))

    allowed = "Q" + ":/Users/you/file"
    blocked = ["Q" + ":/Users/young/file", "Q" + ":/CogniaActual/file",
               "Q" + ":/work/Cognia/file"]
    assert list(copy.findings("sample", " ".join([allowed, *blocked]), rules)) == [
        f"PRIVATE_DATA sample:1 drive_path {path}" for path in blocked
    ]
    spaced = "Q" + ":/Cognia Private/file"
    assert list(copy.findings("sample", f'"{spaced}"', rules)) == [
        f"PRIVATE_DATA sample:1 drive_path {spaced}"
    ]


def test_finding_preview_is_at_most_40_characters():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    path = "Q" + ":/" + "x" * 37
    line = f"{path} {path}-longer"
    assert list(copy.findings("sample", line, rules)) == [
        f"PRIVATE_DATA sample:1 drive_path {path}",
        f"PRIVATE_DATA sample:1 drive_path {path[:37]}...",
    ]


def test_restore_refuses_unlisted_files_without_writing(sample, tmp_path):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert copy.mirror(pkg, lead, manifest, roots, rules, False) == 0
    write(lead / "tools" / "unlisted.py", "unknown tool")
    target = tmp_path / "restore"
    with pytest.raises(ValueError, match="unlisted clone file"):
        copy.restore(target / "_pkg", lead, manifest, roots, rules)
    assert not target.exists()


def test_encoder_prefers_specific_root_and_observes_boundaries():
    prefix = "J" + ":/sample"
    convert = copy.encoder({"HOST": prefix, "WORKSPACE": prefix + "/work"})
    expected = "{" * 2 + "WORKSPACE" + "}" * 2
    assert convert(prefix + "/work/script") == expected + "/script"
    assert convert(prefix + "-backup") == prefix + "-backup"


def test_hint_only_root_gets_a_portable_bootstrap_path(tmp_path):
    specs = copy.template(HERE / "git_copy.roots.example")
    pkg = tmp_path / "_pkg"
    roots = copy.default_roots(pkg, tmp_path / "repo", specs)
    assert roots["PRACTICE_HOST"] == tmp_path / ".local" / "practice-host"


def test_manifest_does_not_walk_excluded_private_directory(sample, monkeypatch):
    pkg, _, _, _ = sample
    manifest = copy.Manifest(write(pkg / "manifest",
                                   "plan/audit/*\nlocal plan/audit/_private* | owner-only\n"))
    write(pkg / "plan" / "audit" / "report", "sample")
    excluded = pkg / "plan" / "audit" / "_private-test"
    excluded.mkdir()
    original = Path.iterdir

    def checked_iterdir(path):
        assert path != excluded
        return original(path)

    monkeypatch.setattr(Path, "iterdir", checked_iterdir)
    selected, problems = manifest.source(pkg)
    assert "plan/audit/report" in selected
    # No tools are copied by this fixture's manifest.
    assert all(problem.startswith("UNLISTED tools/") for problem in problems)
